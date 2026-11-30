#!/usr/bin/env python3
"""Package the generic Alpha image-root init with the accepted VR700 kernel and DT."""
import argparse
import hashlib
import lzma
from pathlib import Path
import shlex
import subprocess
import tempfile

p = argparse.ArgumentParser(description=__doc__)
for key in ("source", "busybox", "arm64-lib", "gen-init-cpio", "output"):
    p.add_argument("--" + key, type=Path, required=True)
a = p.parse_args()
shared = Path(__file__).resolve().parent.parent / "mix-alpha"
if (
    hashlib.sha256(a.source.read_bytes()).hexdigest()
    != "8f496ee2dc28859f1f7b8fde5b68bdca85d7f03afbbad52547833fb3ae037987"
):
    p.error("Expected the validated VR700 Alpha kernel / DT transport")
with tempfile.TemporaryDirectory(dir=a.output.resolve().parent) as tmp:
    t = Path(tmp)
    argv = shlex.split(
        subprocess.check_output(
            [
                "unpack_bootimg",
                "--boot_img",
                a.source,
                "--out",
                t,
                "--format=mkbootimg",
            ],
            text=True,
        )
    )
    (t / "alpha-board").write_text("vr700\n")
    files = {
        "init": shared / "init",
        "shutdown": shared / "shutdown",
        "alpha-board": t / "alpha-board",
        "bin/busybox": a.busybox,
    }
    for name in ("ld-linux-aarch64.so.1", "libc.so.6", "libresolv.so.2"):
        files["lib/" + name] = a.arm64_lib / name
    lines = [
        "dir /" + d + " 0755 0 0"
        for d in ("bin", "lib", "dev", "sys", "proc", "run", "store", "newroot")
    ]
    lines += ["nod /dev/console 0600 0 0 c 5 1", "slink /bin/sh busybox 0777 0 0"]
    for i, (name, original) in enumerate(files.items()):
        alias = t / str(i)
        alias.symlink_to(original.resolve(strict=True))
        mode = "0644" if name == "alpha-board" else "0755"
        lines.append(f"file /{name} {alias} {mode} 0 0")
    spec = t / "spec"
    spec.write_text("\n".join(lines) + "\n")
    cpio = subprocess.check_output([a.gen_init_cpio, "-t", "0", spec])
    (t / "ramdisk").write_bytes(lzma.compress(cpio, check=lzma.CHECK_CRC32))
    boot = t / "boot.img"
    subprocess.run(["mkbootimg", *argv, "--output", boot], check=True)
    if boot.stat().st_size > a.source.stat().st_size:
        raise ValueError("VR700 partition capacity exceeded")
    with a.output.open("xb") as out:
        out.write(boot.read_bytes())
        out.truncate(a.source.stat().st_size)
