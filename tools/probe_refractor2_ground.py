"""
Check a Refractor 2 level's terrain and placements against each other (Battlefield 2, Battlefield 2142).

    python tools/probe_refractor2_ground.py <game folder> [level ...]   (no level: all of them)

Three measures, each with a pass mark; the exit code is 1 when a level fails one:

- spawns: the game modes' `SpawnPoint` objects, which the editor puts on what
  is under them, against the primary heightmap as `refractor2.HeightCluster`
  lays it, and against the seven other ways the square could lie (two axes,
  two signs each). Pass: the layout used gives the smallest median distance
  and at most `SPAWN_MEDIAN` m. Spawns indoors or on structures are off the
  ground, so the median is the measure, not the share.
- bases: every placed copy's lowest vertex against the terrain under it. A
  copy that stands on the ground has its lowest point a little below the
  surface (foundations, trunks) or on it; copies stacked on others (modular
  buildings, catwalks, fittings on walls) are above it. Pass: at least
  `BASE_SHARE` of the copies whose lowest point is within `BASE_NEAR` m of the
  surface are within `BASE_ON` m (0.5 m above to 3 m below), and at least
  `BASE_MARGIN` more than with the heightmap flipped along x, flipped along z
  or transposed. Measured on the 23 shipped levels: 65 to 99 % as laid, 27 to
  57 % for the other layouts tried, 10 to 41 % with the terrain 1 m lower.
- yaw: meshes much longer along one level axis than the other (walls,
  fences, kerbs) placed in rows: two copies of one mesh with the same yaw, as
  far apart as the mesh is long, lie along the mesh's rotated long axis.
  Rows along the world's axes are left out (a mirrored yaw would fit them
  too). Pass: the median angle between the step and the axis is at most
  `YAW_MEDIAN` degrees with `refractorcon.rotation_matrix`, and the mirrored
  yaw is off by more than twice that.

Reads the game's archives only; prints numbers, writes nothing.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from heat3d_ext_battlefield import refractorcon as rc  # noqa: E402
from heat3d_ext_battlefield.refractor2 import (  # noqa: E402
    Refractor2Install, level_scripts, mesh_path, read_heights)
from heat3d_ext_battlefield.staticmesh import MeshError, read_mesh  # noqa: E402

SPAWN_MEDIAN = 0.5
BASE_SHARE = 0.6
BASE_MARGIN = 0.05
BASE_NEAR = 10.0
BASE_ON = (-3.0, 0.5)
YAW_MEDIAN = 10.0


def spawns(install, level, cluster):
    scripts = rc.Scripts()
    run = rc.Interpreter(install.fs.read, scripts)
    for path in sorted(install.fs.under(f"levels/{level}/gamemodes")):
        if path.endswith("gameplayobjects.con"):
            run.run(path)
    points = np.array([p.position for p in scripts.placed
                       if scripts.objects.get(p.template.lower()) is not None
                       and scripts.objects[p.template.lower()].kind.lower() == "spawnpoint"])
    if not len(points):
        return None
    p = cluster.primary
    size = p.size[0]
    results = {}
    for transposed in (False, True):
        for sx in (1, -1):
            for sz in (1, -1):
                grid = p.heights.T if transposed else p.heights
                grid = grid[:, ::sx][::sz]
                from heat3d_ext_battlefield.legacyterrain import height_at

                x0 = -(size - 1) / 2 * p.scale[0]
                h = height_at(grid, x0, x0, p.scale[0], points[:, 0], points[:, 2])
                d = np.abs(points[:, 1] - h)
                d = d[np.isfinite(d)]
                results[(transposed, sx, sz)] = (float(np.median(d)), float((d < 0.5).mean()), len(d))
    return results


def bases(install, level, scripts, cluster):
    placed = rc.placed_geometries(scripts)
    clearances = []
    for geometry, rows in placed.items():
        template = scripts.geometries.get(geometry)
        path = mesh_path(template) if template is not None else None
        data = install.fs.read(path) if path else None
        if data is None:
            continue
        try:
            mesh = read_mesh(data, path.rsplit(".", 1)[-1], path)
            pts = mesh.positions()[np.unique(np.concatenate([u for _m, u, _f in mesh.sections(0, 0)]))]
        except (MeshError, ValueError):
            continue
        if len(pts) > 400:
            pts = pts[np.linspace(0, len(pts) - 1, 400).astype(int)]
        for row in rows:
            world = pts.astype(np.float64) @ row[:3, :3] + row[3, :3]
            ground = cluster.height_at(world[:, 0], world[:, 2])
            gap = world[:, 1] - ground
            if np.isfinite(gap).any():
                clearances.append(float(np.nanmin(gap)))
    c = np.array(clearances)
    near = c[np.abs(c) <= BASE_NEAR]
    on = ((near >= BASE_ON[0]) & (near <= BASE_ON[1])).mean() if len(near) else float("nan")
    return len(c), len(near), float(on), (np.percentile(near, [10, 50, 90]) if len(near) else None)


def yaw(install, scripts):
    """Median angle between row steps and the long axis, with yaw as is and mirrored."""
    lengths = {}
    angles = {1: [], -1: []}
    by_template: dict[str, list] = {}
    for obj in scripts.placed:
        if obj.matrix is None and abs(obj.rotation[1]) < 0.5 and abs(obj.rotation[2]) < 0.5:
            by_template.setdefault(obj.template.lower(), []).append(obj)
    for name, objs in by_template.items():
        template = scripts.objects.get(name)
        geometry = scripts.geometries.get((template.geometry or "").lower()) if template else None
        path = mesh_path(geometry) if geometry else None
        if not path or len(objs) < 2:
            continue
        if path not in lengths:
            try:
                lod = read_mesh(install.fs.read(path), path.rsplit(".", 1)[-1], path).geoms[0][0]
                lengths[path] = lod.high - lod.low
            except (MeshError, TypeError, ValueError):
                lengths[path] = None
        size = lengths[path]
        if size is None:
            continue
        long = 0 if size[0] >= size[2] else 2
        if size[long] < 3 * max(size[2 - long], 0.05) or size[long] < 1.0:
            continue
        pos = np.array([o.position for o in objs])
        yaws = np.array([o.rotation[0] for o in objs])
        for i in range(len(objs)):
            d = pos - pos[i]
            dist = np.hypot(d[:, 0], d[:, 2])
            same = (np.abs(((yaws - yaws[i]) + 180) % 360 - 180) < 0.5) & (np.abs(dist - size[long]) < 0.1 * size[long])
            # Rows along the world's axes say nothing about the yaw's sign.
            if abs(math.sin(math.radians(2 * yaws[i]))) < 0.3:
                continue
            for j in np.nonzero(same)[0]:
                step = d[j, [0, 2]] / dist[j]
                for sign in (1, -1):
                    axis = rc.rotation_matrix(sign * yaws[i], 0, 0)[long]
                    cos = abs(step @ axis[[0, 2]])
                    angles[sign].append(math.degrees(math.acos(min(1.0, cos))))
    return {s: (float(np.median(a)) if a else float("nan"), len(a)) for s, a in angles.items()}


def main(argv: list[str]) -> int:
    install = Refractor2Install(argv[0])
    names = argv[1:] or list(install.levels())
    failed = 0
    for name in names:
        install.mount_level(name)
        cluster = read_heights(install, name)
        scripts = level_scripts(install, name, log=lambda *_: None)
        ok = True
        s = spawns(install, name, cluster)
        line = [f"{name}:"]
        if s:
            used = s[(False, 1, 1)]
            others = min(v[0] for k, v in s.items() if k != (False, 1, 1))
            good = used[0] <= SPAWN_MEDIAN and used[0] < others
            ok &= good
            line.append(f"spawns {used[2]} median {used[0]:.3f} m ({used[1]:.0%} within 0.5 m), other layouts "
                        f">= {others:.2f} m [{'pass' if good else 'FAIL'}]")
        n, near, on, pct = bases(install, name, scripts, cluster)
        heights = cluster.primary.heights
        others = []
        for wrong in (heights[:, ::-1], heights[::-1], heights.T):
            cluster.primary.heights = np.ascontiguousarray(wrong)
            others.append(bases(install, name, scripts, cluster)[2])
        cluster.primary.heights = heights
        good = on >= BASE_SHARE and on >= max(others) + BASE_MARGIN
        ok &= good
        line.append(f"bases {near} of {n} copies near the ground, {on:.0%} on it"
                    + (f" (10/50/90%: {pct[0]:.2f}/{pct[1]:.2f}/{pct[2]:.2f} m)" if pct is not None else "")
                    + f", other layouts <= {max(others):.0%} [{'pass' if good else 'FAIL'}]")
        y = yaw(install, scripts)
        if y[1][1]:
            good = y[1][0] <= YAW_MEDIAN and y[1][0] * 2 < y[-1][0]
            ok &= good
            line.append(f"yaw rows {y[1][1]}: median {y[1][0]:.1f} deg, mirrored {y[-1][0]:.1f} deg "
                        f"[{'pass' if good else 'FAIL'}]")
        print("\n   ".join(line), flush=True)
        failed += not ok
    print(f"{len(names) - failed} of {len(names)} levels pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
