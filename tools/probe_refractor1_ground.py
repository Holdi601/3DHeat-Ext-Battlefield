"""
Check a Refractor 1 level's terrain against its placed objects (Battlefield 1942, Battlefield Vietnam).

    python tools/probe_refractor1_ground.py <game folder> [level ...]   (no level: all of them)

The level's placed objects (`init/terrain.con`, `staticobjects.con`) stand on
what is under them, most on the ground. Their heights are compared with the
heightmap as `refractor1.read_terrain` lays it (rows along +z, columns along
+x, `word x yScale / 256` metres) and with the seven other ways the square
could lie (flipped along either axis, transposed). Pass: the median distance
as laid is at most `MEDIAN` m and no other layout's is more than `MARGIN` m
smaller (on a nearly flat level every layout comes out alike). Measured on
the 51 levels of both games: 0.0 to 1.0 m as laid; the other layouts 0.6 to
80 m, but for two flat city levels where they come within 0.3 m.

Reads the game's archives only; prints numbers, writes nothing. The exit code
is 1 when a level fails.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from heat3d_ext_battlefield.refractor1 import (  # noqa: E402
    Refractor1Error, Refractor1Install, Terrain, _Files, height_at, level_scripts, read_terrain)
from heat3d_ext_battlefield.rfa import ArchiveSet  # noqa: E402

MEDIAN = 1.5
MARGIN = 0.5


def layouts(terrain: Terrain):
    h = terrain.heights
    for transposed in (False, True):
        grid = h.T if transposed else h
        for flip_rows in (False, True):
            for flip_columns in (False, True):
                g = grid[::-1] if flip_rows else grid
                g = g[:, ::-1] if flip_columns else g
                yield (transposed, flip_rows, flip_columns), Terrain(np.ascontiguousarray(g), terrain.spacing, None)


def check(game: Refractor1Install, name: str) -> bool:
    level = game.level(name)
    files = _Files(game.archives(level.mod), ArchiveSet(level.archives))
    scripts, _root = level_scripts(game, level, files)
    terrain = read_terrain(scripts, files)
    points = np.array([p.position for p in scripts.placed], np.float64)
    side = terrain.heights.shape[0] * terrain.spacing
    inside = (points[:, 0] >= 0) & (points[:, 0] <= side) & (points[:, 2] >= 0) & (points[:, 2] <= side)
    points = points[inside]
    if len(points) < 10:
        print(f"{name}: {len(points)} placed objects on the terrain, too few to check")
        return True
    results = {}
    for key, laid in layouts(terrain):
        results[key] = float(np.median(np.abs(points[:, 1] - height_at(laid, points[:, 0], points[:, 2]))))
    used = results[(False, False, False)]
    best = min(results.values())
    others = sorted(v for k, v in results.items() if k != (False, False, False))
    ok = used <= MEDIAN and used <= best + MARGIN
    print(f"{name}: {len(points)} objects, median {used:.2f} m as laid, {others[0]:.2f} to {others[-1]:.2f} m "
          f"otherwise: {'pass' if ok else 'FAIL'}")
    return ok


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    game = Refractor1Install(argv[0])
    names = argv[1:] or sorted(game.levels(), key=str.lower)
    failed = 0
    for name in names:
        try:
            failed += not check(game, name)
        except Refractor1Error as exc:
            print(f"{name}: {exc}")
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
