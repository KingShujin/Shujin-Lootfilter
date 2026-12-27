"""Standalone price popup and full item inspector for Evi Market Adaptive."""

import argparse
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes as wt
from functools import lru_cache
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from queue import Empty, Queue, SimpleQueue
import sqlite3
import subprocess
from threading import Thread
import time
import tkinter as tk
from tkinter import ttk
import webbrowser

from evi_craft_advice import (
    CraftAssessment, actions, assess_craft, best_preview, budget, cost, evaluate, fresh, gamble, locked, rare_affix_room,
    identified_cohort, preview_craft, supported,
    assess_exalt, exalt_scenarios, rare_prefix_suffix_advice,
)
from evi_loot_policy import (GEAR, NATIVE_RARITY_BORDERS, QUEST_ITEM_KINDS, QUEST_STYLE,
                             RARITIES, item_category, rgb_hex, tier_index)
from evi_craft_results import arm, compare_roll, observed_rate, recent_result, record
from evi_filter_reload import CLIENTS, Windows, read_json
from evi_item_pricing import (
    ITEMS_CACHE, NONMARKET_CLASSES, STATS_CACHE, Quote, TradeRateLimited, canonical_base, chaos, compare,
    comparable_query, parse_item, quote_item, stats_choices, trade_catalog, trade_url,
)
from market_currency_settings import SNAPSHOT_PATH, STATE_DIR, atomic_write


PREFERENCES = STATE_DIR / "price-tooltip-settings.json"
STATUS = STATE_DIR / "price-tooltip-status.json"
TASK = "Evi Market Adaptive - Item Tooltip"
WORKER = Path(__file__).with_name("evi_market_hover.exe")
SURFACE = "#192324"
BORDER = "#354743"
INK = "#eef2ee"
VALUE = "#9fe8c5"
MUTED = "#aab9b4"
TOOLTIP_BG = "#10151e"
TOOLTIP_BORDER = "#69778d"
TOOLTIP_RULE = "#303b50"
TOOLTIP_TEXT = "#e8edf6"
TOOLTIP_MUTED = "#b1bacb"
MOD_PRIORITIES = ("level of", "movement speed", "energy shield", "spell damage", "attack speed",
                  "cast speed", "critical", "physical damage", "maximum life", "spirit", "resistance")
ERRORS = (OSError, ValueError, KeyError, ArithmeticError, subprocess.SubprocessError)


def preferences():
    return {"enabled": True, "hover": True, "craft_advice": True,
            "show_rolls": True, "show_craft_results": True,
            "craft_budget": "5", "craft_margin": "1", **read_json(PREFERENCES)}


def save_preferences(**changes):
    atomic_write(PREFERENCES, json.dumps({**preferences(), **changes}))


def nearby(first, second, tolerance=5):
    return first is not None and second is not None and max(
        abs(x - y) for x, y in zip(first, second)) <= tolerance


def mod_priority(mod):
    text = mod.casefold()
    return next((i for i, keyword in enumerate(MOD_PRIORITIES) if keyword in text), len(MOD_PRIORITIES))


def craft_money(value, divine):
    return f"{value / divine:.3g} div" if divine and value >= divine else chaos(value)


def craft_heading(assessment, divine):
    if assessment.gain is not None:
        title = f"Craft upside · +{craft_money(assessment.gain, divine)} modeled"
    elif assessment.target_ask is not None:
        title = f"Finished target · {craft_money(assessment.target_ask, divine)} low ask"
    else:
        title = assessment.heading or ("Craft candidate" if assessment.confidence == "potential" else "Craft review")
    rank = tier_index(GEAR, assessment.gain, divine)
    return title, RARITIES[rank].hex


def hover_craft_advice(item):
    """Describe applicable steps using item state only."""
    if not supported(item):
        return ""
    if item.unidentified:
        return "Identify this item to see its modifiers."
    if reason := locked(item):
        return reason.split(" · ", 1)[0]
    if item.rarity == "Rare":
        room = rare_affix_room(item)
        if room and sum(room):
            side = "prefix or suffix" if all(room) else "prefix" if room[0] else "suffix"
            return f"Exalted Orb can add a {side}."
        if room:
            return "All affix slots are full. Replacing a modifier can remove a good roll."
    if item.rarity in ("Normal", "Magic", "Rare") and not item.affixes and item.rarity != "Normal":
        return "Inspect advanced modifiers to check open affix slots."
    eligible_currencies = (
        "Orb of Transmutation", "Orb of Alchemy", "Orb of Augmentation", "Regal Orb",
        "Lesser Jeweller's Orb", "Greater Jeweller's Orb", "Perfect Jeweller's Orb", "Artificer's Orb",
    )
    results = [f"{step.currency} · {step.effect}" for step in actions(item)
               if step.currency in eligible_currencies]
    return "\n".join(results[:2])


