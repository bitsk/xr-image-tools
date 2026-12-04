# Lumen distribution profiles

`lumen-core-generic` selects the spatial desktop, Wayland clients, settings,
companion and cognitive services on amd64, arm64 and riscv64. Its package list
uses the distribution's Vulkan/OpenXR drivers. The hardware packages, calibration,
firmware and physical KMS activation belong to the arm64 board overlays.
`lumen-board-mix` selects the A081 kernel recipe. `lumen-board-vr700` selects
the VR700 kernel recipe. `lumen-dev-qemu` selects the generic desktop for a
virtual GPU and a snapshot disk. Its guest dependencies come from the base
OS repository. Architecture selection describes the build target. An image
requires a matching verified base and target packages.

```sh
xr-build-components plan --profile lumen-core-generic --architecture riscv64 --output plan
xr-image-builder plan --system openkylin --profile lumen-board-vr700 --architecture arm64
```

Use `xr-build-components build` with the same profile, the offline input cache
and an environment file for the chosen Debian architecture. Set `LUMEN_BUILD_ROOT`
to the shared build directory. A cross toolchain supplies the target linker,
sysroot and Rust standard library. The prepared Smithay crate and the locked
shader compiler are build inputs. Preinstall upstream DSH and Node for the
managed profile. Its credentials are supplied at runtime.

`xros-apt` collects matching packages from one or more exact build receipts.
The source `repo.lock.json` declares layers and architectures. The exported
lock records the component commits, package checksums and Release digest.
An unsigned archive supports inspection. Supply the offline signer's GPG
fingerprint to sign both `InRelease` and `repo.lock.json`. The output includes
`archive-keyring.gpg`. `--base-packages DIRECTORY` imports only the exact
upstream Debian packages pinned in the source lock. Enabling the optional
`base` component supplies the ARM64 Node runtime and amd64 OpenXR loader.
The upstream DSH CLI and its Cordis dependency tree remain separate inputs. Publish or mount the
finished directory at the location used in the client's source configuration.

```sh
xros-apt --manifest core/build-manifest.json --manifest board/build-manifest.json \
  --signing-key "$XROS_SIGNER" --output repository
```

For a locally mounted repository a client can select `Suites: lumen` and
`Components: core board-mix` in a deb822 source with `Types: deb`, a `file:`
URI and `Signed-By` pointing to its previously installed public keyring.
Use `core` alone on generic systems. The repository's lock lists the exact
packages present, including partial builds. The OS base supplies distro
libraries. Indexing a receipt does not imply an installable or booted image.

### MIX release root staging

Use the SHA-256 in the release receipt and a preallocated independent test slot. The slot is a directory directly under the mounted osstore’s `systems` directory. Keep the current system selector and recovery baseline in place. As root, run the following once with the archive and reserved slot supplied locally.

```sh
tools/xr-stage-lumen-root "$ROOTFS_ARCHIVE" "$PUBLISHED_SHA256" "$TEST_SLOT"
```

The command checks the archive, extracts numeric ownership and extended attributes, verifies the ARM64 package database and enabled Lumen service, then publishes the new `rootfs` directory atomically. An occupied destination causes an error. Staging leaves the production selector untouched, so the existing system remains the next boot target. After an interrupted extraction, the partial tree is confined to a hidden staging directory inside the reserved slot.

For the subsequent controlled boot, make the board’s private tracking profile and calibration available at the paths asserted by `xr-lumen-session.service`, and verify that the installed recovery supports the reserved selector before activating it. Record the previous selector and recovery readback digest first. Return to that selector after the trial and verify the production desktop, a fresh pose packet, and the recovery digest. Hardware acceptance is recorded separately from staging.


## MIX cold-boot assembly

The Lumen appliance uses the prepared openKylin ARM64 distribution tar, the
frozen distribution package versions in `systems/openkylin/lumen-mix-base.lock.json`
and the exact Debian archives in `systems/openkylin/lumen-mix-packages.lock.json`.
Work under `LUMEN_BUILD_ROOT` on the host. The source tar comes from the
existing openKylin adapter's locked ISO. The guest needs a registered ARM64
binfmt interpreter on a non-ARM64 builder and a locally available Debian
container with GNU tar and chroot. The installation container has no network.

