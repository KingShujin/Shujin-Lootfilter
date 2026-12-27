<p align="center">
  <img src="docs/shujin.png" alt="Shujin Lootfilter emblem" width="128" height="128">
</p>

# Shujin Lootfilter

A market-aware Windows loot filter for Path of Exile. Set what you want to pick up, keep league prices current, and save filter setups you can restore or share.

**[Download for Windows](https://github.com/KingShujin/Shujin-Lootfilter/releases)** · **[Quick start](#quick-start)** · **[Filter guide](market-filter.md)** · **[Get help](https://github.com/KingShujin/Shujin-Lootfilter/issues)**

## Download for Windows

Sign in with a GitHub account that has access to this private repository. Open **[Releases](https://github.com/KingShujin/Shujin-Lootfilter/releases)** and download **`Shujin-Lootfilter-vX.Y.Z-win.zip`** from the latest stable release under **Assets**. If there is no Windows ZIP on that page, the next stable installer is awaiting publication.

## Quick start

1. **Install.** Extract the entire Windows ZIP. Run **Install.cmd** and select your PoE 2 client log if prompted. The installer includes its own Python runtime.
2. **Select the filter.** In PoE 2, go to **Options → Game → Item Filter** and choose **Shujin**. **Evi Market Adaptive** is a synced copy for existing installs.
3. **Open the app.** Double-click the Shujin icon in the Windows notification area, or launch **Shujin Lootfilter** from Start.
4. **Enable private app updates.** Install [GitHub CLI](https://cli.github.com/) and run `gh auth login` once with your repository account. Approved stable versions install when PoE and the app window are closed.

## Which button should I use?

| Action | What it does |
| --- | --- |
| **Refresh all prices** | Refreshes the supported market categories for the selected game and league, then rebuilds the filter. Recent quotes and provider cooldowns are respected. |
| **Update loot filter** in the system tray | Rebuilds with saved prices and queues a safe PoE 2 reload in your hideout. |
| **Rebuild filter** in the main window | Applies saved settings and prices to the filter files. |
| **Refresh price** on a right-clicked row | Checks the selected item or market category. |
| **Compare copied item** on a right-clicked row | Opens the PoE 2 price checker for item text copied in-game. |

v1.0.4 and earlier use GitHub CLI sign-in. Install v1.0.5 or later once to switch to prompted updates. The app also checks PoE 2 market prices on a 30-minute schedule. App upgrades follow published stable releases. Once you choose **Download update**, installation waits until Path of Exile and the main app window are closed.

## Make it yours

- **Market items** controls individual items, including visibility, stack sizes, labels, sounds, and alerts.
- **Settings → Drops** controls equipment slots and drop families.
- **Settings → Market** controls the global pickup floor. Gold has its own quantity setting in Market items.
- **Settings → Filters & backups** saves and restores named setups, exports JSON backups, and previews or exports a game-ready `.filter` file.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| No filter in the game menu | Finish installing or use **Rebuild filter**, then look for **Shujin** under **Options → Game**. |
| Filter rebuilt but still looks old | Select **Shujin** and enter your hideout with PoE 2 in the foreground and chat closed. PoE 1 uses the game's Reload Filter button. |
| Prices are still unchanged | Check the latest price timestamp. The app can reuse a recent sample or show the last good prices during a cooldown. |
| GitHub access denied | Sign into the account invited to this private repo. For app updates, use that same account when the tray opens GitHub sign-in. |
| The tray icon seems missing | Check the hidden-icons arrow in the Windows notification area. |

If you need help, open an [issue](https://github.com/KingShujin/Shujin-Lootfilter/issues/new) with your game version, league, and the action that failed. Logs are in `%LOCALAPPDATA%\EviMarketFilter`. Remove account details before sharing anything.

[Full filter documentation](market-filter.md) · [Maintainer release guide](docs/releasing.md)
