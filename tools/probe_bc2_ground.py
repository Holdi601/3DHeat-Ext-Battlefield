"""
Check a Bad Company 2 level's terrain and placements against each other.

    python tools/probe_bc2_ground.py <game folder> [level ...]   (no level: every multiplayer level)

Every placed copy's lowest vertex against the finest heightfield under it.
A copy standing on the ground has its lowest point a little below the
surface (foundations, trunks) or on it; copies stacked on others (containers,
fittings on walls) are above it. Pass: at least `BASE_SHARE` of the copies
over the heightfield have their lowest point within `BASE_ON` m of it (0.5 m
above to 3 m below), and at least `BASE_MARGIN` more than with the
heightfield transposed, flipped along x or z, or moved by the
`TerrainEntityData`'s transform (`frostbite15.terrain_fields` does not apply
it). Measured on the 61 multiplayer levels: 62 to 89 % as read, at most 38 %
for the other layouts, at most 16 % moved by the entity.

And the rotation's convention: meshes much longer along their own x than
their z (walls, fences, kerbs) placed in rows - two copies of one mesh with
the same yaw, about a mesh length apart - lie along the mesh's rotated x
axis. Rows along the world's axes are left out, and a level with fewer than
`YAW_ROWS` rows is not judged. Pass: the median angle between the step and
the axis is at most `YAW_MEDIAN` degrees with the transform's rows as the
axes, and the transposed rotation is off by more than `YAW_OTHER` (measured
on the 47 levels judged: 0 to 2 degrees, 38 to 84 transposed).

Reads the game's archives only; prints numbers, writes nothing. The exit code
is 1 when a level fails.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from heat3d_ext_battlefield import frostbite15 as f15  # noqa: E402

BASE_SHARE = 0.5
BASE_MARGIN = 0.1
BASE_ON = (-3.0, 0.5)
YAW_MEDIAN = 10.0
YAW_OTHER = 30.0
YAW_ROWS = 40


def lowest_points(placed, meshes) -> np.ndarray:
    """(x, y, z) of every placed copy's lowest vertex, at the finest level of detail."""
    lows = []
    for base, rows in placed.meshes.items():
        subsets = meshes.get(base)
        if not subsets:
            continue
        pts = np.concatenate([s.positions for s in subsets]).astype(np.float64)
        for m in rows:
            world = pts @ m[:3, :3] + m[3, :3]
            lows.append(world[np.argmin(world[:, 1])])
    return np.array(lows).reshape(-1, 3)


def ground(heights: np.ndarray, x0: float, z0: float, spacing: float, x, z) -> np.ndarray:
    """The height under each (x, z): rows along z, columns along x, nearest sample; NaN outside."""
    side = heights.shape[0]
    c = np.floor((x - x0) / spacing).astype(np.int64)
    r = np.floor((z - z0) / spacing).astype(np.int64)
    inside = (c >= 0) & (c < side) & (r >= 0) & (r < side)
    out = np.full(len(x), np.nan)
    out[inside] = heights[r[inside], c[inside]]
    return out


