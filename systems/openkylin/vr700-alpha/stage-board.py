#!/usr/bin/env python3
"""Stage VR700 distribution inputs. Source calibration and sensor registries stay on the recipient."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess

os.umask(0o022)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "inputs", type=Path, help="Build-host JSON mapping input roles to paths"
)
parser.add_argument("output", type=Path, help="New empty build directory")
args = parser.parse_args()
paths = {
    key: Path(value).resolve()
    for key, value in json.loads(args.inputs.read_text()).items()
}
r = args.output.resolve()
r.mkdir(exist_ok=True)
stage = r / "board"
stage.mkdir()
rec = Path(__file__).resolve().parent.parent
integr = paths["integration_source"] / "devices"
board = integr / "vr700"
gen = paths["generated_profile_root"]
priv = paths["stock_capture_directory"]
if (
    subprocess.check_output(
        ["git", "-C", str(integr), "rev-parse", "HEAD"], text=True
    ).strip()
    != "f5a50147257f6b853c2d50e89e09d8831b3c924f"
):
    raise ValueError("Unexpected VR700 board source")
subprocess.run(
    ["git", "-C", str(integr), "diff-index", "--quiet", "HEAD", "--"], check=True
)
subprocess.run(
    [
        "python3",
        rec / "vr700-alpha/controller-models.py",
        paths["model_archive"],
        stage / "usr/share/xr/devices/vr700/controllers",
    ],
    check=True,
)


def doc(p):
    return json.loads(Path(p).read_bytes())


def copy(src, dst, digest=None):
    src = Path(src)
    dst = stage / str(dst).lstrip("/")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if digest and hashlib.sha256(src.read_bytes()).hexdigest() != digest:
        raise ValueError(src)
    shutil.copyfile(src, dst)
    dst.chmod(0o755 if os.access(src, os.X_OK) else 0o644)


def put(path, text, mode=0o644):
    p = stage / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    p.chmod(mode)


def js(p, d):
    put(p, json.dumps(d, indent=2) + "\n")


def link(path, target):
    p = stage / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.unlink(missing_ok=True)
    p.symlink_to(target)


for over in [integr / "iqiyi-audio/overlay", board / "overlay"]:
    shutil.copytree(over, stage, dirs_exist_ok=True, symlinks=True)
# The release serves an authenticated getty on the board's USB serial port.
units = stage / "etc/systemd/system"
for path in [units / "multi-user.target.wants", units]:
    (path / "vr700-usb-console.service").unlink(missing_ok=True)
prefix = "opt/xr/vr700"
caps = prefix + "/session"
sdk = prefix + "/controller-root"
old = paths["oem_capsule_root"]
manifest = doc(old / sdk / "manifest.json")
files = {
    name: entry
    for name, entry in manifest["files"].items()
    if name.startswith(sdk + "/system/")
}
for name, e in files.items():
    copy(old / name, name, e["sha256"])
js(sdk + "/manifest.json", {**manifest, "files": files})
for sub in ["dev", "proc", "tmp", "data/local/tmp", "mnt/vendor/persist/qvr"]:
    p = stage / sdk / sub
    p.mkdir(parents=True, exist_ok=True)
    p.chmod(0o1777 if sub.endswith("tmp") else 0o755)
put(sdk + "/system/bin/a081-controller-sdk-probe", "")
nativelock = doc(board / "tracking/native-libraries.json")["libraries"]
for name, e in nativelock.items():
    copy(
        old / prefix / "native-libs" / name,
        prefix + "/native-libs/" + name,
        e["sha256"],
    )
for name in ("vr700-controller.json", "hand-tracking.json", "vr700-desktop-icd.json"):
    copy(gen / "etc/xr" / name, "etc/xr/" + name)
for name in ("config6.xml", "config6-cvp-disabled.xml"):
    copy(
        gen / caps / "tracking" / name,
        caps + "/tracking/" + name,
        {
            "config6.xml": "aeef461d9ac5b191f0d2c3e83de3a5d45f305b0f7286c8fc4c5bcecb3b612db9",
            "config6-cvp-disabled.xml": "f67e7189447212a13b82bb18cc14161221e84d1f36eece205eed6a61ed9be276",
        }[name],
    )
copy(gen / caps / "steamvr-settings.json", caps + "/steamvr-settings.json")
profile = doc(gen / "etc/xr/vr700-session.json")
profile["head_tracking"].pop("calibration_sha256")
profile["device"]["kernel_releases"] = ["7.3.0-xr-vr700-alpha"]
profile["controller_plan"] = "/etc/xr/vr700-controller.json"
profile["tracking_recovery_display_guard"] = True
profile["controller_render_models"] = {
    hand: "{monado}vr700_controller_" + hand for hand in ("left", "right")
}
js("usr/share/xr/devices/vr700/session-template.json", profile)
qcom = "usr/share/qcom/sm8250/iqiyi/vr700"
for e in doc(board / "tracking/runtime-files.json")["files"]:
    if e["target"].startswith("dsp/"):
        copy(priv / "stock" / e["source"], qcom + "/" + e["target"], e["sha256"])
link(qcom + "/dsp/slpi", "sdsp")
for d in ["sensors/config", "socinfo"]:
    (stage / qcom / d).mkdir(parents=True, exist_ok=True)
runtime = stage / caps / "tracking/stock-runtime/qcom"
runtime.mkdir(parents=True)
shutil.copytree(stage / qcom / "dsp", runtime / "dsp", symlinks=True)
for name in ("sensors", "socinfo"):
    (runtime / name).symlink_to("/" + qcom + "/" + name)
fw = "usr/lib/firmware/xr/vr700/qcom/sm8250/iqiyi/vr700"
for e in doc(paths["gpu_manifest"])["firmware"]:
    copy(paths["gpu_inputs"] / e["remote"].lstrip("/"), e["destination"], e["sha256"])
for name, e in doc(priv / "dsp-boot-firmware.json").items():
    copy(priv / "stock/vendor/firmware_mnt/image" / name, fw + "/" + name, e["sha256"])
for group in doc(board / "vendor.lock.json")["bundles"].values():
    for e in group["files"]:
        copy(
            paths["audio_firmware"]
            / Path(e["install_path"]).relative_to("usr/lib/firmware/xr/vr700"),
            e["install_path"],
            e["sha256"],
        )
vf = paths["video_firmware"]
for line in (vf / "SHA256SUMS").read_text().splitlines():
    dig, name = line.split()
    name = Path(name).name
    if name.startswith("venus."):
        copy(vf / name, fw + "/" + name, dig)
k = paths["kernel_build"]
krel = "7.3.0-xr-vr700-alpha"
if (
    k / "artifacts/source-commit"
).read_text().strip() != "f1a0391144351d9a2ee0c67e6963736977185784":
    raise ValueError("Kernel build does not match the accepted VR700 modules")
subprocess.run(
    ["sha256sum", "-c", "SHA256SUMS"],
    cwd=k / "artifacts",
    check=True,
    stdout=subprocess.DEVNULL,
)
subprocess.run(
    ["tar", "-xzf", str(k / "artifacts/modules.tar.gz"), "-C", stage / "usr"],
    check=True,
)
for d in ["build", "source"]:
    p = stage / "usr/lib/modules" / krel / d
    if p.is_symlink():
        p.unlink()
copy(rec / "vr700-alpha/provision", "usr/local/libexec/vr700-alpha-provision")
(stage / "usr/local/libexec/vr700-alpha-provision").chmod(0o755)
copy(
    rec / "vr700-alpha/vr700-alpha-provision.service",
    "etc/systemd/system/vr700-alpha-provision.service",
)
put(
    "etc/systemd/system/vr700-sensors-files.service.d/local.conf",
    "[Unit]\nRequires=vr700-alpha-provision.service\nAfter=vr700-alpha-provision.service\n",
)
for name in [
    "vr700-sensors-files",
    "vr700-slpi",
    "vr700-bluetooth-address",
    "vr700-alpha-account",
]:
    link(
        "etc/systemd/system/multi-user.target.wants/" + name + ".service",
        (
            "/etc/systemd/system/"
            if name == "vr700-alpha-account"
            else "/usr/lib/systemd/system/"
        )
        + name
        + ".service",
    )
put("etc/xr-rootfs-id", "vr700-openkylin-3.0-arm64\n")
put("etc/hostname", "vr700-openkylin\n")
put("etc/hosts", "127.0.0.1 localhost\n127.0.1.1 vr700-openkylin\n::1 localhost\n")
put("etc/xr/recording.env", "XR_DIAGNOSTIC_LOGS=1\nXR_DIAGNOSTIC_RAW=0\n")
link("etc/xr/session.json", "vr700-session.json")
put(
    "etc/lightdm/lightdm.conf.d/90-vr700-alpha.conf",
    "[Seat:*]\nautologin-user=xr\nautologin-user-timeout=0\nuser-session=kylin-wlcom\nautologin-session=kylin-wlcom\n",
)
account = (
    (rec / "mix-alpha/mix-alpha-account")
    .read_text()
    .replace(
        "/systems/openkylin-alpha/mix-password", "/systems/vr700-alpha/xr-password"
    )
    .replace("printf 'mix:'", "printf 'xr:'")
)
put("usr/local/libexec/vr700-alpha-account", account, 0o755)
put(
    "etc/systemd/system/vr700-alpha-account.service",
    """[Unit]
