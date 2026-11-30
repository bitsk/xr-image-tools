# A081 Alpha distribution layout

The installation consists of a writable 24 GiB ext4 image in an existing ext4 GPT partition named `osstore`, and an A081 Android-format recovery image in the active Android slot’s recovery partition (`recovery_a` or `recovery_b`). The boot script resolves the partition by name. A shutdown initramfs moves the backing mount out of the old root by its block device number, unmounts the inner root, detaches the loop and unmounts osstore before poweroff or reboot. The end-user instructions are in [the installation guide](https://github.com/bitsk/openkylin-xr-docs/blob/main/wiki/mix-spatial-alpha.md).

Build in a disposable ARM64 root extracted with numeric ownership, hard links and xattrs from the desktop ISO pinned in `../source.lock.json`. Stage the release packages exported by the component builder for the vr-hands, cinema and saberv profiles. Use the package receipts and compiler-header audits for the selected source commits. Keep the matching system Mesa, kbd, v4l-utils and ARM64 Vulkan loader installed.

Before APT installs the packages, set dpkg a path exclusion for `/usr/share/rvvr-saberv/songs/TheFatRat_Timelapse*` only. Install the complete locked `xr-monado-steamvr-driver` package including its pose observer. Disable the live ISO's OSTree/GRUB kernel postinstall/postremove hooks for the writable root (dpkg statoverrides preserve that choice across package upgrades). Keep the A081 module package and verify that `dpkg --audit` is empty and `apt-get check` succeeds.

Keep the adjacent account helper, calibration helper, SEE drop-in and configuration generator alongside the recipe scripts. Supply `MIX_CONTROLLER_RUNTIME` as the absolute path of the locked A081 controller runtime directory in the build root. Run `prepare-session`, then `configure-root`, inside the disposable root with `MIX_IMAGE_BUILD=1`. These scripts create a model-wide XR profile and desktop account and strip installation-only state. The USB serial login uses the password chosen at installation. The account and calibration units consume only the files provisioned on that device.

Set `MIX_GAMESCOPE` to the absolute path of the locked patched executable. Run `import-runtime UPSTREAM_ROOTFS_TAR_ZST STAGED_ROOT` from an isolated root-capable builder. It verifies the source archive before importing the matching native SteamVR and Gamescope pair, private ABI dependencies, and license notices. Then run `enable-xr` with its adjacent unit files, launcher and settings inside the staged root with `MIX_IMAGE_BUILD=1`. The default systemd target starts an unlimited XR session after local calibration and hardware readiness. Distribution of the bundled runtime and observer requires appropriate rights from their holders.

Run `make-root-image SEALED_ARM64_ROOT NEW_IMAGE` as root in an isolated build environment. Use e2fsprogs with extended attribute support. Put the raw image and its recovery into the same payload directory. The raw ext4 file must remain unchanged after generating the release checksums.

Build the ramdisk with `ramdisk.py --help`. Use the locked vendor firmware cache and the kernel's `gen_init_cpio`. Package it with the matching kernel Image, source DTB and the A081 transport template using `xr-kernel/packaging/build-recovery.py`. Verify the packer's readback receipt and publish the full partition-sized recovery.

Name the payload directory `openKylin-3.0-Spatial-Alpha-MIX`. Run `pack-release PAYLOAD_DIRECTORY OUTPUT_DIRECTORY`. The XZ-compressed GNU tar contains exactly two files at its root, the main image and the recovery image. Publish the archive digest, the image checksum list (`SHA256SUMS`), the installer, both Chinese guides, `PACKAGES.tsv` and `release-manifest.json` alongside the archive. Extract it into an empty directory and verify both images with the external checksum list. Keep per-device calibration and Android backups private.

For the R2 maintenance release, use the verified sealed Alpha root as the base and apply the published four-package update in a disposable copy. Place the matching xr-head-tracking, xr-head-tracking-tools, xr-session-manager and xr-diagnostic-tools debs in `packages/` next to `apply-alpha-update`, the first-boot helpers, XR service, SEE drop-in and tracker configuration generator. Generate `payload.sha256` for these inputs and run `apply-alpha-update` as root inside the copy. It refreshes both the dpkg installation and the active tracking capsule. Repack and verify the revised root and recovery, then run `pack-release PAYLOAD_DIRECTORY OUTPUT_DIRECTORY r2`.

Use `pack-repair.py --controller-runtime A081_RUNTIME_DIRECTORY --packages LOCKED_DEB_DIRECTORY --old-recovery ORIGINAL_IMG --new-recovery REVISED_IMG --output COMPANION_INPUT` to export the public repair files. The matching companion for each image release contains that release's download checksums and the same first-boot update tar, unit and repair manifest. The repair manifest identifies the supported recovery images and the delivered update files. Installed headsets stage the update from rooted Android using `install-mix.py repair`, then apply it via systemd on their next openKylin boot. Updating the USB recovery is a separate `update-recovery` operation using the original same-device, same-slot backup. The system image checksum applies to the downloaded bytes and the initial installation transfer. Users can update their writable installed filesystem without matching the pristine image.

Include the signed `openkylin.apk` from the locked integration component’s `devices/a081/android-launcher` in both Alpha companion archives. Use the same APK for both image revisions.


## Rebuild the MIX maintenance release

Start from the original website Alpha `original-root.img` and `original-recovery.img`. For R3.2 take the locked DEBs from `packages/`, the executable `gamescope`, and `controller-runtime/` from the distributed companion's `mix-alpha-repair.tar`. Place them at the paths in `maintenance-inputs.sha256`. The release consumes the exact `xr-build-components` outputs; `maintenance-sources.json` identifies the component revisions and build receipts' lock and recipe digests. The A081 kernel wrapper selects qiyu-kernel `baad4f95c4e20c389b55eab6e2dada328d2654be`. Recovery uses the Image and DT from that same kernel DEB, restores the A081 loader IDs and Alpha boot arguments, and retains the public initramfs firmware and maintained init/shutdown scripts.

The packaged Gamescope matches the ARM64 output of `xr-monado/compat/gamescope/build.py` with its pinned upstream commit and OpenVR initialization patch. The cached build originally had its own prefix to compare it with the stock executable. Install it at `/usr/bin/gamescope`, retaining the matching data and reaper. On first start, the desktop places its UI relative to the first valid stereo pose. Existing explicit anchor choices survive an in-place update. Only the native XR scene gets the private KMS ICD and native interop layers. The original controller model package is generated by `openkylin-xr-integration/tools/package-controller-models.py` from the model-wide qiyi3s assets. The sensor-mode table contains the binned readout and crop registers for the stock IMX471 camera 4 and 5 modes 22, 206 and 390. The exporter combines them with the recipient's XML during the headset calibration service. Session controls expose hands after local asset import and reboot; the display and camera service continue to share one tracking producer.

The model-wide files in `controller-runtime/` come from one A081 stock Android system image. Copy the five ARM libraries listed in the lock from `system/priv-app/ControllerCoreService/lib/arm/`, and the Hexagon skeleton from `system/lib/rfsa/adsp/`. The controller SDK, host SNPE runtime, DSP stubs and 1.61 skeleton form a matched set. A maintainer can also read these from stock Android over USB using the loop below. The builder checks each original against the input lock. End users install the same pair of images without extracting these libraries. The boot scripts obtain calibration from each recipient's headset. No running XR installation is a build input.

On the build host, set `INPUTS` to your input directory and use an authorized A081 ADB transport if extracting from Android:

```sh
mkdir -p "$INPUTS/controller-runtime"
while read -r digest file; do
    case "$file" in controller-runtime/*) ;; *) continue ;; esac
    name=${file##*/}
    case "$name" in
        *_skel.so) dir=/system/lib/rfsa/adsp ;;
        *) dir=/system/priv-app/ControllerCoreService/lib/arm ;;
    esac
    printf 'set -eu\ncat "%s/%s" | cat\n:\n' "$dir" "$name" |
        adb -s "$ADB_SERIAL" shell -T 'su -mm -c sh' > "$INPUTS/$file"
    printf '%s  %s\n' "$digest" "$INPUTS/$file" | sha256sum -c - || exit 1
done < maintenance-inputs.sha256
```

On Linux run the following from this recipe directory. The reference builder is an amd64 OCI image pinned by digest. Enable ARM64 binfmt on the build host (or use an ARM64 builder with matching tools); the root's dpkg maintainer scripts execute ARM64 programs. Set `INPUTS` and `RESULTS` to absolute directories outside the source checkout. Place the input files in `INPUTS`, create `RESULTS` on a filesystem with at least 65 GiB free per simultaneous build, and give the builder read-only inputs. A normal root-capable disposable Linux VM may run `build-maintenance INPUTS NEW_OUTPUT` directly.

```sh
builder=ghcr.io/armbian/docker-armbian-build@sha256:74e4ef4ea7d7d4470465748945e3ef7c001e038d0eb165fa1c6446b7d3bdb5d2
loop=$(sudo losetup -f)
docker run --rm --network none --read-only --tmpfs /tmp \
  --cap-add SYS_ADMIN --security-opt apparmor=unconfined --device "$loop" \
  -e MIX_BUILD_LOOP="$loop" -v "$PWD:/recipe:ro" \
  -v "$INPUTS:/inputs:ro" -v "$RESULTS:/results" \
  --entrypoint /recipe/build-maintenance "$builder" /inputs /results/build-a
```

Repeat with a second empty output name. Compare both `SHA256SUMS` and the files in `repair/`. The recipe opens the original root image read-only, imports it with ownership, hard links and xattrs, installs the locked packages offline and rebuilds the tracking capsule. It also rebuilds the Android recovery from the matched kernel package, the public firmware and the maintained init and shutdown programs. A fresh 24 GiB ext4 is created for each build. Image paths and filesystem times are independent of the host working directory and clock.

Package a build in the same pinned container (read-only recipe, build and document inputs, writable archive directory). Use the Chinese installation guide from the release's docs commit and the signed 1.2 APK distributed with the original Alpha companion. The companion packer reads the installed package list from the generated IMG. The image archive contains exactly two regular files at its root. Reserve 25 GiB on the host for extraction in addition to both downloaded archives.

```sh
pack-release BUILD/openKylin-3.0-Spatial-Alpha-MIX ARCHIVES r3.2
python3 pack-companion.py --build BUILD --archives ARCHIVES --revision r3.2 \
  --guide mix-spatial-alpha.md --apk openkylin.apk
```
