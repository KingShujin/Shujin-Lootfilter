# Build and publish a stable release

Ordinary changes go to Git without publishing a release. Prepare a release only after deciding on a stable version, using 64-bit CPython 3.11 and the Windows SDK already used by the package build.

```powershell
.\scripts\Build-ShujinRelease.ps1 -Version v1.0.0 -OutputDirectory .\builds\v1.0.0
```

The Windows installer bundles Python. The smaller update ZIP carries app files only. The updater reads public GitHub releases over HTTPS and verifies the signed manifest before applying an approved update.

Use the same signing account and key for later versions. The signing key is protected by Windows for the build user under `%LOCALAPPDATA%\ShujinLootfilterSigning`. Keep a protected backup through the build account. Changing the signing key requires reinstalling trusted bootstrap packages.

Prepare a GitHub draft with the version tag, `Shujin-Lootfilter-Setup.exe`, and all three `shujin-update` assets. Publish it as **Latest** only when the release is approved. Users on v1.0.4 or earlier need the new installer once. The new signed asset names keep older silent updaters out of the prompted channel. The update ZIP replaces only the app, so runtime changes require a new installer.

## Check the package before publishing

```powershell
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\scripts\Test-ShujinRelease.ps1 -ReleaseDirectory .\builds\v1.0.0
```

Check the installer choices, signed archive, bundled Python, tray action, and the generated Evi Market Adaptive filter. Add player-facing notes about what changed and whether users need to reinstall. The repository and release assets must be public for installed copies to download updates.

Put the direct Windows installer link at the top of the release notes. Keep the installer filename the same so the README's latest-release download link remains valid.

The PoE 2 preset is published independently of app versions on the `shujin-filter` branch. Only the owner's PC sets `publish-shujin-preset` under `%LOCALAPPDATA%\EviMarketFilter`. The JSON file contains the absolute filter `directory` and the exact `league` allowed to publish. That PC uses its authenticated GitHub CLI. Installed followers read the public preset with no account required.
