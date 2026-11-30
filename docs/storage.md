# Build storage and reclamation

Keep maintained repositories, immutable downloads, disposable working outputs,
release packages, and hardware evidence in separate locations. Reuse canonical
Git object caches with `--source-cache`; SDK and verified OEM caches remain
explicit inputs. A fresh locked build needs isolation, followed by reclamation
when its comparison or validation is complete.

## Space policy

Component builds, base preparation, composition, and the MIX/VR700 image and
release scripts check capacity before writing. Long-running build commands
monitor free space every two seconds and terminate their own process group if
the reserve is reached. Nested build helpers stay in that monitored group.
Generated source checkouts are never used as the maintained source entry.

The default budget retains 64 GiB and requires another 32 GiB of working space
before starting. Image assembly reserves up to 64 GiB of working space. Actual
filesystem free space is used; sparse image logical size is not reclaimed space.

Set `XR_STORAGE_POLICY` to a machine-local JSON file, or place `.xr-storage.json`
in an output ancestor or the builder checkout's enclosing workspace:

```json
{
  "schema": 1,
  "bulk_root": "/data/xr-work",
  "require_separate_filesystem": true,
  "reserve_gib": 64,
  "working_gib": 32,
  "root_reserve_gib": 128
}
```

Installed tools also read `$XDG_CONFIG_HOME/xr-image-tools/storage.json`
(default `~/.config/xr-image-tools/storage.json`) when no explicit or workspace
policy was found, so the host policy remains active outside a source checkout.

An explicit missing policy is an error. `bulk_root` constrains output placement;
`require_separate_filesystem` refuses to use the root filesystem when the data
volume is absent. `root_reserve_gib` also monitors the root filesystem, including
when bulk outputs are elsewhere. Set budgets for the actual build host. Isolated
builders need a policy whose paths and mounts are valid inside that environment.
The policy is machine-local configuration and must not be committed with host
paths, credentials, identity or calibration data.

## Reclaim completed work

New component builds register their storage state in `build-manifest.json` and
hold `.xr-build.lock` while running. Keep the current working output and any
output still needed for a comparison. Mark a release, baseline or other retained
output with `.xr-keep`. Baselines, private calibration, device ownership files,
and evidence must never be placed inside disposable intermediate directories.

Preview registered outputs idle for at least seven days:

```sh
xr-build-components cleanup --output /data/xr-work/builds --scan
```

Apply the same selection with `--apply`. To reclaim a specific completed output
immediately after validation:

```sh
xr-build-components cleanup --output /data/xr-work/builds/completed-output --older-than-days 0
xr-build-components cleanup --output /data/xr-work/builds/completed-output --older-than-days 0 --apply
```

Reclamation removes only `cargo-target`, `component-build`, `vendor-packages`,
`sysroot`, and `kernel/*/build`. It keeps source checkouts, packages, manifests,
logs, images, and unknown directories. Running, pinned, mounted, symlinked or
unregistered outputs are refused. Source checkouts nested in generated directories
are also refused. This is not a recursive deletion command for an old workspace.
After reclamation, a same-lock `--resume` reconstructs required package inputs;
changed locks require a fresh output.

At task completion, keep source changes in their owning repositories, retain the
validated current and previous recovery image/modules, and remove redundant
image staging copies only after complete checksum comparison. Archive unique
historical evidence by copy, full verification and then source removal. Do not
delete evidence or independent source edits because they are old. Never prune
other active builds to satisfy a new build's budget.
