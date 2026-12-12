"""
Check an older Frostbite level's terrain and placements against each other
(Battlefield 3, 4, 1: what `legacylevel` builds).

    python tools/probe_legacy_ground.py <game folder> [level ...]   (no level: all of them)

Two measures, each with a pass mark; the exit code is 1 when a level fails one:

- bases: every placed copy's lowest point (its mesh's box, placed) against
  the terrain under it. A copy that stands on the ground has its lowest point
  a little below the surface (foundations, kerbs) or on it; copies stacked on
  others, indoors or on walls are above it. Pass: at least `BASE_SHARE` of
  the copies whose lowest point is within `BASE_NEAR` m of the surface are
  within `BASE_ON` m of it, and at least `BASE_MARGIN` more than with the
  heightfield flipped along x, flipped along z or transposed. Levels with no
  terrain, or fewer than `BASE_MIN` copies near it, are not judged.
- yaw (static model groups whose copies come from their collision): meshes
  much longer along one axis than the other (walls, fences, kerbs) placed in
  rows - two copies of one mesh with the same rotation, as far apart as the
  mesh is long - lie along the mesh's rotated long axis. Rows along the
  world's axes, and copies turned a multiple of 90 degrees (their mirrored
  rotation lays the mesh along the same line), are left out: a mirrored
  rotation would fit them too. Pass: at least `YAW_SHARE` of the pairs step along the axis
  within `YAW_ON` degrees as placed, and at least twice as many as with the
  mirrored rotation (the inverse quaternion). A share, not a median: a
  level's rubble and furniture repeat at a mesh's length apart without
  being rows. Fewer than `YAW_MIN` pairs: not judged.

Battlefield 3's 29 multiplayer levels, measured: bases pass on the 24 with
terrain (40 to 88% on the ground, median gap -1.1 to +1.7 m; the other
layouts 19 to 64%); yaw passes on the 20 with enough rows (44 to 100% along
the mesh as placed, 0 to 3% mirrored), the indoor and village levels have
too few rows to judge.

Reads the game's files only; prints numbers, writes nothing.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from heat3d_ext_battlefield import legacylevel  # noqa: E402
from heat3d_ext_battlefield.frostbite import UnsupportedFrostbite  # noqa: E402
from heat3d_ext_battlefield.legacy import open_install  # noqa: E402
from heat3d_ext_battlefield.legacymesh import read_meshset  # noqa: E402
from heat3d_ext_battlefield.legacyterrain import height_at, read_heightfield  # noqa: E402

BASE_SHARE = 0.35
BASE_MARGIN = 0.05
BASE_NEAR = 10.0
BASE_ON = (-3.0, 0.5)
BASE_MIN = 50
YAW_ON = 1.0
YAW_SHARE = 0.25
YAW_MIN = 50


def placements(world):
    """(mesh -> transforms) of everything placed, and of the copies placed from a group's collision."""
    from_collision: dict[str, list] = {}
    original = legacylevel._group

    def group(w, part, smg, parent, placed):
        before = {k: len(v) for k, v in placed.meshes.items()}
        original(w, part, smg, parent, placed)
        own = set()
        for m in smg.get("MemberDatas") or []:
            rows = m.get("InstanceTransforms")
            if isinstance(rows, np.ndarray) and len(rows):
                got = w.resolve(part, m.get("MemberType"))
                name = legacylevel._asset_name(w, part, m.get("MeshAsset")) or (
                    legacylevel._asset_name(w, got[0], got[1].get("Mesh")) if got else None)
                own.add(name)
        for k, v in placed.meshes.items():
            if k not in own:  # copies of members listing their own transforms are not the collision's
                from_collision.setdefault(k, []).extend(v[before.get(k, 0):])

    legacylevel._group = group
    try:
        placed = legacylevel.walk(world, legacylevel.level_root(world))
    finally:
        legacylevel._group = original
    return placed.meshes, from_collision


def boxes(world, names):
    out = {}
    for name in names:
        entry = world.level.res.get(name)
        if entry is None or entry.res_type != legacylevel.MESHSET:
            continue
        try:
            mesh = read_meshset(world.install.payload(entry), world.install.generation, name)
        except (UnsupportedFrostbite, ValueError, IndexError):
            continue
        if np.isfinite(mesh.low).all() and np.isfinite(mesh.high).all() and (mesh.high > mesh.low).all():
            out[name] = (mesh.low.astype(np.float64), mesh.high.astype(np.float64))
    return out


