# Outputs

The Horizon instance ZIP and compiled native client are separate deliverables. Minecraft game files are downloaded from Mojang on each ephemeral native-build runner and used only as preparation input; the game ZIP is not uploaded as an Actions artifact.

- horizon-instance-zip: original Horizon instance/data backup ZIP, byte-for-byte.
- native-build-linux-x86_64: the Linux horizon-client binary, the shared libraries it loads, and build logs and reports.
- native-build-windows-x86_64: the Windows horizon-client.exe binary, the DLLs it loads, and build logs and reports.
- build-report: SHA-256 manifest for the Horizon instance ZIP and native-mod bundles, plus per-target build facts/logs.

The native client binary is imported on a player's machine with horizon-launcher import-build <PATH> --trust-unsigned. That command copies the player's installed base release's game files and installs the binary as its own version. A prebuilt-game build is a thin executable, so the artifact's `*.so*`/`*.dll` files and `native-mod-packages/` must also be copied into that imported version's folder (see README-INSTALL.txt). The original Horizon instance ZIP is imported separately when its worlds/settings are needed.
