"""
The `catalog` and `models` verbs: the vehicles of Battlefield 4 and 1 (`legacygear`) and of Battlefield 6
(`frostbitegear`) as a catalogue and a local model pack, for every such game installed (or the one given).
The catalogue lists the soldiers' weapons and gadgets too (`soldiergear`).

    catalog  -> <HEAT3D_LEVELS>/<game>/catalog.json
    models   -> <HEAT3D_LEVELS>/model-packs/<game>/<vehicle>.glb + model-pack.json

The files are made from the user's own install and stay on this machine.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from . import __version__

SOURCE = "heat3d-battlefield-maps"


def installs(given: Path | None) -> list[Path]:
    """Every Battlefield 4, 1 or 6 install found (Steam libraries, the EA app's, Origin's and Epic's folders), or the one given."""
    from heat3d_gamefiles.steam import STEAM_DEFAULTS, steam_libraries

    from .cli import GAME_ENV, LAUNCHER_FOLDERS, _legacy

    if given is not None:
        return [given]
    if os.environ.get(GAME_ENV):
        return [Path(os.environ[GAME_ENV])]
    roots = [lib / "steamapps" / "common" for lib in [Path(p) for p in STEAM_DEFAULTS] + steam_libraries()]
    found, seen = [], set()
    for common in roots + [Path(p) for p in LAUNCHER_FOLDERS]:
        if not common.is_dir():
            continue
        for game in sorted(common.iterdir()):
            key = str(game).lower()
            if key in seen or not (game / "Data" / "layout.toc").is_file():
                continue
            seen.add(key)
            from .frostbitegear import bf6_vehicles_table

            if _legacy(game) is not None or bf6_vehicles_table(game) is not None:
                found.append(game)
    return found


def _levels_root(out: Path | None) -> Path | None:
    if out is not None:
        return out
    lv = os.environ.get("HEAT3D_LEVELS")
    return Path(lv) if lv else None


def _game_build(install: Path) -> str:
    for name in ("version.json", "Data/layout.toc"):
        p = install / name
        if p.is_file():
            st = p.stat()
            return f"{time.strftime('%Y-%m-%d', time.gmtime(st.st_mtime))}-{st.st_size}"
    return "unknown"


def _open(install: Path, vehicles: bool = True):
    from heat3d_gamefiles import levelshome

    from .cli import _legacy
    from .legacygear import Vehicles

    game = _legacy(install)
    if game is None:
        return None, None, levelshome.game_folder(install)
    return game, Vehicles(game) if vehicles else None, levelshome.game_folder(install)


def _bf6(install: Path):
    """(catalogue of the vehicles table, {vehicle id: base mesh}) of a Battlefield 6 install."""
    from .frostbitebundle import LevelCatalogue
    from .frostbitegear import bf6_vehicles_table, vehicles

    cat = LevelCatalogue(bf6_vehicles_table(install))
    return cat, vehicles(cat)


def catalog(args) -> int:
    from .legacygear import describe
    from .modelpack import write_catalog

    games = installs(args.install)
    if not games:
        print("no Battlefield 6, 4 or 1 install found; give --game <its folder>", file=sys.stderr)
        return 2
    root = _levels_root(args.out)
    if root is None:
        print("no output folder: pass --out or set HEAT3D_LEVELS", file=sys.stderr)
        return 2
    for install in games:
        _game, vs, folder = _open(install)
        items, men = [], []
        if vs is None:
            from .frostbitegear import describe as describe6

            _cat, found = _bf6(install)
            items = [describe6(vid, mesh) for vid, mesh in found.items()]
        people = _people(install, textures=False, game=_game)
        men = [soldier_item(d) for d in people.describe()] if people is not None else []
        pack_index = root / "model-packs" / folder / "model-pack.json"
        have = {}
        if pack_index.is_file():
            import json

            have = json.loads(pack_index.read_text(encoding="utf-8")).get("units", {})
        for bp in vs.blueprints() if vs is not None else []:
            d = describe(vs, bp)
            if d["id"] in have:
                d["model"] = f"model-packs/{folder}/{have[d['id']]['file']}"
            items.append(d)
        vehicles = len(items)
        # The soldiers' weapons and gadgets beside the vehicles.
        from . import soldiergear

        gear = soldiergear.legacy_gear(_game) if _game is not None else soldiergear.bf6_gear(install)
        items += gear
        items += men
        weapons = sum(1 for i in gear if i["kind"] == "weapon")
        out = root / folder / "catalog.json"
        write_catalog(out, folder, _game_build(install), f"{SOURCE} {__version__}", items)
        print(f"{folder}: {vehicles} vehicles, {weapons} weapons, {len(gear) - weapons} gadgets, {len(men)} soldiers -> {out}")
    return 0


def models(args) -> int:
    from .legacygear import build_vehicle, describe, fingerprint
    from .modelpack import Pack

    games = installs(args.install)
    if not games:
        print("no Battlefield 6, 4 or 1 install found; give --game <its folder>", file=sys.stderr)
        return 2
    root = _levels_root(args.out)
    if root is None:
        print("no output folder: pass --out or set HEAT3D_LEVELS", file=sys.stderr)
        return 2
    failed_all = 0
    for install in games:
        t0 = time.time()
        only_men = getattr(args, "soldiers", False)
        _game, vs, folder = _open(install, vehicles=not only_men)
        if _game is None:
            failed_all += _models6(install, folder, root, args)
            continue
        pack = Pack(root / "model-packs" / folder, folder, _game_build(install), f"{SOURCE} {__version__}")
        done = same = failed = 0
        bps = vs.blueprints() if vs is not None else []
        looks = None
        siblings: dict = {}
        if bps and getattr(args, "textures", True):
            from .legacygear import VehicleLooks, faction_siblings

            looks = VehicleLooks(vs)
            siblings = faction_siblings(vs, bps)
        print(f"{folder}: {len(bps)} vehicles", flush=True)
        for bp in bps:
            d = describe(vs, bp)
            if args.only and not any(o.lower() in bp.lower() for o in args.only):
                continue
            fp = fingerprint(vs, bp)
            if not args.force and pack.fresh(d["id"], fp):
                same += 1
                continue
            try:
                dm: list = []
                lk = looks.for_unit(bp, siblings.get(bp, [])) if looks is not None else None
                levels, pivots, notes = build_vehicle(vs, bp, d["domain"], dm, looks=lk)
                e = pack.add(d["id"], levels, d["domain"], d["class"], key=d["key"], pivots=pivots, dm=dm, fingerprint=fp,
                             extra={"name": d["name"], "nation": d["nation"], "blueprint": bp, "notes": notes[:4]},
                             materials=lk.items if lk is not None else None,
                             variants=lk.variants if lk is not None else None)
                done += 1
                print(f"  {d['id']}: {e['parts']} {e['tris']} tris, {e['dm']} hit regions, "
                      f"{e['length']} x {e['width']} x {e['height']} m{_looked(lk)}", flush=True)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"  {d['id']}: FAILED {exc}", flush=True)
        a, b, c = _soldiers(install, pack, args, _game)
        done, same, failed = done + a, same + b, failed + c
        pack.save()
        failed_all += failed
        print(f"{folder}: {done} written, {same} unchanged, {failed} failed; {pack.bytes / 1e6:.1f} MB; "
              f"{time.time() - t0:.0f} s -> {pack.index_path}")
    return 0


