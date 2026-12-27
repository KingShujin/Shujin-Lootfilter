"""Shujin Lootfilter desktop configuration for Path of Exile."""

import ctypes as ct
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from math import ceil
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from xml.etree import ElementTree

from evi_native_filter import (IMPORT_MODES,
                               check_game, check_required_sounds, import_native, installed_filter_sources, native_library)
import evi_poe1_filter as poe1
import evi_shared_filter as shared_preset
from evi_market_http import paused_until
from evi_rule_editor import CONDITION_FIELDS, ItemRuleDraft
from evi_row_quotes import lookup_for, refresh_row_quote
from evi_app_instance import build_identity, window_lease
from evi_drop_families import basic_currency_names, classify, drop_visibility, families, family_catalog
from evi_drop_panel import DropPanel
from evi_equipment_panel import EquipmentPanel
from evi_item_appearance import ItemAppearance, color_hex
from evi_filter_backups import FilterBackups, read_filter_backup, write_filter_backup
from evi_filter_reload import (PREFERENCES, SELECTION, STATUS, client_filter_status, filter_load_mismatch, read_json,
                               request_evi_selection)
from evi_price_tooltip import Inspector, preferences as tooltip_preferences, save_preferences as save_tooltip_preferences
from evi_base_opportunities import BASES, opportunity
from evi_item_pricing import ITEMS_CACHE, canonical_base, parse_item
from evi_loot_policy import (CATEGORIES, CURRENCY, LOOT, GEAR, RARITIES, THRESHOLDS,
                             WAYSTONE_BASE, exchange_rankable, fresh_value_snapshot, item_value_gate, money_threshold, pickup_floor_chaos, pickup_threshold, priced_pickup_rules,
                             rarity_thresholds, tier_index, waystone_quote)
from refresh_market_filter import (DEFAULT_LEAGUE, MAX_QUOTE_AGE, cached_filter, cached_unique_estimates,
                                   rebuild_saved_filter, resale_lot, tier_style, trace_filter,
                                   unique_market_rank, valued_stack_ranks)
from market_currency_settings import (
    APPEARANCE_DEFAULTS, EQUIPMENT_RARITIES, EQUIPMENT_SLOTS, POE1_SLOTS, ITEM_VISIBILITY_MODES, MARKET_RULE_FIELDS,
    FILTER_NAME, REFRESH_STATUS_PATH, SETTINGS_PATH, SNAPSHOT_PATH, MANAGED_FILTER_NAMES,
    appearance, atomic_write, bounded_integer, item_filter_identity, item_visibility,
    minimum_market_rank, normalize_filter_rules, profile_for, read_settings, utc_now,
)


TASK_NAME = "Evi Market Adaptive - Refresh Prices"
FEATURED = ("Exalted Orb", "Gemcutter's Prism", "Chaos Orb", "Divine Orb")
PRICE_CHANGES = "Price changes"
UNIQUE_QUOTES = "Unique quotes"
MARKET_COLUMNS = {
    "standard": ("item", "category", "price", "pickup"),
    PRICE_CHANGES: ("item", "previous", "latest", "change", "pickup"),
    UNIQUE_QUOTES: ("item", "low", "high", "pickup"),
}
ALL_MARKET_COLUMNS = tuple(dict.fromkeys(column for columns in MARKET_COLUMNS.values() for column in columns))
BACKGROUND = "#111718"
PANEL = "#192324"
INPUT = "#243031"
TEXT = "#eef2ee"
MUTED = "#aab9b4"
ACCENT = "#8fe0bf"


def default_filter_directory(game):
    documents = ct.create_unicode_buffer(260)
    result = ct.windll.shell32.SHGetFolderPathW(None, 5, None, 0, documents)
    if result:
        raise OSError("Windows could not locate the Documents folder.")
    return Path(documents.value) / "My Games" / ("Path of Exile" if game == poe1.PROFILE else "Path of Exile 2")


