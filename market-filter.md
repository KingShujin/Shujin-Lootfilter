# Shujin Lootfilter player guide

The scheduled filter uses the active league price snapshot. Hover and copy tooltips show item and crafting details without making pricing requests. Use **Compare copied item** in the Market items context menu or Exiled Exchange 2 for a manual lookup.

## Strict filter

Select **Evi Market Adaptive** in PoE 2 under **Options → Game**. The app installs the exact published drop rules and keeps the last verified copy if the feed is unavailable. Other installed filters remain selectable.

The app's **Active filter source** dropdown lists local filter files and online filters PoE has already downloaded. Online entries are labeled **Online**. Select a filter and save to use its rules as the source.

When following **Evi Market Adaptive**, the market table and settings show the published rules and the price sample used to build them. Saving this source also queues it as the game selection. If PoE is already open, you can select it in-game immediately or let Shujin apply the selection when PoE closes.

If familiar junk still shows, use **Sync published filter** to verify and repair the installed file, then use **Reload Filter** in PoE. **Filter status** separates the downloaded file, the selected filter name, and the last name PoE confirmed. Copy that report when troubleshooting a mismatch.

The filter and market table use the market rarity scale. The name and minimap alert show market rank. Gear ground labels use a bright border and dark tinted background for native PoE rarity. Normal is white, Magic is blue, Rare is yellow, and Unique is copper. Currency keeps its market border.

| Market rarity | Currency, whole stack | Loot resale and Gear resale or craft gain |
|---|---:|---:|
| White · Common | Under 5 Chaos | Under 1 Divine |
| Blue · Rare | 5 Chaos | 1 Divine |
| Purple · Epic | ½ Divine | 10 Divines |
| Orange · Legendary | 1 Divine | 50 Divines |
| Red · Exceptional | 10 Divines | 100 Divines |

- **Currency · Circle.** Stackable currency and gold show by default. Individual rules can hide them. Single Divines are Orange. A stack of 10 Divines is Red. Thin or missing prices leave other currency visible with a quiet treatment.
- **Loot · Diamond.** League materials, Omens, Essences, gems, tablets, relics, and waystones use resale evidence. Priced highlighting still uses the resale floor and minimum liquidity. Change the floor under **Settings → Market**. Tier 15+ waystones remain visible for map sustain. Normal uncorrupted Tier 15 waystones can get a priced alert when enough current trade listings agree on the item type.
- **Visible by default.** All jewels, rings, amulets, belts, charms, and cut and uncut gems show at every level. Ordinary gems use a white minimap diamond and priced drops keep their market alerts. Other equipment follows the resale and craft rules.
- **Quest items** use bright green. Green is outside the market rarity ladder.
- **Gear · Square.** Qualified clean bases and known uniques can earn an as-is rank. Validated socket crafts rank by modeled gain after currency cost. An unidentified roll or a high asking price for a finished item cannot trigger a craft alert.
- An ordinary unique base shows when all cataloged variants have adequate listing evidence and meet both resale floors. Other unique bases follow the always-visible rules for their class.
- The updater rotates through four clean bases: Sirenscale Gloves, Tasalian Greaves, Soldier Cuirass and Dueling Wand. At least five comparable sellers and a low ask above the resale floor are required for an as-is rule. Unidentified tiers and gross finished-item prices cannot qualify a drop.
- The supported ground craft adds one socket to eligible armour with an Artificer's Orb. A craft alert needs at least five sellers for each state, at least 1 Divine modeled gain after cost, and support from at least 80% of sampled price pairs. This is agreement between asking prices. The socket outcome is deterministic, while sale proceeds remain uncertain. The rule is restricted to the same clean base, quality, socket count and minimum item level as its Trade cohort. Old cohorts expire after three hours.

The standalone filter never imports the old template. The updater refreshes every 30 minutes and logs to **LocalAppData → EviMarketFilter → refresh.log**. If a refresh fails, it keeps a recent strict filter for the same league. With no qualifying snapshot or one at least two hours old, it writes a filter with currency and essential drops and resumes resale rules at the next successful refresh.

Open **Shujin Lootfilter** from the Start menu to see market prices, filter by category, see the active rarities, change the resale floor, or open **Compare copied item** from a Market items row. **Refresh all prices** requests current quotes. **Rebuild filter** uses saved prices without a market request. **Auto-reload in hideout** applies changed rules after a hideout finishes loading with PoE 2 in the foreground and chat is clear. The **Shujin Lootfilter** tray menu can rebuild from saved prices and queue one guarded PoE 2 reload. You can also use **Reload Filter** in-game.