def _looked(lk) -> str:
    """How a unit's surfaces were resolved, for the log line."""
    if lk is None:
        return ""
    c = lk.unit.counts
    return f", {c['textured']} textured / {c['flat']} flat materials" + (f", {c['failed']} maps unread" if c["failed"] else "")


def _people(install: Path, textures: bool = True, game=None):
    """The soldiers of an install: Battlefield 6 (`frostbitepeople.Soldiers`), or 4 and 1 (`game` open:
    `legacypeople`); None where their tables are not there."""
    from . import frostbitepeople, legacypeople

    if game is not None:
        return legacypeople.open_people(game, textures)
    return frostbitepeople.Soldiers(install, textures) if frostbitepeople.available(install) else None


def soldier_item(d: dict) -> dict:
    """A soldier's catalogue entry."""
    return {"id": d["id"], "kind": "man", "name": d["name"], "class": "soldier", "key": d["name"],
            "nation": d["faction"], "side": d["side"] or "", "role": d["role"] or ""}


def _soldiers(install: Path, pack, args, game=None) -> tuple[int, int, int]:
    """Writes the soldiers into the pack: (written, unchanged, failed)."""
    people = _people(install, getattr(args, "textures", True), game)
    if people is None:
        return 0, 0, 0
    return write_soldiers(people, pack, args)


