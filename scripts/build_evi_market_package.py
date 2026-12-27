"""Build the Windows distribution from the local CPython runtime without downloads."""

import argparse
import json
import pathlib
import re
import shutil
import sys
import subprocess
from tempfile import TemporaryDirectory
import zipfile


SOURCE = pathlib.Path(__file__).resolve().parent
FILES = ("evi_shared_filter.py", "evi_rule_editor.py", "evi_filter_backups.py", "evi_row_quotes.py", "evi_market_http.py", "evi_app_instance.py", "evi_equipment_panel.py", "evi_drop_panel.py", "evi_drop_families.py", "evi_alert_preview.py", "evi_item_appearance.py", "evi_poe1_filter.py", "evi_native_filter.py", "evi_market_helper.py", "market_currency_settings.py", "refresh_market_filter.py",
         "evi_filter_reload.py", "evi_price_tooltip.py", "evi_item_pricing.py",
         "evi_craft_advice.py", "evi_craft_targets.py", "evi_base_opportunities.py",
         "evi_craft_results.py", "evi_loot_policy.py", "Install-EviMarket.ps1", "Restart-EviMarket.ps1", "Update-EviMarket.ps1",
         "Register-ShujinTray.ps1", "Repair-ShujinUpdateTask.ps1",
         "evi_market_hover.exe", "shujin_lootfilter_tray.exe", "shujin_lootfilter.ico")
EXCLUDED = {"__pycache__", "test", "tests", "site-packages", "ensurepip",
            "idlelib", "turtledemo", "pydoc_data"}
INSTALL = '''@echo off
powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0app\\Install-EviMarket.ps1"
if errorlevel 1 pause
'''
README = """# Shujin Lootfilter for Windows

1. Open Path of Exile 2 and select your trade league. Leave the game running for automatic log discovery.
2. Extract the entire ZIP and double-click Install.cmd. The installer builds a standalone filter.
3. In PoE 2, select Evi Market Adaptive under Options > Game. Open Shujin Lootfilter from Start and choose Refresh all prices to update the market snapshot for the selected league.

Windows Task Scheduler checks prices every 30 minutes while you are signed in. The reload helper watches PoE 2's local Client.txt and sends the game's /reloaditemfilter command after a hideout finishes loading with PoE 2 in the foreground. Movement and clicks do not delay it. If the watcher sees a chat-opening key, it defers to the next eligible hideout arrival to protect your draft. Reloads are sent only for changes to filter rules. The status shows when a command was sent. For manual reload use Options > Game.

Turn off **Auto-reload in hideout** in Evi Market Adaptive to keep automatic prices without automatic in-game input. For a different league, run Install.cmd after selecting it in-game. The installer uses your local Documents and LocalAppData folders and does not require administrator access. Currency, Loot and Gear use separate labels, matching map icons and five value tiers through Red. All jewels, rings, amulets, belts, charms, gems, stackable currency and gold show by default. Names show market rank, gear borders show PoE rarity, and green marks quest items. Single Divines are Orange and stacks of 10 Divines are Red. Loot uses the resale floor and minimum liquidity, with a quiet T15+ waystone rule for map sustain. Gear uses eligible resale asks and supported crafting gain after costs. Thin or stale samples cannot qualify. An unavailable market falls back to a recent strict filter or currency and essential drops. Open Settings to manage equipment rarity, market thresholds, appearance and presets. Use the Market items dropdown to browse Currency, Loot, Gear, Price changes, and PoE 2 Unique quotes. Select a row to customize drop visibility, colors and sounds. Import existing .filter files from Settings → Filters & backups.

Hover a visible item tooltip in the foreground PoE 2 window for automatic prices. The helper uses Windows English OCR to confirm a tooltip, then invokes the game copy action and restores the clipboard when safe. Automatic comparable searches are throttled. **Compare copied item** in the Market items context menu lets you refine comparable modifiers. Quotes distinguish exchange prices, named unique estimates, unidentified base ranges, and comparable asking prices.

When an item preview cannot be copied or the clipboard cannot be safely preserved, the helper reads the visible tooltip instead. This works independently of the panel name and can show the visible base, gem level, or stack value in Guild Stash, personal stash, inventory, shops, and trade previews.

**Compare copied item → Craft advice** shows legal steps, live exchange costs, and before/after trade comparisons for supported crafts. Use the advanced game copy for open affix information. The default limit is 5 Chaos per step and a 1 Chaos modeled gain. The break-even calculator uses the current, good, and bad resale values you enter. Use Track next craft before spending, then copy the same item after crafting and select Check copied result. The next tooltip shows confirmed changes and whether the target or protected mod survived. For unidentified gear, the market sample is revealed gear on the same base. Asking prices are market evidence and can differ from realized sales.

Hover a visible loot label in a map or the world to see a price before pickup. The ground reader uses the right-hand game tooltip to confirm the label and reads gem levels and stack sizes when visible. Gear price checks on the ground use the visible base and rarity. For exact rolls and crafting advice, hover the item again in inventory.

Use Update in-game loot filter in the tray to rebuild your filter. Use Check for app updates to look for a stable release. When one is available, the tray shows a Windows notification and offers Download app update. After approval, setup waits for PoE to close and for unfinished settings edits to be resolved. The tray reopens the updated app after installation. Downloads use public GitHub releases.

To stop the background jobs, disable the **Evi Market Adaptive** entries in Windows Task Scheduler. Logs live in %LOCALAPPDATA%\\EviMarketFilter. This package includes CPython and its license.
"""