def lookup_gear(item, snapshot, after_identification=False):
    items = trade_catalog(ITEMS_CACHE, "items")
    base = canonical_base(item, items)
    if item.unidentified and after_identification and item.rarity in ("Magic", "Rare") and supported(item):
        result = compare(snapshot["league"], identified_cohort(item, base), snapshot)
        if result.asks:
            return Quote("After identification · " + result.headline, result.detail,
                         "Trade · revealed same-base asks; hidden rolls can vary", result.asks)
        return Quote("Identify to price this item", "No usable revealed same-base prices.",
                     result.source)
    intrinsic = replace(item, mods=tuple(mod for mod in item.mods if not mod.endswith(" (rune)")))
    options = stats_choices(intrinsic, trade_catalog(STATS_CACHE, "stats")) if intrinsic.mods and not item.unidentified else []
    selected = sorted(options, key=lambda entry: mod_priority(entry[0]))[:3]
    result = compare(snapshot["league"], comparable_query(item, base, [option[1] for option in selected]), snapshot)
    if not result.headline.endswith("ask"):
        return result
    scope = "ground drop · base only" if item.on_ground else (
        "visible tooltip only" if item.visible_tooltip_only else "unidentified base only" if item.unidentified else
         f"{len(selected)} visible mods selected" if selected else "base and visible properties")
    return replace(result, source=result.source + " · " + scope)


def lookup_hover(item, snapshot, show_craft, crafts, maximum, margin, scenarios=()):
    quote = lookup_gear(item, snapshot, show_craft)
    if not (crafts or scenarios):
        return quote, None
    results = []
    try:
        base = canonical_base(item, trade_catalog(ITEMS_CACHE, "items"))
        definitions = trade_catalog(STATS_CACHE, "stats") if item.mods and not item.is_gem else []

        @lru_cache(maxsize=4)
        def same_query(league, encoded, explicit_rows):
            return compare(league, json.loads(encoded), snapshot, explicit_rows)

        def matched_market(league, query, _snapshot, explicit_rows):
            return same_query(league, json.dumps(query, sort_keys=True), explicit_rows)

        if scenarios:
            return quote, assess_exalt(item, base, scenarios, snapshot, definitions, maximum, margin, matched_market)
        for craft in crafts:
            results.append(assess_craft(item, base, craft, snapshot, definitions, maximum, margin, matched_market))
    except ERRORS:
        if not results:
            return quote, CraftAssessment("Craft comparison unavailable · check again in Craft advice")
    best = max(results, key=lambda verdict: (verdict.gain is not None, verdict.gain or 0,
                                             verdict.confidence == "potential"))
    if best.gain is None and (affix_advice := rare_prefix_suffix_advice(item, snapshot, maximum)):
        best = replace(best, message=f"{best.message}\n{affix_advice}")
    return quote, best