def write_soldiers(people, pack, args) -> tuple[int, int, int]:
    done = same = failed = 0
    found = [d for d in people.describe()
             if not args.only or any(o.lower() in f"{d['id']} {d['name']}".lower() for o in args.only)]
    print(f"{pack.index['game']}: {len(found)} soldiers", flush=True)
    for d in found:
        fp = people.fingerprint(d)
        if not args.force and pack.fresh(d["id"], fp):
            same += 1
            continue
        try:
            levels, block, materials, notes = people.build(d)
            extra = {"name": d["name"], "names": d["names"], "type": f"soldier {d['role'] or ''}".strip(),
                     "side": d["side"], "role": d["role"], "faction": d["faction"], "nation": d["faction"],
                     "weapon": d.get("weapon", ""), "notes": notes[:4]}
            if block:
                extra.update(rig=block, pose=block["pose"])
            e = pack.add(d["id"], levels, "person", "soldier", fingerprint=fp, extra=extra, materials=materials)
            done += 1
            print(f"  {d['id']}: {d['name']}, {e['tris']} tris, {e['height']} m{'' if block else ', NO RIG'}", flush=True)
        except Exception as exc:  # noqa: BLE001 - one soldier never stops the rest
            failed += 1
            print(f"  {d['id']}: FAILED {exc}", flush=True)
        if done and done % 20 == 0:
            pack.save()
    return done, same, failed


def _models6(install: Path, folder: str, root: Path, args) -> int:
    from .frostbitegear import build, describe, fingerprint
    from .modelpack import Pack

    t0 = time.time()
    cat, found = _bf6(install)
    pack = Pack(root / "model-packs" / folder, folder, _game_build(install), f"{SOURCE} {__version__}")
    done = same = failed = 0
    if getattr(args, "soldiers", False):
        found = {}
    print(f"{folder}: {len(found)} vehicles", flush=True)
    looks = None
    if found and getattr(args, "textures", True):
        from .frostbitegear import VehicleLooks

        looks = VehicleLooks(cat)
    for vid, mesh in found.items():
        if args.only and not any(o.lower() in vid.lower() for o in args.only):
            continue
        d = describe(vid, mesh)
        fp = fingerprint(cat, mesh)
        if not args.force and pack.fresh(vid, fp):
            same += 1
            continue
        try:
            lk = looks.for_unit(mesh) if looks is not None else None
            levels, pivots, notes = build(cat, mesh, d["domain"], d["class"], looks=lk)
            e = pack.add(vid, levels, d["domain"], d["class"], key=d["key"], pivots=pivots, fingerprint=fp,
                         extra={"name": d["name"], "nation": d["nation"], "mesh": mesh, "notes": notes},
                         materials=lk.items if lk is not None else None,
                         variants=lk.variants if lk is not None else None)
            done += 1
            print(f"  {vid}: {e['parts']} {e['tris']} tris, {e['length']} x {e['width']} x {e['height']} m{_looked(lk)}",
                  flush=True)
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  {vid}: FAILED {exc}", flush=True)
    a, b, c = _soldiers(install, pack, args)
    done, same, failed = done + a, same + b, failed + c
    pack.save()
    print(f"{folder}: {done} written, {same} unchanged, {failed} failed; {pack.bytes / 1e6:.1f} MB; "
          f"{time.time() - t0:.0f} s -> {pack.index_path}")
    return failed