def runtime_files(runtime):
    for pattern in ("python.exe", "pythonw.exe", "python3.dll", "python311.dll",
                    "vcruntime*.dll", "LICENSE.txt", "NEWS.txt"):
        yield from runtime.glob(pattern)
    for directory in ("Lib", "DLLs", "tcl"):
        for item in (runtime / directory).rglob("*"):
            relative = item.relative_to(runtime)
            if item.is_file() and not EXCLUDED.intersection(relative.parts):
                yield item


def build_hover(output):
    project = SOURCE.parent
    win = pathlib.Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319")
    kit = pathlib.Path(r"C:\Program Files (x86)\Windows Kits\10\UnionMetadata")
    metadata = max((file for file in kit.glob("10.*/Windows.winmd") if file.is_file()),
                   key=lambda file: tuple(map(int, file.parent.name.split("."))))
    facades = pathlib.Path(r"C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\v4.8\Facades")
    refs = ("System.Drawing.dll", "System.Windows.Forms.dll", "System.Web.Extensions.dll", win / "System.Runtime.WindowsRuntime.dll",
            metadata, facades / "System.Runtime.dll")
    subprocess.run([str(win / "csc.exe"), "/nologo", "/optimize+",
                    f"/out:{output}",
                    *(f"/reference:{ref}" for ref in refs), str(SOURCE / "EviMarketHover.cs"),
                    str(project / "tools/FollowLad-Screen/HoverPriceReader.cs"),
                    str(project / "tools/PartyPointer2/OcrText.cs")], check=True)


def build_tray(output):
    compiler = pathlib.Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    subprocess.run([str(compiler), "/nologo", "/optimize+", "/target:winexe", f"/out:{output}",
                    "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                    "/reference:System.Web.Extensions.dll", f"/win32icon:{SOURCE / 'shujin_lootfilter.ico'}", str(SOURCE / "ShujinLootfilterTray.cs"),
                    str(SOURCE / "ShujinReleaseMenu.cs"), str(SOURCE / "ShujinBackgroundUpdate.cs")], check=True)


def build_setup(package, version, scratch):
    compiler = pathlib.Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
    assembly = scratch / "SetupVersion.cs"
    assembly.write_text(
        f'[assembly: System.Reflection.AssemblyVersion("{version[1:]}.0")]',
        encoding="ascii",
    )
    output = package.parent / "Shujin-Lootfilter-Setup.exe"
    temporary = scratch / output.name
    subprocess.run([
        str(compiler), "/nologo", "/optimize+", "/target:winexe", f"/out:{temporary}",
        "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll",
        "/reference:System.Web.Extensions.dll", "/reference:System.IO.Compression.FileSystem.dll",
        f"/win32icon:{SOURCE / 'shujin_lootfilter.ico'}",
        f"/resource:{package},ShujinInstaller.zip", str(SOURCE / "ShujinSetup.cs"), str(assembly),
    ], check=True)
    staged = output.with_suffix(".exe.tmp")
    shutil.copyfile(temporary, staged)
    staged.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument("--release-channel", type=pathlib.Path)
    args = parser.parse_args()
    release = args.release_channel.read_bytes() if args.release_channel else None
    if release is not None:
        channel = json.loads(release)
        if not re.fullmatch(r"v(?:0|[1-9][0-9]{0,6})(?:\.(?:0|[1-9][0-9]{0,6})){2}", channel["version"]):
            parser.error("Stable release versions must use vMAJOR.MINOR.PATCH.")
    runtime = pathlib.Path(sys.base_prefix)
    if sys.version_info[:2] != (3, 11) or sys.maxsize <= 2**32:
        raise SystemExit("Build with the installed 64-bit CPython 3.11 runtime.")
    output = args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="shujin-lootfilter-") as scratch:
        worker = pathlib.Path(scratch) / "evi_market_hover.exe"
        build_hover(worker)
        tray = pathlib.Path(scratch) / "shujin_lootfilter_tray.exe"
        build_tray(tray)
        binaries = {entry.name: entry for entry in (worker, tray)}
        files = {name: binaries.get(name, SOURCE / name) for name in FILES}
        temporary = output.with_suffix(".zip.tmp")
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("Install.cmd", INSTALL.replace("\n", "\r\n"))
            archive.writestr("README.md", README)
            for name, source in files.items():
                archive.write(source, "app/" + name)
            archive.write(SOURCE / "Uninstall-Shujin.ps1", "app/Uninstall-Shujin.ps1")
            if release is not None:
                archive.writestr("app/release-channel.json", release)
            for item in runtime_files(runtime):
                archive.write(item, "runtime/" + item.relative_to(runtime).as_posix())
        temporary.replace(output)
        if release is not None:
            build_setup(output, channel["version"], pathlib.Path(scratch))
            update = output.parent / "shujin-update.zip"
            with zipfile.ZipFile(update.with_suffix(".tmp"), "w", zipfile.ZIP_DEFLATED) as archive:
                for name, source in files.items():
                    archive.write(source, name)
                archive.writestr("release-channel.json", release)
            update.with_suffix(".tmp").replace(update)
    print(f"{output} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
