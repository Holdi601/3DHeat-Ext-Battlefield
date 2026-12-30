"""
Detail steps for every level this tool writes (3DHeat-GameFiles `lod-steps`): the level's placed meshes are
melted into one mesh, so 3DHeat's Level detail would have one shape to draw. After a level is written its
structures are cut into cells of the map, each with its finest shape exactly as written and simplified shapes for
the distance (`heat3d_gamefiles.lodcells`). `--no-lod-steps` keeps the level as one mesh.
"""

from __future__ import annotations

from pathlib import Path

#: Set off by `level --no-lod-steps`.
ENABLED = True


def add(path: str | Path) -> None:
    """Give the level just written at `path` its detail steps, in place (nothing for a non-.glb or when off)."""
    path = Path(path)
    if not ENABLED or path.suffix.lower() != ".glb" or not path.is_file():
        return
    from heat3d_gamefiles.lodcells import add_lod_steps

    st = add_lod_steps(path, log=lambda line: print(line, flush=True))
    if st.get("skipped"):
        print(f"Detail steps left out: {st['skipped']}.", flush=True)
