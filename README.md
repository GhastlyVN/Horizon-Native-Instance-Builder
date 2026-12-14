# Horizon Native Instance Builder

Build a Windows or Linux Horizon client with the newest official registry native mods for the pinned game build. The output contains a **real `instances/<id>/` game-home directory**, not an archive that must be restored through the launcher.

**Vietnamese guide:** [docs/HUONG-DAN.md](docs/HUONG-DAN.md)

## What this builder does

1. Validates `input/instance/instance.zip` as Horizon instance data (worlds, settings and player data), not as a Java launcher installation.
2. Resolves the immutable commit behind the selected Horizon Nightly release on GitHub (default `elyby-nightly` on `GhastlyVN/horizon`).
3. Reads the official Horizon mod registry (`horizon-rust.github.io/horizon-mods/index.json`) and selects mods pinned to the same game build.
4. Downloads the newest compatible registry `.hmod` source bundles and verifies their SHA-256 and `horizon-mod.toml`.
5. Downloads the Mojang runtime resources Horizon needs, installs the Nightly base, and builds the selected `.hmod` bundles with Horizon's own native-build command.
6. Refuses mixed-revision builds and refuses to publish a core-only binary as a modded build.
7. Verifies Windows and Linux builds, then unpacks the supplied instance data into a real `instances/<id>/` folder in the output artifact.

## Horizon version catalog and updates

The scheduled **Refresh Horizon versions and native mods** workflow scans the official Horizon Nightly releases every Monday, verifies immutable source commits, then commits the catalog to `catalog/horizon-versions.json`. The same workflow downloads the newest registry `.hmod` source bundles for the pinned game build and synchronizes them into `registry/mods/` plus `registry/mods-index.json`. Old mod files are replaced, not accumulated. The refresh fails closed instead of publishing unverified mods.

To build a version, open **Actions → Build Horizon Native Instance → Run workflow** and set `horizon_ref` to `elyby-nightly` (the default) or one of the dated tags in `catalog/horizon-versions.json` (for example, `elyby-nightly-2026-11-22-f1bb66f`). The default resolves the newest Ely.by-enabled Nightly on `GhastlyVN/horizon` and installs it under the version the launcher gives it (`nightly-YYYY-MM-DD-<commit>` from the release title). `build_targets=auto` (default) builds only the platforms the Nightly actually ships (the Ely.by fork ships Windows, so the run builds Windows only). To force a target, pick it explicitly; a Linux build from upstream needs `horizon_ref=nightly` with a blank `horizon_source_repository`. Set `horizon_source_repository` to another `OWNER/REPO` to build from a different fork. Older versions can be built as core-only by setting `include_native_mods=false`. The workflow records the immutable source commit in its build manifest.

## Inputs

    input/
      instance/
        instance.zip       # Horizon instance data
        horizon.zip        # accepted legacy filename
      mods/
        *.hmod             # registry source bundles; original user-supplied *.hnmod kept for audit

The workflow fetches the current selected registry versions into `input/mods-latest/` on the runner. Original `input/mods/` files are not overwritten.

The current requested mod IDs are:

- appleskin_hzn
- freecam_plus
- inventory_blur
- map_preview
- durability
- chattimestamps
- dynamicfps
- centered_crosshair
- gamma
- imfast

Compatibility is pinned to the game build declared in the registry (`game: "26.3"`). The registry no longer publishes a per-commit native-health report, so the exact selected set is recorded in `registry-mod-selection` and the build manifest.

## Horizon runtime resources

Horizon is a Rust client. The instance data and the runtime resources it needs are separate. The builder downloads the runtime files from Mojang to prepare the Nightly; it does not interpret the instance backup as a Minecraft Java installation and does not rewrite world files.

By default, the runner downloads version 26.3 from Mojang and validates metadata, client data, libraries and assets. The downloaded runtime archive stays on the ephemeral runner.

## Run

Open **Actions → Build Horizon Native Instance → Run workflow**.

