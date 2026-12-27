"""Item appearance editor for the local filter builder."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

from evi_alert_preview import AlertPlayer, built_in_sample, import_clip, local_sample
from evi_native_filter import AUDIO_RE, COLOR_ACTIONS, ICON_COLORS, ICON_SHAPES, item_style


INHERIT = "Use filter default"
SILENT = "Silent"
SOUND_OPTIONS = (INHERIT, SILENT, *(f"Alert {n:02}" for n in range(1, 17)))
MARKER_OFF = "Off"
ICON_SIZES = ("Large", "Medium", "Small")


def color_hex(value, fallback):
    try:
        channels = [int(channel) for channel in value.split()[:3]]
        if len(channels) == 3 and all(0 <= channel <= 255 for channel in channels):
            return "#" + "".join(f"{channel:02x}" for channel in channels)
    except ValueError:
        pass
    return fallback


def inherited_sound(styles):
    for key in ("PlayAlertSoundPositional", "PlayAlertSound"):
        tokens = styles.get(key, "").split()
        if tokens and tokens[0].isdigit() and 1 <= int(tokens[0]) <= 16:
            return int(tokens[0]), int(tokens[1]) if len(tokens) > 1 and tokens[1].isdigit() else 50
    return None, 100


def inherited_clip(styles):
    for command in ("CustomAlertSoundOptional", "CustomAlertSound"):
        value = styles.get(command, "")
        match = AUDIO_RE.fullmatch(f"{command} {value}")
        if match:
            filename = (match[2] or match[3]).split(";", 1)[0]
            if filename != "None":
                return filename, int(match[4] or 100)
    return None, 100


class ItemAppearance:
    def __init__(self, parent, item_name, style, inherited, directory, on_apply, global_volume=100):
        self.window = tk.Toplevel(parent)
        self.window.title("Item appearance")
        self.window.configure(bg=ttk.Style(parent).lookup("TFrame", "background"))
        self.window.transient(parent)
        self.window.resizable(True, True)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.directory = directory
        self.on_apply = on_apply
        self.inherited = inherited
        self.global_volume = global_volume
        self.player = AlertPlayer()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="EviAlert")
        self.preview_poll = None
        self.request = None
        self.playback_source = ""
        self.colors = {key: tk.StringVar(self.window, value=style.get(key, "")) for key in COLOR_ACTIONS}
        self.font = tk.StringVar(self.window, value=style.get("font", ""))
        sound = style.get("sound")
        self.sound = tk.StringVar(self.window, value=SILENT if sound == "None" else
                                  INHERIT if sound is None else f"Alert {sound:02}")
        self.volume = tk.StringVar(self.window, value=style.get("volume", ""))
        self.sound_file = tk.StringVar(self.window, value=style.get("sound_file", ""))
        self.sound_status = tk.StringVar(self.window)
        self.error = tk.StringVar(self.window)
        beam = style.get("beam")
        self.beam = tk.StringVar(self.window, value=MARKER_OFF if beam == "None" else beam or INHERIT)
        icon = style.get("icon", "").split()
        size = INHERIT if not icon else MARKER_OFF if icon[0] == "None" else ICON_SIZES[int(icon[0])]
        self.icon_size = tk.StringVar(self.window, value=size)
        self.icon_color = tk.StringVar(self.window, value=icon[1] if len(icon) > 1 else "White")
        self.icon_shape = tk.StringVar(self.window, value=icon[2] if len(icon) > 2 else "Diamond")
        self.build(item_name)
        self.update_controls()
        self.window.update_idletasks()
        minimum_height = self.window.winfo_reqheight() + 16
        self.window.minsize(530, minimum_height)
        self.window.geometry(f"560x{minimum_height + 8}")
        self.window.grab_set()

    def build(self, item_name):
        content = ttk.Frame(self.window, padding=(20, 16, 20, 14))
        content.pack(expand=True, fill="both")
        ttk.Label(content, text=item_name, style="DialogTitle.TLabel", font=("Segoe UI Semibold", 17), wraplength=475).pack(anchor="w")
        preview = ttk.Frame(content, style="Panel.TFrame", padding=(14, 10))
        preview.pack(fill="x", pady=(8, 10))
        ttk.Label(preview, text="Drop preview", style="PanelMuted.TLabel").pack(anchor="w")
        sample = ttk.Frame(preview, style="Panel.TFrame")
        sample.pack(fill="x", pady=(6, 0))
        self.sample = tk.Label(sample, text=item_name, padx=16, pady=4, borderwidth=0,
                               wraplength=400, highlightthickness=2)
        self.sample.pack()
        self.marker = ttk.Label(sample, style="PanelMuted.TLabel")

        pages = ttk.Notebook(content, takefocus=True)
        pages.pack(expand=True, fill="both")
        label = ttk.Frame(pages, padding=(12, 10))
        sound = ttk.Frame(pages, padding=(12, 10))
        markers = ttk.Frame(pages, padding=(12, 10))
        pages.add(label, text="Label")
        pages.add(sound, text="Sound")
        pages.add(markers, text="Map markers")
        for page in (label, sound, markers):
            page.columnconfigure(1, weight=1)
        for row, (key, name) in enumerate((("text", "Text"), ("border", "Border"), ("background", "Background"))):
            ttk.Label(label, text=name).grid(row=row, column=0, sticky="w", padx=(0, 16))
            editor = ttk.Frame(label)
            editor.grid(row=row, column=1, sticky="ew", pady=3)
            ttk.Entry(editor, textvariable=self.colors[key], width=14).pack(side="left", fill="x", expand=True)
            ttk.Button(editor, text="Choose…", command=lambda selected=key: self.choose_color(selected)).pack(
                side="left", padx=(8, 0))
            ttk.Button(editor, text="Inherit", command=lambda selected=key: self.colors[selected].set("")).pack(
                side="left", padx=(6, 0))
        ttk.Label(label, text="Font size").grid(row=3, column=0, sticky="w")
        ttk.Spinbox(label, from_=18, to=45, textvariable=self.font, width=8).grid(
            row=3, column=1, sticky="w", pady=3)
        ttk.Label(label, text="Empty color and size fields inherit the matching rule.",
                  style="Muted.TLabel").grid(row=4, columnspan=2, sticky="w", pady=(6, 0))

        ttk.Label(sound, text="Game alert").grid(row=0, column=0, sticky="w", padx=(0, 16))
        ttk.Combobox(sound, textvariable=self.sound, values=SOUND_OPTIONS, state="readonly").grid(
            row=0, column=1, sticky="ew", pady=3)
        ttk.Label(sound, text="Custom clip").grid(row=1, column=0, sticky="w")
        clip = ttk.Frame(sound)
        clip.grid(row=1, column=1, sticky="ew", pady=3)
        self.clip_entry = ttk.Entry(clip, textvariable=self.sound_file, width=22)
        self.clip_entry.pack(side="left", fill="x", expand=True)
        self.clip_browse = ttk.Button(clip, text="Browse…", command=self.browse)
        self.clip_browse.pack(side="left", padx=(8, 0))
        ttk.Label(sound, text="Volume").grid(row=2, column=0, sticky="w")
        self.volume_input = ttk.Spinbox(sound, from_=1, to=300, textvariable=self.volume, width=8)
        self.volume_input.grid(row=2, column=1, sticky="w", pady=3)
        ttk.Label(sound, text="Custom clips take priority. The game alert can serve as a fallback.",
                  style="Muted.TLabel", wraplength=430).grid(row=3, columnspan=2, sticky="w", pady=(4, 6))
        playback = ttk.Frame(sound)
        playback.grid(row=4, columnspan=2, sticky="ew")
        self.play_button = ttk.Button(playback, text="Play preview", command=self.play)
        self.play_button.pack(side="left")
        self.stop_button = ttk.Button(playback, text="Stop", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=6)
        ttk.Label(sound, textvariable=self.sound_status, style="Muted.TLabel", wraplength=430).grid(
            row=5, columnspan=2, sticky="w", pady=(5, 0))

        ttk.Label(markers, text="Drop beam").grid(row=0, column=0, sticky="w", padx=(0, 16))
        ttk.Combobox(markers, state="readonly", values=(INHERIT, MARKER_OFF, *ICON_COLORS),
                     textvariable=self.beam).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Label(markers, text="Minimap icon").grid(row=1, column=0, sticky="w")
        ttk.Combobox(markers, state="readonly", values=(INHERIT, MARKER_OFF, *ICON_SIZES),
                     textvariable=self.icon_size).grid(row=1, column=1, sticky="ew", pady=3)
        self.icon_inputs = []
        for row, (label, variable, choices) in enumerate((
            ("Icon color", self.icon_color, ICON_COLORS), ("Icon shape", self.icon_shape, ICON_SHAPES),
        ), 2):
            ttk.Label(markers, text=label).grid(row=row, column=0, sticky="w")
            field = ttk.Combobox(markers, state="readonly", values=choices, textvariable=variable)
            field.grid(row=row, column=1, sticky="ew", pady=3)
            self.icon_inputs.append(field)
        for var in (*self.colors.values(), self.font, self.beam, self.icon_size,
                    self.icon_color, self.icon_shape):
            var.trace_add("write", self.update_controls)
        for var in (self.sound, self.sound_file, self.volume):
            var.trace_add("write", self.sound_changed)

        footer = ttk.Frame(content)
        footer.pack(side="bottom", fill="x", pady=(6, 0), before=pages)
        ttk.Label(content, textvariable=self.error, style="Error.TLabel", wraplength=470).pack(
            side="bottom", fill="x", pady=(5, 0), before=pages)
        ttk.Button(footer, text="Reset to inherited", command=self.reset).pack(side="left")
        ttk.Button(footer, text="Apply appearance", style="Accent.TButton", command=self.apply).pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.close).pack(side="right", padx=7)

    def update_controls(self, *_):
        colors = {}
        for key, default in (("text", "#eef2ee"), ("background", "#1a2126"), ("border", "#677878")):
            value = self.colors[key].get().strip()
            colors[key] = value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else color_hex(
                self.inherited.get(COLOR_ACTIONS[key], ""), default)
        size = self.font.get().strip() or self.inherited.get("SetFontSize", "36")
        points = max(9, min(21, round(int(size) * 0.43))) if size.isdigit() else 15
        self.sample.configure(fg=colors["text"], bg=colors["background"],
                              highlightbackground=colors["border"], font=("Segoe UI Semibold", points))
        size, beam = self.icon_size.get(), self.beam.get()
        markers = [f"{self.icon_color.get()} {self.icon_shape.get()}"] if size in ICON_SIZES else []
        if beam in ICON_COLORS:
            markers.append(f"{beam} beam")
        if markers:
            self.marker.configure(text=" · ".join(markers))
            self.marker.pack(pady=(3, 0))
        else:
            self.marker.pack_forget()
        for field in self.icon_inputs:
            field.configure(state="readonly" if size in ICON_SIZES else "disabled")
        self.sound_controls()

    def sound_controls(self):
        quiet = self.sound.get() == SILENT
        has_custom = bool(self.sound_file.get().strip())
        inherited, _ = inherited_sound(self.inherited)
        inherited_file, _ = inherited_clip(self.inherited)
        selectable = not quiet and (has_custom or self.sound.get() != INHERIT or
                                    inherited is not None or inherited_file is not None)
        self.clip_entry.configure(state="disabled" if quiet else "normal")
        self.clip_browse.configure(state="disabled" if quiet else "normal")
        self.volume_input.configure(state="normal" if not quiet and
                                    (has_custom or self.sound.get() != INHERIT) else "disabled")
        self.play_button.configure(state="normal" if selectable else "disabled")

    def sound_changed(self, *_):
        self.stop()
        self.sound_status.set("")
        self.sound_controls()

    def choose_color(self, key):
        var = self.colors[key]
        current = var.get()
        _, picked = colorchooser.askcolor(parent=self.window, color=current if re.fullmatch(r"#[0-9a-fA-F]{6}", current)
                                          else color_hex(self.inherited.get(COLOR_ACTIONS[key], ""), "#ffffff"))
        if picked:
            var.set(picked)

    def browse(self):
        try:
            folder = self.directory()
            selected = filedialog.askopenfilename(parent=self.window, initialdir=folder,
                                                  filetypes=(("Alert audio", "*.wav *.mp3 *.ogg"),))
            if selected:
                source = Path(selected).resolve()
                if source.is_relative_to(folder.resolve()):
                    relative = source.relative_to(folder.resolve()).as_posix()
                    local_sample(folder, relative)
                    self.sound_file.set(relative)
                    self.sound_status.set("")
                elif messagebox.askyesno("Copy custom clip", "Copy this clip into the current game's Evi Alerts folder?",
                                        parent=self.window):
                    relative = import_clip(source, folder)
                    self.sound_file.set(relative)
                    self.sound_status.set("Clip copied. Play it here or apply it to the item.")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.sound_status.set(str(error))

    def sound_values(self):
        mode = self.sound.get()
        if mode == SILENT:
            return {"sound": "None"}
        fields = {}
        if mode.startswith("Alert "):
            fields["sound"] = int(mode.split()[1])
        if value := self.sound_file.get().strip():
            fields["sound_file"] = value
        if fields and (value := self.volume.get().strip()):
            if not value.isdecimal() or not 1 <= int(value) <= 300:
                raise ValueError("Enter an alert volume from 1 to 300.")
            fields["volume"] = int(value)
        return fields

    def play(self):
        self.stop()
        try:
            fields = item_style(self.sound_values())
            inherited, volume = inherited_sound(self.inherited)
            number = fields.get("sound", inherited)
            if number == "None":
                return
            filename = fields.get("sound_file")
            if not fields:
                inherited_file, custom_volume = inherited_clip(self.inherited)
                if inherited_file:
                    filename, volume = inherited_file, custom_volume
            self.volume_to_play = fields.get("volume", 100 if fields else volume) * self.global_volume // 100
            if self.volume_to_play == 0:
                raise ValueError("Global alert volume is muted in Settings → Appearance.")
        except ValueError as error:
            self.sound_status.set(str(error))
            return
        def resolve():
            if filename:
                try:
                    return local_sample(self.directory(), filename), "Custom clip"
                except (OSError, ValueError):
                    if number is None:
                        raise
            if number is None:
                raise ValueError("Choose an alert or a custom clip.")
            return built_in_sample(number), f"Alert {number:02}" + (" · fallback" if filename else "")
        self.request = self.worker.submit(resolve)
        self.sound_status.set("Loading preview…")
        self.stop_button.configure(state="normal")
        self.preview_poll = self.window.after(60, self.poll_sound)

    def poll_sound(self):
        self.preview_poll = None
        try:
            if self.request is not None:
                if not self.request.done():
                    self.preview_poll = self.window.after(60, self.poll_sound)
                    return
                pending, self.request = self.request, None
                file, self.playback_source = pending.result()
                self.player.play(file, self.volume_to_play)
                self.sound_status.set(f"Playing {self.playback_source}")
                self.playback_time = 0
            if self.player.playing() and self.playback_time < 15000:
                self.playback_time += 120
                self.preview_poll = self.window.after(120, self.poll_sound)
                return
            self.stop()
            self.sound_status.set(f"Previewed {self.playback_source}")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.stop()
            self.sound_status.set(str(error) if not isinstance(error, subprocess.SubprocessError)
                                  else "Could not load the built-in sample. Try again when online.")

    def stop(self):
        if self.request is not None:
            self.request.cancel()
            self.request = None
        if self.preview_poll is not None:
            self.window.after_cancel(self.preview_poll)
            self.preview_poll = None
        self.player.stop()
        if hasattr(self, "stop_button"):
            self.stop_button.configure(state="disabled")
        if self.sound_status.get().startswith(("Playing", "Loading")):
            self.sound_status.set("Preview stopped")

    def reset(self):
        for var in (*self.colors.values(), self.font, self.sound_file, self.volume):
            var.set("")
        for var in (self.sound, self.beam, self.icon_size):
            var.set(INHERIT)
        self.error.set("")

    def apply(self):
        try:
            fields = {key: var.get().strip() for key, var in self.colors.items() if var.get().strip()}
            if value := self.font.get().strip():
                if not value.isdecimal() or not 18 <= int(value) <= 45:
                    raise ValueError("Enter a font size from 18 to 45.")
                fields["font"] = int(value)
            fields.update(self.sound_values())
            beam = self.beam.get()
            if beam != INHERIT:
                fields["beam"] = "None" if beam == MARKER_OFF else beam
            size = self.icon_size.get()
            if size != INHERIT:
                fields["icon"] = "None" if size == MARKER_OFF else (
                    f"{ICON_SIZES.index(size)} {self.icon_color.get()} {self.icon_shape.get()}")
            style = item_style(fields)
        except ValueError as error:
            self.error.set(str(error))
            return
        self.close()
        self.on_apply(style)

    def close(self):
        self.stop()
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.window.destroy()