class MonitorInfo(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


def popup_position(area, pointer, size, tooltip_span=None):
    left, top, right, bottom = area
    width, height = size
    gap = 3
    if tooltip_span is None or width > right - left or height > bottom - top:
        return None

    (panel_left, panel_top, panel_right), blockers = tooltip_span[:2]
    anchor_y = max(top, min(bottom - height, panel_top))
    edges = ((panel_left - width - gap, panel_left - left),
             (panel_right + gap, right - panel_right))
    for candidate, _ in sorted(edges, key=lambda edge: edge[1], reverse=True):
        if not left <= candidate <= right - width:
            continue
        if any(candidate < end and candidate + width > start for start, end in blockers):
            continue
        return candidate, anchor_y
    # A socketed augment reports its own bottom edge. Keep its card attached
    # underneath when the host takes one side and the screen edge takes the other.
    if len(tooltip_span) > 2:
        panel_bottom = tooltip_span[2]
        aligned = max(left, min(right - width, panel_left))
        if panel_bottom + height + gap <= bottom and all(
                aligned + width <= start or aligned >= end for start, end in blockers):
            return aligned, panel_bottom + gap
    return None


class Popup:
    def __init__(self, root, system):
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        frame = tk.Frame(self.window, background=TOOLTIP_BG, highlightthickness=3,
                         highlightbackground=TOOLTIP_BORDER, highlightcolor=TOOLTIP_BORDER, padx=14, pady=10)
        self.frame = frame
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, minsize=270, weight=1)

        def line(row, color, size, weight="normal", pady=0):
            label = tk.Label(frame, background=TOOLTIP_BG, foreground=color,
                             font=("Segoe UI", size, weight), wraplength=370, anchor="w",
                             justify="left", padx=0, pady=0)
            label.grid(row=row, column=0, sticky="ew", pady=pady)
            return label

        self.title = line(0, TOOLTIP_TEXT, 12, "bold")
        self.item_type = line(1, TOOLTIP_MUTED, 10, "bold", pady=(2, 0))
        self.category = line(2, TOOLTIP_TEXT, 9, "bold", pady=(4, 0))
        self.details = line(3, TOOLTIP_MUTED, 9, pady=(6, 0))
        self.craft_rule = tk.Frame(frame, background=TOOLTIP_RULE, height=1)
        self.craft_rule.grid(row=7, column=0, sticky="ew", pady=(8, 7))
        self.craft_title = line(8, TOOLTIP_TEXT, 9, "bold")
        self.rolls = line(9, TOOLTIP_MUTED, 8, pady=(3, 0))
        self.advice = line(10, TOOLTIP_TEXT, 9, pady=(4, 0))
        self.outcome_heading = line(11, TOOLTIP_TEXT, 9, "bold", pady=(8, 0))
        self.outcome = line(12, TOOLTIP_TEXT, 9, pady=(3, 0))
        self.system = system
        self.user = system.user
        self.user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        self.user.GetAncestor.restype = wt.HWND
        self.user.GetWindowLongPtrW.argtypes = [wt.HWND, ct.c_int]
        self.user.GetWindowLongPtrW.restype = ct.c_ssize_t
        self.user.SetWindowLongPtrW.argtypes = [wt.HWND, ct.c_int, ct.c_ssize_t]
        self.user.SetWindowLongPtrW.restype = ct.c_ssize_t
        self.user.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
        self.user.MonitorFromPoint.restype = wt.HANDLE
        self.user.GetMonitorInfoW.argtypes = [wt.HANDLE, ct.POINTER(MonitorInfo)]
        self.user.GetCursorPos.argtypes = [ct.POINTER(wt.POINT)]
        self.user.SetWindowPos.argtypes = [
            wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT]
        self.user.ShowWindow.argtypes = [wt.HWND, ct.c_int]
        self.pointer = None

    def cursor(self):
        point = wt.POINT()
        self.user.GetCursorPos(ct.byref(point))
        return point.x, point.y

    def render(self, item, advice, outcome=None, *, category=GEAR, show_rolls=True):
        native = NATIVE_RARITY_BORDERS.get(item.rarity)
        item_type = " · ".join(part for part in (
            f"PoE {item.rarity}" if native else item.rarity if item.rarity != "Unknown" else "",
            item.base if item.base != item.name else "",
            f"Item level {item.item_level}" if item.item_level else "",
        ) if part)
        quest = item.item_class.casefold() in QUEST_ITEM_KINDS
        neutral = RARITIES[tier_index(category, None, None)]
        outline = rgb_hex(QUEST_STYLE.border if quest else native or neutral.border)
        self.frame.configure(highlightbackground=outline, highlightcolor=outline)
        self.item_type.configure(foreground=outline if native or quest else TOOLTIP_MUTED)
        self.title.configure(foreground=QUEST_STYLE.hex if quest else neutral.hex)
        self.category.configure(foreground=QUEST_STYLE.hex if quest else neutral.hex)
        mods = [mod for mod in item.mods if not mod.endswith(" (rune)")]
        rolls, details = "", ""
        if mods and not item.unidentified:
            if supported(item) and show_rolls:
                rolls = "Visible rolls\n" + "\n".join(sorted(mods, key=mod_priority)[:4])
                if item.affixes:
                    rolls += f"\n{item.affixes.count('prefix')} prefixes · {item.affixes.count('suffix')} suffixes"
            elif not supported(item):
                details = "\n".join(mods[:3])
        if outcome:
            self.outcome_heading.configure(foreground="#76df73" if outcome.hit else "#ff8a86")
        for label, value in (
            (self.title, item.name), (self.item_type, item_type),
            (self.category, "Quest item" if quest else category),
            (self.details, details), (self.craft_title, "Craft review" if advice else ""),
            (self.rolls, rolls), (self.advice, advice),
            (self.outcome_heading, outcome.title if outcome else ""),
            (self.outcome, outcome.body if outcome else ""),
        ):
            label.configure(text=value)
            if value:
                label.grid()
            else:
                label.grid_remove()
        if advice or rolls:
            self.craft_rule.grid()
        else:
            self.craft_rule.grid_remove()

    def show(self, item, pointer, advice="", outcome=None, tooltip_span=None, **classification):
        self.render(item, advice, outcome, **classification)
        self.window.update_idletasks()
        native = self.user.GetAncestor(self.window.winfo_id(), 2)
        self.user.SetWindowLongPtrW(native, -20, self.user.GetWindowLongPtrW(native, -20)
                                    | 0x08000000 | 0x00000080 | 0x00000020)
        monitor = self.user.MonitorFromPoint(wt.POINT(*pointer), 2)
        info = MonitorInfo()
        info.size = ct.sizeof(MonitorInfo)
        if self.user.GetMonitorInfoW(monitor, ct.byref(info)):
            rect = info.work
            area = (rect.left, rect.top, rect.right, rect.bottom)
        else:
            area = (0, 0, self.window.winfo_screenwidth(), self.window.winfo_screenheight())
        size = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
        position = popup_position(area, pointer, size, tooltip_span)
        if position is None:
            self.hide()
            return
        x, y = position
        self.window.deiconify()
        self.user.SetWindowPos(native, -1, x, y, *size, 0x0010 | 0x0040)
        self.user.ShowWindow(native, 4)
        self.pointer = pointer

    def hide(self):
        if self.pointer is not None:
            self.window.withdraw()
            self.pointer = None


def decode_hover(data):
    if data and data.get("diagnostic") not in ("moving-or-input-held", "no-tooltip-markers", "legacy"):
        logging.info("Hover acquisition: %s", data.get("diagnostic"))
    layout = data.get("tooltipSpan") if data else None
    span = None
    if isinstance(layout, dict):
        main, blockers = layout.get("Main"), layout.get("Blockers")
        if (isinstance(main, list) and len(main) == 3
                and all(type(value) is int for value in main) and main[0] < main[2]
                and isinstance(blockers, list)):
            span = (tuple(main), tuple(tuple(row) for row in blockers
                                      if isinstance(row, list) and len(row) == 2
                                      and all(type(value) is int for value in row) and row[0] < row[1]))
            bottom = layout.get("Bottom")
            if type(bottom) is int and bottom > main[1] and bottom != 0:
                span += (bottom,)
    if data and data.get("itemText"):
        return parse_item(data["itemText"]), True, span
    if data and (visible := data.get("ground") or data.get("tooltip")):
        name, base, rarity = visible["Name"], visible.get("Base"), visible["Rarity"]
        flags = ("\nUnidentified" if visible.get("Unidentified") else "")
        flags += "\nCorrupted" if visible.get("Corrupted") else ""
        title = f"{name}\n{base}" if base and name != base else name
        count = max(1, int(visible["Count"]))
        kind = visible.get("ItemClass") or ("Equipment" if base else "Stackable Currency")
        item = parse_item(f"Item Class: {kind}\nRarity: {rarity}\n{title}\n--------\n"
                          f"Stack Size: {count}/{count}\nItem Level: {visible.get('ItemLevel', 0)}"
                          f"\nUnidentified Tier: {visible.get('Tier', 0)}\nGem Level: {visible.get('GemLevel', 0)}"
                          f"{flags}")
        if item:
            effect = visible.get("Effect")
            return replace(item, on_ground="ground" in data, visible_tooltip_only="tooltip" in data,
                           mods=(effect,) if isinstance(effect, str) and effect else ()), False, span
    if data and data.get("uniqueBase"):
        return parse_item(f"Item Class: Equipment\nRarity: Unique\n{data['name']}\n{data['uniqueBase']}"), False, span
    if data and data.get("name"):
        return parse_item(f"Item Class: Currency\nRarity: Currency\n{data['name']}"
                          f"\n--------\nStack Size: {data['count']}/{data['count']}"), False, span
    return None, False, None


