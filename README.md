<p align="center">
  <img src="docs/shujin.png" alt="Shujin Lootfilter emblem" width="128" height="128">
</p>

# Shujin Lootfilter

A market-aware Windows loot filter for Path of Exile. Set what you want to pick up, keep league prices current, and save filter setups you can restore or share.

**[Download Windows installer](https://github.com/KingShujin/Shujin-Lootfilter/releases/latest/download/Shujin-Lootfilter-Setup.exe)** · **[Quick start](#quick-start)** · **[Filter guide](market-filter.md)** · **[Get help](https://github.com/KingShujin/Shujin-Lootfilter/issues)**

## Download for Windows

Run **Shujin-Lootfilter-Setup.exe** to install. If Shujin Lootfilter is already installed, setup offers **Update** or **Remove**. Removing the app keeps your filter settings and backups.

## Quick start

1. **Install.** Run **Shujin-Lootfilter-Setup.exe** and select your PoE 2 client log if prompted. The installer includes its own Python runtime.
2. **Select the filter.** In PoE 2, go to **Options → Game → Item Filter** and choose **Evi Market Adaptive**. Starting in v1.0.10, this installs the owner's published filter and displays its price sample.
3. **Open the app.** Double-click the Shujin icon in the Windows notification area, or launch **Shujin Lootfilter** from Start.
4. **Software updates.** Install v1.0.5 or later once to enable public updates. The tray offers new stable releases for download. Starting with v1.0.10, PoE can stay open during updates. Shujin waits for unfinished settings edits and reopens after updating.

## Which button should I use?

| Action | What it does |
| --- | --- |
| **Refresh all prices** | Refreshes the supported market categories for the selected game and league, then rebuilds the filter. Recent quotes and provider cooldowns are respected. |
| **Update in-game loot filter** in the system tray | Rebuilds with saved prices and queues a PoE 2 reload in your hideout. |
| **Check for app updates** in the system tray | Checks for a stable Shujin Lootfilter release. When one is available, choose **Download app update**. |
| **Rebuild filter** in the main window | Applies saved settings and prices to the filter files. |
| **Refresh price** on a right-clicked row | Checks the selected item or market category. |
| **Compare copied item** on a right-clicked row | Opens the PoE 2 price checker for item text copied in-game. |

The app checks PoE 2 market prices on a 30-minute schedule. App update checks run in the background. Windows notifications are reserved for new stable app releases. Updates use public GitHub downloads in v1.0.5 and later.

## Make it yours

- **Market items** controls individual items, including visibility, stack sizes, labels, sounds, and alerts.
- **Settings → Drops** controls equipment slots and drop families.
- **Settings → Market** controls the global pickup floor. Gold has its own quantity setting in Market items.
- **Settings → Filters & backups** saves and restores named setups, exports JSON backups, and previews or exports a game-ready `.filter` file.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| No filter in the game menu | Finish installing or use **Rebuild filter**, then look for **Evi Market Adaptive** under **Options → Game**. |
| Filter rebuilt but still looks old | Select **Evi Market Adaptive** and enter your hideout with PoE 2 in the foreground and chat closed. PoE 1 uses the game's Reload Filter button. |
| Prices are still unchanged | Check the latest price timestamp. The app can reuse a recent sample or show the last good prices during a cooldown. |
| App update check failed | Make sure GitHub is reachable, then choose **Retry app update check** in the tray. |
| The tray icon seems missing | Check the hidden-icons arrow in the Windows notification area. |

If you need help, open an [issue](https://github.com/KingShujin/Shujin-Lootfilter/issues/new) with your game version, league, and the action that failed. Logs are in `%LOCALAPPDATA%\EviMarketFilter`. Remove account details before sharing anything.

[Full filter documentation](market-filter.md) · [Maintainer release guide](docs/releasing.md)
