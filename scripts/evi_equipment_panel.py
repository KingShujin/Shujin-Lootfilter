"""Slot-focused equipment settings with separate staged edits per slot."""

import tkinter as tk
from tkinter import ttk

from evi_item_pricing import canonical_base, parse_item
from market_currency_settings import EQUIPMENT_RARITIES, equipment_bases, equipment_visibility, rarity_visibility


RARITY_LABELS = ("Normal (white)", "Magic (blue)", "Rare (yellow)", "Unique")
DEFAULTS = "global_defaults"


class EquipmentPanel(ttk.Frame):
    def __init__(self, parent, slots, catalog=()):
        super().__init__(parent, padding=(12, 12))
        self.slots = slots
        self.catalog = catalog
        self.current = DEFAULTS
        self.draft = {}
        self.defaults = {rarity: tk.StringVar(self, "Auto") for rarity in EQUIPMENT_RARITIES}
        self.notice = tk.StringVar(self)
        self.title = tk.StringVar(self)
        self.build()
        for slot in slots:
            auto = tk.BooleanVar(self, True)
            rarities = {rarity: tk.BooleanVar(self, True) for rarity in EQUIPMENT_RARITIES}
            names = tk.StringVar(self)
            self.draft[slot] = auto, rarities, names
            for var in (auto, *rarities.values(), names):
                var.trace_add("write", lambda *_args, key=slot: self.refresh_slot(key))
        self.select(DEFAULTS)

    def build(self):
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text="Equipment slots", style="DialogTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        sidebar = ttk.Frame(self)
        sidebar.grid(row=1, column=0, sticky="nsew", padx=(0, 14))
        self.list = ttk.Treeview(sidebar, columns=("summary",), show="tree", selectmode="browse", height=14)
        self.list.column("#0", width=126, minwidth=110, stretch=True)
        self.list.column("summary", width=66, minwidth=62, anchor="e", stretch=False)
        scrollbar = ttk.Scrollbar(sidebar, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.list.pack(side="left", fill="both", expand=True)
        self.list.insert("", "end", iid=DEFAULTS, text="All gear defaults")
        for key, (label, _) in self.slots.items():
            self.list.insert("", "end", iid=key, text=label)
        self.list.bind("<<TreeviewSelect>>", self.on_select)

        detail = ttk.Frame(self)
        detail.grid(row=1, column=1, sticky="nsew")
        detail.columnconfigure(0, weight=1)
        ttk.Label(detail, textvariable=self.title, font=("Segoe UI Semibold", 15)).grid(row=0, column=0, sticky="w")

        self.defaults_box = ttk.LabelFrame(detail, text="Default visibility by rarity", padding=(9, 7))
        self.defaults_box.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.defaults_box.columnconfigure(1, weight=1)
        for row, (rarity, label) in enumerate(zip(EQUIPMENT_RARITIES, RARITY_LABELS)):
            ttk.Label(self.defaults_box, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=3)
            ttk.Combobox(self.defaults_box, textvariable=self.defaults[rarity], values=("Auto", "Show", "Hide"),
                         state="readonly", width=10).grid(row=row, column=1, sticky="ew", pady=3)
        ttk.Label(self.defaults_box, text="Slots that inherit use these defaults. Auto follows the current filter.",
                  style="Muted.TLabel", wraplength=310, justify="left").grid(
                      row=len(EQUIPMENT_RARITIES), columnspan=2, sticky="w", pady=(6, 0))

        self.slot_box = ttk.Frame(detail)
        self.slot_box.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        visibility = ttk.LabelFrame(self.slot_box, text="Rarity visibility", padding=(9, 7))
        visibility.pack(fill="x")
        self.inherit = ttk.Checkbutton(visibility, text="Inherit all-gear defaults")
        self.inherit.grid(row=0, columnspan=2, sticky="w", pady=(0, 6))
        self.checks = {}
        for index, (key, label) in enumerate(zip(EQUIPMENT_RARITIES, RARITY_LABELS)):
            check = self.checks[key] = ttk.Checkbutton(visibility, text=label)
            check.grid(row=index // 2 + 1, column=index % 2, sticky="w", padx=(0, 10), pady=2)

        bases = ttk.LabelFrame(self.slot_box, text="Base types", padding=(9, 7))
        bases.pack(fill="x", pady=(10, 0))
        self.base_entry = ttk.Entry(bases)
        self.base_entry.pack(fill="x")
        ttk.Label(bases, text="Enter exact names separated by commas. Leave empty to allow all bases.",
                  style="Muted.TLabel", wraplength=310, justify="left").pack(anchor="w", pady=(6, 8))
        actions = ttk.Frame(bases)
        actions.pack(fill="x")
        ttk.Button(actions, text="Add copied base", command=self.add_copied_base).pack(side="left")
        self.clear = ttk.Button(actions, text="Clear list", command=self.clear_bases)
        self.clear.pack(side="right")
        ttk.Label(bases, textvariable=self.notice, style="Muted.TLabel", wraplength=310,
                  justify="left").pack(anchor="w", pady=(5, 0))
        ttk.Label(self.slot_box, text="Listed bases show even when other rules hide them. Explicit slot rarity choices still apply.",
                  style="Muted.TLabel", wraplength=310, justify="left").pack(anchor="w", pady=(9, 0))

    def on_select(self, _event):
        if (selection := self.list.selection()) and selection[0] != self.current:
            self.select(selection[0])

    def select(self, key):
        self.current = key
        self.list.selection_set(key)
        self.list.see(key)
        self.notice.set("")
        if key == DEFAULTS:
            self.title.set("All gear defaults")
            self.slot_box.grid_remove()
            self.defaults_box.grid()
            return
        self.title.set(self.slots[key][0])
        self.defaults_box.grid_remove()
        self.slot_box.grid()
        auto, rarities, names = self.draft[key]
        self.inherit.configure(variable=auto)
        self.base_entry.configure(textvariable=names)
        for rarity, field in self.checks.items():
            field.configure(variable=rarities[rarity])
        self.refresh_slot(key)

    @staticmethod
    def names(value):
        return [entry.strip() for entry in value.split(",") if entry.strip()]

    def refresh_slot(self, key):
        auto, rarities, names = self.draft[key]
        count = len(self.names(names.get()))
        summary = f"{count} {'base' if count == 1 else 'bases'}" if count else ""
        if not auto.get() and not count:
            summary = f"{sum(var.get() for var in rarities.values())} rarities"
        self.list.item(key, values=(summary,))
        if key == self.current:
            for field in self.checks.values():
                field.state(("disabled" if auto.get() else "!disabled",))
            self.clear.state(("!disabled" if count else "disabled",))

    def add_copied_base(self):
        try:
            copied = parse_item(self.clipboard_get())
        except tk.TclError:
            copied = None
        if copied is None:
            self.notice.set("Copy an item in the game first.")
            return
        label, classes = self.slots[self.current]
        if copied.item_class not in classes:
            self.notice.set(f"That item belongs to {copied.item_class}. Select its slot to add it.")
            return
        names = self.draft[self.current][2]
        current = self.names(names.get())
        known = (*self.catalog, {"entries": tuple({"type": base} for base in current)})
        base = canonical_base(copied, known)
        if copied.rarity == "Magic" and base == copied.base and not any(
            base == entry.get("type") for group in known for entry in group.get("entries", ())
        ):
            self.notice.set("Enter this Magic item's exact base name, or copy a Normal or Rare item.")
            return
        try:
            combined = equipment_bases({"equipment_bases": {self.current: [*current, base]}})
        except ValueError as error:
            self.notice.set(str(error))
            return
        names.set(", ".join(combined[self.current]))
        self.notice.set(f"{base} added to {label.lower()}." if len(combined[self.current]) > len(current)
                        else f"{base} is already in the list.")

    def clear_bases(self):
        self.draft[self.current][2].set("")
        self.notice.set("All base types are allowed for this slot.")

    def load(self, rules):
        overrides = equipment_visibility(rules)
        bases = equipment_bases(rules)
        defaults = rarity_visibility(rules)
        for rarity, var in self.defaults.items():
            var.set(defaults.get(rarity, "auto").title())
        for slot, (auto, rarities, names) in self.draft.items():
            auto.set(slot not in overrides)
            for rarity, var in rarities.items():
                var.set(rarity in overrides.get(slot, EQUIPMENT_RARITIES))
            names.set(", ".join(bases.get(slot, ())))

    def rules(self):
        return {
            "equipment_visibility": {
                slot: [rarity for rarity, var in rarities.items() if var.get()]
                for slot, (auto, rarities, _) in self.draft.items() if not auto.get()
            },
            "equipment_bases": {
                slot: bases for slot, (_, _, names) in self.draft.items()
                if (bases := self.names(names.get()))
            },
            "rarity_visibility": {
                rarity: var.get().lower() for rarity, var in self.defaults.items() if var.get() != "Auto"
            },
        }
