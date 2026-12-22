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

Materials (unit file version 2, `asset.extras.version`; `textured` in the index): a part's mesh holds one primitive
per material, the one with most triangles first, each with its own vertices: POSITION, TEXCOORD_0 where the material
has a colour map (v 0 at the top of the image, a repeating sampler), COLOR_0 (unsigned bytes: the material's colour,
the map's average with its paint, so a draw without textures has the right colours) and the material:
`baseColorTexture` (an embedded JPEG, or PNG where its alpha cuts the surface out: `alphaMode` MASK, cutoff 0.5,
both sides), BLEND for glass, `extras.kind` paint, glass, light, track or decal. Images are shared by every level of
detail, at most 1,024 pixels a side, smaller where a unit's would pass about 3 MB.

Version 3: on the finest level a material may add `normalTexture` (tangent space, +y up, JPEG) and
`metallicRoughnessTexture` (green roughness, blue metal; factors 1), at most 512 pixels a side and about 2 MB a
unit; the coarse and far levels draw a twin of it without them (constant roughness/metal factors). A unit with other
looks than its default (a faction's paint, a climate's) carries them as glTF's `KHR_materials_variants` (in
`extensionsUsed`, not required): the variants at the root (`extras`: default, label, faction, team, env, source),
the default first and drawn by `primitive.material`; a primitive whose paint changes maps each variant to its
material. The index entry lists the variants (`variants`).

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
#: The unit file's own version (`asset.extras.version`): 2 since the parts carry their materials and textures, 3 since
#: they carry normal and roughness/metal maps, baked camouflage and paint schemes, and variants.
UNIT_VERSION = 3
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
    return sum(len(g[1]) for g in parts.values())


# ---------------------------------------------------------------------------
# Parts with materials
#
# A part is (verts, faces) or, with materials, (verts, faces, uvs, mats): the texture coordinates of each vertex
# ((n, 2) float, or None) and the material of each triangle ((m,) int, an index into the unit's material list).
# Every helper below keeps the form it is given.


def geo(g) -> tuple:
    """A part as (verts, faces, uvs or None, mats or None)."""
    return (g[0], g[1], g[2] if len(g) > 2 else None, g[3] if len(g) > 3 else None)


def _form(v, f, uv, mat):
    return (v, f) if uv is None and mat is None else (v, f, uv, mat)


def weld_geo(g, step: float = 1e-4, uv_step: float = 1e-5) -> tuple:
    """`weld` for a part with materials: vertices are joined only where their texture coordinates agree too, so a
    texture's seams stay."""
    v, f, uv, mat = geo(g)
    if uv is None and mat is None:
        return weld(v, f, step)
    v = np.asarray(v, np.float64)
    f = np.asarray(f, np.int64).reshape(-1, 3)
    mat = np.zeros(len(f), np.int64) if mat is None else np.asarray(mat, np.int64)
    if not len(f):
        return (np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64), np.zeros((0, 2), np.float32),
                np.zeros(0, np.int64))
    q = np.round(v / step).astype(np.int64)
    if uv is not None:
        q = np.concatenate([q, np.round(np.asarray(uv, np.float64) / uv_step).astype(np.int64)], 1)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    f2 = inv.reshape(-1)[f]
    ok = (f2[:, 0] != f2[:, 1]) & (f2[:, 1] != f2[:, 2]) & (f2[:, 0] != f2[:, 2])
    f2, mat = f2[ok], mat[ok]
    used, inv2 = np.unique(f2, return_inverse=True)
    uv2 = None if uv is None else np.asarray(uv, np.float32)[first][used]
    return v[first][used].astype(np.float32), inv2.reshape(-1, 3), uv2, mat


def merge_geo(items: list) -> tuple:
    """`merge` for parts that may carry materials: where any does, the result does (texture coordinates 0 and
    material -1 for those without)."""
    if all(len(g) == 2 for g in items):
        return merge(items)
    vs, fs, uvs, mats, at = [], [], [], [], 0
    for g in items:
        v, f, uv, mat = geo(g)
        f = np.asarray(f, np.int64).reshape(-1, 3)
        if not len(f):
            continue
        vs.append(np.asarray(v, np.float64))
        fs.append(f + at)
        uvs.append(np.zeros((len(v), 2), np.float32) if uv is None else np.asarray(uv, np.float32))
        mats.append(np.full(len(f), -1, np.int64) if mat is None else np.asarray(mat, np.int64))
        at += len(v)
    if not vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros((0, 2), np.float32), np.zeros(0, np.int64)
    return np.concatenate(vs), np.concatenate(fs), np.concatenate(uvs), np.concatenate(mats)


