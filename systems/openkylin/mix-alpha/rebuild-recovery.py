#!/usr/bin/env python3
"""Rebuild the A081 maintenance recovery from the original distribution recovery."""
import gzip
import lzma
import shutil
import struct
from pathlib import Path
import subprocess
import sys
import tempfile

original, kernel_package, output = map(Path, sys.argv[1:])
source = Path(__file__).resolve().parent

# Keep the original firmware, static libraries, board DT and Android header fields.
# Rebuild only the two maintained initramfs programs in the original newc order.
def ramdisk(archive):
    entries = bytearray()
    pos = 0
    replacements = {n.encode(): (source / n).read_bytes() for n in ('init', 'shutdown')}
    while True:
        if archive[pos:pos+6] != b'070701':
            raise ValueError('Invalid newc member')
        header = archive[pos:pos+110]
        size = int(header[54:62], 16)
        end = pos + 110 + int(header[94:102], 16)
        name = archive[pos+110:end-1]
        start = (end + 3) & ~3
        following = (start + size + 3) & ~3
        if name in replacements:
            content = replacements.pop(name)
            entries.extend(header[:54] + f'{len(content):08X}'.encode() + archive[pos+62:start])
            entries.extend(content)
            entries.extend(bytes(-len(entries) % 4))
        else:
            entries.extend(archive[pos:following])
        pos = following
        if name == b'TRAILER!!!':
            break
    if replacements:
        raise ValueError('Missing maintained ramdisk program')
    entries.extend(bytes(-len(entries) % 512))
    return lzma.compress(entries, check=lzma.CHECK_CRC32)

with tempfile.TemporaryDirectory() as tmp:
    args = subprocess.check_output(['unpack_bootimg', '--boot_img', original.resolve(), '--out', tmp,
                                    '--format', 'mkbootimg', '-0']).rstrip(b'\0').split(b'\0')
    # Use the same package that supplies the root's modules. Carry the public
    # loader identifiers and firmware search path across to the new board DT.
    tree = Path(tmp, 'package')
    subprocess.run(['dpkg-deb', '-x', kernel_package.resolve(), tree], check=True)
    vmlinuz, = (tree / 'boot').glob('vmlinuz-*')
    fresh_kernel = gzip.decompress(vmlinuz.read_bytes())
    if not 0 < struct.unpack_from('<Q', fresh_kernel, 16)[0] <= 0xf80000:
        raise ValueError('Kernel does not fit the A081 recovery transport')
    Path(tmp, 'kernel').write_bytes(fresh_kernel)
    dtb = Path(tmp, 'dtb')
    board, = (tree / 'usr/lib').glob('linux-image-*/qcom/sm8250-iqiyi-a081.dtb')
    for node, prop, kind in [('/', 'qcom,msm-id', 'x'), ('/', 'qcom,board-id', 'x'),
                              ('/', 'qcom,pmic-id', 'x'), ('/chosen', 'bootargs', 's')]:
        value = subprocess.check_output(['fdtget', '-t', kind, dtb, node, prop], text=True).strip()
        fields = [value] if kind == 's' else value.split()
        subprocess.run(['fdtput', '-t', kind, board, node, prop, *fields], check=True)
    shutil.copyfile(board, dtb)
    rd = Path(tmp, 'ramdisk')
    rd.write_bytes(ramdisk(lzma.decompress(rd.read_bytes())))
    boot = Path(tmp, 'boot')
    subprocess.run(['mkbootimg', *args, '--output', boot], check=True)
    if boot.stat().st_size > original.stat().st_size:
        raise ValueError('Recovery exceeds the partition')
    with output.open('xb') as f:
        f.write(boot.read_bytes())
        f.truncate(original.stat().st_size)