def lowest_points(meshes, box):
    pts = []
    for name, rows in meshes.items():
        if name not in box:
            continue
        lo, hi = box[name]
        corners = np.array([[x, y, z, 1.0] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        for m in np.asarray(rows).reshape(-1, 4, 4):
            placed = corners @ m
            k = int(np.argmin(placed[:, 1]))
            pts.append(placed[k, :3])
    return np.array(pts).reshape(-1, 3)


def bases(install, level, meshes, box) -> tuple[bool | None, str]:
    try:
        grid, x0, z0, spacing = read_heightfield(install, level, max_size=4096)
    except UnsupportedFrostbite as exc:
        return None, f"no terrain ({exc})"
    pts = lowest_points(meshes, box)
    shares = {}
    for label, g in (("as laid", grid), ("x flipped", grid[:, ::-1]), ("z flipped", grid[::-1, :]),
                     ("transposed", grid.T)):
        ground = height_at(g, x0, z0, spacing, pts[:, 0], pts[:, 2])
        gap = pts[:, 1] - ground
        near = np.isfinite(gap) & (np.abs(gap) <= BASE_NEAR)
        on = near & (gap >= BASE_ON[0]) & (gap <= BASE_ON[1])
        shares[label] = (on.sum() / max(1, near.sum()), int(near.sum()), float(np.median(gap[near])) if near.any() else 0)
    share, near, median = shares["as laid"]
    other = max(v[0] for k, v in shares.items() if k != "as laid")
    text = (f"bases: {share:.0%} of {near} copies near the ground stand on it (median gap {median:+.2f} m); "
            f"other layouts at most {other:.0%}")
    if near < BASE_MIN:
        return None, text + " - too few to judge"
    return bool(share >= BASE_SHARE and share >= other + BASE_MARGIN), text


def yaw(meshes, box) -> tuple[bool | None, str]:
    found = {"as placed": [], "mirrored": []}
    for name, rows in meshes.items():
        if name not in box or len(rows) < 2:
            continue
        lo, hi = box[name]
        size = hi - lo
        if size[0] < 3 * size[2] and size[2] < 3 * size[0]:
            continue
        axis = np.array([1.0, 0, 0]) if size[0] > size[2] else np.array([0, 0, 1.0])
        length = max(size[0], size[2])
        rows = np.asarray(rows).reshape(-1, 4, 4)
        rot = rows[:, :3, :3]
        pos = rows[:, 3, :3]
        for i in range(len(rows)):
            placed, mirrored = ((axis @ r)[[0, 2]] for r in (rot[i], rot[i].T))
            if abs(placed @ mirrored) >= np.cos(np.radians(YAW_ON)) * np.linalg.norm(placed) * np.linalg.norm(mirrored):
                continue  # turned 0, 90 or 180 degrees: the mirrored rotation lays the mesh along the same line
            same = np.abs(rot - rot[i]).max(axis=(1, 2)) < 1e-3
            d = np.linalg.norm(pos - pos[i], axis=1)
            for j in np.where(same & (np.abs(d - length) < 0.05 * length))[0]:
                if j <= i:
                    continue
                step = (pos[j] - pos[i])[[0, 2]]
                step /= np.linalg.norm(step) + 1e-12
                if min(abs(step[0]), abs(step[1])) < 0.05:
                    continue  # along a world axis: a mirrored rotation fits too
                for label, r in (("as placed", rot[i]), ("mirrored", rot[i].T)):
                    a = (axis @ r)[[0, 2]]
                    a /= np.linalg.norm(a) + 1e-12
                    found[label].append(np.degrees(np.arccos(min(1.0, abs(float(a @ step))))))
    n = len(found["as placed"])
    if n < YAW_MIN:
        return None, f"yaw: {n} row pairs - too few to judge"
    if "--angles" in sys.argv:
        print("      as placed", np.round(sorted(found["as placed"]), 1).tolist())
        print("      mirrored ", np.round(sorted(found["mirrored"]), 1).tolist())
    share = float(np.mean(np.array(found["as placed"]) <= YAW_ON))
    mirrored = float(np.mean(np.array(found["mirrored"]) <= YAW_ON))
    text = f"yaw: {share:.0%} of {n} row pairs along the mesh as placed, {mirrored:.0%} mirrored"
    return bool(share >= YAW_SHARE and share >= 2 * mirrored), text


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    install = open_install(argv[0])
    levels = [a for a in argv[1:] if not a.startswith("--")] or sorted(install.multiplayer_levels())
    failed = 0
    for level in levels:
        world = legacylevel.World(install, level)
        meshes, collision = placements(world)
        box = boxes(world, meshes)
        print(f"== {level}")
        for ok, text in (bases(install, level, meshes, box), yaw(collision, box)):
            print(f"   {'pass' if ok else 'FAIL' if ok is False else '----'}  {text}")
            failed += ok is False
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
