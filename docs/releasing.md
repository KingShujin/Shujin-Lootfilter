# Build and publish a stable release

Ordinary changes go to Git without publishing a release. Prepare a release only after deciding on a stable version, using 64-bit CPython 3.11 and the Windows SDK already used by the package build.

```powershell
.\scripts\Build-ShujinRelease.ps1 -Version v1.0.0 -OutputDirectory .\builds\v1.0.0
```

The Windows installer bundles Python. The smaller update ZIP carries app files only. The updater reads public GitHub releases over HTTPS and verifies the signed manifest before applying an approved update.

Use the same signing account and key for later versions. The signing key is protected by Windows for the build user under `%LOCALAPPDATA%\ShujinLootfilterSigning`. Keep a protected backup through the build account. Changing the signing key requires reinstalling trusted bootstrap packages.

Prepare a GitHub draft manually with the version tag, full Windows ZIP, and all three `shujin-update` assets. Publish it as **Latest** only when the release is approved. Users on v1.0.4 or earlier need the new full installer once. The new signed asset names keep older silent updaters out of the prompted channel. The update ZIP replaces only the app, so runtime changes require a new full installer.

## Check the package before publishing

```powershell
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File .\scripts\Test-ShujinRelease.ps1 -ReleaseDirectory .\builds\v1.0.0
```

Check the signed archive, bundled Python, tray action, and both generated filter names. Attach the full installer and the signed update assets to the same draft. Add player-facing notes about what changed and whether users need to reinstall. The repository and release assets must be public for installed copies to download updates.

Put the direct Windows installer link at the top of the release notes. After publishing, update the README download link to the new installer.
