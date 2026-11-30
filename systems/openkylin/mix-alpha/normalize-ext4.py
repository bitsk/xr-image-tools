#!/usr/bin/env python3
"""Normalize imported inode timestamps without rewriting contents, xattrs or ownership."""
import os
import re
import subprocess
import sys
import tempfile

image, epoch = sys.argv[1:]
timestamp = int(epoch)
if not 0 < timestamp <= 0x7fffffff:
    raise ValueError("Use a positive SOURCE_DATE_EPOCH before 2038")
env = dict(os.environ, LC_ALL="C", TZ="UTC", E2FSPROGS_FAKE_TIME=epoch)
layout = subprocess.check_output(["dumpe2fs", image], text=True, env=env,
                                 stderr=subprocess.DEVNULL)
count = int(re.search(r"^Inode count:\s+(\d+)$", layout, re.M)[1])
free_count = int(re.search(r"^Free inodes:\s+(\d+)$", layout, re.M)[1])
allocated = bytearray(b"\x01") * (count + 1)
allocated[0] = 0
for group in re.findall(r"^  Free inodes:[ \t]*(.*)$", layout, re.M):
    for field in group.split(","):
        if field.strip():
            bounds = [int(n) for n in field.strip().split("-")]
            first, last = bounds[0], bounds[-1]
            allocated[first:last+1] = bytes(last - first + 1)
if allocated.count(0) != free_count + 1:
    raise ValueError("Unable to account for every allocated inode")
with tempfile.TemporaryFile(mode="w+") as commands:
    for inode, used in enumerate(allocated):
        if used and (inode == 2 or inode >= 11):
            for name in ("atime", "mtime", "ctime", "crtime"):
                commands.write(f"set_inode_field <{inode}> {name} @{epoch}\n")
    commands.seek(0)
    result = subprocess.run(["debugfs", "-w", "-f", "/dev/stdin", image], env=env,
                            stdin=commands, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True, check=True)
    if any(line and not line.startswith("debugfs ") for line in result.stderr.splitlines()):
        raise RuntimeError(result.stderr)