Run the Windows installer to set up the filter on another PC. It includes the runtime and generates the standalone filter. On an existing installation, choose **Update** or **Remove**. [Download Windows installer](https://github.com/KingShujin/Shujin-Lootfilter/releases/latest/download/Shujin-Lootfilter-Setup.exe)

## Settings

- **Drops → Equipment** lists slots on the left and shows the selected slot's settings on the right. Choose **All gear defaults** for general rarity behavior. Each slot can inherit those defaults or choose which rarities appear. Under **Base types**, enter exact base names or add a base from an item copied in-game. Named bases take priority over hide rules and market minimums. Explicit slot rarity choices still apply. Clear the list to allow all bases. Your older belt-only setting appears under **Belts**.
- **Market** controls the minimum resale value, liquidity, unique value and listing evidence. Set the global alert volume under **Appearance**.
- **Appearance** controls label size, alert volume, beams, minimap icons and native rarity borders. Quest labels remain green.
- **Filters & backups** stages presets and imports from shared JSON. Preview shows the filter text and can explain the first rule that matches a copied item. The preview relies on the stats included in the clipboard text. Export writes a local preset or a standalone filter.
- **Item tooltips** manages the visible companion tooltip, crafting guidance and tracked craft results. Use **Compare copied item** in the Market items context menu for explicit market lookups.

**Save settings** applies the draft and rebuilds changed filter rules. **Cancel** discards the draft. Preview and export use the draft while it is open.

For an individual drop, search **Market items**. Enable **Include unpriced bases** to browse the equipment catalog, or copy an item in PoE 2 and choose **Use copied item** to edit its rule. Choose **Auto**, **Always show**, **Hide**, or **Minimum stack** when applicable. Eligible gear can add item-level, quality, sockets and corruption conditions. **Save item rule** applies the current item’s changes and rebuilds using saved quotes. You can browse other items and return to an unsaved edit during the same session. A base row applies to all native rarities, while a unique base row applies to all unique variants of that base. A leveled uncut gem row targets that level.

Quest rules take priority. Individual overrides come next, then slot rules or all-gear defaults, then automatic market and essential drop rules. Slot and all-gear Show rules preserve applicable market alerts. Reload remains restricted to the hideout when the auto-reload helper is enabled.

## Choose your game

Use the game selector at the top of Shujin Lootfilter. Each game has its own saved filter library, item rules, output folder and price cache. Select **Evi Market Adaptive** in the options of the matching game. Changing the workspace does not change the filter selected in either game.

- **PoE 2** keeps the scheduled refresh and hideout reload workflow.
- **PoE 1** writes to Windows **Documents → My Games → Path of Exile**. Use **Refresh all prices** to download the current challenge league's exchange quotes, or set an economy league under **Settings → Market** and refresh. Market priority covers supported exchange categories such as currency, cards, fragments and scarabs. Use the game's **Reload Filter** button after saving.
- Switch games before importing a native filter. The app catches known game-specific conditions and keeps saved copies separate. JSON presets carry a game tag. Older Evi presets import in PoE 2.

## Set a global pickup floor

At the bottom of **Settings → Market**, enter **Global minimum pickup value** as `1ex`, `5c`, or `0.5d`. Currency and other stackable drops compare their whole stack value with that floor. The saved league exchange rate converts Exalted and Divine amounts after each price refresh.

While the floor is active, automatic market prices govern pickup. Ordinary and unique resale floors, the minimum market rarity, and explicit Show overrides are suspended. Quest items, explicit hides, and the Gold quantity rule still apply. Other drops without a usable market price stay hidden. Clear the field to restore your saved rules.

## Require a minimum market rarity

Open **Settings → Market → Minimum market rarity**. When a tier is selected, automatic rules only show drops that qualify for that market rank or higher. Quest items and explicit Show rules still apply. Price-qualified Blue or higher drops and validated socket crafts take priority over item, equipment, and drop-family Hide rules. Equipment base lists and rarity overrides become exceptions to the market floor, so a priced drop can still qualify outside an equipment exception. Imported fallback rules and the usual common-drop fallback are skipped. Unavailable pricing leaves the explicit exceptions and quest items visible.

## Set value tiers and currency exceptions

Under **Settings → Appearance**, edit the minimum value of each colored tier for **Currency**, **Loot**, and **Gear**. Use Chaos (5c) or Divines (0.5d). Common remains the base tier. Market ranking uses the latest usable Divine conversion. The tier table controls styling and alerts.

In **Market items**, choose **Currency** in the category filter and search for an item. Select its row and use **Visibility** to choose **Auto**, **Always show**, **Hide**, **Hide all stacks**, **Minimum stack**, or **Minimum value**. **Hide** still shows Blue or higher market matches. **Hide all stacks** hides the selected currency at every value. Minimum value is the total value of a ground stack. For example, a 5c minimum with an item valued at 0.4c each shows from stacks of 13. The filter recalculates after price refreshes. Missing, stale, and thin quotes hide items with an explicit value minimum. These rules override family settings and apply to imported filters too. Use **Save item rule** or right-click the item and choose **Set visibility**. Unpriced currencies appear in this list too. Gold has a separate quantity rule in Market items. Set **Minimum Gold** to 0 to show every pile, or enter a positive minimum to hide smaller piles. The global market floor does not affect Gold.

## Set rules for a drop family

Open **Settings → Drops** for family and equipment settings. Use **Crafting & basics**, **League rewards**, and **Maps & progression** for family rules, and **Equipment** for slot and base-type rules.

**Auto** uses the current filter. **Always show** includes unpriced matches and keeps any existing priced alert. **Hide** suppresses the entire family. **Minimum stack** is available for stackable drops. **Minimum tier** is available for maps and waystones. Individual item overrides take priority over family rules. Quest items always show.

Use the category filter in **Market items** to browse a family's known bases and manage an individual item. The app retains the last known exchange classifications when a price source is unavailable. Family settings are included when you export a settings preset.

## Save and restore filters

**Settings → Filters & backups → Saved setups** saves named snapshots of the current filter settings, including imported rule text. Restore loads the snapshot into the settings dialog. **Save settings** makes it active. The app keeps **Previous settings** for each game profile as a quick rollback after edits.

Use **Export current backup** or **Export selected** to save a portable JSON backup. **Import backup** accepts those files and older exported Evi settings. To share a ready-to-use game file, use **Filter sources → Preview or export filter**. Keep any custom alert audio files alongside your game filters when transferring to another PC.

## Market views

Choose **Price changes** in the Market items dropdown for the previous and current save points and the percentage change. Choose **Unique quotes** in PoE 2 for saved low and high asks across variants. Both views use the main search and drop-rule editor. **Priced show** means the base qualifies for an automatic price rule. **Auto** follows the other applicable rules.

## Quick actions in Market items

Right-click a row, or press **Shift+F10** on a selected row. **Set visibility** applies the same options as the item editor. Minimum stack and value rules prompt for a number. The menu can also edit colors and sounds, copy the name or quote.

**Refresh price** checks the selected row's exchange category or supported comparable source using the shared cache and cooldown. The quote updates the desktop row. **Refresh all prices** still updates the market snapshot used to build the filter.

## Import a filter or style a drop

- Open **Settings → Filters & backups → Filter sources → Import .filter**. Select a filter for the current game from disk, then preview it or save. Import keeps the rule order and snapshots local includes. The source file stays intact. **Edit rule source** edits the saved copy and can search the rule text.
- **Imported rules** uses the imported filter with Evi's quest protection and personal rules. **Market + imported rules** puts Evi's priced rules ahead of imported rules. Select **Evi Market Adaptive** as the source to return to the published preset in PoE 2 or the built-in rules in PoE 1.
- Select an item in **Market items** and open **Colors & sounds**. Use **Label** for colors and font size, **Sound** for game alerts and custom audio, and **Map markers** for icons and beams. **Play preview** auditions an alert at the selected volume. Stop is available during playback, and closing the editor stops playback. Apply the appearance and then **Save item rule**. With visibility set to **Auto**, the style follows the selected filter's existing visibility rules. Use **None** to disable an alert, beam or icon, or leave a field blank to inherit it.
- Use **Browse** to select a clip. The app can copy a clip from outside the game folder into **Evi Alerts** after confirmation. You can also enter a path relative to the current game's filter folder. Built-in alert samples are cached after the first preview. Windows plays WAV and MP3 directly. OGG playback depends on the available decoder. Optional item sounds can use a built-in fallback. If an imported filter requires a missing sound, the previous generated filter stays on disk and the app reports the missing file.
- Preview can match common copied-item conditions and use an optional area level. If the clipboard does not include a condition's data, preview reports what is missing. A downloaded .filter imports its playable rules and styling. FilterBlade's account saves, editor sections and hosted sync use a separate format and service.

## Refreshing prices

**Refresh all prices** downloads the documented poe.ninja bulk economy overviews. Requests for the same overview reuse a local sample for up to ten minutes, and the app keeps the sample's original timestamp. The optional PoE 2 Trade comparisons have their own roughly 30-minute refresh cadence. Identical manual comparisons can reuse a short-lived response.

Scheduled refreshes and the desktop share a cooldown for each provider. On a rate-limit response, the app waits for the reported retry time and keeps the last usable snapshot. A Trade cooldown can leave exchange updates available. Other trade tools and the game can contribute to shared provider limits.

## Updating a running copy

Use [Restart-EviMarket.ps1](scripts/Restart-EviMarket.ps1) after a source update. It closes prior Evi Market processes for the installed app in the current Windows session, restarts the tooltip and hideout watchers, and reopens Settings if it was open. Pass `-OpenSettings` to open Settings on demand, or `-HoverWorker <path>` to install a freshly built hover worker during the restart. The Settings app allows one window per Windows session. Launching the same or an older build focuses the current window. A newer build closes the older window and waits for it to exit before opening. Increase the build number in evi_app_instance.py for a packaged release. The installer uses the same scoped stop and launch routines.

## Item tooltip

The popup follows the game tooltip and accounts for rune and comparison panes. It preserves the native PoE rarity border, item details, rune effects, visible affixes, and tracked craft outcomes. Quest items use green. Hover and item copy use game text or local OCR. They make no price requests and show no exchange estimates or craft costs. Use **Compare copied item** from a Market items row for explicit comparisons.

## Craft advice

On hover, craft advice uses only visible item state. It identifies open affix sides where the copied item provides them and gives applicable actions. Market comparisons and break-even calculations are available in the separate Craft advice window.

To check a roll, copy the item before crafting with **Ctrl+Alt+C**, choose **Compare copied item → Craft advice** from a Market items row, choose the currency and click **Track next craft**. Use the exact modifier wording and a minimum roll for random crafts. You can also select one existing modifier to protect. Apply the craft yourself, copy that same item again, then click **Check copied result**. The app displays the target hit or miss, lost protected roll, and visible changes. Rehover the resulting item to see the report. A missing item or unchanged copy cannot prove a craft happened.

Confirmed outcomes are stored locally as changes and a fingerprint of the resulting item, without raw clipboard text. Like-for-like setups need 20 confirmed attempts before the app reports a personal observed hit rate and interval. Hits measure the requested item outcome, and only sale proceeds confirm actual profit.

Hover an unidentified item to see that identification is needed. In **Compare copied item → Craft advice**, copy inventory gear with **Ctrl+Alt+C** for exact prefix and suffix counts.

- **Compare this craft** can check selected guaranteed Essence modifiers and equipment or gem sockets against matched listings. It uses at least five distinct sellers before and after, a current median, a low target ask, and the currency's exchange cost. It checks the known rolls, item class, rarity, quality, and socket count. Rare or Magic items with unmatched visible modifiers get a hold verdict. The window compares the selected craft on request.
- **Step budget** defaults to 5 Chaos. **Minimum gain** defaults to 1 Chaos. Exchange rates come from the current league snapshot and must be less than one hour old for a recommendation. A market premium can still be difficult to realize at sale.
- **Break-even for a gamble** accepts the current, successful, and failed resale values. It reports the minimum hit rate needed to cover the currency and the configured gain. This is useful for Chaos, Annulment, Vaal, Chance, Divine, random rarity upgrades and other steps without reliable item-specific outcome probabilities.
- Craft actions and hints cover rarity changes, affix additions, crafted sockets, quality, Essences, catalysts, anoints, Abyss and Forgemarks. Some entries require manual checks and are marked accordingly. The adviser re-evaluates a newly copied or hovered item after every craft. It never applies crafting currency.

Rules were checked against the [PoE 2 1.0 patch notes](https://pathofexile2.com/community/post/683), the game-data [currency definitions](https://poe2db.tw/us/Currency_Stash_Tab), [Essence effects](https://poe2db.tw/us/Essence), [Forgemark mechanics](https://poe2db.tw/us/Forgemarks), and the [current Craft of Exile model](https://beta.craftofexile.com/?game=poe2). The adviser uses actual Trade asks and does not use extrapolated mod weights as confirmed success probabilities.
