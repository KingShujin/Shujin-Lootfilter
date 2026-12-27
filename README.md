# Shujin Lootfilter

Shujin Lootfilter is a Windows helper for Path of Exile. Select **Shujin** in-game. **Evi Market Adaptive** is a synced copy for existing installs.

## System tray

The installer starts Shujin Lootfilter in the Windows notification area and registers it for logon. Double-click the icon to open the main window. Right-click for Settings, **Update loot filter**, and Exit tray. Closing the main window leaves the tray running.

**Update loot filter** rebuilds the configured PoE 2 filter from saved prices and queues a one-time reload. The watcher waits for the foreground game, a completed hideout entry, and a clear chat before applying it. Select **Shujin** or **Evi Market Adaptive** once in PoE 2. No command needs to be typed by the user. This action neither fetches prices nor installs a software release.

## Install and update

- Use the full Windows ZIP from a stable release. Extract it and run Install.cmd once.
- Each PC needs GitHub CLI on PATH. Run `gh auth login` using an account with read access to this private repository. No shared token is included in the app.
- The scheduled updater considers only GitHub's latest published stable release. Commits, tags alone, drafts, and prereleases are ignored. It checks every four hours and installs when Path of Exile and the app window are closed. It validates the release signature and archive, checks the new app, and restores the previous app if the watchers fail to start.
- To turn off software updates, disable the **Shujin Lootfilter - Stable Updates** task. See `%LOCALAPPDATA%\EviMarketFilter\app-update.log` for update results.

## Release procedure

Ordinary changes go to Git without publishing a release. Prepare a release only after deciding on a stable version, using 64-bit CPython 3.11 and the Windows SDK already used by the package build.

```powershell
.\scripts\Build-ShujinRelease.ps1 -Version v1.0.0 -OutputDirectory .\builds\v1.0.0
```

Use the same signing account and key for later versions. The signing key is protected by Windows for the build user under `%LOCALAPPDATA%\ShujinLootfilterSigning`. Keep a protected backup through the build account. Changing the signing key requires reinstalling trusted bootstrap packages.

Prepare a GitHub draft manually with the version tag, full Windows ZIP, and all three `evi-market-update` assets. Publish it as **Latest** only when the release is approved. Users with the older manual-only installer need to bootstrap once. The update ZIP replaces only the app, so runtime changes require a new full installer.
