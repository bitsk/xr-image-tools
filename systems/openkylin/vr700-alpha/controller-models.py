#!/usr/bin/env python3
"""Install the two original VR700 browser rendermodels for the spatial shell."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

MEMBERS = {
    "L_handle.obj": "418f8c927ba5013a9578a169bdffb597bd4d2024a6754e3c418c9d8959c2faf0",
    "R_handle.obj": "6fb812d45750e8a281d7d95858c5a4fc8e31e2ec00d3c2f135cba012a96ac0d8",
    "L_handle.mtl": "40b1de8f778dc94a140b6ba6372baf09d5fe24241d9bd6c0846a89a4a17a05d1",
    "R_handle.mtl": "40b1de8f778dc94a140b6ba6372baf09d5fe24241d9bd6c0846a89a4a17a05d1",
    "handle_D.png": "2c1aaace88184f902410bf77a0fcfd0ad91a65f670f7d862a266b7cb9cf39eef",
}


def triangles(data):
    positions, normals, uvs, vertices = [], [], [], []
    for line in data.decode("ascii").splitlines():
        row = line.split()
        if not row:
            continue
        if row[0] in {"v", "vn", "vt"}:
            target = {"v": positions, "vn": normals, "vt": uvs}[row[0]]
            target.append(tuple(map(float, row[1:])))
        if row[0] == "f":
            face = []
            for reference in row[1:]:
                point, uv, normal = (int(v) - 1 for v in reference.split("/"))
                u, v = uvs[uv][:2]
                face.append((*positions[point], *normals[normal], u, 1 - v))
            for i in range(1, len(face) - 1):
                vertices.extend((face[0], face[i], face[i + 1]))
    return vertices


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "archive",
        type=Path,
        help="Original Firefox.apk or ZIP of its five model members",
    )
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    with zipfile.ZipFile(args.archive) as apk:
        prefix = "assets/" if "assets/L_handle.obj" in apk.namelist() else ""
        assets = {name: apk.read(prefix + name) for name in MEMBERS}
    for name, digest in MEMBERS.items():
        if hashlib.sha256(assets[name]).hexdigest() != digest:
            raise ValueError(f"Unexpected VR700 model member: {name}")
    receipt = {
        "source": "/system/priv-app/Firefox/Firefox.apk",
        "source_apk_sha256": "0fd6039d553548d199f3f54cd497d75663aee5a716ef2f7338c7d5d1c4acdf27",
        "members_sha256": MEMBERS,
        "hands": {},
    }
    for hand, letter in [("left", "L"), ("right", "R")]:
        d = args.destination / hand
        d.mkdir(parents=True, exist_ok=True)
        obj = letter + "_handle.obj"
        mesh = triangles(assets[obj])
        (d / "mesh.json").write_text(
            json.dumps({"vertices": mesh}, separators=(",", ":"))
        )
        (d / "texture.png").write_bytes(assets["handle_D.png"])
        for name in (obj, letter + "_handle.mtl", "handle_D.png"):
            (d / name).write_bytes(assets[name])
        bounds = [
            [f(axis) for axis in zip(*(row[:3] for row in mesh))] for f in (min, max)
        ]
        receipt["hands"][hand] = {"triangles": len(mesh) // 3, "bounds_m": bounds}
    (args.destination / "stock-models.json").write_text(
        json.dumps(receipt, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