def game_filter_directory(game="PoE 2"):
    if game == poe1.PROFILE:
        directory = default_filter_directory(game)
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    task = subprocess.run(
        ["schtasks.exe", "/Query", "/TN", TASK_NAME, "/XML"], capture_output=True,
        text=True, encoding="oem", timeout=5, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    config = ElementTree.fromstring(task.stdout)
    args = config.findtext(".//{*}Actions/{*}Exec/{*}Arguments", default="")
    match = re.search(r'(?<!\S)--directory\s+(?:"([^"]+)"|(\S+))', args)
    if not match:
        raise ValueError("The refresh task is missing its PoE 2 filter directory.")
    directory = Path(match[1] or match[2])
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("The configured PoE 2 filter directory is unavailable.")
    return directory


class MarketHelper:
    def __init__(self, root, game="PoE 2"):
        self.root = root
        self.game = game
        self.game_option = tk.StringVar(value=game)
        self.snapshot_cache = {}
        self.load_workspace()
        self.query = tk.StringVar()
        self.category_filter = tk.StringVar(value="All")
        self.browse_bases = tk.BooleanVar(value=False)
        self.copied_rows = {}
        self.copied_items = {}
        self.selected = tk.StringVar(value="Currency settings")
        self.preview = tk.StringVar()
        self.status = tk.StringVar()
        self.market_status = tk.StringVar()
        self.reload_status = tk.StringVar()
        self.auto_reload = tk.BooleanVar(value=read_json(PREFERENCES).get("enabled", False))
        self.current_item = None
        self.rule_drafts = {}
        self.rule_saved = None
        self.loading_rule = False
        self.rule_editor_status = tk.StringVar(self.root)
        self.item_mode = tk.StringVar(value="Auto")
        self.item_minimum = tk.StringVar(value="1")
        self.item_conditions = {field: tk.StringVar() for field in CONDITION_FIELDS}
        self.item_corrupted = tk.StringVar(value="Either")
        self.selected_style = {}
        self.rows = {}
        self.pending = None
        self.refresh_launcher = None
        self.pending_rebuild = None
        self.pending_quote = None
        self.active_market_menu = None
        self.inspector = None
        self.settings_dialog = None
        self.row_quotes = {}
        self.refreshing_poe1 = False
        self.rebuild_requested_again = False
        self.repair_requested = False
        self.rebuild_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="EviFilterBuild")
        self.quote_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="EviRowQuote")
        self.configure_window()
        self.build()
        self.redraw()
        self.load_item(FEATURED[0] if FEATURED[0] in self.snapshot["prices"] else None)
        self.query.trace_add("write", lambda *_: self.redraw(rebuild=False))
        self.category_filter.trace_add("write", lambda *_: self.redraw(rebuild=False))
        self.update_market_status()
        self.root.after(1800, self.poll_snapshot)

    def load_workspace(self):
        self.snapshot = self.local_snapshot = self.game_snapshot()
        self.settings = read_settings()
        self.profile_key = poe1.PROFILE if self.game == poe1.PROFILE else self.snapshot["league"]
        self.profile = profile_for(self.settings, self.profile_key, self.snapshot)
        self.followed_filter = None
        self.preset_stamp = None
        self.following_preset = None
        self.followed_market = None
        if self.game == "PoE 2":
            try:
                self.followed_filter = game_filter_directory() / FILTER_NAME
            except (OSError, ValueError, subprocess.SubprocessError, ElementTree.ParseError):
                pass
        self.sync_effective_rules()
        self.equipment_slots = POE1_SLOTS if self.game == poe1.PROFILE else EQUIPMENT_SLOTS
        self.catalog = () if self.game == poe1.PROFILE else read_json(ITEMS_CACHE).get("result", ())
        self.drop_definitions = families(self.game)
        self.drop_families = {family.key: family.title for family in self.drop_definitions}

    def sync_effective_rules(self):
        local = self.profile["rules"]
        old = getattr(self, "rules", None)
        previous = self.following_preset
        if (self.followed_filter is None or local.get("native_active")
                or shared_preset.publisher_for(self.followed_filter.parent, self.profile_key)):
            self.following_preset = self.preset_stamp = None
            self.followed_market = None
        else:
            stamps = []
            for path in (self.followed_filter, shared_preset.APPLIED, shared_preset.CACHE):
                try:
                    stat = path.stat()
                    stamps.append((stat.st_mtime_ns, stat.st_size))
                except OSError:
                    stamps.append(None)
            stamps = tuple(stamps)
            if stamps != self.preset_stamp:
                self.following_preset = shared_preset.applied_preset(self.followed_filter)
                self.followed_market = (shared_preset.compiled_market(self.following_preset)
                                        if self.following_preset else None)
                self.preset_stamp = stamps
        self.rules = self.following_preset["rules"] if self.following_preset else local
        self.snapshot = self.followed_market or self.local_snapshot
        return self.rules != old or previous != self.following_preset

    def filter_price_time(self):
        if self.followed_market and self.followed_market.get("updated"):
            return datetime.fromisoformat(self.followed_market["updated"])
        return utc_now()

    def follows_published_source(self):
        return (self.followed_filter is not None and shared_preset.follower_install()
                and not self.profile["rules"].get("native_active")
                and not shared_preset.publisher_for(self.followed_filter.parent, self.profile_key))

    def switch_game(self, _event=None):
        game = self.game_option.get()
        if game == self.game:
            return
        if self.pending or self.pending_rebuild is not None:
            self.status.set("Wait for the current filter operation to finish before switching games.")
            self.game_option.set(self.game)
            return
        self.capture_item_draft()
        previous_item = self.current_item
        self.current_item = None
        previous = self.game
        self.game = game
        try:
            self.load_workspace()
        except (OSError, ValueError, KeyError) as error:
            self.game = previous
            self.game_option.set(previous)
            self.load_workspace()
            self.load_item(previous_item, keep_draft=False)
            self.status.set(f"Could not switch games. {error}")
            return
        self.copied_rows.clear()
        self.copied_items.clear()
        self.row_quotes.clear()
        self.current_item = None
        self.browse_bases.set(False)
        self.query.set("")
        self.category_filter.set("All")
        self.category_picker.configure(values=self.market_views())
        self.redraw()
        self.load_item(FEATURED[0] if FEATURED[0] in self.rows else None)
        self.update_market_status()
        self.update_reload_status()
        self.browse_button.configure(state="disabled" if self.game == poe1.PROFILE else "normal")
        self.status.set("")

    def game_snapshot(self):
        files = (poe1.PRICES,) if self.game == poe1.PROFILE else (SNAPSHOT_PATH, REFRESH_STATUS_PATH)
        stamps = []
        for path in files:
            try:
                stat = path.stat()
                stamps.append((stat.st_mtime_ns, stat.st_size, stat.st_ino))
            except FileNotFoundError:
                stamps.append(None)
        last = self.snapshot_cache.get(self.game)
        if last is not None and last[0] == stamps:
            return last[1]
        snapshot = poe1.read_snapshot() if self.game == poe1.PROFILE else self.read_snapshot()
        self.snapshot_cache[self.game] = stamps, snapshot
        return snapshot

    @staticmethod
    def read_snapshot():
        if SNAPSHOT_PATH.exists():
            return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
        status = read_json(REFRESH_STATUS_PATH)
        if status.get("league"):
            return {"league": status["league"], "updated": "", "prices": {}}
        return {"league": DEFAULT_LEAGUE, "updated": "", "prices": {}}

    def close_main(self):
        self.capture_item_draft()
        if self.rule_drafts and not messagebox.askyesno(
                "Discard unsaved item rules?", "You have unsaved item rule changes. Close without saving?",
                parent=self.root, default="no"):
            return
        self.root.destroy()

    def check_update_handoff(self):
        if not Path(__file__).with_name("release-channel.json").is_file():
            return False
        state = SETTINGS_PATH.parent
        status = read_json(state / "software-update.json")
        if status.get("mode") not in ("queued", "downloading"):
            return False
        self.capture_item_draft()
        ready = not (
            self.rule_drafts or self.pending or self.pending_rebuild is not None
            or self.pending_quote is not None or self.root.tk.call("grab", "current", self.root._w)
            or (self.settings_dialog and self.settings_dialog.winfo_exists())
        )
        request = read_json(state / "app-update-close.json")
        expires = request.get("expires")
        if (ready and request.get("pid") == os.getpid() and request.get("version") == status.get("version")
                and isinstance(expires, (float, int)) and utc_now().timestamp() < expires):
            self.root.destroy()
            return True
        path = state / "app-update-window.json"
        report = {"pid": os.getpid(), "version": status.get("version"), "ready": ready}
        if report != read_json(path):
            try:
                atomic_write(path, json.dumps(report) + "\n")
            except OSError:
                pass
        return False

    def configure_window(self):
        self.root.title("Shujin Lootfilter")
        icon = Path(__file__).with_name("shujin_lootfilter.ico")
        if icon.is_file():
            self.root.iconbitmap(default=str(icon))
        self.root.protocol("WM_DELETE_WINDOW", self.close_main)
        self.root.geometry("1140x760")
        self.root.minsize(980, 715)
        self.root.configure(background=BACKGROUND)
        self.root.option_add("*Font", "{Segoe UI} 10")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BACKGROUND, foreground=TEXT,
                        fieldbackground=INPUT, bordercolor=INPUT,
                        lightcolor=INPUT, darkcolor=INPUT)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
        style.configure("PanelMuted.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Header.TLabel", font=("Segoe UI Semibold", 23))
        style.configure("Section.TLabel", background=PANEL, font=("Segoe UI Semibold", 15))
        style.configure("DialogTitle.TLabel", font=("Segoe UI Semibold", 18))
        style.configure("Error.TLabel", foreground="#ffc0a7")
        style.configure("TLabelframe", borderwidth=1, relief="solid", bordercolor="#384848")
        style.configure("TLabelframe.Label", padding=(4, 2), font=("Segoe UI Semibold", 10))
        style.configure("TNotebook", borderwidth=1, tabmargins=(0, 1, 0, 0))
        style.configure("TNotebook.Tab", padding=(14, 7), foreground=MUTED)
        style.map("TNotebook.Tab", foreground=[("selected", TEXT), ("active", TEXT)],
                  background=[("selected", "#2c403d"), ("active", "#283433")])
        for control in ("TEntry", "TSpinbox", "TCombobox"):
            style.configure(control, borderwidth=1, relief="solid", bordercolor="#435454")
            style.map(control, bordercolor=[("focus", ACCENT), ("disabled", "#263131")])
        style.configure("TSpinbox", padding=(6, 4), arrowsize=12, insertcolor=TEXT)
        style.configure("Accent.TLabel", background=PANEL, foreground=ACCENT,
                        font=("Segoe UI Semibold", 10))
        style.configure("Accent.TButton", background=ACCENT, foreground=BACKGROUND,
                        padding=(14, 8))
        style.configure("TButton", background=INPUT, padding=(11, 7))
        style.configure("TEntry", padding=(7, 5), insertcolor=TEXT)
        style.configure("TCombobox", padding=(6, 4), arrowcolor=ACCENT)
        style.configure("TCheckbutton", background=PANEL, indicatorcolor=INPUT)
        style.map("TCheckbutton", background=[("active", PANEL)],
                  indicatorcolor=[("selected", ACCENT)])
        style.map("TButton", background=[("disabled", "#1b2325"), ("active", "#334544")],
                  foreground=[("disabled", "#869891")], bordercolor=[("focus", ACCENT)])
        style.map("Accent.TButton", background=[("active", "#bbf4d8")])
        style.map("TCombobox", fieldbackground=[("readonly", INPUT)],
                  foreground=[("readonly", TEXT)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, rowheight=29)
        style.configure("Treeview.Heading", background=INPUT, padding=(8, 5))
        style.map("Treeview", background=[("selected", "#2f5248")],
                  foreground=[("selected", "#ffffff")])
        self.root.option_add("*TCombobox*Listbox.background", INPUT)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)

    def build(self):
        body = ttk.Frame(self.root, padding=(24, 18))
        body.pack(fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x")
        ttk.Label(header, text="Shujin Lootfilter", style="Header.TLabel").pack(side="left")
        installed_version = read_json(Path(__file__).with_name("release-channel.json")).get("version")
        if installed_version:
            ttk.Label(header, text=installed_version, style="Muted.TLabel").pack(side="left", padx=(8, 0))
        game_picker = ttk.Combobox(header, textvariable=self.game_option, values=(poe1.PROFILE, "PoE 2"),
                                   state="readonly", width=10)
        game_picker.pack(side="right")
        game_picker.bind("<<ComboboxSelected>>", self.switch_game)
        ttk.Label(body, textvariable=self.market_status, style="Muted.TLabel").pack(
            anchor="w", pady=(2, 5))
        reload_bar = ttk.Frame(body)
        reload_bar.pack(fill="x", pady=(0, 10))
        ttk.Label(reload_bar, textvariable=self.reload_status, style="Muted.TLabel").pack(
            side="left")
        self.refresh_button = ttk.Button(reload_bar, text="Refresh all prices", command=self.refresh)
        self.refresh_button.pack(side="right")
        self.root.bind("<Control-Shift-P>", lambda _event: self.open_price_check())
        self.update_reload_status()

        toolbar = ttk.Frame(body)
        toolbar.pack(fill="x", pady=(0, 12))
        self.browse_button = ttk.Checkbutton(toolbar, text="Include unpriced bases", variable=self.browse_bases,
                                             command=self.redraw,
                                             state="disabled" if self.game == poe1.PROFILE else "normal")
        self.browse_button.pack(side="left")
        ttk.Button(toolbar, text="Use copied item", command=self.use_copied_item).pack(side="left", padx=(12, 0))
        ttk.Button(toolbar, text="Settings", command=self.edit_rules).pack(side="right", padx=(0, 8))

        content = ttk.Frame(body)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=3, minsize=470)
        content.columnconfigure(1, weight=2, minsize=360)
        content.rowconfigure(0, weight=1)
        collection = ttk.Frame(content, style="Panel.TFrame", padding=14)
        collection.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        list_header = ttk.Frame(collection, style="Panel.TFrame")
        list_header.pack(fill="x")
        ttk.Label(list_header, text="Market items", style="Section.TLabel").pack(side="left")
        self.list_count = tk.StringVar()
        ttk.Label(list_header, textvariable=self.list_count, style="PanelMuted.TLabel").pack(side="right")
        search = ttk.Frame(collection, style="Panel.TFrame")
        search.pack(fill="x", pady=(8, 8))
        ttk.Label(search, text="Search", style="Panel.TLabel").pack(side="left", padx=(0, 8))
        search_entry = ttk.Entry(search, textvariable=self.query)
        search_entry.pack(side="left", fill="x", expand=True)
        self.root.bind("<Control-f>", lambda _: search_entry.focus_set())
        search_entry.bind("<Escape>", lambda _: self.query.set(""))
        self.category_picker = ttk.Combobox(search, textvariable=self.category_filter,
                                            values=self.market_views(),
                                            state="readonly", width=18)
        self.category_picker.pack(side="right", padx=(8, 0))
        listing = ttk.Frame(collection, style="Panel.TFrame")
        listing.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(listing, columns=ALL_MARKET_COLUMNS,
                                 displaycolumns=MARKET_COLUMNS["standard"],
                                 show="headings", selectmode="browse", takefocus=True)
        scrollbar = ttk.Scrollbar(listing, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        for key, heading, width in (("item", "Item", 225), ("category", "Category", 83),
                                    ("price", "Chaos each", 85), ("pickup", "Drop rule", 120),
                                    ("previous", "Before (c)", 68), ("latest", "Now (c)", 68),
                                    ("change", "Change", 70), ("low", "Low (c)", 74), ("high", "High (c)", 74)):
            self.tree.heading(key, text=heading, anchor="w" if key == "item" else "e")
            self.tree.column(key, width=width, minwidth=60, stretch=key == "item",
                             anchor="w" if key == "item" else "e")
        for rarity in RARITIES:
            self.tree.tag_configure(rarity.name, foreground=rarity.hex)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.select)
        self.tree.bind("<Button-3>", self.open_market_menu)
        self.tree.bind("<Shift-F10>", self.open_market_menu)
        self.tree.bind("<Menu>", self.open_market_menu)
        self.tree.bind("<Return>", self.select_focused_row)

        editor = ttk.Frame(content, style="Panel.TFrame", padding=16)
        editor.grid(row=0, column=1, sticky="nsew")
        editor.columnconfigure(0, weight=1)
        ttk.Label(editor, textvariable=self.selected, style="Section.TLabel",
                  wraplength=335).grid(row=0, column=0, sticky="w")
        ttk.Label(editor, textvariable=self.preview, style="Accent.TLabel",
                  wraplength=335, justify="left").grid(row=1, column=0, sticky="ew", pady=(6, 10))
        drop = ttk.LabelFrame(editor, text="Drop rule", padding=(10, 8))
        drop.grid(row=2, column=0, sticky="ew")
        drop.columnconfigure(1, weight=1)
        ttk.Label(drop, text="Visibility").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.item_mode_input = ttk.Combobox(
            drop, textvariable=self.item_mode, values=("Auto", *ITEM_VISIBILITY_MODES.values()),
            state="readonly")
        self.item_mode_input.grid(row=0, column=1, sticky="ew")
        self.stack_row = ttk.Frame(drop)
        self.stack_row.grid(row=1, columnspan=2, sticky="ew", pady=(8, 0))
        self.minimum_label = ttk.Label(self.stack_row, text="Minimum stack")
        self.minimum_label.pack(side="left", padx=(0, 12))
        self.item_minimum_input = ttk.Entry(self.stack_row, textvariable=self.item_minimum, width=8)
        self.item_minimum_input.pack(side="left")
        self.item_rule_help = tk.StringVar(self.root)
        self.item_rule_hint = ttk.Label(drop, textvariable=self.item_rule_help, style="Muted.TLabel",
                                        wraplength=315, justify="left")
        self.item_rule_hint.grid(row=4, columnspan=2, sticky="w", pady=(6, 0))
        for variable in (self.item_mode, self.item_minimum, self.item_corrupted, *self.item_conditions.values()):
            variable.trace_add("write", self.item_editor_changed)
        self.condition_button = ttk.Button(drop, text="Conditions…", command=self.toggle_item_conditions)
        self.condition_button.grid(row=2, columnspan=2, sticky="w", pady=(8, 0))
        self.conditions_panel = ttk.Frame(drop)
        self.conditions_panel.grid(row=3, columnspan=2, sticky="ew", pady=(6, 0))
        self.conditions_panel.grid_remove()
        for row, (field, (label, _)) in enumerate(CONDITION_FIELDS.items()):
            ttk.Label(self.conditions_panel, text=f"{label} ≥").grid(row=row, column=0, sticky="w")
            ttk.Entry(self.conditions_panel, textvariable=self.item_conditions[field], width=8).grid(
                row=row, column=1, padx=10, pady=2, sticky="w")
        ttk.Label(self.conditions_panel, text="Corruption").grid(row=3, column=0, sticky="w")
        ttk.Combobox(self.conditions_panel, textvariable=self.item_corrupted, width=14, state="readonly",
                     values=("Either", "Uncorrupted", "Corrupted")).grid(row=3, column=1, padx=10, sticky="w")
        self.item_style_button = ttk.Button(editor, text="Colors & sounds…", command=self.edit_item_style)
        self.item_style_button.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        actions = ttk.Frame(editor, style="Panel.TFrame")
        actions.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        self.item_save_button = ttk.Button(actions, text="Save item rule", style="Accent.TButton",
                                           command=self.save_item_rule)
        self.item_save_button.pack(side="right")
        self.discard_rule_button = ttk.Button(actions, text="Discard changes", command=self.discard_item_draft)
        ttk.Label(editor, textvariable=self.rule_editor_status, style="PanelMuted.TLabel",
                  wraplength=315).grid(row=5, column=0, sticky="w", pady=(5, 0))
        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(11, 0))
        ttk.Label(footer, textvariable=self.status, style="Muted.TLabel",
                  wraplength=700, justify="left").pack(side="left", fill="x", expand=True)
        self.apply_button = ttk.Button(footer, text="Rebuild filter", style="Accent.TButton",
                                       command=lambda: self.rebuild(repair=self.follows_published_source()))
        self.apply_button.pack(side="right")
        ttk.Button(footer, text="Filter status…", command=self.show_filter_status).pack(side="right", padx=(0, 8))

    def open_price_check(self):
        if self.game != "PoE 2":
            return
        if self.inspector and self.inspector.window.winfo_exists():
            self.inspector.window.deiconify()
            self.inspector.window.lift()
            self.inspector.window.focus_set()
        else:
            self.inspector = Inspector(self.root)

    def market_views(self):
        insights = (PRICE_CHANGES,) if self.game == poe1.PROFILE else (PRICE_CHANGES, UNIQUE_QUOTES)
        return ("All", *CATEGORIES, *insights, *self.drop_families.values())

    def redraw(self, rebuild=True):
        current = self.current_item
        self.tree.delete(*self.tree.get_children())
        query = self.query.get().strip().casefold()
        view = self.category_filter.get()
        self.tree.configure(displaycolumns=MARKET_COLUMNS.get(view, MARKET_COLUMNS["standard"]))
        if rebuild:
            self.rows = self.market_rows()
            self.family_by_base = {base: key for key, names in family_catalog(self.snapshot, self.game).items()
                                   for base in names}
            self.drop_overrides = drop_visibility(self.rules)
            self.item_overrides = item_visibility(self.rules)
        if view == PRICE_CHANGES:
            keys = sorted(self.price_changes, key=lambda key: (-abs(self.price_changes[key][2]), key.casefold()))
        elif view == UNIQUE_QUOTES:
            keys = sorted(self.unique_ranges, key=str.casefold)
        else:
            keys = sorted(self.rows, key=lambda key: (
                key not in FEATURED, FEATURED.index(key) if key in FEATURED else self.rows[key][0].casefold()))
        for key in keys:
            name, category, raw, pickup, rank, _ = self.rows[key]
            if query not in name.casefold():
                continue
            if view not in (PRICE_CHANGES, UNIQUE_QUOTES):
                family = self.drop_families.get(self.item_family(key))
                if view not in ("All", category, family):
                    continue
                if key in self.unique_ranges and key not in self.ranked_uniques and key not in self.item_overrides:
                    continue
            history, price_range = (), ()
            if view == PRICE_CHANGES:
                before, after, delta = self.price_changes[key]
                history = (f"{before:.4g}", f"{after:.4g}", f"{delta:+.1f}%")
            elif view == UNIQUE_QUOTES:
                price_range = tuple(f"{quote:.4g}" if quote is not None else "—" for quote in self.unique_ranges[key])
            values = {
                **dict(zip(MARKET_COLUMNS["standard"], (
                    name, category, f"{raw:.5g}" if raw is not None else "—", self.family_pickup(key, pickup)))),
                **dict(zip(("previous", "latest", "change"), history)),
                **dict(zip(("low", "high"), price_range)),
            }
            self.tree.insert("", "end", iid=key, values=tuple(values.get(column, "") for column in ALL_MARKET_COLUMNS),
                             tags=(RARITIES[rank].name,))
        count = len(self.tree.get_children())
        empty = ("No price changes in the saved sample" if view == PRICE_CHANGES and not self.price_changes else
                 "No unique quotes in the saved sample" if view == UNIQUE_QUOTES and not self.unique_ranges else
                 "No matching items")
        self.list_count.set(f"{count:,} items" if count else empty)
        if count and not self.tree.focus():
            self.tree.focus(self.tree.get_children()[0])
        if current and self.tree.exists(current):
            self.tree.selection_set(current)
        elif current:
            self.load_item(None)

    def item_family(self, key):
        if key == "waystone:15":
            return "waystones"
        identity = item_filter_identity(key)
        name = identity[0] if identity else key
        if family := self.family_by_base.get(name):
            return family
        if copied := self.copied_items.get(key):
            item, _, _ = copied
            return (classify(name, None, False, self.drop_definitions)
                    or next((family.key for family in self.drop_definitions if item.item_class in family.classes(self.game)), None))
        return None

    def family_pickup(self, key, default):
        if self.item_overrides.get(key, {}).get("mode") not in (None, "auto"):
            return default
        rule = self.drop_overrides.get(self.item_family(key), {})
        mode = rule.get("mode")
        if mode == "hide":
            return "Family hides ordinary"
        if mode == "show":
            return "Family shown"
        if mode == "stack":
            return f"{rule['minimum']:,}+ (family)"
        if mode == "tier":
            return f"Tier {rule['minimum']}+"
        return default

    def select_focused_row(self, _event=None):
        if key := self.tree.focus():
            self.load_item(key)
        return "break"

    def select(self, _event):
        selection = self.tree.selection()
        if selection and selection[0] != self.current_item:
            self.load_item(selection[0])

    def open_market_menu(self, event):
        if getattr(event, "num", None) == 3:
            key = self.tree.identify_row(event.y) if self.tree.identify_region(event.x, event.y) in ("tree", "cell") else ""
            if not key:
                return "break"
            self.tree.focus_set()
            x, y = event.x_root, event.y_root
        else:
            selected = self.tree.selection()
            if not selected:
                return "break"
            key = selected[0]
            box = self.tree.bbox(key)
            if not box:
                return "break"
            x = self.tree.winfo_rootx() + box[0] + 12
            y = self.tree.winfo_rooty() + box[1] + box[3]
        if self.current_item != key:
            self.load_item(key)
        self.tree.focus(key)
        if self.active_market_menu is not None:
            self.active_market_menu.destroy()
        menu = self.active_market_menu = self.market_menu(key)
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
        return "break"

    def market_menu(self, key):
        def menu_for(parent):
            return tk.Menu(parent, tearoff=False, background=PANEL, foreground=TEXT,
                           activebackground="#2f5248", activeforeground="#ffffff",
                           disabledforeground=MUTED)

        menu = menu_for(self.tree)
        lookup = self.lookup_row(key)
        available = self.pending_quote is None and lookup is not None
        menu.add_command(label="Refresh price", command=lambda: self.refresh_row(key),
                         state="normal" if available else "disabled")
        if self.game == "PoE 2":
            menu.add_command(label="Compare copied item…", command=self.open_price_check)
        can_edit = not self.following_preset and item_filter_identity(key) is not None
        if can_edit:
            visibility = menu_for(menu)
            chosen = item_visibility(self.rules).get(key, {}).get("mode", "auto")
            selection = tk.StringVar(visibility, value=chosen)
            visibility.rule_choice = selection
            for mode, label in self.visibility_modes(key):
                visibility.add_radiobutton(label=label + ("…" if mode in ("stack", "value") else ""),
                                           variable=selection, value=mode,
                                           command=lambda mode=mode: self.set_menu_visibility(key, mode))
            menu.add_cascade(label="Set visibility", menu=visibility)
            menu.add_command(label="Colors & sounds…", command=lambda: self.open_row_style(key))
        menu.add_separator()
        menu.add_command(label="Copy item name", command=lambda: self.copy_market_text(self.rows[key][0]))
        price = self.rows[key][2]
        menu.add_command(label="Copy price", command=lambda: self.copy_market_text(f"{price:.5g}c"),
                         state="normal" if price is not None else "disabled")
        return menu

    def set_menu_visibility(self, key, mode):
        self.load_item(key)
        if mode in ("stack", "value"):
            initial = self.item_minimum.get()
            if mode == "stack":
                question = ("Enter the minimum Gold pile size. Use 0 to show every pile."
                            if key == "Gold" else "Show stacks with at least this many items.")
            else:
                question = "Enter the minimum total stack value, such as 5c or 0.5d."
            field = simpledialog.askstring(ITEM_VISIBILITY_MODES[mode], question,
                                           initialvalue=initial, parent=self.root)
            if field is None:
                return
            self.item_minimum.set(field.strip())
        self.item_mode.set(ITEM_VISIBILITY_MODES.get(mode, "Auto"))
        self.update_item_controls()
        self.save_item_rule()

    def open_row_style(self, key):
        if self.current_item != key:
            self.load_item(key)
        self.edit_item_style()

    def copy_market_text(self, value):
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        self.status.set(f"Copied {value}.")

    def lookup_row(self, key):
        return lookup_for(key, self.snapshot, self.game, self.rules.get("poe1_league", ""))

    def refresh_row(self, key):
        if self.pending_quote:
            return
        lookup = self.lookup_row(key)
        if not lookup or key not in self.rows:
            return
        snapshot, rules, game = self.snapshot, self.rules, self.game
        future = self.quote_worker.submit(refresh_row_quote, lookup, snapshot, rules, game)
        workspace = (game, snapshot.get("league"), snapshot.get("updated"))
        self.pending_quote = key, workspace, future
        self.status.set(f"Refreshing {self.rows[key][0]}…")
        self.root.after(120, self.poll_row_quote)

    def poll_row_quote(self):
        if not self.pending_quote:
            return
        key, previous, future = self.pending_quote
        if not future.done():
            self.root.after(120, self.poll_row_quote)
            return
        self.pending_quote = None
        active = (self.game, self.snapshot.get("league"), self.snapshot.get("updated"))
        if previous != active:
            return
        try:
            self.row_quotes[key] = future.result()
            # Update the row's quote without changing the snapshot used by the filter.
            self.redraw()
            self.update_preview()
            self.status.set("Item quote updated. The filter still uses the saved market snapshot.")
        except (OSError, ValueError, KeyError, ArithmeticError, subprocess.SubprocessError) as error:
            self.status.set(f"Price refresh failed. {error}")

    def use_copied_item(self):
        try:
            raw = self.root.clipboard_get()
            item = parse_item(raw)
        except tk.TclError:
            item = None
        if item is None:
            self.status.set("Copy an item in the game, then select Use copied item.")
            return
        base = canonical_base(item, self.catalog)
        gear = any(item.item_class in classes for _, classes in self.equipment_slots.values())
        category = GEAR if gear else CURRENCY if item.rarity == "Currency" and base in self.snapshot.get("currencies", ()) else LOOT
        key, name = base, base
        if self.game == "PoE 2" and item.waystone_tier == 15:
            key = "waystone:15"
        elif gear and item.rarity in EQUIPMENT_RARITIES:
            name = f"{base} ({item.rarity})"
            prefix = {"Normal": "base", "Unique": "unique"}.get(item.rarity)
            key = f"{prefix}:{base}" if prefix else f"gear:{name}"
        elif item.level and item.is_gem and base.startswith("Uncut "):
            leveled = f"gem:{base}:{item.level}"
            if item_filter_identity(leveled):
                key, name = leveled, f"{base} (Level {item.level})"
        if not item_filter_identity(key):
            self.status.set("This item does not have a supported filter identity.")
            return
        self.copied_rows[key] = (name, category, None, "Auto", 0, "Copied item · exact filter identity")
        self.copied_items[key] = (item, base, raw)
        self.redraw()
        self.category_filter.set("All")
        self.query.set(base)
        self.load_item(key)
        self.status.set("Choose a drop rule for this item and save it.")

    def resale_preview(self, name, *, currency, effective):
        raw_prices = self.snapshot.get("raw_prices", self.snapshot["prices"])
        raw = Decimal(raw_prices[name])
        volume = Decimal(self.snapshot.get("volumes", {}).get(name, 0))
        pickup = resale_lot(raw, effective, currency=currency, volume=volume) if effective is not None else None
        if self.rules.get("pickup_floor"):
            if (not fresh_value_snapshot(self.snapshot, self.filter_price_time(), self.rules, self.game)
                    or not exchange_rankable(name, volume, self.rules["volume"])):
                pickup = None
            label = f"{pickup:,}+" if pickup is not None else "No priced rule"
        elif self.game == poe1.PROFILE and self.rules.get("native_active") and (
            self.rules.get("native_mode") != "Market + imported rules" or
            currency and name != "Divine Orb" and raw < Decimal(self.rules["resale_floor"])
        ):
            pickup = None
            label = "Imported rules"
        elif currency:
            label = "All stacks"
        elif pickup is None:
            label = "No priced rule"
        else:
            label = f"{pickup:,}"
        category = CURRENCY if currency else LOOT
        divine = Decimal(raw_prices.get("Divine Orb", 0))
        minimum_rank = minimum_market_rank(effective or {})
        if minimum_rank and pickup is not None:
            qualified = (count for count, rank in valued_stack_ranks(category, raw, pickup, divine, self.rules)
                         if rank >= minimum_rank)
            pickup = (min(qualified, default=None) if exchange_rankable(name, volume, self.rules["volume"])
                      and fresh_value_snapshot(self.snapshot, self.filter_price_time(), self.rules, self.game) else None)
            label = f"{pickup:,}+" if pickup is not None else "No priced rule"
        ranked = pickup is not None and exchange_rankable(name, volume, self.rules["volume"])
        rank = tier_index(category, raw * pickup if ranked else None, divine, self.rules)
        return raw, label, category, rank

    def market_rows(self):
        rows = {}
        raw_prices = self.snapshot.get("raw_prices", self.snapshot["prices"])
        divine = Decimal(raw_prices.get("Divine Orb", 0))
        try:
            effective = priced_pickup_rules(self.rules, raw_prices)
        except ValueError:
            effective = None
        floor = Decimal(effective["resale_floor"]) if effective is not None else Decimal("Infinity")
        now = self.filter_price_time()
        prices = self.snapshot["prices"]
        if self.game == poe1.PROFILE and self.snapshot.get("league_request", "") != self.rules.get("poe1_league", ""):
            prices = {}
        currencies = basic_currency_names(self.snapshot)
        for name in prices:
            price, pickup, category, rank = self.resale_preview(name, currency=name in currencies, effective=effective)
            rows[name] = (name, category, price, pickup, rank, "Exchange price per unit")
        for name in currencies:
            if item_filter_identity(name):
                basis = "Gold has no exchange price" if name == "Gold" else "No current market quote"
                action = ("All piles" if name == "Gold" else
                          "Hidden by pickup floor" if self.rules.get("pickup_floor") else "Auto")
                rows.setdefault(name, (name, CURRENCY, None, action, 0, basis))
        self.price_changes = {}
        for name, old in self.snapshot.get("changes", {}).items():
            if name in prices and name in raw_prices:
                before, after = Decimal(old), Decimal(raw_prices[name])
                if before.is_finite() and after.is_finite() and before > 0 and after != before:
                    self.price_changes[name] = before, after, (after / before - 1) * 100

        self.unique_ranges = {}
        self.ranked_uniques = set()
        estimates = cached_unique_estimates(self.snapshot, self.rules)
        ranges = {name: (quote.low, quote.high) for name, quote in estimates.items()}
        if not ranges:
            ranges = {name: (None, Decimal(high)) for name, high in self.snapshot.get("unique_bases", {}).items()}
        try:
            age = now - datetime.fromisoformat(self.snapshot.get("updated", ""))
            current = timedelta(0) <= age < MAX_QUOTE_AGE and divine > 0
        except (TypeError, ValueError):
            current = False
        for name, (low, high) in ranges.items():
            key = f"unique:{name}"
            if not item_filter_identity(key):
                continue
            self.unique_ranges[key] = low, high
            rank = (unique_market_rank(estimates[name], effective, divine)
                    if current and effective is not None and name in estimates else None)
            if rank is not None:
                self.ranked_uniques.add(key)
            rule = "Priced show" if rank is not None else "Auto"
            basis = "Low asking price across known unique variants" if low is not None else "No comparable low ask"
            rows[key] = (name, GEAR, low, rule, rank or 0, basis)
        for rarity, bases in self.snapshot.get("catalog_loot_quotes", {}).items():
            for name, quote in bases.items():
                price = Decimal(quote)
                label = f"{name} ({rarity})"
                rows[f"loot:{label}"] = (label, LOOT, price, "Shown", tier_index(LOOT, price, divine, self.rules),
                                        "Low asking price across matching drops")
        for base in BASES:
            appraisal = opportunity(base, self.snapshot, now)
            if appraisal is None:
                continue
            gain = appraisal.gain
            if self.rules.get("pickup_floor") and gain is not None and gain < floor:
                gain = None
            if gain is None and appraisal.sale_ask < floor:
                continue
            value = gain if gain is not None else appraisal.sale_ask
            source = "Modeled socket-craft gain after cost" if gain is not None else "Low as-is asking price"
            rows[f"base:{base.name}"] = (base.name, GEAR, value, "Shown", tier_index(GEAR, value, divine, self.rules), source)
        if self.game == "PoE 2":
            maps = waystone_quote(self.snapshot, now)
            price = maps[0] if maps else None
            rows["waystone:15"] = (WAYSTONE_BASE, LOOT, price, "Shown", tier_index(LOOT, price, divine, self.rules),
                                   "Normal Tier 15 market sample" if maps else "Map sustain · no current quote")
        for name, level, price in self.snapshot.get("item_prices", ()):
            if level and name.startswith("Uncut "):
                key = f"gem:{name}:{level}"
                if item_filter_identity(key):
                    rows[key] = (f"{name} (Level {level})", LOOT, Decimal(price), "Auto", 0, "Gem-level market quote")
        if self.browse_bases.get():
            for group in self.catalog:
                if group.get("id") not in ("accessory", "armour", "flask", "weapon", "jewel"):
                    continue
                for entry in group["entries"]:
                    name = entry.get("type")
                    if name and item_filter_identity(name):
                        rows.setdefault(name, (name, GEAR, None, "Auto", 0, "Base type · all native rarities"))
        for key, row in self.copied_rows.items():
            rows.setdefault(key, row)
        for key, override in item_visibility(self.rules).items():
            row = rows.get(key)
            if row is None:
                base, qualifier = item_filter_identity(key)
                name = key[5:] if key.startswith(("loot:", "gear:")) else base
                category = GEAR if key.startswith(("base:", "unique:", "gear:")) else LOOT if qualifier else CURRENCY
                row = (name, category, None, "—", 0, "Saved rule · no current market quote")
            if key == "Gold":
                mode = override["mode"]
                label = ("Hidden" if mode in ("hide", "never") else
                         f'{override["minimum"]:,} Gold+' if mode == "stack" and override["minimum"] else "All piles")
                rows[key] = (*row[:3], label + (" · Styled" if override.get("style") else ""), *row[4:])
                continue
            if self.rules.get("pickup_floor") and override["mode"] in ("show", "stack", "value"):
                if override.get("style"):
                    rows[key] = (*row[:3], row[3] + " · Styled", *row[4:])
                continue
            label = (f'{override["minimum"]:,} (manual)' if override["mode"] == "stack"
                     else ITEM_VISIBILITY_MODES.get(override["mode"], row[3]))
            if override["mode"] == "hide" and label == "Hide":
                label = "Hide ordinary drops"
            if override["mode"] == "value":
                gate = item_value_gate(key, override["value"], self.snapshot, now, self.rules, self.game)
                if gate:
                    minimum, unit, rate, category = gate
                    row = (*row[:4], tier_index(category, unit * minimum, rate, self.rules), row[5])
                    label = f"{minimum:,}+ for {override['value']}"
                else:
                    label = f"{override['value']} · No quote"
            if override.get("style"):
                label += " · Styled"
            if override["mode"] in ("show", "hide") and any(
                    field in override for field in (*self.item_conditions, "corrupted")):
                label = {"show": "Show if matched", "hide": "Hide if matched"}[override["mode"]]
            rows[key] = (*row[:3], label, *row[4:])
        for key, (quote, detail) in self.row_quotes.items():
            if key in rows:
                name, category, _, pickup, rank, _ = rows[key]
                rows[key] = name, category, quote, pickup, rank, detail
        return rows

    def draft_key(self, item):
        return self.game, self.profile_key, item

    def item_draft(self):
        return ItemRuleDraft(self.item_mode.get(), self.item_minimum.get(),
                             {field: var.get() for field, var in self.item_conditions.items()},
                             self.item_corrupted.get(), dict(self.selected_style))

    def capture_item_draft(self):
        if self.following_preset or self.current_item is None or self.rule_saved is None or self.loading_rule:
            return
        key = self.draft_key(self.current_item)
        draft = self.item_draft()
        if draft != self.rule_saved:
            self.rule_drafts[key] = draft
        else:
            self.rule_drafts.pop(key, None)

    def item_editor_changed(self, *_):
        if self.loading_rule:
            return
        self.capture_item_draft()
        self.update_item_controls()

    def discard_item_draft(self):
        self.rule_drafts.pop(self.draft_key(self.current_item), None)
        self.load_item(self.current_item, keep_draft=False)

    def load_item(self, name, *, keep_draft=True):
        if keep_draft:
            self.capture_item_draft()
        self.current_item = name
        self.selected.set(self.rows[name][0] if name in self.rows else "Drop rules")
        if name and self.tree.exists(name):
            self.tree.selection_set(name)
            self.tree.see(name)
        rule = item_visibility(self.rules).get(name, {})
        self.rule_saved = ItemRuleDraft.from_rule(name, rule) if name is not None else None
        draft = (None if self.following_preset else self.rule_drafts.get(self.draft_key(name))) or ItemRuleDraft.from_rule(name, rule)
        self.loading_rule = True
        try:
            self.item_mode.set(draft.visibility)
            self.selected_style = draft.style
            self.item_minimum.set(draft.minimum)
            for field, var in self.item_conditions.items():
                var.set(draft.conditions[field])
            self.item_corrupted.set(draft.corruption)
        finally:
            self.loading_rule = False
        if any(draft.conditions.values()) or draft.corruption != "Either":
            self.conditions_panel.grid()
        else:
            self.conditions_panel.grid_remove()
        self.update_item_controls()
        self.update_preview()

    def update_item_controls(self):
        can_edit = (not self.following_preset and self.current_item in self.rows
                    and item_filter_identity(self.current_item) is not None)
        self.item_mode_input.configure(state="readonly" if can_edit else "disabled")
        stackable = self.is_stack_row(self.current_item)
        value_rule = self.item_mode.get() == "Minimum value"
        self.minimum_label.configure(text="Minimum Gold" if self.current_item == "Gold"
                                     else "Minimum total value" if value_rule else "Minimum stack")
        self.item_mode_input.configure(values=tuple(label for _, label in self.visibility_modes(self.current_item)))
        stack_rule = stackable and (value_rule or self.item_mode.get() == "Minimum stack")
        self.item_minimum_input.configure(state="normal" if can_edit and stack_rule else "disabled")
        if (can_edit or self.following_preset) and stack_rule:
            self.stack_row.grid()
        else:
            self.stack_row.grid_remove()
        if can_edit and not stackable:
            self.condition_button.grid()
        else:
            self.condition_button.grid_remove()
        dirty = can_edit and self.draft_key(self.current_item) in self.rule_drafts
        self.item_save_button.configure(state="normal" if dirty else "disabled")
        if dirty and not self.discard_rule_button.winfo_manager():
            self.discard_rule_button.pack(side="right", padx=(0, 8))
        elif not dirty:
            self.discard_rule_button.pack_forget()
        self.rule_editor_status.set("Published rules · read only" if self.following_preset else "Unsaved changes" if dirty else "")
        self.item_style_button.configure(state="normal" if can_edit else "disabled",
                                         text="Colors & sounds… · Custom" if self.selected_style else "Colors & sounds…")
        self.condition_button.configure(state="normal" if can_edit and not stackable else "disabled")

        self.update_item_rule_help()

    def update_item_rule_help(self, *_):
        key = self.current_item
        mode = self.item_mode.get()
        if key is None:
            self.item_rule_hint.grid_remove()
            return
        if key == "Gold":
            help_text = ("Hide Gold piles." if mode in ("Hide", "Hide all stacks") else
                         "Show piles with at least this much Gold. Enter 0 to show every pile." if mode == "Minimum stack"
                         else "Show every Gold pile. The market floor applies to tradeable drops.")
            self.item_rule_help.set(help_text)
            self.item_rule_hint.grid()
            return
        if self.rules.get("pickup_floor") and mode in ("Always show", "Minimum stack", "Minimum value"):
            self.item_rule_help.set("The global pickup floor controls this drop. This rule is saved for when the floor is off.")
            self.item_rule_hint.grid()
            return
        if key not in basic_currency_names(self.snapshot):
            self.item_rule_hint.grid_remove()
            return
        help_text = {
            "Auto": "Use the family, market, or imported rules.",
            "Always show": "Show every stack of this currency.",
            "Hide": "Hide ordinary stacks. Blue or higher market matches still show.",
            "Hide all stacks": "Hide every stack, including high-value drops.",
            "Minimum stack": "Show from this stack size. High-value stacks can still show below it.",
        }.get(mode, "")
        if mode == "Minimum value":
            try:
                threshold = money_threshold(self.item_minimum.get().strip())
            except ValueError:
                help_text = "Enter a total stack value, such as 5c or 0.5d."
            else:
                gate = item_value_gate(key, threshold, self.snapshot, utc_now(), self.rules, self.game)
                help_text = (f"Shows from {gate[0]:,} per stack at the saved rate." if gate else
                             "A fresh market quote is needed to apply this minimum.")
                help_text += " High-value matches can still show."
        self.item_rule_help.set(help_text)
        self.item_rule_hint.grid()

    def visibility_modes(self, key):
        yield "auto", "Auto"
        stackable = self.is_stack_row(key)
        currency = key in basic_currency_names(self.snapshot)
        for mode, label in ITEM_VISIBILITY_MODES.items():
            if mode == "never" and not currency:
                continue
            if mode in ("stack", "value") and not stackable:
                continue
            if mode == "value" and key == "Gold":
                continue
            yield mode, label

    def is_stack_row(self, key):
        return key in basic_currency_names(self.snapshot) or key in self.snapshot["prices"] or bool(key and key.startswith("gem:")) or (
            item_visibility(self.rules).get(key, {}).get("mode") in ("stack", "value")
        )

    def toggle_item_conditions(self):
        if self.conditions_panel.winfo_manager():
            self.conditions_panel.grid_remove()
        else:
            self.conditions_panel.grid()

    def save_item_rule(self):
        if self.following_preset:
            return
        key = self.current_item
        if key not in self.rows or not item_filter_identity(key):
            return
        try:
            rules = {**self.rules}
            overrides = item_visibility(rules)
            rule = self.item_draft().to_rule(key, stackable=self.is_stack_row(key))
            if rule is None:
                overrides.pop(key, None)
            else:
                overrides[key] = rule
            if overrides:
                rules["item_visibility"] = overrides
            else:
                rules.pop("item_visibility", None)
            if rules != self.rules:
                self.persist_rules(rules)
                self.rebuild()
            else:
                self.status.set("Item rule is already saved.")
            self.rule_drafts.pop(self.draft_key(key), None)
            self.load_item(key if self.tree.exists(key) else None, keep_draft=False)
        except (OSError, ValueError) as error:
            self.status.set(f"Could not save the item rule. {error}")

    def edit_item_style(self):
        if self.following_preset:
            return
        if self.current_item not in self.rows:
            return
        inherited = {}
        if copied := self.copied_items.get(self.current_item):
            try:
                overrides = {key: value for key, value in item_visibility(self.rules).items() if key != self.current_item}
                profile = {**self.profile, "rules": {**self.rules, "item_visibility": overrides}}
                compile_filter = poe1.cached_filter if self.game == poe1.PROFILE else cached_filter
                body, _ = compile_filter(self.snapshot, profile, utc_now())
                _, _, _, inherited = trace_filter(body, *copied)
            except (ValueError, ArithmeticError):
                pass
        elif not self.rules.get("native_active"):
            _, category, price, _, rank, _ = self.rows[self.current_item]
            if price is not None:
                inherited = dict(line.split(" ", 1) for line in tier_style(category, rank))
        game = self.game
        ItemAppearance(self.root, self.selected.get(), self.selected_style, inherited,
                       lambda: game_filter_directory(game), self.stage_item_style,
                       appearance(self.rules)["alert_volume"])

    def stage_item_style(self, style):
        self.selected_style = style
        self.item_editor_changed()
        self.status.set("Appearance staged. Select Save item rule to apply it.")

    def update_preview(self):
        self.update_item_rule_help()
        if self.current_item in self.rows:
            _, category, price, pickup, rank, basis = self.rows[self.current_item]
            tier = RARITIES[rank].name if pickup != "No priced rule" else "Unpriced"
            value = f"{price:.5g}c · " if price is not None else ""
            details = [f"{category} · {tier}", f"{value}{basis}"]
            if self.current_item in self.unique_ranges:
                low, high = self.unique_ranges[self.current_item]
                if low is not None and high is not None and low != high:
                    details.append(f"Saved range · {low:.4g}–{high:.4g}c")
            details.append(f"Saved rule · {self.family_pickup(self.current_item, pickup)}")
            self.preview.set("\n".join(details))
        else:
            self.preview.set("Select a market item to edit when it drops and how it looks.")

    def edit_rules(self, select_equipment=False):
        if self.settings_dialog and self.settings_dialog.winfo_exists():
            self.settings_dialog.deiconify()
            self.settings_dialog.lift()
            self.settings_dialog.focus_set()
            return
        dialog = self.settings_dialog = tk.Toplevel(self.root)
        dialog.title("Shujin Lootfilter Settings")
        dialog.transient(self.root)
        dialog.grab_set()
        body = ttk.Frame(dialog, padding=18)
        body.pack(fill="both", expand=True)
        dialog.minsize(640, 650)
        body.rowconfigure(1, weight=1)
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text=f"Filter settings · {self.game}", style="DialogTitle.TLabel",
                  font=("Segoe UI Semibold", 17)).grid(row=0, column=0, sticky="w", pady=(0, 10))
        tabs = ttk.Notebook(body)
        tabs.grid(row=1, column=0, sticky="nsew")
        market = ttk.Frame(tabs, padding=18)
        alerts = ttk.Frame(tabs, padding=14)
        presets = ttk.Frame(tabs, padding=14)
        tooltips = ttk.Frame(tabs, padding=14)
        drop_panel = DropPanel(tabs, self.game, self.snapshot)
        drop_panel.load(self.rules)
        tabs.add(drop_panel, text="Drops")
        equipment_tab = EquipmentPanel(drop_panel.tabs, self.equipment_slots, self.catalog)
        equipment_tab.load(self.rules)
        drop_panel.add_detail(equipment_tab, "Equipment")
        tabs.add(market, text="Market")
        tabs.add(alerts, text="Appearance")
        tabs.add(presets, text="Filters & backups")
        filter_tabs = ttk.Notebook(presets)
        filter_tabs.pack(fill="both", expand=True)
        sources = ttk.Frame(filter_tabs, padding=10)
        saved_setups = ttk.Frame(filter_tabs, padding=10)
        filter_tabs.add(sources, text="Filter sources")
        filter_tabs.add(saved_setups, text="Saved setups")
        if self.game == "PoE 2":
            tabs.add(tooltips, text="Item tooltips")
        saved_tooltips = tooltip_preferences()
        tooltip_vars = {}
        for key, title, description in (
            ("hover", "Show on hover", "Shows the companion tooltip beside a visible PoE 2 item."),
            ("enabled", "Show on item copy", "Shows the companion tooltip when you copy item details."),
            ("show_rolls", "Show visible rolls", "Shows gear modifiers and available prefix and suffix counts."),
            ("craft_advice", "Show crafting guidance", "Suggests applicable actions from the visible item state."),
            ("show_craft_results", "Show tracked craft results", "Shows recorded hits, misses and changed modifiers."),
        ):
            var = tooltip_vars[key] = tk.BooleanVar(dialog, value=saved_tooltips[key])
            ttk.Checkbutton(tooltips, text=title, variable=var).pack(anchor="w")
            ttk.Label(tooltips, text=description, style="Muted.TLabel", wraplength=500).pack(
                anchor="w", padx=(22, 0), pady=(0, 8))
        reload_enabled = tk.BooleanVar(dialog, value=self.auto_reload.get())
        if self.game == "PoE 2":
            ttk.Checkbutton(market, text="Auto-reload when entering a hideout", variable=reload_enabled).grid(
                row=0, columnspan=2, sticky="w", pady=(0, 12))
        rules = self.rules
        following = self.following_preset is not None
        draft_personal = self.profile["rules"]
        market_fields = [(key, label) for key, label, _, _ in MARKET_RULE_FIELDS
                         if self.game == "PoE 2" or not key.startswith("unique_")]
        values = {}
        market_entries = {}
        if self.game == poe1.PROFILE:
            market_fields.append(("poe1_league", "Economy league (blank for current)"))
        for row, (key, label) in enumerate(market_fields, 1):
            ttk.Label(market, text=label).grid(row=row, column=0, sticky="w", pady=5, padx=(0, 12))
            values[key] = tk.StringVar(value=rules.get(key, ""))
            entry = market_entries[key] = ttk.Entry(market, textvariable=values[key], width=14)
            entry.grid(row=row, column=1, sticky="ew")
        ttk.Label(market, text="Price alerts require qualifying market evidence. " + ("Unique price estimates require at least five comparables." if self.game == "PoE 2" else
                   "Refresh all prices uses the named trade league or poe.ninja’s current challenge league."),
                  style="Muted.TLabel", wraplength=480, justify="left").grid(
                      row=len(market_fields)+1, columnspan=2, sticky="w", pady=(12, 0))

        market_rank_options = ("Off", *(f"{rarity.color} · {rarity.name}" for rarity in RARITIES[1:]))
        market_rank = tk.StringVar(dialog, market_rank_options[minimum_market_rank(rules)])
        cutoff_row = len(market_fields) + 2
        ttk.Label(market, text="Minimum market rarity").grid(row=cutoff_row, column=0, sticky="w", pady=(12, 0))
        rank_input = ttk.Combobox(market, textvariable=market_rank, values=market_rank_options, state="readonly", width=18)
        rank_input.grid(row=cutoff_row, column=1, sticky="ew", pady=(12, 0))
        ttk.Label(market, text="With a minimum set, automatic drops need a qualifying price. "
                  "Quest items, validated crafts, and explicit Show rules still appear. Imported fallback rules are skipped.",
                  style="Muted.TLabel", wraplength=470, justify="left").grid(
                      row=cutoff_row + 1, columnspan=2, sticky="w", pady=(5, 0))

        floor_row = cutoff_row + 2
        floor_input = values["pickup_floor"] = tk.StringVar(dialog, value=rules.get("pickup_floor", ""))
        ttk.Label(market, text="Global minimum pickup value").grid(row=floor_row, column=0, sticky="w", pady=(12, 0))
        ttk.Entry(market, textvariable=floor_input, width=14).grid(row=floor_row, column=1, sticky="ew", pady=(12, 0))
        floor_help = tk.StringVar(dialog)
        ttk.Label(market, textvariable=floor_help, style="Muted.TLabel", wraplength=490, justify="left").grid(
            row=floor_row + 1, columnspan=2, sticky="w", pady=(5, 0))

        def update_pickup_floor(*_):
            active = bool(floor_input.get().strip())
            rank_input.configure(state="disabled" if active else "readonly")
            for key in ("resale_floor", "unique_floor"):
                if key in market_entries:
                    market_entries[key].configure(state="disabled" if active else "normal")
            text = "Use a whole-stack value such as 1ex, 5c or 0.5d. Leave blank to use the rules above."
            if active:
                try:
                    threshold = pickup_threshold(floor_input.get())
                except ValueError:
                    text = "Enter a valid amount, such as 1ex, 5c or 0.5d."
                else:
                    quote = pickup_floor_chaos(threshold, self.snapshot.get("raw_prices", self.snapshot["prices"]))
                    text = f"{threshold} ≈ {quote:.4g}c in the saved sample." if quote is not None else "Waiting for a rate."
                    text += " Gold uses its own quantity rule. Quest items and explicit hides still apply."
            floor_help.set(text)

        floor_input.trace_add("write", update_pickup_floor)
        update_pickup_floor()

        tier_entries = {category: [] for category in CATEGORIES}
        style_values = appearance(rules)
        style_vars = {key: (tk.BooleanVar(dialog, value=value) if type(value) is bool
                            else tk.StringVar(dialog, value=value)) for key, value in style_values.items()}
        for row, (key, title) in enumerate((("icons", "Minimap icons"), ("beams", "Light beams"),
                                           ("native_borders", "Native gear rarity borders"))):
            ttk.Checkbutton(alerts, text=title, variable=style_vars[key]).grid(
                row=row, column=0, columnspan=2, sticky="w", pady=2)
        for row, (key, title) in enumerate((("font_delta", "Label font adjustment (−10 to +10)"),
                                           ("alert_volume", "Alert volume (0–100%)")), 3):
            ttk.Label(alerts, text=title).grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            ttk.Entry(alerts, textvariable=style_vars[key], width=9).grid(row=row, column=2, sticky="w")
        ttk.Separator(alerts, orient="horizontal").grid(row=5, columnspan=4, sticky="ew", pady=10)
        for column, title in enumerate(("Rarity", *CATEGORIES)):
            ttk.Label(alerts, text=title).grid(row=6, column=column, padx=8, pady=(0, 9), sticky="w")
        for index, rarity in enumerate(RARITIES):
            row = index + 7
            tk.Label(alerts, text=f"{rarity.color} · {rarity.name}", background=BACKGROUND,
                     foreground=rarity.hex, anchor="w").grid(row=row, column=0, padx=8, pady=6, sticky="w")
            for column, category in enumerate(CATEGORIES, 1):
                if index == 0:
                    ttk.Label(alerts, text="Base tier").grid(row=row, column=column, padx=8, sticky="w")
                    continue
                saved_tiers = rules.get("rarity_thresholds", {}).get(category, THRESHOLDS[category][1:])
                value = tk.StringVar(dialog, value=saved_tiers[index - 1])
                tier_entries[category].append(value)
                ttk.Entry(alerts, width=11, textvariable=value).grid(row=row, column=column, padx=8, pady=2, sticky="w")
        def load_tiers(source):
            for category, entries in tier_entries.items():
                floor = source.get("rarity_thresholds", {}).get(category, THRESHOLDS[category][1:])
                for var, value in zip(entries, floor):
                    var.set(value)
        ttk.Button(alerts, text="Reset rarity thresholds", command=lambda: load_tiers({})).grid(
            row=0, column=2, columnspan=2, sticky="e", padx=(8, 0))
        ttk.Label(alerts, text="Enter minimum values in Chaos (c) or Divines (d). Currency and exchange loot "
                  "use the total stack value. Gear uses credible sale value or modeled craft gain.",
                  style="Muted.TLabel", wraplength=475, justify="left").grid(
                      row=len(RARITIES)+7, columnspan=4, sticky="w", pady=(12, 0))

        error = tk.StringVar()
        ttk.Label(body, textvariable=error, style="Muted.TLabel", wraplength=570).grid(
            row=2, column=0, sticky="ew", pady=(6, 0))
        draft_items = item_visibility(rules)
        if select_equipment:
            tabs.select(drop_panel)
            drop_panel.tabs.select(equipment_tab)
        draft_library, current_filter, current_mode = native_library(draft_personal)
        personal_source = "Evi Market Adaptive"
        active_filter = tk.StringVar(value=current_filter or personal_source)
        filter_mode = tk.StringVar(value=current_mode)

        def draft_rules():
            source = {"native_filters": draft_library,
                      "native_active": "" if active_filter.get() == personal_source else active_filter.get(),
                      "native_mode": filter_mode.get()}
            if following:
                return normalize_filter_rules({**draft_personal, **source})
            result = {**rules, **{key: var.get().strip() for key, var in values.items()}}
            result["item_visibility"] = draft_items
            result["minimum_market_rank"] = market_rank_options.index(market_rank.get())
            result["rarity_thresholds"] = {
                category: [var.get().strip() for var in entries] for category, entries in tier_entries.items()
            }
            result["drop_visibility"] = drop_panel.rules()
            result.update(source)
            result.update(equipment_tab.rules())
            try:
                style = {key: var.get() for key, var in style_vars.items()}
                style["font_delta"] = int(style["font_delta"])
                style["alert_volume"] = int(style["alert_volume"])
            except ValueError:
                raise ValueError("Label size and alert volume must be whole numbers.") from None
            result["appearance"] = style
            normalized = normalize_filter_rules(result)
            proposed = normalized.get("rarity_thresholds", {})
            previous = self.rules.get("rarity_thresholds", {})
            if proposed != previous and fresh_value_snapshot(self.snapshot, utc_now(), normalized, self.game):
                rate = Decimal(self.snapshot.get("raw_prices", self.snapshot.get("prices", {})).get("Divine Orb") or 0)
                if rate.is_finite() and rate > 0:
                    rarity_thresholds({"rarity_thresholds": {key: value for key, value in proposed.items()
                                                             if previous.get(key) != value}}, rate)
            return normalized

        def load_draft(incoming):
            nonlocal draft_personal
            normalized = normalize_filter_rules(incoming, self.snapshot)
            library, selected, mode = native_library(normalized)
            for source in library.values():
                check_game(source, self.game)
            draft_personal = normalized
            if following:
                draft_library.clear()
                draft_library.update(library)
                active_filter.set(selected or personal_source)
                filter_mode.set(mode)
                update_library()
                return
            drop_panel.load(normalized)
            equipment_tab.load(normalized)
            load_tiers(normalized)
            market_rank.set(market_rank_options[minimum_market_rank(normalized)])
            for key, var in values.items():
                var.set(normalized.get(key, ""))
            for key, value in appearance(normalized).items():
                style_vars[key].set(value)
            draft_items.clear()
            draft_items.update(item_visibility(normalized))
            draft_library.clear()
            draft_library.update(library)
            active_filter.set(selected or personal_source)
            filter_mode.set(mode)
            update_library()

        backups = FilterBackups(self.game, self.profile_key)

        def stage_backup(path):
            try:
                preset = read_filter_backup(path, self.game)
                load_draft(preset["rules"])
                error.set("Backup loaded. Select Save settings to apply it.")
            except (OSError, ValueError, ArithmeticError) as exc:
                error.set(str(exc))

        def import_preset():
            path = filedialog.askopenfilename(parent=dialog, filetypes=(("Filter backups", "*.json"),))
            if path:
                stage_backup(path)

        def export_preset(setup=None):
            try:
                current = read_filter_backup(setup.path, self.game)["rules"] if setup else draft_rules()
                path = filedialog.asksaveasfilename(parent=dialog, defaultextension=".json",
                                                    filetypes=(("Filter backups", "*.json"),))
                if path:
                    write_filter_backup(Path(path), self.game, current, name=setup.name if setup else "")
                    error.set("Filter backup exported.")
            except (OSError, ValueError, ArithmeticError) as exc:
                error.set(str(exc))

        def preview_filter():
            try:
                compile_filter = poe1.cached_filter if self.game == poe1.PROFILE else cached_filter
                rules = draft_rules()
                following = (self.followed_filter is not None and active_filter.get() == personal_source
                             and not shared_preset.publisher_for(self.followed_filter.parent, self.profile_key)
                             and (self.following_preset or shared_preset.cached_preset()))
                output = shared_preset.compiled_filter(following, self.profile_key) if following else None
                priced = bool(output)
                if output is None:
                    output, priced = compile_filter(self.snapshot, {**self.profile, "rules": following["rules"] if following else rules}, utc_now())
            except (ValueError, ArithmeticError) as exc:
                error.set(str(exc))
                return
            preview = tk.Toplevel(dialog)
            preview.title("Filter preview")
            preview.transient(dialog)
            preview.geometry("760x550")
            pane = ttk.Frame(preview, padding=14)
            pane.pack(fill="both", expand=True)
            status = ("Preview · Published Evi Market Adaptive rules" if following else
                      f"Preview · {active_filter.get()}" if active_filter.get() in draft_library else
                      "Preview using saved market prices" if priced else
                      "Market sample unavailable. Preview includes essentials and custom rules.")
            ttk.Label(pane, text="Filter preview", style="DialogTitle.TLabel").pack(anchor="w")
            ttk.Label(pane, text=status, style="Muted.TLabel").pack(anchor="w", pady=(3, 10))
            controls = ttk.Frame(pane)
            controls.pack(side="bottom", fill="x", pady=(8, 0))
            source = ttk.Frame(pane)
            source.pack(fill="both", expand=True)
            source.rowconfigure(0, weight=1)
            source.columnconfigure(0, weight=1)
            text = tk.Text(source, wrap="none", background=INPUT, foreground=TEXT, height=18,
                           font=("Consolas", 10), undo=False, relief="flat", padx=6, pady=4)
            vertical = ttk.Scrollbar(source, command=text.yview)
            horizontal = ttk.Scrollbar(source, orient="horizontal", command=text.xview)
            text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
            text.insert("1.0", output)
            text.configure(state="disabled")
            text.grid(row=0, column=0, sticky="nsew")
            vertical.grid(row=0, column=1, sticky="ns")
            horizontal.grid(row=1, column=0, sticky="ew")

            def export_filter():
                path = filedialog.asksaveasfilename(parent=preview, defaultextension=".filter",
                                                    filetypes=((f"{self.game} item filter", "*.filter"),))
                if path:
                    try:
                        destination = Path(path)
                        if (destination.name.casefold() in {name.casefold() for name in MANAGED_FILTER_NAMES}
                                and destination.parent.resolve() == game_filter_directory(self.game).resolve()):
                            raise ValueError("Choose a different file name for this export. Shujin manages that file.")
                        check_required_sounds(output, destination.parent)
                        atomic_write(Path(path), output)
                        error.set("Filter file exported.")
                    except (OSError, ValueError) as exc:
                        messagebox.showerror("Could not export filter", str(exc), parent=preview)
            def check_clipboard():
                try:
                    raw = self.root.clipboard_get()
                except tk.TclError:
                    raw = ""
                item = parse_item(raw)
                if item is None:
                    messagebox.showinfo("Check a copied item", "Copy an item in the game, then try again.", parent=preview)
                    return
                base = canonical_base(item, self.catalog)
                try:
                    level = bounded_integer(area_level.get(), 1, 100) if area_level.get().strip() else None
                except ValueError:
                    reason.configure(text="Enter an optional area level from 1 to 100.")
                    return
                action, line, conditions, style = trace_filter(output, item, base, raw, level)
                label = f"{action.upper()} · {base}"
                status.set(label)
                reason.configure(text=("Rule at line " + str(line) + " · " + " · ".join(conditions)
                                       if conditions else "No specific rule matched." ))
                result.configure(highlightthickness=2,
                                 highlightbackground=color_hex(style.get("SetBorderColor", ""), "#364649"),
                                 foreground=color_hex(style.get("SetTextColor", ""), TEXT),
                                 background=color_hex(style.get("SetBackgroundColor", ""), PANEL))
                if line:
                    text.see(f"{line}.0")
                    text.tag_remove("matched", "1.0", "end")
                    text.tag_add("matched", f"{line}.0", f"{line}.end")
            text.tag_configure("matched", background="#385c54")
            status = tk.StringVar(preview, value="")
            result = tk.Label(controls, textvariable=status, background=PANEL, foreground=TEXT)
            result.pack(anchor="w")
            reason = ttk.Label(controls, wraplength=710, style="Muted.TLabel")
            reason.pack(anchor="w")
            actions = ttk.Frame(controls)
            actions.pack(fill="x", pady=(6, 0))
            ttk.Button(actions, text="Check copied item", command=check_clipboard).pack(side="left")
            area_level = tk.StringVar()
            ttk.Label(actions, text="Area level").pack(side="left", padx=(10, 4))
            ttk.Entry(actions, textvariable=area_level, width=5).pack(side="left")
            ttk.Button(actions, text="Export .filter", command=export_filter, style="Accent.TButton").pack(side="right")
            def close_preview():
                preview.destroy()
                dialog.grab_set()
            preview.grab_set()
            preview.protocol("WM_DELETE_WINDOW", close_preview)
            preview.bind("<Escape>", lambda _event: close_preview())
            ttk.Button(actions, text="Close", command=close_preview).pack(side="right", padx=8)

        library_panel = ttk.LabelFrame(sources, text="Active filter source", padding=10)
        library_panel.pack(fill="x", pady=(0, 12))
        library_panel.columnconfigure(0, weight=1)
        chooser = ttk.Combobox(library_panel, textvariable=active_filter, state="readonly", width=37)
        chooser.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        mode_input = ttk.Combobox(library_panel, textvariable=filter_mode, values=IMPORT_MODES, state="readonly")
        mode_input.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(library_panel, text="Personal overrides apply first. Market + imported rules adds Evi's priced "
                  "drops ahead of the imported filter.", style="Muted.TLabel", wraplength=580).grid(
                      row=2, column=0, columnspan=2, sticky="w", pady=(0, 6))

        directories = []
        for find_directory in (game_filter_directory, default_filter_directory):
            try:
                directory = find_directory(self.game)
                if directory not in directories:
                    directories.append(directory)
            except (OSError, ValueError, subprocess.SubprocessError, ElementTree.ParseError):
                continue
        filter_folder = directories[0] if directories else Path.home()
        installed_filters = installed_filter_sources(directories, self.game, MANAGED_FILTER_NAMES)

        def update_library(*_):
            choices = set(draft_library) | set(installed_filters)
            chooser.configure(values=(personal_source, *sorted(choices, key=str.casefold)))
            enabled = active_filter.get() in draft_library
            mode_input.configure(state="readonly" if enabled else "disabled")
            remove_button.configure(state="normal" if enabled else "disabled")
            source_button.configure(state="normal" if enabled else "disabled")

        def refresh_installed_filters():
            installed_filters.clear()
            installed_filters.update(installed_filter_sources(directories, self.game, MANAGED_FILTER_NAMES))
            update_library()

        chooser.configure(postcommand=refresh_installed_filters)

        def stage_filter(path, library_name=None):
            try:
                if library_name is None and path.suffix.casefold() != ".filter":
                    raise ValueError(f"Choose a {self.game} .filter file.")
                if path.name.casefold() in {name.casefold() for name in MANAGED_FILTER_NAMES}:
                    raise ValueError("This is a managed output. Export a copy under another name to import it.")
                source = check_game(import_native(path), self.game)
                library_name = library_name or path.name
                previous = draft_library.get(library_name)
                if previous is not None and previous != source and not messagebox.askyesno(
                        "Replace library copy", f"Replace the saved copy of {library_name}?", parent=dialog):
                    return
                new_library = {**draft_library, library_name: source}
                native_library({"native_filters": new_library, "native_active": library_name})
                draft_library.update(new_library)
                active_filter.set(library_name)
                filter_mode.set(IMPORT_MODES[0])
                error.set("Filter staged. Preview or save to use this copy.")
            except (OSError, ValueError) as exc:
                if active_filter.get() not in draft_library:
                    active_filter.set(personal_source)
                error.set(str(exc))

        def add_filter():
            selected = filedialog.askopenfilename(parent=dialog, initialdir=filter_folder,
                                                  filetypes=((f"{self.game} filters", "*.filter"),))
            if selected:
                stage_filter(Path(selected))

        def choose_installed(_event):
            name = active_filter.get()
            if name in installed_filters and name not in draft_library:
                stage_filter(installed_filters[name], name)

        chooser.bind("<<ComboboxSelected>>", choose_installed)

        def remove_filter():
            if active_filter.get() in draft_library:
                del draft_library[active_filter.get()]
                active_filter.set(personal_source)
                error.set("Removal staged. The original file stays on disk.")

        def edit_source():
            name = active_filter.get()
            if name not in draft_library:
                return
            editor = tk.Toplevel(dialog)
            editor.title(f"Rule source · {name}")
            editor.transient(dialog)
            editor.geometry("860x600")
            editor.grab_set()
            area = ttk.Frame(editor, padding=12)
            area.pack(fill="both", expand=True)
            controls = ttk.Frame(area)
            controls.pack(side="bottom", fill="x", pady=(8, 0))
            source = ttk.Frame(area)
            source.pack(fill="both", expand=True)
            source.rowconfigure(0, weight=1)
            source.columnconfigure(0, weight=1)
            vertical = ttk.Scrollbar(source)
            horizontal = ttk.Scrollbar(source, orient="horizontal")
            text = tk.Text(source, wrap="none", undo=True, yscrollcommand=vertical.set, xscrollcommand=horizontal.set,
                           background=INPUT, foreground=TEXT, insertbackground=TEXT, font=("Consolas", 10),
                           relief="flat", padx=6, pady=4)
            text.insert("1.0", draft_library[name])
            text.edit_reset()
            text.grid(row=0, column=0, sticky="nsew")
            vertical.grid(row=0, column=1, sticky="ns")
            horizontal.grid(row=1, column=0, sticky="ew")
            vertical.configure(command=text.yview)
            horizontal.configure(command=text.xview)
            search = tk.StringVar()
            ttk.Label(controls, text="Find rule text").pack(side="left", padx=(0, 6))
            field = ttk.Entry(controls, textvariable=search, width=22)
            field.pack(side="left")
            editor_error = tk.StringVar()
            editor_status = ttk.Label(editor, padding=(12, 0, 12, 8), textvariable=editor_error, style="Muted.TLabel")
            editor_status.pack(side="bottom", fill="x")

            def find_next():
                needle = search.get()
                if needle:
                    match = text.search(needle, "insert +1c", nocase=True) or text.search(needle, "1.0", nocase=True)
                    if match:
                        text.tag_remove("sel", "1.0", "end")
                        text.tag_add("sel", match, f"{match}+{len(needle)}c")
                        text.mark_set("insert", match)
                        text.see(match)
                    editor_error.set("" if match else "No matching rule text.")

            def close_source():
                editor.destroy()
                dialog.grab_set()

            def apply_source():
                new = {**draft_library, name: text.get("1.0", "end-1c") + "\n"}
                try:
                    native_library({"native_filters": new, "native_active": name})
                    check_game(new[name], self.game)
                except ValueError as exc:
                    editor_error.set(str(exc))
                    return
                draft_library.update(new)
                error.set("Rule changes staged. Preview or save to use this copy.")
                close_source()

            ttk.Button(controls, text="Find next", command=find_next).pack(side="left", padx=4)
            ttk.Button(controls, text="Apply source edits", command=apply_source, style="Accent.TButton").pack(side="right")
            ttk.Button(controls, text="Cancel", command=close_source).pack(side="right", padx=6)
            field.bind("<Return>", lambda _event: find_next())
            editor.bind("<Control-f>", lambda _event: field.focus_set())
            editor.bind("<Escape>", lambda _event: close_source())
            editor.protocol("WM_DELETE_WINDOW", close_source)

        ttk.Button(library_panel, text="Import .filter…", command=add_filter).grid(row=3, column=0, sticky="w")
        source_button = ttk.Button(library_panel, text="Edit rule source…", command=edit_source)
        source_button.grid(row=4, column=0, sticky="w", pady=(6, 0))
        remove_button = ttk.Button(library_panel, text="Remove saved copy", command=remove_filter)
        remove_button.grid(row=3, column=1, sticky="e")
        active_filter.trace_add("write", update_library)
        update_library()
        ttk.Button(sources, text="Preview or export filter…", command=preview_filter).pack(anchor="w")
        note = ("In PoE 2, select Evi Market Adaptive to follow the published preset. "
                + shared_preset.status_message()) if self.game == "PoE 2" else (
                    "In PoE 1, select Evi Market Adaptive to use your personal rules.")
        ttk.Label(sources, text=note,
                  style="Muted.TLabel", wraplength=525).pack(anchor="w", pady=(8, 0))

        backup_list = ttk.Frame(saved_setups)
        backup_list.pack(fill="both", expand=True)
        backup_rows = ttk.Treeview(backup_list, columns=("name", "saved"), show="headings",
                                   selectmode="browse", height=8)
        backup_rows.heading("name", text="Saved setup")
        backup_rows.heading("saved", text="Saved at")
        backup_rows.column("name", width=230)
        backup_rows.column("saved", width=145, stretch=False)
        backup_rows.pack(side="left", fill="both", expand=True)
        backup_scroll = ttk.Scrollbar(backup_list, orient="vertical", command=backup_rows.yview)
        backup_scroll.pack(side="right", fill="y")
        backup_rows.configure(yscrollcommand=backup_scroll.set)
        entries = {}

        def selection():
            choices = backup_rows.selection()
            return entries.get(choices[0]) if choices else None

        def update_backup_actions(_event=None):
            entry = selection()
            restore_button.configure(state="normal" if entry else "disabled")
            export_selected_button.configure(state="normal" if entry else "disabled")
            delete_button.configure(state="normal" if entry and not entry.previous else "disabled")

        def refresh_backups(selected=None):
            backup_rows.delete(*backup_rows.get_children())
            entries.clear()
            for index, entry in enumerate(backups.list()):
                key = str(index)
                entries[key] = entry
                try:
                    stamp = datetime.fromisoformat(entry.saved_at).astimezone().strftime("%Y-%m-%d %H:%M")
                except ValueError:
                    stamp = "Unknown"
                backup_rows.insert("", "end", iid=key, values=(entry.name, stamp))
                if entry.path == selected:
                    backup_rows.selection_set(key)
                    backup_rows.see(key)
            update_backup_actions()

        def save_setup():
            try:
                current = draft_rules()
                name = simpledialog.askstring("Save filter setup", "Name this setup", parent=dialog)
                if name is not None:
                    saved = backups.save(name, current)
                    refresh_backups(saved)
                    error.set(f"Saved “{name.strip()}” in Saved setups. Select Export selected to copy it to another PC.")
            except (OSError, ValueError, ArithmeticError) as exc:
                error.set(str(exc))

        def restore_setup(_event=None):
            if entry := selection():
                stage_backup(entry.path)

        def delete_setup():
            entry = selection()
            if entry and not entry.previous and messagebox.askyesno(
                    "Delete saved setup", f"Delete the saved setup “{entry.name}”?", parent=dialog):
                try:
                    backups.remove(entry)
                    refresh_backups()
                    error.set("Saved setup deleted.")
                except (OSError, ValueError) as exc:
                    error.set(str(exc))

        backup_actions = ttk.Frame(saved_setups)
        backup_actions.pack(fill="x", pady=(8, 4))
        ttk.Button(backup_actions, text="Save current setup…", command=save_setup).pack(side="left")
        restore_button = ttk.Button(backup_actions, text="Restore selected", command=restore_setup)
        restore_button.pack(side="left", padx=(6, 0))
        delete_button = ttk.Button(backup_actions, text="Delete selected", command=delete_setup)
        delete_button.pack(side="right")
        backup_files = ttk.Frame(saved_setups)
        backup_files.pack(fill="x", pady=(4, 0))
        ttk.Button(backup_files, text="Import backup…", command=import_preset).pack(side="left")
        ttk.Button(backup_files, text="Export current backup…", command=export_preset).pack(side="left", padx=(6, 0))
        export_selected_button = ttk.Button(backup_files, text="Export selected…", command=lambda: export_preset(selection()))
        export_selected_button.pack(side="left", padx=(6, 0))
        ttk.Label(saved_setups, text="Your last saved rules are backed up before each change. "
                  "Restore loads a draft until you choose Save settings.", style="Muted.TLabel",
                  wraplength=510).pack(anchor="w", pady=(8, 0))
        backup_rows.bind("<<TreeviewSelect>>", update_backup_actions)
        backup_rows.bind("<Return>", restore_setup)
        refresh_backups()

        def commit():
            try:
                result = draft_rules()
            except (ValueError, ArithmeticError) as exc:
                error.set(str(exc))
                return
            try:
                changed_tooltips = {key: var.get() for key, var in tooltip_vars.items()
                                    if var.get() != saved_tooltips[key]}
                if changed_tooltips:
                    save_tooltip_preferences(**changed_tooltips)
                if reload_enabled.get() != self.auto_reload.get():
                    atomic_write(PREFERENCES, json.dumps({**read_json(PREFERENCES), "enabled": reload_enabled.get()}))
                    self.auto_reload.set(reload_enabled.get())
                changed_filter = result != self.profile["rules"]
                if changed_filter:
                    self.persist_rules(result)
                    self.load_item(self.current_item)
                if self.game == "PoE 2":
                    if active_filter.get() == personal_source:
                        request_evi_selection(game_filter_directory())
                    else:
                        SELECTION.unlink(missing_ok=True)
            except (OSError, ValueError, KeyError, ElementTree.ParseError, subprocess.SubprocessError) as exc:
                error.set(f"Could not save settings. {exc}")
                return
            dialog.destroy()
            self.update_reload_status()
            self.update_preview()
            if changed_filter or (self.game == "PoE 2" and active_filter.get() == personal_source):
                self.rebuild()
            else:
                self.status.set("Settings saved.")

        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        if following:
            def lock_controls(container):
                for child in container.winfo_children():
                    if isinstance(child, (ttk.Entry, ttk.Button, ttk.Checkbutton, ttk.Radiobutton)):
                        if not isinstance(child, ttk.Checkbutton) or str(child.cget("variable")) != str(reload_enabled):
                            child.state(["disabled"])
                    lock_controls(child)
            for view in (drop_panel, market, alerts):
                lock_controls(view)
            error.set("Showing published rules. Choose another filter source to use personal rules.")
        footer = ttk.Frame(body)
        footer.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(footer, text="Save settings", style="Accent.TButton", command=commit).pack(side="right")
        ttk.Button(footer, text="Cancel", command=dialog.destroy).pack(side="right", padx=8)

    def update_market_status(self):
        refresh = read_json(REFRESH_STATUS_PATH) if self.game == "PoE 2" else {}
        mode = refresh.get("mode") if refresh.get("league") == self.snapshot["league"] else None
        fallback = "Pickup floor waiting for prices" if self.rules.get("pickup_floor") else "Currency and essential drops fallback"
        state = {"currency only": fallback, "last good": "Using last good prices"}.get(mode)
        stamp = self.snapshot["updated"]
        updated = datetime.fromisoformat(stamp).astimezone() if stamp else None
        detail = state or (f"Prices updated {updated:%H:%M} local time" if updated else "Waiting for prices")
        active = self.rules.get("native_active") or "Evi Market Adaptive"
        if self.following_preset:
            active = "Evi Market Adaptive · Following"
        league = self.snapshot["league"] or self.game
        if self.game == poe1.PROFILE and self.snapshot.get("league_request", "") != self.rules.get("poe1_league", ""):
            league = self.rules.get("poe1_league") or "Current PoE 1 league"
            detail = "Refresh all prices to load this league"
        floor = self.rules.get("pickup_floor")
        if floor:
            detail += f"  |  Floor {floor}"
            if fresh_value_snapshot(self.snapshot, self.filter_price_time(), self.rules, self.game):
                quote = pickup_floor_chaos(floor, self.snapshot.get("raw_prices", self.snapshot["prices"]))
                if quote is not None:
                    detail += f" ≈ {quote:.4g}c"
        self.market_status.set(f"{league}  |  {active}  |  {detail}")
        self.apply_button.configure(text="Sync published filter" if self.follows_published_source() else "Rebuild filter")

    def persist_rules(self, rules):
        desired = {**self.profile, "rules": rules}
        settings = read_settings()
        previous = profile_for(settings, self.profile_key, self.snapshot)["rules"]
        native_fields = (
            "native_active", "native_filters", "native_mode",
            "pickup_floor", "minimum_market_rank", "appearance",
        )
        if rules.get("native_active") and any(rules.get(key) != previous.get(key) for key in native_fields):
            compiler = poe1.cached_filter if self.game == poe1.PROFILE else cached_filter
            compiled, _ = compiler(self.snapshot, desired, utc_now())
            check_required_sounds(compiled, game_filter_directory(self.game))
        if previous != rules:
            FilterBackups(self.game, self.profile_key).save_previous(previous)
        settings["profiles"][self.profile_key] = desired
        atomic_write(SETTINGS_PATH, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
        self.profile = desired
        self.sync_effective_rules()
        self.settings = settings
        self.redraw()
        self.update_preview()
        self.update_market_status()

    def show_filter_status(self):
        if self.followed_filter is None:
            messagebox.showinfo("Filter status", "This check needs the configured PoE 2 filter directory.", parent=self.root)
            return
        preset = shared_preset.applied_preset(self.followed_filter)
        artifact = preset.get("compiled") if preset else None
        selected, loaded, hidden = client_filter_status(self.followed_filter.parent)
        version = read_json(Path(__file__).with_name("release-channel.json")).get("version", "Local build")
        lines = [
            f"Shujin Lootfilter {version}",
            f"Source: {self.profile['rules'].get('native_active') or 'Evi Market Adaptive'}",
            f"Exact published file: {'Verified' if artifact else 'Not verified'}",
            f"Filter checksum: {artifact['sha256'][:16] if artifact else 'Unavailable'}",
            f"Selected in PoE: {selected}",
            f"Last successfully loaded name: {loaded}",
            f"Hide filtered ground items: {hidden}",
        ]
        if self.follows_published_source():
            lines.append("Use PoE’s Reload Filter button to apply the file." if artifact
                         else "Click Sync published filter to download and verify the file.")
        report = "\n".join(lines)
        dialog = tk.Toplevel(self.root)
        dialog.title("Filter status")
        dialog.transient(self.root)
        pane = ttk.Frame(dialog, padding=16)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text=report, justify="left", wraplength=420).pack(anchor="w")
        ttk.Button(pane, text="Copy status", command=lambda: self.copy_market_text(report)).pack(anchor="e", pady=(12, 0))

    def rebuild(self, *, repair=False):
        if self.pending_rebuild is not None:
            self.rebuild_requested_again = True
            self.repair_requested |= repair
            return
        if self.game == "PoE 2":
            try:
                self.adopt_market_snapshot(self.game_snapshot())
            except (OSError, ValueError, KeyError) as error:
                self.status.set(f"Could not read the current market workspace. {error}")
                return
        league = self.snapshot["league"]
        self.apply_button.configure(state="disabled")
        self.status.set("Downloading and checking the published filter…" if repair
                        else "Rebuilding with saved prices…")

        if self.game == poe1.PROFILE:
            self.pending_rebuild = self.rebuild_worker.submit(lambda: poe1.publish(game_filter_directory(poe1.PROFILE)))
        else:
            self.pending_rebuild = self.rebuild_worker.submit(
                lambda: rebuild_saved_filter(game_filter_directory(), league, repair=repair))

    def refresh(self):
        if self.pending or self.refreshing_poe1:
            return
        if self.pending_rebuild is not None:
            self.status.set("Wait for the current filter rebuild before refreshing prices.")
            return
        remaining = paused_until("exchange") - utc_now().timestamp()
        if remaining > 0:
            self.status.set(f"poe.ninja is paused for {ceil(remaining)}s. Saved prices remain active.")
            return
        self.refresh_button.configure(state="disabled", text="Refreshing prices…")
        self.apply_button.configure(state="disabled")
        self.status.set("Refreshing current-league market prices and rebuilding the filter…")
        if self.game == poe1.PROFILE:
            self.refreshing_poe1 = True
            self.pending_rebuild = self.rebuild_worker.submit(
                lambda: poe1.publish(game_filter_directory(poe1.PROFILE), refresh=True))
        else:
            self.pending = (self.local_snapshot["updated"], utc_now())
            self.refresh_launcher = self.rebuild_worker.submit(self.start_refresh)

    @staticmethod
    def start_refresh():
        result = subprocess.run(["schtasks.exe", "/Run", "/TN", TASK_NAME],
                                capture_output=True, text=True, timeout=5,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise OSError((result.stderr or result.stdout).strip() or "Windows could not start the refresh task.")

    def update_reload_status(self):
        if self.game == poe1.PROFILE:
            self.reload_status.set("Select Evi Market Adaptive in PoE 1 and reload after changes.")
        elif SELECTION.is_file():
            self.reload_status.set("Evi Market Adaptive is ready to select in PoE 2. It will be selected automatically when PoE closes.")
        elif self.followed_filter and filter_load_mismatch(self.followed_filter.parent):
            self.reload_status.set("PoE has not confirmed Evi Market Adaptive. Use Reload Filter in the game options to check for an error.")
        elif self.auto_reload.get():
            self.reload_status.set(read_json(STATUS).get("message", "Waiting for the reload helper."))
        else:
            self.reload_status.set("Use Reload Filter in PoE 2.")

    def adopt_market_snapshot(self, snapshot):
        if self.game == "PoE 2" and snapshot["league"] != self.profile_key:
            settings_open = self.settings_dialog and self.settings_dialog.winfo_exists()
            if settings_open or self.pending_rebuild is not None:
                self.reload_status.set("New league prices are ready. Finish the current settings or filter operation.")
                return
            self.capture_item_draft()
            self.current_item = None
            self.settings = read_settings()
            self.profile_key = snapshot["league"]
            self.profile = profile_for(self.settings, self.profile_key, snapshot)
            self.copied_rows.clear()
            self.copied_items.clear()
            self.row_quotes.clear()
            self.status.set(f"Loaded saved settings for {self.profile_key}.")
        elif snapshot.get("updated") != self.local_snapshot.get("updated"):
            self.row_quotes.clear()
        elif snapshot.get("settings_revision") == self.local_snapshot.get("settings_revision"):
            if self.sync_effective_rules():
                self.redraw()
                self.load_item(self.current_item, keep_draft=False)
                self.update_market_status()
            return
        self.local_snapshot = snapshot
        changed_rules = self.sync_effective_rules()
        self.redraw()
        if changed_rules:
            self.load_item(self.current_item, keep_draft=False)
        self.update_market_status()
        self.update_preview()

    def poll_snapshot(self):
        if self.refresh_launcher is not None and self.refresh_launcher.done():
            launch, self.refresh_launcher = self.refresh_launcher, None
            try:
                launch.result()
            except (OSError, subprocess.SubprocessError) as exc:
                self.finish_refresh(f"Unable to start refresh. {exc}")
        if self.pending_rebuild is not None and self.pending_rebuild.done():
            future, self.pending_rebuild = self.pending_rebuild, None
            if not self.pending:
                self.apply_button.configure(state="normal")
            try:
                priced = future.result()
                message = ("Imported filter rebuilt" if self.rules.get("native_active") else
                           "Filter rebuilt" if priced else "Filter rebuilt with essentials and custom rules")
                if self.follows_published_source():
                    applied = shared_preset.applied_preset(self.followed_filter)
                    message = ("Exact published file verified" if applied and applied.get("compiled")
                               else "Published filter unavailable. Using the strict fallback.")
                if self.refreshing_poe1:
                    message = "PoE 1 prices updated and filter rebuilt"
                action = ("reloads in hideout" if self.game == "PoE 2" and self.auto_reload.get()
                          else f"use Reload Filter in {self.game}")
                self.status.set(f"{message} · {action}.")
            except (OSError, ValueError, KeyError, TypeError, ArithmeticError,
                    subprocess.SubprocessError, ElementTree.ParseError) as error:
                action = "refresh PoE 1 prices" if self.refreshing_poe1 else "rebuild the saved filter"
                self.status.set(f"Could not {action}. {error}")
            if self.refreshing_poe1:
                self.refresh_button.configure(state="normal", text="Refresh all prices")
            self.refreshing_poe1 = False
            if self.rebuild_requested_again:
                self.rebuild_requested_again = False
                repair = self.repair_requested
                self.repair_requested = False
                self.rebuild(repair=repair)
        self.update_reload_status()
        self.update_market_status()
        try:
            snapshot = self.game_snapshot()
            self.adopt_market_snapshot(snapshot)
            if self.pending and self.refresh_launcher is None:
                previous, requested = self.pending
                refresh = read_json(REFRESH_STATUS_PATH)
                same_attempt = (refresh.get("operation") == "market" and
                                refresh.get("league") == snapshot["league"] and
                                datetime.fromisoformat(refresh["updated"]) >= requested)
                if same_attempt and refresh.get("mode") == "ready":
                    message = ("Prices are already current. Used the saved market sample."
                               if snapshot["updated"] == previous else "Market prices updated.")
                    hint = " Filter reloads in hideout." if self.auto_reload.get() else " Use Reload Filter in PoE 2."
                    self.finish_refresh(message + hint)
                elif same_attempt and refresh.get("mode") in ("currency only", "last good"):
                    self.finish_refresh(refresh.get("reason") or "Market refresh paused. Showing saved prices.")
                elif (utc_now() - requested).total_seconds() >= 240:
                    self.finish_refresh("Refresh has not applied. Check the refresh log or retry.")
        except (OSError, ValueError, KeyError):
            if self.pending and (utc_now() - self.pending[1]).total_seconds() >= 240:
                self.finish_refresh("Refresh status unavailable. Saved prices are still displayed.")
        if not self.check_update_handoff():
            self.root.after(1800, self.poll_snapshot)

    def finish_refresh(self, message):
        self.pending = None
        self.refresh_button.configure(state="normal", text="Refresh all prices")
        if self.pending_rebuild is None:
            self.apply_button.configure(state="normal")
        self.status.set(message)


def open_settings_app(smoke, lease=None):
    root = tk.Tk()
    if smoke:
        root.withdraw()
    elif "--minimized" in sys.argv:
        root.iconify()
    try:
        helper = MarketHelper(root, poe1.PROFILE if "--poe1" in sys.argv else "PoE 2")
        if lease:
            root.update_idletasks()
            lease.register(root.winfo_id())

            def open_requested_settings():
                if lease.settings_requested():
                    root.deiconify()
                    root.lift()
                    helper.edit_rules()
                root.after(500, open_requested_settings)

            root.after(500, open_requested_settings)
        if smoke:
            root.update_idletasks()
            if helper.game == "PoE 2" and helper.snapshot["prices"]:
                assert helper.current_item == "Exalted Orb"
                assert helper.tree.exists("Gemcutter's Prism")
                assert "Saved rule" in helper.preview.get()
            helper.edit_rules()
            root.update_idletasks()
            root.destroy()
            return 0
        if "--equipment-settings" in sys.argv:
            root.after_idle(helper.edit_rules, True)
        elif "--settings" in sys.argv:
            root.after_idle(helper.edit_rules)
        if helper.follows_published_source() and (
                "--minimized" in sys.argv or not (helper.following_preset or {}).get("compiled")):
            root.after_idle(lambda: helper.rebuild(repair=True))
    except (OSError, ValueError, KeyError) as error:
        if smoke:
            raise
        messagebox.showerror("Shujin Lootfilter",
                             f"Could not open the market snapshot or settings.\n\n{error}", parent=root)
        root.destroy()
        return 1
    try:
        root.mainloop()
    finally:
        helper.rebuild_worker.shutdown(wait=False, cancel_futures=True)
        helper.quote_worker.shutdown(wait=False, cancel_futures=True)
    return 0


def main():
    if "--smoke-test" in sys.argv:
        return open_settings_app(True)
    try:
        with window_lease(build_identity(Path(__file__).resolve().parent),
                          open_settings="--settings" in sys.argv) as lease:
            return open_settings_app(False, lease) if lease else 0
    except OSError as error:
        ct.windll.user32.MessageBoxW(None, str(error), "Shujin Lootfilter", 0x10)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