Description=Set the local VR700 account password
After=local-fs.target
Before=display-manager.service serial-getty@ttyGS0.service
ConditionPathExists=/osstore/systems/vr700-alpha/xr-password.sha512
[Service]
Type=oneshot
ExecStart=/usr/local/libexec/vr700-alpha-account
""",
)
s = (
    (rec / "mix-alpha/mix-alpha-xr.target")
    .read_text()
    .replace("MIX", "VR700")
    .replace("mix-alpha", "vr700-alpha")
)
put("etc/systemd/system/vr700-alpha-xr.target", s)
s = (
    (rec / "mix-alpha/mix-alpha-xr.service")
    .read_text()
    .replace("MIX", "VR700")
    .replace("mix-alpha", "vr700-alpha")
    .replace("vr700-alpha-calibration", "vr700-alpha-provision")
    .replace(
        "Requires=user@1000.service",
        "Requires=user@1000.service vr700-alpha-provision.service\nWants=vr700-sensors-files.service",
    )
    .replace(
        "After=user@1000.service", "After=vr700-sensors-files.service user@1000.service"
    )
    .replace("/etc/xr/session.json", "/etc/xr/vr700-session.json")
    .replace(
        "/usr/local/libexec/vr700-alpha-start-xr",
        "/usr/bin/python3 /usr/lib/xr/session-manager/session.py start --seconds 0 --gain 16",
    )
)
put("etc/systemd/system/vr700-alpha-xr.service", s)
link("etc/systemd/system/default.target", "/etc/systemd/system/vr700-alpha-xr.target")
out = r / "debs"
out.mkdir(exist_ok=True)
b = paths["component_build"]
m = doc(b / "build-manifest.json")
if not m["compiler_project_headers"] or m["failures"]:
    raise ValueError(
        "A successful component build and compiler header audit are required"
    )
required_packages = {
    "xr-controller-worker-bionic",
    "xr-device-tools",
    "xr-head-tracking",
    "xr-head-tracking-tools",
    "xr-hexagonrpc-daemon",
    "xr-session-manager",
    "xr-diagnostic-tools",
}
selected = [entry for entry in m["packages"] if entry["package"] in required_packages]
if {entry["package"] for entry in selected} != required_packages or len(
    selected
) != len(required_packages):
    raise ValueError("Expected one package for each VR700 component override")
for entry in selected:
    source = b / "packages" / entry["file"]
    if hashlib.sha256(source.read_bytes()).hexdigest() != entry["sha256"]:
        raise ValueError(f"Component package digest mismatch: {source.name}")
    shutil.copyfile(source, out / source.name)
anchor_file = rec / "vr700-alpha/controller-anchors.json"
copy(anchor_file, "usr/share/xr/devices/vr700/controllers/controller-anchors.json")
anchors = doc(anchor_file)
steamvr_model = runpy.run_path(str(integr.parent / "tools/package-controller-models.py"))["steamvr_model"]
for hand, letter in (("left", "L"), ("right", "R")):
    name = "vr700_controller_" + hand
    directory = (
        Path("usr/lib/aarch64-linux-gnu/xr/monado/resources/rendermodels") / name
    )
    source = stage / "usr/share/xr/devices/vr700/controllers" / hand
    for file in (letter + "_handle.obj", letter + "_handle.mtl", "handle_D.png"):
        copy(source / file, directory / file)
    model = steamvr_model(anchors)
    model["components"]["body"]["filename"] = letter + "_handle.obj"
    js(directory / (name + ".json"), model)
for entry in [stage, *stage.rglob("*")]:
    if entry.is_symlink():
        continue
    if entry.is_dir():
        entry.chmod(
            0o1777
            if entry in (stage / sdk / "tmp", stage / sdk / "data/local/tmp")
            else 0o755
        )
    else:
        entry.chmod(0o755 if entry.stat().st_mode & 0o111 else 0o644)
print("Staged", sum(p.is_file() for p in stage.rglob("*")), "VR700 files")

packages = {
    entry["file"]: entry["sha256"]
    for entry in m["packages"]
    if (out / entry["file"]).is_file()
}
manifest = {
    "base_root_sha256": "3c055cf9c71494e00ce7581070c61b9e7d47ddc0ba7ad098a3e5ed61291047f1",
    "kernel": {
        "repository": "bitsk/qiyu-kernel",
        "commit": (k / "artifacts/source-commit").read_text().strip(),
        "kernel_sha256": hashlib.sha256(
            (k / "artifacts/Image").read_bytes()
        ).hexdigest(),
        "modules_archive_sha256": hashlib.sha256(
            (k / "artifacts/modules.tar.gz").read_bytes()
        ).hexdigest(),
    },
    "components": {
        "retained_r32_builds": doc(rec / "mix-alpha/maintenance-sources.json"),
        "vr700_board": subprocess.check_output(
            ["git", "-C", str(integr), "rev-parse", "HEAD"], text=True
        ).strip(),
        "vr700_packages": {
            name: m["components"][name]["commit"] for name in m["completed"]
        },
        "component_lock_sha256": m["component_lock_sha256"],
        "recipes_sha256": m["recipes_sha256"],
    },
    "packages_sha256": packages,
    "controller_models": doc(
        stage / "usr/share/xr/devices/vr700/controllers/stock-models.json"
    ),
    "per_device_calibration_included": False,
    "private_hand_weights_included": False,
}
(r / "vr700-inputs.json").write_text(json.dumps(manifest, indent=2) + "\n")
