"""
A local model pack and catalogue in 3DHeat's formats, shared by the `models` and `catalog` commands.

Model pack: a folder with `model-pack.json` (`{format: "3dheat-model-pack", version: 1, game, gameBuild, source,
units: {<unit id>: {file, name, names, displayName, kind, type, domain, key, aliases, parts, box, pivots, length,
width, height, tris, sourceLods}}}`; `name` is the real vehicle's name, the same in every game's pack) and one
`.glb` per unit. A unit's file has a root node `unit` (extras: the index entry) with children `lod0`, `lod1`,
`lod2` (full, coarse, far; extras {triangles, sourceLod, simplified}), each holding one mesh node per part: `hull`,
`aerial` (antennas), `gear` (wheels and tracks), `turret` (extras {joint: "yaw", pivot}), `gun` (extras {joint:
"pitch", pivot, parent}) and `rotor` (extras {joint: "spin", spin: "rotor", pivot, axis, diameter}); a hull, aerial or
gear part over `VERT_CAP` vertices is split into `hull`, `hull.2`, ... (the viewer packs a part in 16 bits). An
optional child `dm` holds one node per hit region, `dm:<name>`, extras {part, group}. Positions are float32 metres in
the viewer's figure frame (x forward, y up, z right) about the unit's own origin.

The levels are the game's own: full = the mesh's finest level of detail whole (never simplified), coarse = its next
level, far = the coarsest level after that with `FAR_MIN` to `FAR_MAX` triangles (`lod_chain`). Only a mesh without
such a level gets one simplified (`lods_of`).

Catalogue: `catalog.json` (`{format: "3dheat-catalog", version: 1, game, gameBuild, source, items: [{id, kind,
name, class, nation, key, model, numbers}]}`). `key` is the real-world name of the vehicle or weapon (like
"T-72B3"), which lets one game's unit be drawn with another game's model of the same real vehicle.

Everything written here stays on this machine: the files are made from the user's own installation.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path

import numpy as np

PACK_FORMAT = "3dheat-model-pack"
CATALOG_FORMAT = "3dheat-catalog"
PARTS = ("hull", "aerial", "gear", "turret", "gun", "rotor")
#: Triangles of a simplified coarse level, by domain: only for a mesh the game gives no lower level of.
BUDGET = {"person": 2000, "ground": 2600, "air": 3000, "heli": 3000, "sea": 6000, "item": 800}
#: The viewer packs a part's positions in 16 bits and its indices in u16: a part holds at most this many vertices.
VERT_CAP = 65000
#: The far level: the game's coarsest level after the coarse one with `FAR_MIN` to `FAR_MAX` triangles over the whole
#: unit; without one, a level simplified part by part to about `FAR_MAX` (never below `FAR_MIN`).
FAR_MIN = 600
FAR_MAX = 8000
#: Parts that do not move: one over `VERT_CAP` is split in chunks (`hull`, `hull.2`, ...), drawn alike by the viewer.
STATIC = ("hull", "aerial", "gear")


def norm_key(s: str) -> str:
    """A real-vehicle key as compared across games: lower case, letters and digits only ("T-72B3" -> "t72b3")."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def weld(v: np.ndarray, f: np.ndarray, step: float = 1e-4) -> tuple[np.ndarray, np.ndarray]:
    """Joins vertices closer than `step`, drops degenerate triangles and unused vertices."""
    v = np.asarray(v, np.float64)
    f = np.asarray(f, np.int64).reshape(-1, 3)
    if not len(f):
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64)
    q = np.round(v / step).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    f2 = inv.reshape(-1)[f]
    ok = (f2[:, 0] != f2[:, 1]) & (f2[:, 1] != f2[:, 2]) & (f2[:, 0] != f2[:, 2])
    f2 = f2[ok]
    used, inv2 = np.unique(f2, return_inverse=True)
    return v[first][used].astype(np.float32), inv2.reshape(-1, 3)


