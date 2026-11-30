# VR700 Alpha image

Start with the published MIX R3.2 ARM64 ext4 root (SHA-256 `3c055cf9c71494e00ce7581070c61b9e7d47ddc0ba7ad098a3e5ed61291047f1`). The resulting writable image and Android recovery are for VR700 / DREAM Pro. The existing Android B installation on each recipient supplies private camera and sensor calibration through the installer. The [installation guide](https://github.com/bitsk/openkylin-xr-docs/blob/main/wiki/vr700-spatial-alpha.md) goes in the companion archive.

`stage-board.py INPUTS.json BUILD` stages VR700 into a new build directory. The input map contains paths on the build machine.

| Input role | Selected input |
| --- | --- |
| integration_source | Locked openkylin-xr-integration checkout |
| generated_profile_root | Output root of the VR700 tracking preparer with the kernel three-phase exposure profile |
| stock_capture_directory | Board capture containing stock DSP files and their firmware receipt |
| oem_capsule_root | Original OEM dependency files and controller-root manifest |
| gpu_manifest, gpu_inputs | GPU installation receipt and its original firmware input tree |
| video_firmware, audio_firmware | Video firmware with SHA256SUMS and audio vendor-lock payload |
| kernel_build | Validated Alpha kernel build with artifacts, modules and source commit |
| component_build | Locked component builder output with packages and compiler header audits |
| model_archive | VR700 stock Firefox.apk or ZIP containing only its original five handle resources |

Place a sparse, writable copy of the public R3.2 root at `BUILD/root-working.img`. In the pinned MIX R3.2 offline builder, bind BUILD to `/work`, pass an unused loop device as `XR_BUILD_LOOP`, and run `convert-root`. It checks the input image hash, switches board packages and installs the staged overlay. Unmounting completes before `seal-root BUILD/root-working.img` changes the ext4 identity and checks the filesystem. Name the result `openKylin-3.0-Spatial-Alpha-VR700-arm64.img`.

Build the companion recovery with `recovery.py`. Supply the validated VR700 recovery transport, its static ARM64 BusyBox, the official ARM64 C library directory and the kernel's gen_init_cpio. The script preserves the kernel, DTB, recovery DTBO and header fields, and generates a new ramdisk from the shared image-root init and shutdown scripts. No serial or storage UUID is required.

Place both images under `BUILD/openKylin-3.0-Spatial-Alpha-VR700/`. Run the shared `mix-alpha/pack-release` for revision `r3.2`, copy its two-image SHA256SUMS back to BUILD, and run `mix-alpha/pack-companion.py --board VR700` with that build, the archive directory, the installation guide and the signed generic Alpha launcher. The companion includes installed package versions, component revisions and the five original model member hashes.