def yaw_angles(placed, meshes) -> dict[str, list[float]]:
    """Angles (degrees) between a row's step and the mesh's long axis, rotated by the rows and transposed."""
    out: dict[str, list[float]] = {"rows": [], "transposed": []}
    for base, rows in placed.meshes.items():
        subsets = meshes.get(base)
        if not subsets or len(rows) < 3:
            continue
        pts = np.concatenate([s.positions for s in subsets]).astype(np.float64)
        ext = pts.max(0) - pts.min(0)
        if ext[0] < 2.0 or ext[0] < 3 * ext[2]:
            continue
        length = ext[0]
        r = np.array(rows)
        t = r[:, 3, :3]
        for i in range(len(r)):
            d = t - t[i]
            dist = np.linalg.norm(d[:, [0, 2]], axis=1)
            fit = (dist > 0.7 * length) & (dist < 1.3 * length) & (np.abs(d[:, 1]) < 1.0)
            if not fit.any():
                continue
            j = int(np.argmin(np.where(fit, dist, np.inf)))
            if abs(float(np.dot(r[i, 0, [0, 2]], r[j, 0, [0, 2]]))) < 0.98:
                continue
            step = d[j, [0, 2]] / dist[j]
            if min(abs(step[0]), abs(step[1])) < 0.1:
                continue
            for key, m in (("rows", r[i, :3, :3]), ("transposed", r[i, :3, :3].T)):
                axis = (np.array([1.0, 0.0, 0.0]) @ m)[[0, 2]]
                axis = axis / (np.linalg.norm(axis) + 1e-9)
                out[key].append(float(np.degrees(np.arccos(min(1.0, abs(float(np.dot(axis, step))))))))
    return out


def share_on(gaps: np.ndarray) -> float:
    """The share of the copies over the heightfield whose lowest point is on the ground."""
    gaps = gaps[np.isfinite(gaps)]
    if not len(gaps):
        return 0.0
    return float(np.mean((gaps >= BASE_ON[0]) & (gaps <= BASE_ON[1])))


def check(game: f15.Bc2Install, name: str) -> bool:
    level = game.level(name)
    paths, _missing = game.archives(level)
    files = f15.Bc2Files([a for a in (game.archive(p) for p in paths) if a is not None])
    placed = f15.walk_level(files, f"levels/{level.name}")
    fields = f15.terrain_fields(files, placed, {})
    if not fields:
        print(f"{level.name}: no heightfield")
        return False
    main = fields[0]
    meshes = f15._load_meshes(files, list(placed.meshes), 0, {})
    lows = lowest_points(placed, meshes)
    x, y, z = lows[:, 0], lows[:, 1], lows[:, 2]
    h, x0, z0, s = main.heights.astype(np.float64), float(main.lo[0]), float(main.lo[2]), main.spacing
    shift = float(placed.terrain[1][3, 1]) if placed.terrain is not None else 0.0
    layouts = {
        "as read": ground(h, x0, z0, s, x, z),
        "transposed": ground(h.T, x0, z0, s, x, z),
        "flipped x": ground(h[:, ::-1], x0, z0, s, x, z),
        "flipped z": ground(h[::-1], x0, z0, s, x, z),
    }
    if abs(shift) > 1.0:
        layouts["moved by the terrain entity"] = layouts["as read"] + shift
    shares = {k: share_on(y - g) for k, g in layouts.items()}
    gaps = y - layouts["as read"]
    gaps = gaps[np.isfinite(gaps)]
    best_other = max(v for k, v in shares.items() if k != "as read")
    ok = shares["as read"] >= BASE_SHARE and shares["as read"] - best_other >= BASE_MARGIN
    angles = yaw_angles(placed, meshes)
    yaw = {k: float(np.median(v)) if v else float("nan") for k, v in angles.items()}
    yaw_ok = len(angles["rows"]) < YAW_ROWS or (yaw["rows"] <= YAW_MEDIAN and yaw["transposed"] > YAW_OTHER)
    print(f"{level.name}: {len(lows)} copies, median gap {np.median(gaps):+.2f} m; on the ground: "
          + ", ".join(f"{k} {v:.0%}" for k, v in shares.items())
          + f"; rows {len(angles['rows'])}, yaw off {yaw['rows']:.1f} deg (transposed {yaw['transposed']:.1f})"
          + ("" if len(angles["rows"]) >= YAW_ROWS else ", too few rows to judge")
          + ("" if ok and yaw_ok else "  FAIL"))
    return ok and yaw_ok


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    game = f15.Bc2Install(argv[0])
    names = argv[1:] or sorted(game.levels())
    failed = [n for n in names if not check(game, n)]
    print(f"{len(names) - len(failed)} of {len(names)} levels pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