def nearest_uv(src_v: np.ndarray, src_uv: np.ndarray, v: np.ndarray, block: int = 256) -> np.ndarray:
    """Each of `v`'s texture coordinates: those of its nearest vertex in `src_v` (a simplified level keeps the
    texture of the surface it was made from)."""
    src_v = np.asarray(src_v, np.float32)
    out = np.zeros((len(v), 2), np.float32)
    v = np.asarray(v, np.float32)
    s2 = (src_v * src_v).sum(1)
    for k in range(0, len(v), block):
        q = v[k : k + block]
        d = s2[None, :] - 2.0 * q @ src_v.T
        out[k : k + block] = src_uv[np.argmin(d, 1)]
    return out


def _decimate_geo(fs, g, want: int) -> tuple:
    """`_decimate` material by material: each material's triangles simplified by the same share, their texture
    coordinates taken from the nearest vertex of the same material."""
    v, f, uv, mat = geo(g)
    if uv is None and mat is None:
        return _decimate(fs, v, f, want)
    f = np.asarray(f, np.int64).reshape(-1, 3)
    mat = np.zeros(len(f), np.int64) if mat is None else np.asarray(mat, np.int64)
    out = []
    for m in np.unique(mat):
        fm = f[mat == m]
        used = np.unique(fm)
        vm, fm = np.asarray(v, np.float64)[used], np.searchsorted(used, fm)
        wm = max(4, int(round(want * len(fm) / max(1, len(f)))))
        v2, f2 = _decimate(fs, vm, fm, wm) if wm < len(fm) else (vm, fm)
        if uv is not None:
            uvm = np.asarray(uv, np.float32)[used]
            uv2 = uvm if v2 is vm else nearest_uv(vm, uvm, v2)
        else:
            uv2 = None
        out.append((v2, f2, uv2, np.full(len(f2), m, np.int64)))
    return merge_geo(out)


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
    keep = {n: min(len(g[1]), int(len(g[1]) * min(1.0, ratio * weight[n]))) for n, g in parts.items() if n in weight}
    rest = sum(len(g[1]) for n, g in parts.items() if n not in weight)
    rest_ratio = max(0.02, (budget - sum(keep.values())) / rest) if rest else 1.0
    out = {}
    for name, g in parts.items():
        f = g[1]
        want = max(12, keep.get(name, int(len(f) * rest_ratio)))
        if len(f) <= want:
            out[name] = g
            continue
        g2 = _decimate_geo(fast_simplification, g, want)
        out[name] = weld_geo(g2, 1e-5) if len(g2[1]) else g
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


def _chunks(v: np.ndarray, f: np.ndarray, cap: int, uv=None, mat=None) -> list[tuple]:
    """A mesh cut by its faces, in order, into pieces of at most `cap` vertices each (every triangle kept whole)."""
    out = []
    k = 0
    while k < len(f):
        j = min(len(f), k + int(cap * 1.8))
        used = np.unique(f[k:j])
        while len(used) > cap and j - k > 1:
            j = k + max(1, int((j - k) * 0.85))
            used = np.unique(f[k:j])
        out.append(_form(v[used], np.searchsorted(used, f[k:j]).astype(np.int64).reshape(-1, 3),
                         None if uv is None else uv[used], None if mat is None else mat[k:j]))
        k = j
    return out