def read_hover(point, preview=None):
    if not WORKER.is_file():
        return None, False, None
    args = [str(WORKER), str(SNAPSHOT_PATH), "--full-item"]
    try:
        if preview is None:
            reply = subprocess.run(args, input=f"{point[0]} {point[1]}\n", capture_output=True,
                                   text=True, encoding="utf-8", timeout=4,
                                   creationflags=subprocess.CREATE_NO_WINDOW, check=True)
            return decode_hover(json.loads(reply.stdout))

        packets = Queue()
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW) as process:
            def receive():
                try:
                    for line in process.stdout:
                        packets.put(line)
                finally:
                    packets.put(None)

            Thread(target=receive, daemon=True).start()
            deadline = time.monotonic() + 4
            try:
                process.stdin.write(f"{point[0]} {point[1]} preview\n")
                process.stdin.close()
                while True:
                    line = packets.get(timeout=max(0, deadline - time.monotonic()))
                    if line is None:
                        return None, False, None
                    data = json.loads(line)
                    packet = decode_hover(data)
                    if not (data and data.get("preview")):
                        return packet
                    if packet[0] and packet[2]:
                        preview(packet)
            finally:
                if process.poll() is None:
                    process.kill()
    except (*ERRORS, Empty):
        return None, False, None


class Watcher:
    def __init__(self, root, game_directory):
        self.root, self.game_directory = root, game_directory
        self.system = Windows()
        self.popup = Popup(root, self.system)
        self.mouse = self.system.user
        self.mouse.GetAsyncKeyState.argtypes = [ct.c_int]
        self.mouse.GetAsyncKeyState.restype = ct.c_short
        self.mouse.GetClipboardSequenceNumber.restype = wt.DWORD
        self.mouse.GetClientRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
        self.mouse.ClientToScreen.argtypes = [wt.HWND, ct.POINTER(wt.POINT)]
        self.last_sequence = self.mouse.GetClipboardSequenceNumber()
        self.snapshot_stamp = None
        self.data = {}
        self.pid = None
        self.game_valid = False
        self.hover_point = None
        self.tooltip_anchor = None
        self.inspect_keys = (False, False)
        self.hover_retried = False
        self.hover_wait = self.pref_wait = 0
        self.pending = None
        self.copied = None
        self.preview_packets = SimpleQueue()
        self.pref = preferences()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="EviHover")
        self.last_seen = ""
        self.root.after(35, self.poll)

    def status(self, message):
        if message != self.last_seen:
            atomic_write(STATUS, json.dumps({"message": message}, ensure_ascii=False))
            self.last_seen = message

    def snapshot(self):
        if SNAPSHOT_PATH.is_file():
            stamp = SNAPSHOT_PATH.stat().st_mtime_ns
            if stamp != self.snapshot_stamp:
                self.data = read_json(SNAPSHOT_PATH)
                self.snapshot_stamp = stamp
        return self.data

    def over_game(self, hwnd, point):
        rect, origin = wt.RECT(), wt.POINT()
        if not self.mouse.GetClientRect(hwnd, ct.byref(rect)) or not self.mouse.ClientToScreen(hwnd, ct.byref(origin)):
            return False
        return (origin.x <= point[0] < origin.x + rect.right
                and origin.y <= point[1] < origin.y + rect.bottom)

    def render_hover(self, item, native, point, *, preview=False):
        self.show(item, point, native)
        if not preview:
            logging.info("Hover tooltip shown: rarity=%s unidentified=%s native=%s visual=%s ground=%s",
                         item.rarity, item.unidentified, native, item.visible_tooltip_only, item.on_ground)

    def matching_anchor(self, item, point):
        anchor = self.tooltip_anchor
        if anchor and nearby(anchor[0], point, 5) and anchor[2].name.casefold() == item.name.casefold():
            return anchor[1]
        return None

    def show(self, item, point, native=True):
        span = self.matching_anchor(item, point)
        if not span:
            self.popup.hide()
            return
        snapshot = self.snapshot()
        advice = hover_craft_advice(item) if self.pref["craft_advice"] else ""
        outcome = recent_result(snapshot.get("league"), item) if native and self.pref.get("show_craft_results", True) else None
        self.popup.show(item, point, advice, outcome, tooltip_span=span,
                        category=item_category(item, snapshot), show_rolls=self.pref.get("show_rolls", True))

    def poll(self):
        try:
            self.check()
        except ERRORS:
            self.popup.hide()
            self.status("Item tooltip is waiting for the game.")
        finally:
            self.root.after(35, self.poll)

    def check(self):
        now = time.monotonic()
        if now >= self.pref_wait:
            self.pref = preferences()
            self.pref_wait = now + 1
        hwnd, pid = self.system.foreground()
        if pid != self.pid:
            self.pid = pid
            image = self.system.image(pid) if pid else None
            self.game_valid = bool(image and image.name.casefold() in CLIENTS
                                   and image.parent == self.game_directory)
        sequence = self.mouse.GetClipboardSequenceNumber()
        if not self.game_valid or not (self.pref["enabled"] or self.pref["hover"]):
            self.last_sequence = sequence
            self.hover_point = self.tooltip_anchor = self.copied = None
            self.popup.hide()
            self.status("Item tooltip is waiting for foreground PoE 2." if not self.game_valid
                        else "Both item tooltip modes are off.")
            return
        self.status("Item tooltip ready in PoE 2. Automatic pricing is off.")
        pointer = self.popup.cursor()
        clicking = self.mouse.GetAsyncKeyState(1) < 0
        inspect_keys = tuple(self.mouse.GetAsyncKeyState(key) < 0 for key in (0x10, 0x12))
        if inspect_keys != self.inspect_keys:
            self.inspect_keys = inspect_keys
            self.tooltip_anchor = self.copied = None
            self.popup.hide()
            self.hover_wait = now + 0.045
        if clicking:
            self.hover_point = self.tooltip_anchor = self.copied = None
            self.popup.hide()
        if self.popup.pointer and not nearby(pointer, self.popup.pointer):
            self.popup.hide()
        if self.copied and not nearby(self.copied[0], pointer, 5):
            self.copied = None
        if self.pending:
            expected, expected_keys, future = self.pending
            current = ((self.pref["hover"] or self.copied) and not clicking and expected_keys == inspect_keys
                       and nearby(expected, pointer) and self.system.foreground() == (hwnd, pid))
            while not self.preview_packets.empty():
                item, native, span = self.preview_packets.get_nowait()
                if current and not future.done() and item and span:
                    if self.copied:
                        copied = self.copied[1]
                        if copied.name.casefold() == item.name.casefold():
                            item, native = copied, True
                        elif not self.pref["hover"]:
                            continue
                    self.tooltip_anchor = (pointer, span, item, native)
                    self.render_hover(item, native, pointer, preview=True)
            if not future.done():
                return
            self.pending = None
            item, native, span = future.result()
            if native:
                self.last_sequence = self.mouse.GetClipboardSequenceNumber()
            if current:
                copied = self.copied[1] if self.copied else None
                if copied and item and copied.name.casefold() == item.name.casefold():
                    item, native = copied, True
                elif copied and not self.pref["hover"]:
                    item = None
                if item and span:
                    self.copied = None
                    if self.tooltip_anchor and nearby(self.tooltip_anchor[0], pointer):
                        previous_item, previous_native = self.tooltip_anchor[2:]
                        if previous_native and not native and item.name.casefold() == previous_item.name.casefold():
                            item, native = previous_item, previous_native
                    self.tooltip_anchor = (pointer, span, item, native)
                    self.render_hover(item, native, pointer)
                elif not self.hover_retried and nearby(self.hover_point, pointer):
                    self.hover_retried = True
                    self.hover_wait = now + 0.085
                else:
                    self.copied = None
        if not self.pref["enabled"]:
            self.last_sequence = sequence
        if sequence != self.last_sequence and self.mouse.GetClipboardSequenceNumber() == sequence:
            self.last_sequence = sequence
            try:
                text = self.root.clipboard_get()
            except tk.TclError:
                text = None
            item = parse_item(text)
            if item and self.system.foreground() == (hwnd, pid):
                if self.matching_anchor(item, pointer):
                    self.show(item, pointer)
                    return
                self.copied = (pointer, item)
                self.tooltip_anchor = None
                self.popup.hide()
                self.hover_point, self.hover_wait = pointer, now
                self.hover_retried = False

        if clicking or not (self.pref["hover"] or self.copied) or not WORKER.is_file() or not self.over_game(hwnd, pointer):
            self.hover_point = None
            return
        if not nearby(self.hover_point, pointer):
            self.hover_point, self.hover_wait = pointer, now + 0.045
            self.tooltip_anchor = None
            self.hover_retried = False
        if self.hover_wait is not None and now >= self.hover_wait and self.system.foreground() == (hwnd, pid):
            self.hover_wait = None
            self.pending = (pointer, inspect_keys, self.pool.submit(read_hover, pointer, self.preview_packets.put))


