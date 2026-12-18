#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Audit the installed system and export a deterministic, unpersonalized root tar."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from lumen_mix_image import ROOT, container, digest

# Boot code and the public overlay do not contain an individual headset's calibration.
CLEAN = '''
set -eu
rm -rf /var/cache/apt/archives/* /var/lib/apt/lists/* /run/image-builder
find /var/log -type f -delete
rm -f /var/lib/systemd/random-seed /etc/ssh/ssh_host_* /var/cache/ldconfig/aux-cache
rm -f /var/lib/dbus/machine-id
: > /etc/machine-id
printf 'lumen-mix\\n' > /etc/hostname
printf '127.0.0.1 localhost\\n127.0.1.1 lumen-mix\\n::1 localhost ip6-localhost\\n' > /etc/hosts
# Preserve the locked account and make its creation age independent of build time.
sed -i '/^mix:/s/^\\([^:]*:[^:]*:\\)[0-9]*:/\\11:/' /etc/shadow
rm -f /etc/shadow- /etc/gshadow- /etc/passwd- /etc/group-
test ! -s /etc/machine-id
test ! -e /etc/xr/lumen/tracking.json
test ! -e /etc/NetworkManager/conf.d/90-a081-wireless-identity.conf
test ! -e /opt/qiyu-passthrough-motion/private-calibration.json
for key in deepseek.key openai.key anthropic.key; do
    test ! -e /etc/credstore/$key
    test ! -e /etc/credstore.encrypted/$key
done
test ! -e /usr/sbin/policy-rc.d
test -z "$(find /etc/ssh /var/log -type f \( -name 'ssh_host_*' -o -name 'history.log' \) -print 2>/dev/null)"
for f in /var/lib/xr-session/.[!.]*; do
    test ! -e "$f" || cmp -s "$f" "/etc/skel/${f##*/}"
done
test -z "$(find /var/lib/xr-session -mindepth 1 ! -name .bashrc ! -name .profile ! -name .bash_logout -print)"
'''