1. Run `tools/lumen_mix_base.py PREPARED_TAR BASE.tar.zst` to derive a base.
2. Build the board and generic packages at their image lock revisions. For
   the portable DSH and selected openKylin media-parsing runtime, use
   `tools/lumen_runtime_packages.py --dsh PORTABLE_TGZ --gst GST_DEB --output DIR`.
   Supply an object mapping each package name to its local Debian archive.
   Run `xros-apt --mix-packages PACKAGE_PATHS.json --signing-key KEY --output REPO`.
   The publisher verifies every frozen package digest and source component
   revision. The result includes a signed Release and signed package manifest.
3. In the trusted release configuration, record the absolute paths to that
   host-side repository and its trusted public keyring under `repository` and
   `keyring`, their expected `inrelease_sha256` and `keyring_sha256` digests,
   and `layers` equal to `["base","core","board-mix"]`. Pass this array as
   `--apt-archives TRUST.json` to `xr-image-builder assemble --system openkylin
   --profile lumen-board-mix --base-archive BASE.tar.zst --base-sha256 SHA
   --output NEW_STAGE`. APT and dpkg install and configure the target packages
   in the fresh directory. The installer records package versions and source
   locks in `installation.json` alongside the directory.
4. Run `tools/lumen_mix_verify.py --stage NEW_STAGE` and verify
   `sha256sum -c SHA256SUMS` in its parent directory. This exports
   `lumen-mix-arm64.rootfs.tar.zst` with numeric ownership and relative paths.
   The system enables the native KMS ATW session, the user settings socket and
   cognitive listeners. The session starts Fcitx after Wayland becomes ready.
   The debug console stays opt-in.

The unpersonalized image contains the shared tracker, controller worker, public
firmware and QSP1 library. Before physical boot, provision the new slot with
the matching private tracking configuration and calibration. The existing
`xr-session configure` command accepts a validated board profile, an output
profile path and a new private asset capsule. The Lumen desktop expects
`/etc/xr/lumen/tracking.json`, the application scene mode and tracker unit
`xr-lumen-tracking.service`. Its camera reader is the Direct child only. It
expects the per-headset QSP1 descriptor at
`/opt/qiyu-passthrough-motion/private-calibration.json`. Keep the configured
reader group outside the ordinary session user's supplementary groups.
When a MIX boots a generic recovery DTB, provision its verified factory WLAN
address in a root-owned, mode 0600 NetworkManager drop-in at
`/etc/NetworkManager/conf.d/90-a081-wireless-identity.conf`. Use a
`[connection-a081-radio]` section with `match-device=interface-name:wlan0`
and set `wifi.cloned-mac-address` to the address from that unit's private
radio inventory. Clear an imported profile's explicit `permanent` setting
so the connection inherits this device default. Preserve the drop-in with
the unit's private network configuration across root replacements.
Use the separately documented empty-slot staging procedure for an authorized
cold-boot trial. The assembly and verification commands operate on directories.

The archived board inputs include two libraries with compiler-generated
diagnostic locations. `tools/lumen_mix_diagnostics.py INPUT OUTPUT --prefix
COMPILER_PREFIX` accepts the exact original library SHA-256. It remaps the
filename prefix in read-only diagnostic data, removes the old debug links and
uses a GNU build ID derived from the new ELF with its ID field zeroed. Code,
dynamic symbols, version tables and relocations must match the original.
`lumen-mix-release-elf.lock.json` records both identities and section digests.
`tools/lumen_mix_release_deb.py PACKAGE --template DEB --repository SOURCE
--inputs ELF_PATHS.json --output DIR` reproduces each of the eight derived
binary packages and checks it against the frozen package SHA-256. On an
installed appliance, mounting the signed snapshot at `/media/xros-apt` makes
it available to APT using the installed public keyring.

The separate acceptance-tools lock records the demonstration script revision
and digest. The ARM64 workbench package lock points to the actual compiled
revision. The subsequent script-only commit changes no installed package file.