class Inspector:
    def __init__(self, parent):
        self.window = tk.Toplevel(parent)
        self.window.title("Item price check")
        self.window.geometry("730x665")
        self.window.minsize(690, 570)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="EviTrade")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.item = None
        self.base = None
        self.snapshot = {}
        self.stats = []
        self.status = tk.StringVar(value="Copy an item in PoE 2 with Ctrl+C, then paste it here.")
        self.result = tk.StringVar()
        content = ttk.Frame(self.window, padding=18)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="Item price check", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        ttk.Label(content, textvariable=self.status, wraplength=575).pack(anchor="w", pady=(2, 8))
        source = ttk.LabelFrame(content, text="Item text", padding=9)
        source.pack(fill="both", expand=True)
        self.clipboard = tk.Text(source, height=7, background=SURFACE, foreground=INK,
                                 insertbackground=INK, wrap="word", font=("Segoe UI", 10))
        self.clipboard.pack(fill="both", expand=True)
        options = ttk.Frame(source)
        options.pack(fill="x", pady=(7, 0))
        ttk.Button(options, text="Read clipboard", command=self.paste).pack(side="left")
        ttk.Button(options, text="Read text", command=self.parse).pack(side="left", padx=6)
        ttk.Label(content, textvariable=self.result, wraplength=625, justify="left").pack(anchor="w", pady=8)
        table = ttk.LabelFrame(content, text="Comparable modifiers", padding=8)
        table.pack(fill="both", expand=True)
        self.mod_list = tk.Listbox(table, selectmode="multiple", exportselection=False, height=7,
                                  background=SURFACE, foreground=INK, highlightthickness=0,
                                  selectbackground=BORDER, selectforeground=INK)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.mod_list.yview)
        self.mod_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.mod_list.pack(side="left", fill="both", expand=True)
        footer = ttk.Frame(content)
        footer.pack(fill="x", pady=(10, 0))
        self.prepare_button = ttk.Button(footer, text="Load comparable filters", command=self.prepare)
        self.prepare_button.pack(side="left")
        self.compare_button = ttk.Button(footer, text="Compare listings", command=self.lookup,
                                         style="Accent.TButton", state="disabled")
        self.compare_button.pack(side="left", padx=7)
        self.craft_button = ttk.Button(footer, text="Craft advice", command=self.craft, state="disabled")
        self.craft_button.pack(side="left")
        self.open_button = ttk.Button(footer, text="Open official Trade", command=self.open_trade, state="disabled")
        self.open_button.pack(side="right")
        self.generation = 0
        self.paste(quiet=True)

    def close(self):
        self.generation += 1
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.window.destroy()

    def paste(self, quiet=False):
        try:
            text = self.window.clipboard_get()
        except tk.TclError:
            if not quiet:
                self.status.set("The clipboard has no copied item text.")
            return
        if quiet and parse_item(text) is None:
            return
        self.clipboard.delete("1.0", "end")
        self.clipboard.insert("1.0", text[:32768])
        self.parse()

    def parse(self):
        self.generation += 1
        item = parse_item(self.clipboard.get("1.0", "end"))
        self.item, self.base, self.stats = item, None, []
        self.mod_list.delete(0, "end")
        self.compare_button.configure(state="disabled")
        self.open_button.configure(state="disabled")
        self.prepare_button.configure(state="disabled")
        self.craft_button.configure(state="disabled")
        if item is None:
            self.status.set("Copy the full item text from PoE 2, starting with Item Class and Rarity.")
            self.result.set("")
            return
        self.snapshot = read_json(SNAPSHOT_PATH)
        details = quote_item(item, self.snapshot)
        self.status.set(f"{item.name}  ·  {item.item_class}")
        self.result.set("\n".join((details.headline, details.detail, details.source)))
        if supported(item):
            self.craft_button.configure(state="normal")
        if item.item_class.casefold() not in NONMARKET_CLASSES and item.base.casefold() != "gold":
            self.prepare_button.configure(state="normal")
            self.open_button.configure(state="normal")

    def background(self, operation, done):
        current = self.generation
        future = self.pool.submit(operation)
        def check():
            if current != self.generation:
                return
            if not future.done():
                self.window.after(100, check)
                return
            try:
                done(future.result())
            except ERRORS as error:
                self.prepare_button.configure(state="normal")
                self.compare_button.configure(state="normal" if self.base else "disabled")
                self.status.set(str(error))
        self.window.after(100, check)

    def prepare(self):
        if not self.item:
            return
        item = self.item
        self.prepare_button.configure(state="disabled")
        self.status.set("Reading official base and modifier filters…")
        def load():
            items = trade_catalog(ITEMS_CACHE, "items")
            stats = trade_catalog(STATS_CACHE, "stats") if item.mods and not item.unidentified else []
            return canonical_base(item, items), stats_choices(item, stats)
        self.background(load, self.prepared)

    def prepared(self, result):
        self.base, self.stats = result
        self.mod_list.delete(0, "end")
        for name, _ in self.stats:
            self.mod_list.insert("end", name)
        if self.stats:
            self.mod_list.selection_set(0, min(2, len(self.stats) - 1))
            self.status.set("Select the mods that matter before comparing listings.")
        else:
            self.status.set("Ready to compare the base and visible properties.")
        self.prepare_button.configure(state="normal")
        self.compare_button.configure(state="normal")

    def query(self):
        return comparable_query(self.item, self.base or self.item.base,
                                [self.stats[i][1] for i in self.mod_list.curselection()])

    def lookup(self):
        if not self.item or not self.base or not self.snapshot.get("league"):
            self.status.set("A valid item and current league price snapshot are required.")
            return
        self.compare_button.configure(state="disabled")
        self.status.set("Checking up to ten current listings…")
        snapshot, query = self.snapshot, self.query()
        self.background(lambda: compare(snapshot["league"], query, snapshot), self.compared)

    def compared(self, result):
        self.compare_button.configure(state="normal")
        self.status.set(f"{self.item.name} · Select other mods to refine the comparison.")
        self.result.set("\n".join((result.headline, result.detail, result.source)))

    def open_trade(self):
        if self.item and self.snapshot.get("league"):
            webbrowser.open(trade_url(self.snapshot["league"], self.query()))
        else:
            self.status.set("Refresh the market snapshot to resolve the trade league.")

    def craft(self):
        if self.item:
            CraftWindow(self.window, self.item)