- `instance_release_tag`: optional Release tag containing the instance backup.
- `instance_asset_name`: backup filename, default `instance.zip`.
- `mods_release_tag`: optional Release tag in this repository holding your own `.hmod` assets. It takes precedence over the registry, so you can build your own mods on a weak machine without a local Rust toolchain.
- `mods_asset_pattern`: asset glob for `mods_release_tag`, default `*.hmod`.
- `minecraft_version`: runtime version, default `26.3`; it must match the selected Nightly's lock.
- Leave `minecraft_release_tag` blank for the normal Mojang download.

The Horizon source commit and compatible mod set are resolved automatically.

## Output

The workflow uploads:

- `horizon-instance-windows-x86_64`
- `horizon-instance-linux-x86_64`
- `native-build-verification`
- `registry-mod-selection`
- `input-inspection-report`
- `horizon-instance-zip`

Extract the Windows or Linux artifact **once**. Its root contains:

- `instances/horizon-native-<commit7>/...`: the actual instance game-home directory, ready to copy into Horizon's existing `GAME_HOME/instances/` folder.
- `native-build/<target>/horizon-client[.exe]`: the platform-specific native client.
- `native-build/<target>/*.so*` or `*.dll` plus `native-mod-packages/`: the runtime files the thin client loads from beside itself.
- `build-inputs/mods/*.hmod`: exact native-mod inputs used for provenance.
- `build-manifest.json`: source commit, instance archive checksum, file counts and SHA-256 hashes.
- `README-INSTALL.txt`: platform-specific installation steps.

### Install on Windows

1. Copy the extracted `instances/horizon-native-<commit7>` folder into Horizon's existing `GAME_HOME/instances/` directory. Do not put it in the launcher's program folder.
2. Open PowerShell in the extracted artifact folder and run:

       $build = horizon-launcher --json import-build "native-build/windows-x86_64/horizon-client.exe" --trust-unsigned | ConvertFrom-Json
       horizon-launcher instance version "horizon-native-<commit7>" $build.imported
       horizon-launcher instance select "horizon-native-<commit7>"

   Replace `<commit7>` with the exact folder name from the artifact. The JSON result supplies the real imported version tag; it is date- and binary-hash-based, not the Horizon source commit.
3. Copy the runtime files into that imported version's folder (`%APPDATA%\horizon-launcher\versions\$($build.imported)`, or `%HORIZON_LAUNCHER_HOME%\versions\$($build.imported)` when that variable is set):

       Copy-Item "native-build/windows-x86_64/*.dll" (Join-Path $env:APPDATA "horizon-launcher/versions/$($build.imported)")
       Copy-Item "native-build/windows-x86_64/native-mod-packages" (Join-Path $env:APPDATA "horizon-launcher/versions/$($build.imported)") -Recurse

4. Open Horizon Launcher. The new instance should appear in its instance list and use the imported native client.

The instance directory itself is a direct drop-in. The separate import and pin commands are required because Horizon stores native versions and instance metadata outside `GAME_HOME/instances/`; putting an executable inside the instance folder would not register it.

### Install on Linux

Copy the extracted `instances/horizon-native-<commit7>` folder into `GAME_HOME/instances/`, then run the equivalent commands using `native-build/linux-x86_64/horizon-client`. The thin client also needs its runtime files: copy `native-build/linux-x86_64/*.so*` and `native-mod-packages/` into `${HORIZON_LAUNCHER_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/horizon-launcher}/versions/<imported tag>`, beside `horizon-client`.

The Linux client is built on Ubuntu 22.04 and targets **GLIBC 2.35** or newer. CI rejects any artifact that needs a newer GLIBC symbol version and smoke-tests the binary in an `ubuntu:22.04` container; see [docs/LINUX-GLIBC-BASELINE.md](docs/LINUX-GLIBC-BASELINE.md) for the tested matrix. Distributions older than GLIBC 2.35 (Debian 11, Ubuntu 20.04) are not supported.

## Security and limits

Native mods are Rust code, not sandboxed scripts; they run with the permissions of the user who launches Horizon. Registry review and SHA-256 checks establish provenance and integrity, not harmlessness. Only import builds and mods you trust.

Linux x86_64 and Windows x86_64 are configured. macOS remains unverified. A successful compile is not proof of runtime compatibility; test the imported client before relying on it with important worlds.