def merge(items: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    vs, fs, at = [], [], 0
    for v, f in items:
        if not len(f):
            continue
        vs.append(np.asarray(v, np.float64))
        fs.append(np.asarray(f, np.int64).reshape(-1, 3) + at)
        at += len(v)
    if not vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    return np.concatenate(vs), np.concatenate(fs)


def tris(parts: dict) -> int:
    return sum(len(f) for _, f in parts.values())


#: A connected piece of at most this many triangles (a strut, a wire, a rung) is kept whole when a part is simplified:
#: quadric simplification folds thin pieces away, and they are what a silhouette at a distance is made of.
KEEP_PIECE = 24


def pieces(f: np.ndarray, n: int) -> np.ndarray:
    """The connected piece of each of `n` vertices (sharing a triangle), as labels 0..k-1."""
    parent = np.arange(n)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in np.unique(np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]]]), 1), axis=0).tolist():
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    roots = np.array([find(x) for x in range(n)])
    return np.unique(roots, return_inverse=True)[1]


def _decimate(fs, v: np.ndarray, f: np.ndarray, want: int) -> tuple[np.ndarray, np.ndarray]:
    """One part to about `want` triangles: small connected pieces (`KEEP_PIECE`) whole, the others simplified each by
    the same share."""
    v = np.asarray(v, np.float64)
    f = np.asarray(f, np.int64).reshape(-1, 3)
    lab = pieces(f, len(v))[f[:, 0]]
    sizes = np.bincount(lab)
    small = sizes[lab] <= KEEP_PIECE
    big_total = int((~small).sum())
    if not big_total:
        return v, f
    ratio = min(1.0, max(0.1, (want - int(small.sum())) / big_total))
    out = [(v, f[small])]
    for k in np.flatnonzero(sizes > KEEP_PIECE):
        fk = f[lab == k]
        used = np.unique(fk)
        vk, fk = v[used], np.searchsorted(used, fk)
        target = max(4, int(round(len(fk) * ratio)))
        if target >= len(fk):
            out.append((vk, fk))
            continue
        try:
            v2, f2 = fs.simplify(vk, fk, target_reduction=1 - target / len(fk), agg=5)
        except Exception:  # noqa: BLE001
            v2, f2 = vk, fk
        if not len(f2):
            v2, f2 = vk, fk
        lo, hi = vk.min(0), vk.max(0)
        pad = 0.01 * float((hi - lo).max()) + 1e-3
        bad = ~((v2 >= lo - pad) & (v2 <= hi + pad)).all(1)
        if bad.any():
            f2 = f2[~bad[f2].any(1)]
        out.append((v2, f2))
    return merge(out)


def simplify(parts: dict, budget: int) -> dict:
    """Quadric simplification of the parts to `budget` triangles in all, part by part (each keeps its name, so the
    joints stay); the gun and rotor keep more of theirs, and small pieces stay whole (`_decimate`)."""
    total = tris(parts)
    if total <= budget:
        return parts
    try:
        import fast_simplification
    except ImportError:  # without the simplifier the parts stay whole
        return parts

    weight = {"gun": 3.0, "turret": 1.5, "rotor": 2.0}
    ratio = budget / total
    keep = {n: min(len(f), int(len(f) * min(1.0, ratio * weight[n]))) for n, (_, f) in parts.items() if n in weight}
    rest = sum(len(f) for n, (_, f) in parts.items() if n not in weight)
    rest_ratio = max(0.02, (budget - sum(keep.values())) / rest) if rest else 1.0
    out = {}
    for name, (v, f) in parts.items():
        want = max(12, keep.get(name, int(len(f) * rest_ratio)))
        if len(f) <= want:
            out[name] = (v, f)
            continue
        v2, f2 = _decimate(fast_simplification, v, f, want)
        out[name] = weld(v2, f2, 1e-5) if len(f2) else (v, f)
    return out


def lod_chain(counts: list[int]) -> list[int]:
    """The game's levels used as full, coarse and far, by their triangles: the finest (level 0), the next level with
    fewer triangles, then the coarsest level after that with `FAR_MIN` to `FAR_MAX` triangles. Without such a level
    the chain has no far entry (`lods_of` simplifies one)."""
    if not counts:
        return []
    chain = [0]
    rest = [i for i in range(1, len(counts)) if 0 < counts[i] < counts[0]]
    if rest:
        chain.append(rest[0])
        far = [i for i in rest[1:] if FAR_MIN <= counts[i] <= FAR_MAX]
        if far:
            chain.append(min(far, key=lambda i: (counts[i], -i)))
    return chain


