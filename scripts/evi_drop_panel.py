"""Staged drop-family preferences for the settings dialog."""

import tkinter as tk
from tkinter import ttk

from evi_drop_families import GROUPS, MAX_STACK, MODES, drop_visibility, families, family_catalog


AUTO = "Auto"


class DropPanel(ttk.Frame):
    def __init__(self, parent, game, snapshot):
        super().__init__(parent, padding=12)
        self.rows = {}
        self.detail_tabs = set()
        ttk.Label(self, text="Drop rules", style="DialogTitle.TLabel").pack(anchor="w")
        ttk.Label(
            self, text="Auto follows the current filter. High-value drops and validated crafts bypass Hide. "
                       "Quest items always show.",
            style="Muted.TLabel", wraplength=555,
        ).pack(anchor="w", pady=(3, 12))
        tabs = self.tabs = ttk.Notebook(self)
        tabs.pack(expand=True, fill="both")
        definitions = families(game)
        known = family_catalog(snapshot, game)
        for group in GROUPS:
            container = ttk.Frame(tabs)
            tabs.add(container, text="Crafting & basics" if group == GROUPS[0] else group)
            canvas = tk.Canvas(container, background=ttk.Style(self).lookup("TFrame", "background"),
                               borderwidth=0, highlightthickness=0, height=335, width=545, yscrollincrement=32)
            scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
            scrollbar.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)
            canvas.configure(yscrollcommand=scrollbar.set)
            page = ttk.Frame(canvas, padding=(10, 9))
            region = canvas.create_window(0, 0, window=page, anchor="nw")
            page.bind("<Configure>", lambda _, view=canvas: view.configure(scrollregion=view.bbox("all")))
            canvas.bind("<Configure>", lambda event, view=canvas, window=region:
                        view.itemconfigure(window, width=event.width))
            canvas.bind("<MouseWheel>", lambda event, view=canvas: view.yview_scroll(-event.delta // 120, "units"))
            page.columnconfigure(0, weight=1)
            for col, label in enumerate(("Family · known bases", "Visibility", "Minimum")):
                ttk.Label(page, text=label, font=("Segoe UI Semibold", 10)).grid(
                    row=0, column=col, sticky="w", padx=(0, 12), pady=(0, 8))
            for row, family in enumerate((item for item in definitions if item.group == group), 1):
                mode = tk.StringVar(page, AUTO)
                minimum = tk.StringVar(page)
                options = [AUTO, MODES["show"], MODES["hide"]]
                if family.stack:
                    options.append(MODES["stack"])
                if family.tier:
                    options.append(MODES["tier"])
                count = len(known.get(family.key, ()))
                label = family.title + (f" · {count}" if count else "")
                ttk.Label(page, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=2)
                ttk.Combobox(page, textvariable=mode, values=options, state="readonly", width=17).grid(
                    row=row, column=1, sticky="ew", padx=(0, 12), pady=2)
                entry = ttk.Spinbox(page, from_=1, to=20 if family.tier else MAX_STACK,
                                    textvariable=minimum, width=9, state="disabled")
                entry.grid(row=row, column=2, sticky="ew", pady=2)
                mode.trace_add("write", lambda *_args, trigger=mode, field=entry: field.configure(
                    state="normal" if trigger.get() in (MODES["stack"], MODES["tier"]) else "disabled"))
                self.rows[family.key] = family, mode, minimum
        footer = self.footer = ttk.Frame(self)
        footer.pack(side="bottom", fill="x", pady=(9, 0), before=tabs)
        ttk.Label(footer, text="Edit individual currencies and items in Market items.", style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Reset family rules", command=lambda: self.load({})).pack(side="right")
        tabs.bind("<<NotebookTabChanged>>", self.update_footer)

    def add_detail(self, panel, title):
        self.detail_tabs.add(str(panel))
        self.tabs.add(panel, text=title)
        self.update_footer()

    def update_footer(self, _event=None):
        if self.tabs.select() in self.detail_tabs:
            self.footer.pack_forget()
        elif not self.footer.winfo_manager():
            self.footer.pack(side="bottom", fill="x", pady=(9, 0), before=self.tabs)

    def load(self, rules):
        overrides = drop_visibility(rules)
        for key, (_, choice, minimum) in self.rows.items():
            rule = overrides.get(key, {})
            choice.set(MODES.get(rule.get("mode"), AUTO))
            minimum.set(rule.get("minimum", ""))

    def rules(self):
        result = {}
        modes = {name: key for key, name in MODES.items()}
        for key, (family, mode_var, minimum_var) in self.rows.items():
            if (mode := modes.get(mode_var.get())) is None:
                continue
            rule = {"mode": mode}
            if mode in ("tier", "stack"):
                value = minimum_var.get().strip()
                highest = 20 if mode == "tier" else MAX_STACK
                if not value.isascii() or not value.isdigit() or len(value) > 9 or not 1 <= int(value) <= highest:
                    description = "tier" if mode == "tier" else "stack size"
                    raise ValueError(f"{family.title} needs a minimum {description} from 1 to {highest:,}.")
                rule["minimum"] = int(value)
            result[key] = rule
        return result