def fit_parts(parts: dict, cap: int = VERT_CAP) -> tuple[dict, bool]:
    """Every part under `cap` vertices: a static part (hull, aerial, gear) over it is split in chunks (`hull`,
    `hull.2`, ...), a jointed one (turret, gun, rotor) simplified just enough. Returns the parts and whether anything
    was simplified."""
    out: dict = {}
    cut = False
    for name, g in parts.items():
        v, f, uv, mat = geo(g)
        if len(v) <= cap:
            out[name] = g
            continue
        base = name.split(".")[0]
        if base in STATIC:
            for k, piece in enumerate(_chunks(v, f, cap, uv, mat)):
                nm = name if k == 0 else f"{base}.{k + 1}"
                while k and (nm in parts or nm in out):
                    nm = f"{nm}_{k + 1}"
                out[nm] = piece
            continue
        cur = g
        for _ in range(4):
            if len(cur[0]) <= cap:
                break
            nxt = simplify({name: cur}, int(len(cur[1]) * cap / len(cur[0]) * 0.9))[name]
            if len(nxt[0]) >= len(cur[0]):
                break
            cur, cut = nxt, True
        v2 = cur[0]
        step = float(np.linalg.norm(v2.max(0) - v2.min(0))) / 4096 if len(v2) else 1.0
        while len(cur[0]) > cap:
            # Last resort: corners snapped to a grid, finer first.
            cur = weld_geo(cur, step, uv_step=1.0)
            step *= 2
            cut = True
        out[name] = cur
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
        view = {"buffer": 0, "byteOffset": self.size, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        self.views.append(view)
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

    def mesh_geo(self, g, colours: list, fallback: int, lod: int = 0) -> dict:
        """A part with materials: one primitive per material, the one with most triangles first (a reader that takes
        only the first primitive still gets the body), each with its own vertices: POSITION, TEXCOORD_0 where the
        material has a texture, COLOR_0 (the material's colour, unsigned bytes) and the material. `colours` is each
        material's (sRGB RGBA bytes, textured, its glTF material on the finest level and on the others, the variant
        mappings on each - see `material_table`); triangles of material -1 take `fallback`."""
        v, f, uv, mat = geo(g)
        v = np.asarray(v, np.float32)
        f = np.asarray(f, np.int64).reshape(-1, 3)
        mat = np.where(np.asarray(mat, np.int64) < 0, fallback, mat) if mat is not None else np.full(len(f), fallback)
        ids, counts = np.unique(mat, return_counts=True)
        prims = []
        for m in ids[np.argsort(-counts, kind="stable")]:
            fm = f[mat == m]
            used = np.unique(fm)
            fm = np.searchsorted(used, fm)
            vm = np.ascontiguousarray(v[used])
            pv = self.add(vm.tobytes(), 34962)
            self.accessors.append({"bufferView": pv, "componentType": 5126, "count": len(vm), "type": "VEC3",
                                   "min": vm.min(0).tolist(), "max": vm.max(0).tolist()})
            attrs = {"POSITION": len(self.accessors) - 1}
            rgba, textured, gl, mappings = colours[int(m)]
            if textured and uv is not None:
                um = np.ascontiguousarray(np.asarray(uv, np.float32)[used])
                self.accessors.append({"bufferView": self.add(um.tobytes(), 34962), "componentType": 5126,
                                       "count": len(um), "type": "VEC2"})
                attrs["TEXCOORD_0"] = len(self.accessors) - 1
            cm = np.ascontiguousarray(np.tile(np.asarray(rgba, np.uint8), (len(vm), 1)))
            self.accessors.append({"bufferView": self.add(cm.tobytes(), 34962), "componentType": 5121,
                                   "normalized": True, "count": len(cm), "type": "VEC4"})
            attrs["COLOR_0"] = len(self.accessors) - 1
            idx = np.ascontiguousarray(fm.reshape(-1), np.uint16 if len(vm) < 65536 else np.uint32)
            self.accessors.append({"bufferView": self.add(idx.tobytes(), 34963),
                                   "componentType": 5123 if idx.dtype == np.uint16 else 5125, "count": len(idx),
                                   "type": "SCALAR"})
            far = 1 if lod else 0
            prim = {"attributes": attrs, "indices": len(self.accessors) - 1, "mode": 4, "material": gl[far]}
            if mappings[far]:
                prim["extensions"] = {"KHR_materials_variants": {"mappings": mappings[far]}}
            prims.append(prim)
        return {"primitives": prims}


#: Images in a unit file: the longest side of each, and the bytes of all of them aimed at - colour maps, normal and
#: roughness/metal maps (the finest level only), and each further variant's own colour maps.
IMAGE_SIDE = 1024
IMAGE_BUDGET = 3_000_000
DETAIL_SIDE = 512
DETAIL_BUDGET = 2_000_000
VARIANT_BUDGET = 3_000_000
#: The colour of a surface whose material says nothing (sRGB).
NEUTRAL = (0.45, 0.45, 0.43)


def _encode(image: np.ndarray, alpha: bool, side: int, quality: int = 85) -> tuple[bytes, str]:
    import io

    from PIL import Image

    from .looks import resize_bands

    im = Image.fromarray(np.ascontiguousarray(image[..., :4] if alpha else image[..., :3], np.uint8))
    if max(im.size) > side:
        k = side / max(im.size)
        im = resize_bands(im, (max(1, round(im.size[0] * k)), max(1, round(im.size[1] * k))), Image.LANCZOS)
    out = io.BytesIO()
    if alpha:
        im.convert("RGBA").save(out, format="PNG", optimize=True)
        return out.getvalue(), "image/png"
    im.convert("RGB").save(out, format="JPEG", quality=quality)
    return out.getvalue(), "image/jpeg"


def _blobs(materials: list[dict], field: str, side: int, budget: int, quality: int = 85) -> dict:
    """The encoded images of one kind (`image`, `normal`, `mr`) of `materials`, by key: at most `side` a side,
    halved until all of them fit `budget` (or 128 pixels)."""
    while True:
        blobs: dict[str, tuple[bytes, str]] = {}
        for m in materials:
            im = m.get(field)
            if im is None:
                continue
            key = m.get(f"{field}_key" if field != "image" else "image_key") or f"{field} {id(im)}"
            if key not in blobs:
                alpha = field == "image" and m.get("alpha") == "MASK" and im.ndim == 3 and im.shape[2] == 4
                blobs[key] = _encode(im, alpha, side, quality)
        if sum(len(x[0]) for x in blobs.values()) <= budget or side <= 128:
            return blobs
        side //= 2


def material_table(materials: list[dict], b: _Bin, variants: list[dict] | None = None) -> tuple[dict, list, list]:
    """The glTF materials, textures, images and sampler of a unit's `materials` (see `Pack.add`), images embedded in
    `b`; each material's (COLOR_0 bytes, textured, (glTF material on the finest level, on the others), (variant
    mappings on the finest level, on the others)) for `_Bin.mesh_geo`; and the variants for the root's
    `KHR_materials_variants`. Images are shared by key: colour maps at most `IMAGE_SIDE` a side (smaller where they
    would pass `IMAGE_BUDGET`), normal and roughness/metal maps at most `DETAIL_SIDE` (`DETAIL_BUDGET`); a material
    with such maps has a twin without them for the coarse and far levels. A variant's own colour maps fit
    `VARIANT_BUDGET`."""
    variants = [v for v in (variants or []) if v.get("materials") or v.get("extras", {}).get("default")]
    if len(variants) < 2:
        variants = []
    extra = [m for v in variants for m in v["materials"].values()]
    blobs = _blobs(materials, "image", IMAGE_SIDE, IMAGE_BUDGET)
    for v in variants:
        own = [m for m in v["materials"].values() if (m.get("image_key") or "") not in blobs]
        blobs.update(_blobs(own, "image", IMAGE_SIDE, VARIANT_BUDGET))
    details = {**_blobs(materials + extra, "normal", DETAIL_SIDE, DETAIL_BUDGET // 2, 90),
               **_blobs(materials + extra, "mr", DETAIL_SIDE, DETAIL_BUDGET // 2, 90)}
    gl_images, gl_textures, gl_materials = [], [], []
    textures: dict[str, int] = {}

    def texture(key: str, data: tuple[bytes, str], name: str) -> int:
        if key not in textures:
            gl_images.append({"bufferView": b.add(data[0], None), "mimeType": data[1], "name": name})
            gl_textures.append({"source": len(gl_images) - 1, "sampler": 0})
            textures[key] = len(gl_textures) - 1
        return textures[key]

    def material(m: dict, detail: bool) -> tuple[int, bool]:
        im = m.get("image")
        tex = None
        if im is not None:
            key = m.get("image_key") or f"image {id(im)}"
            tex = texture(key, blobs[key], key.rsplit("/", 1)[-1].split(" ")[0])
        pbr: dict = {"baseColorFactor": [1.0, 1.0, 1.0, float(m.get("opacity", 1.0))],
                     "metallicFactor": float(m.get("metallic", 0.0)), "roughnessFactor": float(m.get("roughness", 0.8))}
        if tex is not None:
            pbr["baseColorTexture"] = {"index": tex}
        gm: dict = {"name": m.get("name", ""), "pbrMetallicRoughness": pbr}
        if detail and m.get("mr") is not None:
            key = m.get("mr_key") or f"mr {id(m['mr'])}"
            pbr.update(metallicFactor=1.0, roughnessFactor=1.0,
                       metallicRoughnessTexture={"index": texture(key, details[key], "mr")})
        if detail and m.get("normal") is not None and tex is not None:
            key = m.get("normal_key") or f"normal {id(m['normal'])}"
            gm["normalTexture"] = {"index": texture(key, details[key], "normal"), "texCoord": 0, "scale": 1.0}
        if m.get("alpha") == "MASK" and tex is not None:
            gm.update(alphaMode="MASK", alphaCutoff=float(m.get("cutoff", 0.5)))
        elif m.get("alpha") == "BLEND":
            gm["alphaMode"] = "BLEND"
        if m.get("double"):
            gm["doubleSided"] = True
        if m.get("kind"):
            gm["extras"] = {"kind": m["kind"]}
        gl_materials.append(gm)
        return len(gl_materials) - 1, tex is not None

    def pair(m: dict) -> tuple[tuple[int, int], bool]:
        full, textured = material(m, True)
        has_detail = m.get("mr") is not None or (m.get("normal") is not None and m.get("image") is not None)
        return (full, material(m, False)[0] if has_detail else full), textured

    colours = []
    for m in materials:
        gl, textured = pair(m)
        colour = tuple(float(c) for c in (m.get("colour") or NEUTRAL)[:3])
        rgba = [int(round(255 * min(1.0, max(0.0, c)))) for c in colour] + [int(round(255 * float(m.get("opacity", 1.0))))]
        colours.append([rgba, textured, gl, ([], [])])
    for vi, v in enumerate(variants):
        for at, vm in sorted(v["materials"].items()):
            gl, _textured = pair(vm)
            for far in (0, 1):
                maps = colours[at][3][far]
                hit = next((x for x in maps if x["material"] == gl[far]), None)
                if hit is None:
                    maps.append({"material": gl[far], "variants": [vi]})
                else:
                    hit["variants"].append(vi)
    out = {"materials": gl_materials}
    if gl_images:
        out.update(images=gl_images, textures=gl_textures,
                   samplers=[{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}])
    root = [{"name": v["name"], "extras": dict(v.get("extras") or {})} for v in variants]
    return out, [tuple(c) for c in colours], root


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
                   dm: list | None = None, sources: list[tuple[int, bool]] | None = None,
                   materials: list[dict] | None = None, variants: list[dict] | None = None) -> int:
    """Writes one unit; `dm` is a list of (name, verts, faces, extras), `sources` each level's (game level,
    simplified), `materials` the unit's materials its parts' triangles name and `variants` its other looks (see
    `Pack.add`). Returns the file's size."""
    joints = joints_of(pivots, lods[0] if lods else {})
    b = _Bin()
    meshes: list[dict] = []
    nodes: list[dict] = [{"name": "unit", "children": [], "extras": meta}]
    table, colours, looks = ({}, [], [])
    fallback = -1
    if materials:
        materials = list(materials) + [{"name": "unresolved", "colour": NEUTRAL}]
        fallback = len(materials) - 1
        table, colours, looks = material_table(materials, b, variants)

    def node(name: str, parent: int, v=None, f=None, extras=None, g=None, lod: int = 0) -> int:
        n: dict = {"name": name}
        if g is not None and materials and len(g[1]):
            meshes.append(b.mesh_geo(g, colours, fallback, lod))
            n["mesh"] = len(meshes) - 1
        elif v is not None and len(f):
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
            g = lod[part]
            node(part, li, g[0], g[1], joints.get(part), g, k)
    if dm:
        di = node("dm", 0)
        for name, v, f, ex in dm:
            node(f"dm:{name}", di, v, f, ex)
    gltf = {
        "asset": {"version": "2.0", "generator": asset_extras.get("source", ""), "extras": asset_extras},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "meshes": meshes,
        "buffers": [{"byteLength": b.size}], "bufferViews": b.views, "accessors": b.accessors, **table,
    }
    if looks:
        gltf["extensionsUsed"] = ["KHR_materials_variants"]
        gltf["extensions"] = {"KHR_materials_variants": {"variants": looks}}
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
            anchor: str | None = None, materials: list[dict] | None = None,
            variants: list[dict] | None = None) -> dict:
        """Writes the unit from the game's levels of detail: `levels` is [(level index, {part: (verts, faces)})] in
        the figure frame, finest first (or one part set: the finest only). The full level is the finest whole;
        coarse and far are the game's own (`lods_of`); a part over `VERT_CAP` vertices is split (`fit_parts`).

        With `materials`, a part is (verts, faces, uvs, mats) - each triangle's material an index into `materials`,
        each a dict: name, image (8-bit RGB or RGBA, or None), image_key (images of the same key are written once),
        colour (sRGB 0-1: the texture's average times its tint, or the flat colour; written as COLOR_0), alpha
        ("MASK" for cut-outs, "BLEND" for glass), cutoff, opacity, double (both sides drawn), kind (paint,
        glass, light, track, decal, emissive), and optionally normal (RGB normal map, +y up), mr (RGB: roughness in
        green, metal in blue), normal_key / mr_key, roughness and metallic (constants where there is no map).

        `variants`: the unit's looks besides the default, for glTF's KHR_materials_variants: [{name, extras
        ({default, label, faction, team, nation, env, source}), materials: {index into `materials`: the material
        drawn there in this variant}}], the default first (`extras.default`, no materials). Written only with at
        least one other look; the index entry lists them (`variants`)."""
        pivots = pivots or {}
        if isinstance(levels, dict):
            levels = [(0, levels)]
        welded = []
        for li, parts in levels:
            parts = {p: weld_geo(parts[p]) for p in parts if len(parts[p][1])}
            welded.append((li, {p: x for p, x in parts.items() if len(x[1])}))
        chosen = lods_of(welded, domain)
        if not chosen:
            raise ValueError("no geometry")
        lods, sources = [], []
        for src, parts, simplified in chosen:
            fitted, cut = fit_parts(parts)
            lods.append(fitted)
            sources.append((src, simplified or cut))
        allv = np.concatenate([g[0] for g in lods[0].values()])
        lo, hi = allv.min(0), allv.max(0)
        fname = re.sub(r"[^a-z0-9_.-]", "_", unit.lower()) + ".glb"
        meta = {
            "kind": kind, "domain": domain, "key": key,
            "anchor": anchor or ("centre" if domain in ("air",) else "ground"),
            "box": [round(float(x), 4) for x in (*lo, *hi)], "pivots": pivots,
            "length": round(float(hi[0] - lo[0]), 3), "width": round(float(hi[2] - lo[2]), 3),
            "height": round(float(hi[1] - lo[1]), 3),
            "parts": sorted(lods[0], key=part_rank), "tris": [tris(x) for x in lods], "dm": len(dm or []),
            "sourceLods": [src for src, _s in sources], "textured": bool(materials),
        }
        looks = [v for v in (variants or []) if v.get("materials") or (v.get("extras") or {}).get("default")]
        if materials and len(looks) >= 2:
            meta["variants"] = [{"name": v["name"], **{k: x for k, x in (v.get("extras") or {}).items()
                                                       if k in ("default", "label", "team", "faction", "nation", "env",
                                                                "source")}} for v in looks]
        if extra:
            meta.update(extra)
        size = write_unit_glb(self.folder / fname, lods, pivots, {"unit": unit, **meta},
                              {"source": self.index["source"], "version": UNIT_VERSION, "game": self.index["game"],
                               "gameBuild": self.index["gameBuild"], "unit": unit, "scale": 1}, dm, sources,
                              materials, looks if len(looks) >= 2 else None)
        self.bytes += size
        entry = {**meta, "file": fname, "aliases": sorted(set(aliases or [])), "fingerprint": fingerprint,
                 "gameBuild": self.index["gameBuild"], "source": self.index["source"],
                 "sha256": hashlib.sha256((self.folder / fname).read_bytes()).hexdigest()}
        # `name` is the real vehicle's name (what other games' units are matched on), `names` further names,
        # `type` the class word the viewer picks a stand-in figure by.
        display = entry.get("name") or ""
        entry["displayName"] = display
        entry["name"] = key or display
        # A person's names (`names` in `extra`: the ones recordings use for his side and class) and class word stay.
        given = [n for n in (extra or {}).get("names", []) if n != entry["name"]]
        entry["names"] = given or ([display] if display and display != entry["name"] else [])
        entry["type"] = (extra or {}).get("type") or kind + (" helicopter" if kind.startswith("heli") else "")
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