AUDIT = r'''
set -eu
export LC_ALL=C HOME=/tmp XDG_CACHE_HOME=/tmp/cache
test "$(dpkg --print-architecture)" = arm64
test "$(id -u mix)" = 1000
test -x /sbin/init
test "$(systemctl --root=/ get-default)" = multi-user.target
test "$(systemctl --root=/ is-enabled xr-lumen-session.service)" = enabled
test "$(systemctl --root=/ is-enabled display-manager.service)" = masked
test -z "$(dpkg --audit)"
verification=$(dpkg --verify xr-environment-aether xr-environment-qingkong)
test -z "$verification"
mkdir -p /tmp/empty-apt-parts
: > /tmp/empty.list
apt-get -o Dir::Etc::sourcelist=/tmp/empty.list -o Dir::Etc::sourceparts=/tmp/empty-apt-parts check
systemd-analyze --root=/ verify --man=no xr-lumen-session.service xr-realtime.slice xr-cognitive.slice
test -e /etc/systemd/user/default.target.wants/xr-cognitive.target
test -e /etc/systemd/user/sockets.target.wants/xr-settingsd.socket
test -e /usr/lib/systemd/user/xr-agent-dsh.socket
test -e /usr/lib/systemd/user/xr-agxrui-bridge.socket
test -e /usr/lib/systemd/user/xr-debug-console.service
test -x /usr/libexec/xr-session/xr-dsh-request
test -e /usr/lib/systemd/user/xr-agent-dsh@.service.d/99-provider-keys.conf
python3 -B -c 'import xr_zhiwei, xr_zhiwei_host'
command -v systemd-creds
test -e /usr/lib/aarch64-linux-gnu/xr-mesa/icd.d/freedreno_icd.aarch64.json
test -e /usr/share/xdg-desktop-portal/portals/xros.portal
test -x /usr/libexec/xdg-desktop-portal
test -x /usr/lib/aarch64-linux-gnu/xr/head-tracking/a081-qvr-stock-live-stream
test -e /usr/lib/aarch64-linux-gnu/xr/controller/controller-sdk-pose
test -n "$(find /usr/lib/modules -mindepth 1 -maxdepth 1 -type d | head -1)"
test -e /usr/lib/tmpfiles.d/xr-lumen-user-state.conf
grep -Fxq 'f /var/lib/systemd/linger/mix 0644 root root -' /usr/lib/tmpfiles.d/xr-lumen-user-state.conf
test "$(readlink /etc/resolv.conf)" = ../run/NetworkManager/no-stub-resolv.conf
python3 -c 'import ssl; assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0'
grep -Fxq 'd /var/lib/xr-session/.local/state/xr 0700 mix mix -' /usr/lib/tmpfiles.d/xr-lumen-user-state.conf
test -e /usr/share/alsa/ucm2/ucm.conf
test -e "/usr/share/alsa/ucm2/conf.d/sm8250/Qiyu MIX WCD9385 DMIC.conf"
test -e /usr/share/openxr/1/openxr_monado.json
test -x /usr/bin/xr-controller-haptic-check
test -x /usr/bin/xr-zhiwei
test -x /usr/libexec/xr-agent-dsh/xr-zhiwei-applet
grep -Fxq 'Slice=xr-cognitive.slice' /usr/lib/systemd/user/xr-zhiwei.service
for app in libreoffice-writer libreoffice-calc libreoffice-impress wps-office-wps wps-office-et wps-office-wpp; do
    grep -Eq '^Categories=.*Office;' "/usr/share/applications/$app.desktop"
done
fc-match -f '%{family}' ':lang=zh-cn' | grep -F 'Noto Sans CJK'
libreoffice --headless --version
test -s /usr/share/applications/mimeinfo.cache
for name in update-desktop-database ffplay ffmpeg ffprobe brightnessctl powerprofilesctl wpctl pactl pw-cat pipewire wireplumber Xwayland pluma mate-terminal firefox fcitx5 nmcli bluetoothctl upower; do command -v "$name"; done
ffmpeg -hide_banner -encoders >/tmp/encoders 2>&1
grep -w h264_v4l2m2m /tmp/encoders
grep -w libx264 /tmp/encoders
ffmpeg -nostdin -hide_banner -v error -f lavfi -i color=blue:size=128x64:rate=2 -frames:v 2 -c:v libx264 -threads 1 /tmp/codec.mp4
test "$(ffprobe -v error -select_streams v:0 -show_entries stream=nb_frames -of csv=p=0 /tmp/codec.mp4)" = 2
test -e /usr/share/fcitx5/inputmethod/pinyin.conf
test "$(node --version)" = v24.13.0
test "$(dsh --version)" = 0.2.2-rc.3
node /usr/share/xr-agent-dsh/tools/prepare-profile.mjs /tmp/managed-xros /usr/bin/dsh
test "$(find /tmp/managed-xros -name 'dsh-plugin-*' -type l | wc -l)" = 5
python3 - <<'PYTHON'
import ctypes, json, os, pathlib, re, subprocess, sys
p=pathlib.Path
sys.path.insert(0, '/usr/lib/xr/session-manager')
from desktop_session import read_profile
profile = read_profile(p('/usr/share/xr/lumen/mix/desktop.json'))
children=profile['native']['children']
assert '--atw' in children[0]['argv'] and all(os.access(c['argv'][0], os.X_OK) for c in children)
assert len([c for c in children if c.get('qsp1_reader')]) == 1
assert profile['shared_units']==['xr-lumen-tracking.service']
assert len(list(p('/usr/share/xr/environments').glob('*/theme.json'))) == 5
gst = ctypes.CDLL('libgstreamer-1.0.so.0')
gst.gst_init(None, None)
gst.gst_element_factory_find.argtypes = [ctypes.c_char_p]
gst.gst_element_factory_find.restype = ctypes.c_void_p
for name in (b'h264parse', b'h265parse', b'appsink'):
    assert gst.gst_element_factory_find(name), name
# GTK asks GIO for MIME information before loading icons from the configured theme.
import gi
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi, GdkPixbuf, Gio
svg = '/usr/share/icons/Adwaita/scalable/status/image-missing.svg'
assert Gio.content_type_guess(svg, None)[0] == 'image/svg+xml'
assert 'svg' in {f.get_name() for f in GdkPixbuf.Pixbuf.get_formats()}
# The default GdkPixbuf decoder launches a nested glycin/bwrap sandbox on
# the headset. The image-builder container can check the actual SVG contents
# and installed rendering library without spawning that nested sandbox.
rsvg = ctypes.CDLL('librsvg-2.so.2')
rsvg.rsvg_handle_new_from_file.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
rsvg.rsvg_handle_new_from_file.restype = ctypes.c_void_p
rsvg.rsvg_handle_get_pixbuf.argtypes = [ctypes.c_void_p]
rsvg.rsvg_handle_get_pixbuf.restype = ctypes.c_void_p
handle = rsvg.rsvg_handle_new_from_file(svg.encode(), None)
assert handle and rsvg.rsvg_handle_get_pixbuf(handle)
schemas = Gio.SettingsSchemaSource.get_default()
assert schemas.lookup('org.mate.pluma', True) is not None
assert p('/usr/share/dbus-1/services/org.a11y.Bus.service').is_file()
assert p('/usr/libexec/at-spi-bus-launcher').is_file()
assert Atspi.Role.PUSH_BUTTON
turnip = ctypes.CDLL('/usr/lib/aarch64-linux-gnu/xr-mesa/libvulkan_freedreno.so')
getattr(turnip, 'vk_icdGetInstanceProcAddr')
direct = ctypes.CDLL('libvultra-direct.so')
for symbol in ('vultra_direct_read_home', 'vultra_direct_recenter'):
    getattr(direct, symbol)
qsp = ctypes.CDLL('libxros-passthrough.so')
for symbol in ['xros_qsp1_create','xros_qsp1_visible','xros_qsp1_prepare','xros_qsp1_destroy']:
    getattr(qsp, symbol)
files=[p('/usr/bin')/s for s in ('xr-shell-direct','xr-shell','xr-shellctl','xr-window-server',
       'xr-system-ui','xr-dock','xr-agxrui-bridge','xr-synapse','xr-settings','xr-files','xr-cinema','xr-debug-server')]
files.extend([p('/usr/lib/aarch64-linux-gnu/libvultra-direct.so'),
              p('/usr/lib/aarch64-linux-gnu/xr/passthrough/libxros-passthrough.so')])
for f in files:
    assert f.read_bytes()[:4]==b'\x7fELF', f
    libs=subprocess.check_output(['ldd',str(f)],text=True)
    assert 'not found' not in libs and 'ld-linux-aarch64' in libs, f
print('Installed ELF dependency closure:', len(files))
PYTHON
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, type=Path)
    parser.add_argument('--runtime', default='debian:stable')
    args = parser.parse_args()
    stage = args.stage.resolve(strict=True)
    build = Path(os.environ['LUMEN_BUILD_ROOT']).resolve(strict=True)
    if build not in stage.parents or stage == build or args.stage.is_symlink():
        parser.error('Choose an isolated build stage')
    manifest = stage.parent / 'installation.json'
    receipt = json.loads(manifest.read_text())
    if receipt['profile'] != 'lumen-board-mix' or receipt['component_lock_sha256'] != digest(ROOT/'components.lock.json'):
        parser.error('Installation receipt does not match the active component lock')
    releases = json.loads((ROOT/'systems/openkylin/lumen-mix-release-elf.lock.json').read_text())
    for recipe in releases['packages'].values():
        for installed, expected in {**recipe['binaries'], **recipe.get('source_sha256', {})}.items():
            if digest(stage / installed.lstrip('/')) != expected:
                parser.error('Installed release file differs: ' + installed)
    if digest(stage/'usr/share/keyrings/xros-appliance.gpg') != receipt['archives'][0]['keyring_sha256']:
        parser.error('Installed offline keyring differs from the release')
    container(stage, args.runtime, ['chroot', '/target', 'sh', '-c', CLEAN])
    # Disposable temporary files (GStreamer registry, DSH profile) are removed
    # before export, including when an audit exits with an error.
    container(stage, args.runtime, ['sh', '-eu', '-c',
        'trap "find /target/tmp/ -mindepth 1 -delete" EXIT; chroot /target sh -s'],
        [(Path('/dev/null'), '/target/dev/null'), (Path('/dev/urandom'), '/target/dev/urandom')],
        input=AUDIT.encode())
    container(stage, args.runtime, ['sh', '-eu', '-c',
        'for f in /target/dev/null /target/dev/zero /target/dev/urandom; do test ! -f "$f" || rm -f "$f"; done'])
    target=stage.parent/'lumen-mix-arm64.rootfs.tar.zst'
    part=target.with_suffix('.part')
    with part.open('wb') as out, subprocess.Popen(['zstd','-q','-T4','-9','-c'],stdin=subprocess.PIPE,stdout=out) as zstd:
        container(stage,args.runtime,['tar','--numeric-owner','--sort=name','--format=posix','--mtime=@0',
            '--pax-option=exthdr.name=%d/PaxHeaders/%f,delete=atime,delete=ctime',
            '--acls','--xattrs','--xattrs-include=*','-cf','-','-C','/target','.'],stdout=zstd.stdin)
        zstd.stdin.close()
        if zstd.wait():raise SystemExit('Root archive compression failed')
    part.replace(target)
    receipt.update(rootfs={'file':target.name,'sha256':digest(target),'bytes':target.stat().st_size},
                   checks={'arm64_offline_apt':True,'dpkg_audit':True,'systemd_system':True,
                           'elf_dependency_closure':14,'qsp1_loader_symbols':4,'direct_home_loader_symbols':2,
                           'node':'24.13.0','dsh':'0.2.2-rc.3','managed_plugins':5,
                           'ffmpeg_encoders':['h264_v4l2m2m','libx264'],
                           'private_tracking_and_calibration_required':True})
    manifest.write_text(json.dumps(receipt,indent=2)+'\n')
    (stage.parent/'SHA256SUMS').write_text(f"{receipt['rootfs']['sha256']}  {target.name}\n{digest(manifest)}  {manifest.name}\n")


if __name__ == '__main__':
    main()
