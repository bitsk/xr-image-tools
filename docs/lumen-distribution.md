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