def far_target(triangles: int) -> int:
    """The triangles a simplified far level aims at, from a source of `triangles`: about `FAR_MAX`, or half a smaller
    source, never below `FAR_MIN`."""
    return FAR_MAX if triangles > FAR_MAX else max(FAR_MIN, triangles // 2)


def _chunks(v: np.ndarray, f: np.ndarray, cap: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """A mesh cut by its faces, in order, into pieces of at most `cap` vertices each (every triangle kept whole)."""
    out = []
    k = 0
    while k < len(f):
        j = min(len(f), k + int(cap * 1.8))
        used = np.unique(f[k:j])
        while len(used) > cap and j - k > 1:
            j = k + max(1, int((j - k) * 0.85))
            used = np.unique(f[k:j])
        out.append((v[used], np.searchsorted(used, f[k:j]).astype(np.int64).reshape(-1, 3)))
        k = j
    return out


def fit_parts(parts: dict, cap: int = VERT_CAP) -> tuple[dict, bool]:
    """Every part under `cap` vertices: a static part (hull, aerial, gear) over it is split in chunks (`hull`,
    `hull.2`, ...), a jointed one (turret, gun, rotor) simplified just enough. Returns the parts and whether anything
    was simplified."""
    out: dict = {}
    cut = False
    for name, (v, f) in parts.items():
        if len(v) <= cap:
            out[name] = (v, f)
            continue
        base = name.split(".")[0]
        if base in STATIC:
            for k, piece in enumerate(_chunks(v, f, cap)):
                nm = name if k == 0 else f"{base}.{k + 1}"
                while k and (nm in parts or nm in out):
                    nm = f"{nm}_{k + 1}"
                out[nm] = piece
            continue
        cur = (v, f)
        for _ in range(4):
            if len(cur[0]) <= cap:
                break
            nxt = simplify({name: cur}, int(len(cur[1]) * cap / len(cur[0]) * 0.9))[name]
            if len(nxt[0]) >= len(cur[0]):
                break
            cur, cut = nxt, True
        v2, f2 = cur
        step = float(np.linalg.norm(v2.max(0) - v2.min(0))) / 4096 if len(v2) else 1.0
        while len(v2) > cap:
            # Last resort: corners snapped to a grid, finer first.
            v2, f2 = weld(v2, f2, step)
            step *= 2
            cut = True
        out[name] = (v2, f2)
    return out, cut


def lods_of(levels: list[tuple[int, dict]], domain: str) -> list[tuple[int, dict, bool]]:
    """The full, coarse and far levels as (the game's level, parts, simplified) from the game's own levels
    [(level index, parts)] (`lod_chain`). A model with one level gets a coarse level simplified from it (`BUDGET`); a
    far level the game has none for is simplified part by part (`far_target`) from its smallest level over
    `FAR_MAX` after the coarse one, else from the coarse one."""
    levels = [(i, p) for i, p in levels if tris(p)]
    if not levels:
        return []
    counts = [tris(p) for _i, p in levels]
    chain = lod_chain(counts)
    out = [(levels[k][0], levels[k][1], False) for k in chain]
    if len(out) == 1:
        src, last, _s = out[0]
        lod = simplify(last, min(BUDGET.get(domain, BUDGET["ground"]), max(12, tris(last) // 3)))
        out.append((src, lod, tris(lod) < tris(last)))
    if len(out) == 2:
        after = [k for k in range(chain[1] + 1, len(levels)) if counts[k] > FAR_MAX] if len(chain) > 1 else []
        if after:
            k = min(after, key=lambda k: counts[k])
            src, base = levels[k]
        else:
            src, base = out[1][0], out[1][1]
        lod = simplify(base, far_target(tris(base)))
        out.append((src, lod, tris(lod) < tris(base)))
    return out


def part_rank(name: str) -> tuple[int, int, str]:
    """The order parts are written in: unnumbered first, then by number; within a number in `PARTS` order."""
    base, _, k = name.partition(".")
    return (int(k) if k.isdigit() else 0, PARTS.index(base) if base in PARTS else 9, name)


class _Bin:
    def __init__(self):
        self.chunks: list[bytes] = []
        self.size = 0
        self.views: list[dict] = []
        self.accessors: list[dict] = []

    def add(self, data: bytes, target: int) -> int:
        pad = (-self.size) % 4
        if pad:
            self.chunks.append(b"\0" * pad)
            self.size += pad
        self.views.append({"buffer": 0, "byteOffset": self.size, "byteLength": len(data), "target": target})
        self.chunks.append(data)
        self.size += len(data)
        return len(self.views) - 1

    def mesh(self, v: np.ndarray, f: np.ndarray) -> dict:
        v = np.ascontiguousarray(v, np.float32)
        pv = self.add(v.tobytes(), 34962)
        self.accessors.append({"bufferView": pv, "componentType": 5126, "count": len(v), "type": "VEC3",
                               "min": v.min(0).tolist(), "max": v.max(0).tolist()})
        pa = len(self.accessors) - 1
        idx = np.ascontiguousarray(np.asarray(f).reshape(-1), np.uint16 if len(v) < 65536 else np.uint32)
        iv = self.add(idx.tobytes(), 34963)
        self.accessors.append({"bufferView": iv, "componentType": 5123 if idx.dtype == np.uint16 else 5125,
                               "count": len(idx), "type": "SCALAR"})
        return {"primitives": [{"attributes": {"POSITION": pa}, "indices": len(self.accessors) - 1, "mode": 4}]}


def joints_of(pivots: dict, full: dict) -> dict:
    """The joint extras of the parts: the turret turns about its pivot, the gun rises on it, the rotor spins about
    the vertical through its hub."""
    out = {}
    if "turret" in pivots:
        out["turret"] = {"joint": "yaw", "pivot": pivots["turret"]}
    if "gun" in pivots:
        out["gun"] = {"joint": "pitch", "pivot": pivots["gun"], "parent": "turret" if "turret" in pivots else None}
    if "rotor" in pivots:
        ex = {"joint": "spin", "spin": "rotor", "pivot": pivots["rotor"], "axis": [0.0, 1.0, 0.0]}
        if "rotor" in full and len(full["rotor"][0]):
            d = np.asarray(full["rotor"][0], np.float64) - np.asarray(pivots["rotor"], np.float64)
            ex["diameter"] = round(2 * float(np.hypot(d[:, 0], d[:, 2]).max()), 3)
        out["rotor"] = ex
    return out


def write_unit_glb(path: Path, lods: list[dict], pivots: dict, meta: dict, asset_extras: dict,
                   dm: list | None = None, sources: list[tuple[int, bool]] | None = None) -> int:
    """Writes one unit; `dm` is a list of (name, verts, faces, extras), `sources` each level's (game level,
    simplified). Returns the file's size."""
    joints = joints_of(pivots, lods[0] if lods else {})
    b = _Bin()
    meshes: list[dict] = []
    nodes: list[dict] = [{"name": "unit", "children": [], "extras": meta}]

    def node(name: str, parent: int, v=None, f=None, extras=None) -> int:
        n: dict = {"name": name}
        if v is not None and len(f):
            meshes.append(b.mesh(v, f))
            n["mesh"] = len(meshes) - 1
        if extras:
            n["extras"] = extras
        nodes.append(n)
        nodes[parent].setdefault("children", []).append(len(nodes) - 1)
        return len(nodes) - 1

    for k, lod in enumerate(lods):
        src, simplified = (sources[k] if sources and k < len(sources) else (k, False))
        li = node(f"lod{k}", 0, extras={"triangles": tris(lod), "sourceLod": src, "simplified": simplified})
        for part in sorted(lod, key=part_rank):
            if not len(lod[part][1]):
                continue
            v, f = lod[part]
            node(part, li, v, f, joints.get(part))
    if dm:
        di = node("dm", 0)
        for name, v, f, ex in dm:
            node(f"dm:{name}", di, v, f, ex)
    gltf = {
        "asset": {"version": "2.0", "generator": asset_extras.get("source", ""), "extras": asset_extras},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": meshes,
        "buffers": [{"byteLength": b.size}], "bufferViews": b.views, "accessors": b.accessors,
    }
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binb = b"".join(b.chunks)
    binb += b"\0" * ((-len(binb)) % 4)
    total = 12 + 8 + len(js) + 8 + len(binb)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".glb.part")
    with tmp.open("wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        fh.write(struct.pack("<II", len(binb), 0x004E4942) + binb)
    tmp.replace(path)
    return total


def write_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.part")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


class Pack:
    """A model pack folder: its index, kept up to date as units are written."""

    def __init__(self, folder: Path, game: str, game_build: str, source: str):
        self.folder = Path(folder)
        self.index_path = self.folder / "model-pack.json"
        self.index = {"format": PACK_FORMAT, "version": 1, "game": game, "gameBuild": game_build, "source": source,
                      "units": {}}
        if self.index_path.is_file():
            try:
                old = json.loads(self.index_path.read_text(encoding="utf-8"))
                if old.get("format") == PACK_FORMAT and old.get("game") == game:
                    self.index["units"] = old.get("units", {})
            except (OSError, ValueError):
                pass
        self.index.update({"gameBuild": game_build, "source": source})
        self.bytes = 0

    def fresh(self, unit: str, fingerprint: str) -> bool:
        e = self.index["units"].get(unit)
        return bool(e and e.get("fingerprint") == fingerprint and e.get("source") == self.index["source"]
                    and (self.folder / e["file"]).is_file())

    def add(self, unit: str, levels, domain: str, kind: str, key: str = "", pivots: dict | None = None,
            aliases: list | None = None, dm: list | None = None, fingerprint: str = "", extra: dict | None = None,
            anchor: str | None = None) -> dict:
        """Writes the unit from the game's levels of detail: `levels` is [(level index, {part: (verts, faces)})] in
        the figure frame, finest first (or one part set: the finest only). The full level is the finest whole;
        coarse and far are the game's own (`lods_of`); a part over `VERT_CAP` vertices is split (`fit_parts`)."""
        pivots = pivots or {}
        if isinstance(levels, dict):
            levels = [(0, levels)]
        welded = []
        for li, parts in levels:
            parts = {p: weld(*parts[p]) for p in parts if len(parts[p][1])}
            welded.append((li, {p: x for p, x in parts.items() if len(x[1])}))
        chosen = lods_of(welded, domain)
        if not chosen:
            raise ValueError("no geometry")
        lods, sources = [], []
        for src, parts, simplified in chosen:
            fitted, cut = fit_parts(parts)
            lods.append(fitted)
            sources.append((src, simplified or cut))
        allv = np.concatenate([v for v, _ in lods[0].values()])
        lo, hi = allv.min(0), allv.max(0)
        fname = re.sub(r"[^a-z0-9_.-]", "_", unit.lower()) + ".glb"
        meta = {
            "kind": kind, "domain": domain, "key": key,
            "anchor": anchor or ("centre" if domain in ("air",) else "ground"),
            "box": [round(float(x), 4) for x in (*lo, *hi)], "pivots": pivots,
            "length": round(float(hi[0] - lo[0]), 3), "width": round(float(hi[2] - lo[2]), 3),
            "height": round(float(hi[1] - lo[1]), 3),
            "parts": sorted(lods[0], key=part_rank), "tris": [tris(x) for x in lods], "dm": len(dm or []),
            "sourceLods": [src for src, _s in sources],
        }
        if extra:
            meta.update(extra)
        size = write_unit_glb(self.folder / fname, lods, pivots, {"unit": unit, **meta},
                              {"source": self.index["source"], "version": 1, "game": self.index["game"],
                               "gameBuild": self.index["gameBuild"], "unit": unit, "scale": 1}, dm, sources)
        self.bytes += size
        entry = {**meta, "file": fname, "aliases": sorted(set(aliases or [])), "fingerprint": fingerprint,
                 "gameBuild": self.index["gameBuild"], "source": self.index["source"],
                 "sha256": hashlib.sha256((self.folder / fname).read_bytes()).hexdigest()}
        # `name` is the real vehicle's name (what other games' units are matched on), `names` further names,
        # `type` the class word the viewer picks a stand-in figure by.
        display = entry.get("name") or ""
        entry["displayName"] = display
        entry["name"] = key or display
        entry["names"] = [display] if display and display != entry["name"] else []
        entry["type"] = kind + (" helicopter" if kind.startswith("heli") else "")
        self.index["units"][unit] = entry
        return entry

    def save(self) -> None:
        write_json(self.index_path, self.index)


def write_catalog(path: Path, game: str, game_build: str, source: str, items: list[dict]) -> None:
    write_json(path, {"format": CATALOG_FORMAT, "version": 1, "game": game, "gameBuild": game_build,
                      "source": source, "items": sorted(items, key=lambda i: (i.get("kind", ""), i["id"]))})


def levels_dir(given: str | None = None) -> Path | None:
    import os

    lv = given or os.environ.get("HEAT3D_LEVELS")
    return Path(lv) if lv else None
