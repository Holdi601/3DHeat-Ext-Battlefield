"""
The standalone app's description of this tool (app/spec.py): the Battlefield
6, V, 4, 1, 2142, 2, Vietnam, 1942 and Bad Company 2 installs it reads, the checks before a level can be extracted, and
their levels as maps (new ones after a game update are found by
app/manifest.py). `python -m heat3d_ext_battlefield.standalone_spec` runs the
app from a checkout; the release executables run the same.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import __version__
from .app import paths
from .app.spec import Check, GameSpec, MapSource, Spec

#: Game key -> (label, Steam/launcher folder name, generation as the readers tell it).
GAMES = {
    "bf6": ("Battlefield 6", "Battlefield 6", "modern"),
    "bf4": ("Battlefield 4", "Battlefield 4", "bf4"),
    "bf1": ("Battlefield 1", "Battlefield 1", "bf1"),
    "bfv": ("Battlefield V", "Battlefield V", "bfv"),
}

#: The Refractor games: key -> (label, the folder their installers chose, their levels' folder).
REFRACTOR = {
    "bf2142": ("Battlefield 2142", "Battlefield 2142", "battlefield-2142"),
    "bf2": ("Battlefield 2", "Battlefield 2", "battlefield-2"),
    "bfvietnam": ("Battlefield Vietnam", "Battlefield Vietnam", "battlefield-vietnam"),
    "bf1942": ("Battlefield 1942", "Battlefield 1942", "battlefield-1942"),
}
#: Where the Refractor games' installers put them, besides the launchers' folders.
REFRACTOR_FOLDERS = (
    r"C:\Program Files (x86)\EA GAMES",
    r"C:\Program Files\EA GAMES",
    r"C:\Program Files (x86)\Electronic Arts",
    r"C:\Games",
)


def _generation(folder: Path) -> str | None:
    """`bf4` / `bf1` for an older Frostbite install, `modern` for a newer one, None for neither."""
    from . import library

    try:
        if not (folder / "Data" / "layout.toc").is_file():
            return None
    except OSError:
        return None
    if not library.ensure():
        return None
    from .cli import _legacy

    game = _legacy(folder)
    return game.generation if game is not None else "modern"


def _finder(key: str):
    label, folder_name, generation = GAMES[key]

    def find(given: str | None) -> Path | None:
        from .cli import GAME_ENV, LAUNCHER_FOLDERS

        test = lambda p: _generation(p) == generation  # noqa: E731
        if given:
            return Path(given) if test(Path(given)) else None
        candidates: list[Path | str | None] = [os.environ.get(GAME_ENV)]
        candidates += paths.steam_game_dirs(folder_name)
        candidates += [Path(base) / folder_name for base in LAUNCHER_FOLDERS]
        found = paths.first(candidates, test)
        if found is not None:
            return found
        # A folder named otherwise ("... Premium Edition"): any Battlefield folder of that generation.
        for common in [lib / "steamapps" / "common" for lib in paths.steam_libraries()] + [Path(p) for p in LAUNCHER_FOLDERS]:
            try:
                games = sorted(d for d in common.iterdir() if d.is_dir() and d.name.lower().startswith("battlefield"))
            except OSError:
                continue
            for d in games:
                if test(d):
                    return d
        return None

    return find


#: Levels that are not maps to play on: menus and lobbies.
NOT_A_MAP = re.compile(r"lobby|frontend|mainmenu|(^|_)test(_|$)", re.I)


def _maps_modern(game: Path) -> list[MapSource]:
    from .frostbitebundle import level_sources

    return [MapSource(name, name, [t.toc, *t.supplements], note=t.source)
            for name, t in sorted(level_sources(game).items()) if not NOT_A_MAP.search(name)]


def _maps_legacy(game: Path) -> list[MapSource]:
    from .cli import _legacy

    g = _legacy(game)
    if g is None:
        return []
    # Battlefield V keeps no table per level on disk: its levels are read through `Data/layout.toc`.
    return [MapSource(name, name, [t for t in tocs if t.is_file()] or [game / "Data" / "layout.toc"],
                      note=tocs[0].relative_to(game).parts[0])
            for name, tocs in sorted(g.multiplayer_levels().items())]


# --------------------------------------------------------------------------- the Refractor games


def _refractor(folder: Path):
    """The Refractor game in `folder` (`refractor1.Refractor1Install` or `refractor2.Refractor2Install`), or None."""
    from .frostbite import UnsupportedFrostbite
    from .refractor1 import Refractor1Install
    from .refractor2 import Refractor2Install

    for kind in (Refractor1Install, Refractor2Install):
        try:
            return kind(folder)
        except (UnsupportedFrostbite, OSError):
            continue
    return None


def _refractor_finder(key: str):
    label, folder_name, _ = REFRACTOR[key]

    def test(p: Path) -> bool:
        game = _refractor(p)
        return game is not None and game.game == key

    def find(given: str | None) -> Path | None:
        if given:
            return Path(given) if test(Path(given)) else None
        from .cli import LAUNCHER_FOLDERS

        return paths.first([Path(base) / folder_name for base in (*REFRACTOR_FOLDERS, *LAUNCHER_FOLDERS)], test)

    return find


def _maps_refractor(game: Path) -> list[MapSource]:
    g = _refractor(game)
    if g is None:
        return []
    out = []
    for name, level in sorted(g.levels().items(), key=lambda kv: kv[0].lower()):
        # Refractor 1: the level's archives; Refractor 2: its server.zip and client.zip.
        sources = list(getattr(level, "archives", None) or [p for p in (level.server, level.client) if p])
        out.append(MapSource(name, name.replace("_", " "), sources))
    return out


def _extract_refractor(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    code = cli.main(["level", m.id, "--game", str(game), "-o", str(out / f"{m.id}.glb"), "--textures"])
    if code != 0:
        raise RuntimeError(f"heat3d-battlefield-maps level exited {code}")
    return _outputs(out, m)


#: 0.11.0 was their first; 0.17.0: meshes in the game's own levels of detail.
REFRACTOR_OUTPUT_VERSION = "0.17.0"


def _refractor_game(key: str) -> GameSpec:
    label, _folder, subdir = REFRACTOR[key]
    return GameSpec(key=key, label=label, find=_refractor_finder(key), subdir=subdir, maps=_maps_refractor,
                    extract=_extract_refractor, existing_outputs=_outputs, output_version=REFRACTOR_OUTPUT_VERSION,
                    platforms=("windows-x64",))


# --------------------------------------------------------------------------- Bad Company 2


#: Bad Company 2: (label, the folder its installers chose, its levels' folder).
BC2 = ("Battlefield: Bad Company 2", "Battlefield Bad Company 2", "battlefield-bad-company-2")


def _bc2_finder(given: str | None) -> Path | None:
    from .frostbite15 import is_bc2_install

    if given:
        return Path(given) if is_bc2_install(given) else None
    from .cli import LAUNCHER_FOLDERS

    candidates = [*paths.steam_game_dirs(BC2[1]), *(Path(base) / BC2[1] for base in (*REFRACTOR_FOLDERS, *LAUNCHER_FOLDERS))]
    return paths.first(candidates, is_bc2_install)


def _maps_bc2(game: Path) -> list[MapSource]:
    from .frostbite import UnsupportedFrostbite
    from .frostbite15 import Bc2Install

    try:
        g = Bc2Install(game)
    except (UnsupportedFrostbite, OSError):
        return []
    out = []
    for name, level in sorted(g.levels().items(), key=lambda kv: kv[0].lower()):
        sources = [p for _layer, folder in level.folders for p in folder.glob("*-00.fbrb")]
        out.append(MapSource(name, name, sources, note=level.folders[0][0]))
    return out


def _extract_bc2(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    code = cli.main(["level", m.id, "--game", str(game), "-o", str(out / f"{m.id}.glb"), "--textures"])
    if code != 0:
        raise RuntimeError(f"heat3d-battlefield-maps level exited {code}")
    return _outputs(out, m)


#: Bad Company 2 levels written before this have untextured ground, which the viewer draws white.
#: 0.17.0: meshes in the game's own levels of detail.
BC2_OUTPUT_VERSION = "0.17.0"


def _bc2_game() -> GameSpec:
    return GameSpec(key="bc2", label=BC2[0], find=_bc2_finder, subdir=BC2[2], maps=_maps_bc2, extract=_extract_bc2,
                    existing_outputs=_outputs, output_version=BC2_OUTPUT_VERSION,
                    platforms=("windows-x64",))


def _stems(m: MapSource) -> re.Pattern:
    """
    The names a level's outputs may have: its id in any case (`MP_Prison` for `mp_prison`), or, for a
    Battlefield 6 level, its name without `mp_` and with what the export added (`capstone_textured_ground_nav`
    for `mp_capstone`, as `layouts` names them too). A name starting `mp_` is always another level's own.
    """
    short = re.sub(r"^mp_", "", m.id.lower())
    return re.compile(rf"{re.escape(m.id.lower())}|{re.escape(short)}(_[a-z0-9_]+)?")


def _outputs(out: Path, m: MapSource) -> list[Path]:
    """
    What a level has in `out`: its .glb and its layouts (content - catalogue, models - its own files).
    A level counts as extracted by its .glb: layouts alone (written for levels whose .glb was never made)
    are not the level, so such a level is still new.
    """
    if m.kind != "map":
        return [p for p in _content_files(out, m) if p.is_file()]
    if not out.is_dir():
        return []
    rx = _stems(m)
    files = [p for p in out.iterdir() if p.is_file()]
    glbs = sorted(p for p in files if p.suffix.lower() == ".glb" and rx.fullmatch(p.stem.lower())
                  and (p.stem.lower() == m.id.lower() or not p.stem.lower().startswith("mp_")))
    if not glbs:
        return []
    stems = {p.stem.lower() for p in glbs} | {m.id.lower()}
    layouts = sorted(p for p in files if p.name.lower().endswith(".layouts.json")
                     and p.name.lower()[: -len(".layouts.json")] in stems)
    return glbs + layouts


def _extract(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    from . import cli

    had_level = bool(_outputs(out, m))
    modern = _generation(game) == "modern"
    target = out / f"{m.id}.glb" if modern else out
    # Battlefield 6: with its colour maps, the terrain decals baked into the ground, and the walkable surfaces;
    # Battlefield 4 and 1: with their colour maps (and Battlefield 1's ground colour map as a texture).
    extra = ["--textures", "--ground-texture", "--navmesh"] if modern else ["--textures"]
    code = cli.main(["level", m.id, "--game", str(game), "-o", str(target), *extra])
    if code != 0:
        raise RuntimeError(f"heat3d-battlefield-maps level exited {code}")
    # The game modes' capture points, objectives and spawns; a level without any is not an error. A level
    # extracted for the first time keeps layouts made before (nothing is replaced); extracting it again redoes both.
    have_layouts = out.is_dir() and any(p.name.lower() == f"{m.id.lower()}.layouts.json" for p in out.iterdir())
    if had_level or not have_layouts:
        cli.main(["layouts", m.id, "--game", str(game), "-o", str(out)])
    return _outputs(out, m)


# --------------------------------------------------------------------------- content: catalogue and models


def _source(id_: str, title: str, sources: list[Path], kind: str) -> MapSource:
    """A content entry: a MapSource whose `kind` is not a map."""
    return MapSource(id_, title, sources, kind=kind)


def _tables(game: Path, pattern: str) -> list[Path]:
    from .cli import _legacy
    from .soldiergear import bf6_tables, legacy_tables

    g = _legacy(game)
    if g is None:
        return [t for t in bf6_tables(game) if re.search(pattern, t.stem, re.I)]
    return legacy_tables(g, pattern)


def _contents(game: Path) -> list[MapSource]:
    """The catalogue and the model pack (vehicles and soldiers), by the tables they are read from."""
    out = []
    gear = _tables(game, r"vehicle|weapon|character|soldierpresentation")
    if gear:
        out.append(_source("catalog", "Vehicles, weapons, gadgets and soldiers", gear, "catalog"))
    models = _tables(game, r"vehicle|character|soldierpresentation")
    if models:
        out.append(_source("models", "Vehicle and soldier models", models, "models"))
    return out


def _content_files(out: Path, m: MapSource) -> list[Path]:
    if m.id == "catalog":
        return [out / "catalog.json"]
    if m.id == "models":
        return [out.parent / "model-packs" / out.name / "model-pack.json"]
    return []


def _extract_content(game: Path, m: MapSource, out: Path, log) -> list[Path]:
    """Writes the catalogue or the model pack of this install (`out` is `<levels>/<game>`)."""
    import argparse

    from . import gearcli

    if m.id == "catalog":
        code = gearcli.catalog(argparse.Namespace(install=game, out=out.parent))
        if code != 0:
            raise RuntimeError(f"catalog exited {code}")
        return [p for p in _content_files(out, m) if p.is_file()]
    if m.id == "models":
        failed = gearcli.models(argparse.Namespace(install=game, out=out.parent, only=None, force=False))
        if failed:
            raise RuntimeError(f"models: {failed} vehicles or soldiers failed")
        pack = out.parent / "model-packs" / out.name
        return sorted(pack.glob("*.glb")) + [p for p in _content_files(out, m) if p.is_file()]
    raise ValueError(f"no content called {m.id!r}")


def _catalog_items(game: Path) -> dict[str, list[str]]:
    """The item ids the install holds by kind (vehicle, weapon, gadget), as the catalogue names them."""
    from . import soldiergear as sg
    from .cli import _legacy

    g = _legacy(game)
    if g is None:
        from .frostbitebundle import LevelCatalogue
        from .frostbitegear import bf6_vehicles_table, vehicles

        table = bf6_vehicles_table(game)
        vids = sorted(vehicles(LevelCatalogue(table))) if table is not None else []
        gear = sg.bf6_gear(game)
    else:
        vids = sg.legacy_vehicle_ids(g)
        gear = sg.legacy_gear(g)
    found: dict[str, list[str]] = {"vehicle": vids}
    for item in gear:
        found.setdefault(item["kind"], []).append(item["id"])
    return {k: sorted(v) for k, v in found.items()}


def _build(game: Path) -> str | None:
    from .gearcli import _game_build

    b = _game_build(game)
    return None if b == "unknown" else b


def _checks(found: dict, levels: Path) -> list[Check]:
    from . import library

    checks = [Check(
        "gamefiles", "3DHeat GameFiles (the library the readers build on)", library.ensure(),
        "found" if library.ensure() else library.MISSING,
    )]
    bf6 = found.get("bf6")
    if bf6 is not None and checks[0].ok:
        from heat3d_gamefiles.oodle import find_oodle

        own = next((p for p in sorted(bf6.glob("oo2core_*_win64.dll"))), None)
        lib = own or find_oodle(bf6)
        checks.append(Check(
            "oodle", "Oodle library (from your own Battlefield 6 install)", lib is not None,
            str(lib) if lib else "not found; Battlefield 6 levels need it (4 and 1 do not). "
                                 "Set HEAT3D_OODLE to the oo2core_*_win64.dll in the game's folder.",
        ))
    return checks


#: The version whose model packs are current (raise it with the unit file version: tests check the pair).
#: 0.12.0: the soldiers are new (the vehicles' unit files are as they were).
MODELS_OUTPUT_VERSION = "0.12.0"
#: The unit file version MODELS_OUTPUT_VERSION was set for.
MODELS_OUTPUT_FORMAT = 3
#: The version whose Frostbite levels (Battlefield 6, V, 4 and 1) are current: a level extracted before is outdated.
#: 0.13.0: no pictures on cards, scenery within reach of the play area, backdrop terrain and Battlefield 4's ground
#: textured. 0.17.0: Battlefield V's, 4's and 1's meshes in the games' own levels of detail.
LEVELS_OUTPUT_VERSION = "0.17.0"
#: The version whose Battlefield 6 levels are current. 0.13.2: palette buildings drawn through their facade and roof
#: arrays, block tints carried in the vertices (one image per map) rather than baked into copies. 0.13.4: palette
#: buildings coloured by their shader's rule, every layout of facade and roof arrays. 0.15.0: meshes in the game's own
#: levels of detail; leaves cut out by their opacity maps.
BF6_LEVELS_OUTPUT_VERSION = "0.15.0"
#: The version whose Battlefield V levels are current. 0.13.4: house shells drawn from their texture arrays. 0.17.0: as
#: `LEVELS_OUTPUT_VERSION`.
BFV_LEVELS_OUTPUT_VERSION = "0.17.0"


def _game(key: str, maps, output_version: str, content: bool = True) -> GameSpec:
    label, folder_name, _ = GAMES[key]
    spec = GameSpec(
        key=key, label=label, find=_finder(key), subdir=folder_name.lower().replace(" ", "-"), build=_build,
        maps=maps, extract=_extract, existing_outputs=_outputs, output_version=output_version,
        platforms=("windows-x64",),
    )
    if content:
        # New content beside new maps: the catalogue and the vehicle models, and the items the install holds.
        spec.contents, spec.extract_content, spec.catalog_items = _contents, _extract_content, _catalog_items
        # Packs and catalogues of an older version (no soldiers before 0.12.0) are outdated: `extract` rewrites them.
        spec.content_output_versions = {"models": MODELS_OUTPUT_VERSION, "catalog": MODELS_OUTPUT_VERSION}
    return spec


SPEC = Spec(
    id="heat3d-battlefield",
    name="3DHeat Battlefield",
    repo="Holdi601/3DHeat-Ext-Battlefield",
    version=__version__,
    tools={"heat3d-battlefield-maps": "heat3d_ext_battlefield.cli:main"},
    default_tool="heat3d-battlefield-maps",
    description="Battlefield 6, V, 4, 1, 2142, 2, Vietnam, 1942 and Bad Company 2 levels as 3D levels for the 3DHeat viewer",
    module="heat3d_ext_battlefield.standalone_spec",
    # Battlefield 6, V, 4 and 1: 0.13.0, their levels redone: pictures on cards (skylines, matte paintings, smoke
    # plumes) left out, far scenery kept within reach of the play area, backdrop terrain drawn as textured ground, and
    # Battlefield 4's terrain drawn through a texture. The vehicle packs are rewritten by `models`, whose units record
    # the tool's version (0.10.0 changed the vehicles only: camouflage, normal and roughness maps, variants).
    # Battlefield 6 alone: 0.13.2, its palette buildings drawn through their facade and roof arrays and its block
    # tints carried in the vertices; 0.13.4, those buildings coloured by their shader's rule. Battlefield V alone:
    # 0.13.4, its house shells drawn from their texture arrays. All but Battlefield 6: 0.17.0, their meshes in the
    # games' own levels of detail. The Refractor games and Bad Company 2: their levels only (no catalogue or vehicle
    # models).
    games=[_game("bf6", _maps_modern, BF6_LEVELS_OUTPUT_VERSION),
           _game("bfv", _maps_legacy, BFV_LEVELS_OUTPUT_VERSION, content=False),
           _game("bf4", _maps_legacy, LEVELS_OUTPUT_VERSION), _game("bf1", _maps_legacy, LEVELS_OUTPUT_VERSION),
           *(_refractor_game(k) for k in REFRACTOR), _bc2_game()],
    checks=_checks,
    min_free_gb=5.0,
    notice="Not affiliated with or endorsed by Electronic Arts or DICE.",
)

if __name__ == "__main__":
    from . import update
    from .app.entry import main

    raise SystemExit(main(SPEC, apply_source=update.apply))