class CraftWindow:
    def __init__(self, parent, item):
        self.window = tk.Toplevel(parent)
        self.window.title("Craft advice")
        self.window.geometry("720x610")
        self.window.minsize(675, 550)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="EviCraft")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.item = item
        saved = preferences()
        self.maximum = tk.StringVar(value=saved["craft_budget"])
        self.margin = tk.StringVar(value=saved["craft_margin"])
        self.status = tk.StringVar()
        self.result = tk.StringVar()
        self.outcomes = [tk.StringVar() for _ in range(3)]
        self.tracking = None
        self.track_goal = tk.StringVar()
        self.track_protected = tk.StringVar()
        self.track_status = tk.StringVar(value="Choose a craft, then track it before spending.")
        self.snapshot = read_json(SNAPSHOT_PATH)
        self.crafts = tuple(actions(item))
        content = ttk.Frame(self.window, padding=16)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text=item.name, font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(content, textvariable=self.status, wraplength=605).pack(anchor="w", pady=(3, 8))
        settings = ttk.LabelFrame(content, text="Craft budget", padding=8)
        settings.pack(fill="x")
        for name, var in (("Step budget (c)", self.maximum), ("Minimum gain (c)", self.margin)):
            ttk.Label(settings, text=name).pack(side="left", padx=(0, 5))
            ttk.Entry(settings, textvariable=var, width=8).pack(side="left", padx=(0, 12))
        ttk.Button(settings, text="Save budget", command=self.save).pack(side="left")
        options = ttk.LabelFrame(content, text="Available crafts", padding=8)
        options.pack(fill="both", expand=True, pady=8)
        self.list = tk.Listbox(options, height=7, exportselection=False, background=SURFACE,
                               foreground=INK, selectbackground=BORDER, selectforeground=INK)
        scroll = ttk.Scrollbar(options, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.list.bind("<<ListboxSelect>>", self.selected)
        self.check = ttk.Button(content, text="Compare this craft", command=self.lookup)
        self.check.pack(anchor="w")
        gamble_box = ttk.LabelFrame(content, text="Break-even for a gamble", padding=8)
        gamble_box.pack(fill="x", pady=(8, 0))
        for label, value in zip(("Sell now (c)", "Success (c)", "Failure (c)"), self.outcomes):
            ttk.Label(gamble_box, text=label).pack(side="left", padx=(0, 4))
            ttk.Entry(gamble_box, textvariable=value, width=7).pack(side="left", padx=(0, 8))
        ttk.Button(gamble_box, text="Calculate", command=self.break_even).pack(side="left")
        ttk.Label(content, textvariable=self.result, wraplength=605, justify="left").pack(anchor="w", pady=8)
        tracker = ttk.LabelFrame(content, text="Craft result", padding=8)
        tracker.pack(fill="x")
        tracker.columnconfigure(1, weight=1)
        ttk.Label(tracker, text="Target roll").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(tracker, textvariable=self.track_goal).grid(row=0, column=1, sticky="ew")
        ttk.Label(tracker, text="Protect roll").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Combobox(tracker, textvariable=self.track_protected, state="readonly",
                     values=("", *sorted(item.mods, key=mod_priority))).grid(row=1, column=1, sticky="ew")
        controls = ttk.Frame(tracker)
        controls.grid(row=2, columnspan=2, sticky="ew", pady=(2, 0))
        ttk.Button(controls, text="Track next craft", command=self.track).pack(side="left")
        self.track_check = ttk.Button(controls, text="Check copied result", command=self.check_roll,
                                      state="disabled")
        self.track_check.pack(side="left", padx=6)
        ttk.Label(tracker, textvariable=self.track_status, wraplength=605, justify="left").grid(
            row=3, columnspan=2, sticky="w", pady=(5, 0))
        self.busy = False
        self.reload()
        self.selected()

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.window.destroy()

    def reload(self):
        self.snapshot = read_json(SNAPSHOT_PATH)
        position = self.list.curselection()
        self.list.delete(0, "end")
        ready = fresh(self.snapshot)
        for craft in self.crafts:
            price = cost(craft, self.snapshot) if ready else None
            self.list.insert("end", f"{craft.currency}   ·   {chaos(price) if price is not None else craft.risk}")
        if self.crafts:
            first = preview_craft(self.item, self.snapshot, budget(self.maximum.get())) if ready else None
            index = position[0] if position else self.crafts.index(first) if first else 0
            self.list.selection_set(index)
            self.list.see(index)
        self.status.set(best_preview(self.item, self.snapshot, budget(self.maximum.get()))
                        or "No applicable resale craft for this item.")

    def save(self):
        maximum = budget(self.maximum.get(), None)
        margin = budget(self.margin.get(), None)
        if maximum is None or margin is None:
            self.result.set("Enter budget and gain amounts from 0 to 100,000 Chaos.")
            return
        try:
            save_preferences(craft_budget=str(maximum), craft_margin=str(margin))
            self.reload()
            self.selected()
        except OSError as error:
            self.result.set(f"Could not save crafting settings. {error}")

    def selection(self):
        position = self.list.curselection()
        return self.crafts[position[0]] if position else None

    def track(self):
        craft = self.selection()
        if craft is None:
            self.track_status.set("Select the currency you are about to use.")
            return
        try:
            league = read_json(SNAPSHOT_PATH).get("league")
            base = canonical_base(self.item, read_json(ITEMS_CACHE).get("result", ()))
            self.tracking = arm(league, base, self.item, craft, self.track_goal.get(),
                                self.track_protected.get())
        except ValueError as error:
            self.track_status.set(str(error))
            return
        self.track_check.configure(state="normal")
        self.track_status.set(f"Tracking {craft.currency}. Apply it manually, copy this same item "
                              "with Ctrl+Alt+C, then click Check copied result.")

    def check_roll(self):
        if not self.tracking:
            return
        try:
            after = parse_item(self.window.clipboard_get())
            if not after:
                raise ValueError("Copy the same item after crafting, then check again.")
            if read_json(SNAPSHOT_PATH).get("league") != self.tracking.league:
                raise ValueError("The active league changed during tracking.")
            base = canonical_base(after, read_json(ITEMS_CACHE).get("result", ()))
            verdict = compare_roll(self.tracking, after, base)
            hits, trials = record(self.tracking, after, verdict)
        except (ValueError, OSError, sqlite3.Error, tk.TclError) as error:
            self.track_status.set(str(error))
            return
        self.track_status.set(f"{verdict.title}\n{verdict.body}\n{observed_rate(hits, trials)}")
        self.tracking = None
        self.track_check.configure(state="disabled")
        self.item = after
        self.crafts = tuple(actions(after))
        self.list.selection_clear(0, "end")
        self.reload()
        self.selected()

    def selected(self, event=None):
        craft = self.selection()
        self.check.configure(state="disabled" if self.busy or not (craft and craft.state or
                             self.item.unidentified and self.item.rarity in ("Magic", "Rare")) else "normal")
        self.check.configure(text="Estimate after identification" if self.item.unidentified else "Compare this craft")
        if craft:
            self.result.set(f"{craft.effect}\n{craft.risk}")

    def break_even(self):
        craft = self.selection()
        values = [budget(var.get(), None) for var in self.outcomes]
        margin = budget(self.margin.get(), None)
        snapshot = read_json(SNAPSHOT_PATH)
        expense = cost(craft, snapshot) if craft and fresh(snapshot) else None
        if expense is None or margin is None or None in values:
            self.result.set("Select a priced craft and enter current, successful, and failed resale values.")
            return
        self.result.set(gamble(*values, expense, margin))

    def lookup(self):
        if self.busy:
            return
        snapshot = read_json(SNAPSHOT_PATH)
        item, craft = self.item, self.selection()
        maximum, margin = budget(self.maximum.get(), None), budget(self.margin.get(), None)
        if not fresh(snapshot) or maximum is None or margin is None:
            self.result.set("Refresh exchange prices and enter a valid step budget and minimum gain.")
            return
        self.busy = True
        self.selected()
        self.result.set("Checking current trade listings…")

        def check_market():
            if item.unidentified:
                quote = lookup_gear(item, snapshot, True)
                return "\n".join((quote.headline, quote.detail, quote.source))
            base = canonical_base(item, trade_catalog(ITEMS_CACHE, "items"))
            definitions = trade_catalog(STATS_CACHE, "stats") if item.mods and not item.is_gem else []
            return evaluate(item, base, craft, snapshot, definitions, maximum, margin)

        future = self.pool.submit(check_market)

        def finish():
            if not future.done():
                self.window.after(125, finish)
                return
            self.busy = False
            self.selected()
            try:
                if craft == self.selection():
                    self.result.set(future.result())
            except ERRORS as error:
                self.result.set(f"Trade comparison unavailable. {error}")

        self.window.after(125, finish)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client-log", type=Path, required=True)
    args = parser.parse_args()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[RotatingFileHandler(STATE_DIR / "price-tooltip.log",
                                                      maxBytes=128 * 1024, backupCount=1)])
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ct.c_void_p, wt.BOOL, wt.LPCWSTR]
    kernel.CreateMutexW.restype = wt.HANDLE
    kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel.WaitForSingleObject.restype = wt.DWORD
    kernel.ReleaseMutex.argtypes = [wt.HANDLE]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel.CreateMutexW(None, False, "Local\\EviMarketAdaptivePriceTooltip")
    if not handle:
        logging.error("Could not open the tooltip instance mutex: %s", ct.get_last_error())
        return 1
    try:
        # During a restart the old process can still be releasing its handle.
        wait = kernel.WaitForSingleObject(handle, 5000)
        if wait == 0x102:
            logging.info("Another tooltip watcher is still running.")
            return 0
        if wait not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            logging.error("Could not acquire the tooltip instance mutex: %s", ct.get_last_error())
            return 1
        try:
            ct.WinDLL("user32").SetProcessDPIAware()
            root = tk.Tk()
            root.report_callback_exception = lambda exc_type, exc, trace: logging.error(
                "Tooltip callback failed", exc_info=(exc_type, exc, trace))
            root.withdraw()
            watcher = Watcher(root, args.client_log.resolve().parent.parent)
            watcher.status("Item tooltip is waiting for PoE 2.")
            logging.info("Tooltip watcher started with automatic pricing disabled.")
            root.mainloop()
        except Exception:
            logging.exception("Tooltip watcher stopped unexpectedly.")
            return 1
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
