"""
The terrain heightfield of a Battlefield 4 or Battlefield 1 level.

The older Frostbite keeps a level's terrain the way the later one does (see
`frostbiteterrain`): one **TerrainStreamingTree** resource and the chunks its
quadtree of streaming nodes names. The details differ; each one below was
measured on shipped levels and checked against something independent of it.

The resource
------------
::

    header          34 bytes, little-endian: the node count (u32) at 21, the
                    samples a side of a height page (u32) at 31
    raster trees    from 34, ended by a 0xFF byte; the heightfield's header
                    comes first: the height range (f32) at 47 and the
                    terrain's bounding box (x, y, z min, then max; six f32)
                    at 108
    streaming nodes the quadtree, depth first, to the last byte

The raster trees in between are not read: their length fields do not chain
the way the later layout's do. The quadtree is found from the back instead:
the one offset after a 0xFF byte from which it parses to the last byte with
the declared node count. Its records are the later layout's::

    u32 size, GUID                   its chunk (all zero: none)
    u8 has-second [u32 size, GUID]   an optional second chunk
    u8 flags, u8 has-children        then four children: (0,0), (1,0), (1,1), (0,1)

The flags do not say which chunks hold heights here (most nodes with heights
have flags 0). Chunks are in the level's bundles or, mostly, in the shared
chunk tables (`...Chunks*.toc`, by hash or by offset into the `.sb` beside
them); `ChunkTable` reads those, newest layer first.

The height page
---------------
The first `S x S` little-endian 16-bit words of a node's chunk, row by row,
height = word x range / 65,535 metres, no offset. `S` is a power of two plus
a border on each side and one: 69, 133 and 261 with a border of 2, 265 with
a border of 4. Columns run along world x and rows along world z from the
node's low corner; sample `border + k` is `k` sample steps into the node.
Measured on the 63 multiplayer levels with a terrain of the two games (34
and 29; two more have none):

- neighbouring pages share their `2 x border + 1` edge lines exactly: 86,683
  of 86,730 lines (the other 47 in 12 levels);
- every page taken equals its parent at every second sample in its quadrant,
  outside holes (9,517 pages); this fixes the border, the stride and the
  child order;
- the lowest decoded height equals the box's lowest y within 0.01 m in 60
  levels and within 0.25 m in the other three;
- of the eight ways the square could lie on the world (two axes, two signs
  each), only x along x and z along z, unflipped, puts the spawn points on it.
  On six levels examined in detail (three of each game) 91 to 100 % of
  spawn points are within 0.5 m of the surface in the four open ones,
  median 0.01 to 0.02 m, where every other way gives at most 36 % and
  medians of 1 to 37 m. In two built-up levels most spawns are indoors or on
  structures above or inside the terrain (median 9 and 38 m), and the
  orientation still wins: 14 and 25 % on the surface against at most 3 %.
  Over all levels with spawn points found, the median spawn is within
  0.1 m of the surface in 43 of 50.

Which chunks hold a page does not follow from the records, and a chunk's
length alone does not settle it. A chunk long enough is taken when its
samples equal the page above it (at every `2**k`-th sample for a page `k`
levels up); one with no page above it when a child agrees with it, or,
having no child page, when an edge of it equals a neighbour's. The chunks
this rejects (822 of 10,339 checked) are colour and mask data: in the ones
inspected nearly every sample differs.

Holes
-----
Where a level's declared lowest point is above word 0, word 0 marks a cut
out of the terrain (tunnels, bunkers): a child's samples are 0 exactly where
the samples it disagrees with its parent on lie, and nowhere else in the
levels checked. `read_heightfield` gives NaN there by default.

The colormap
------------
In Battlefield 1 a chunk's last 67,600 bytes are its node's colormap: BC3,
260 x 260 texels (256 and a border of two), rows along z, columns along x;
nodes without heights below the finest height pages carry a chunk of
exactly that page. Evidence: the border texels equal the neighbour's edge
texels (mean difference 0.0 over 746 shared edges of one level), and a page
halved matches its parent's quadrant (mean 2.45 of 255) where the seven other
orientations give 15 to 30. In Battlefield 4 the same bytes read so agree
with nothing (the candidates decode to flat grey or noise) and no colour is
read.

Battlefield 3
-------------
The same resource with the header's fields elsewhere (`BF3_AT`): the node
count at 17, the samples a side at 27, the height range at 43 and the box at
84, the box being the first record of the heightfield's raster tree, which
here carries pages of its own. Each of its nodes, depth first in the
quadtree's child order::

    box             six f32, the node's square (checked against its place)
    u8              1: nothing more (an empty corner); else three more bytes,
                    the last of them 1 when a page follows: `S x S` words and
                    a 17 x 17 grid of (lowest, highest) words, 1,156 bytes
    u8 has-children (only after the four bytes)

Small levels carry every page here; the others only the root's, the rest in
the streaming quadtree's chunks, which start with their page as Battlefield
4's do. `inline_pages` reads the raster tree; its pages join the chunks' as
candidates and pass the same checks.

Superbundles not in cas mode
----------------------------
Some expansion levels of Battlefield 4 keep their bundles whole in the
superbundle; `FlatLevel` reads those. A patch's bundle stored as a
difference is read from its unpatched copy (the terrain chunks still come
from the newest chunk tables).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite, decompress_payload
from .groundcheck import mask_colours
from .legacy import LegacyInstall, _is_chain, apply_delta, read_toc

#: The res type of a terrain's streaming tree, as bundle manifests give it.
STREAMING_TREE = 0x22FE8AC8

#: Fixed places in the resource, from its first byte.
NODE_COUNT_AT = 21
SAMPLES_AT = 31
HEIGHT_RANGE_AT = 47
BOX_AT = 108
#: The same in Battlefield 3: (node count, samples, height range, box); see "Battlefield 3".
BF3_AT = (17, 27, 43, 84)
#: The raster trees start here; their end is marked by a 0xFF byte.
TREES_AT = 34
END = 0xFF

#: Samples a height page may have outside its node on each side, measured:
#: 2 on pages of 69, 133 and 261 samples, 4 on pages of 265.
BORDERS = (2, 4)
#: The share of a page's samples that must equal its parent's.
AGREEMENT = 0.9
#: The word of a cut-out sample (a hole in the terrain), in levels whose
#: declared lowest point is above it.
HOLE = 0


@dataclass
class Node:
    depth: int
    ix: int
    iz: int
    size: int
    chunk: bytes
    flags: int
    second: bytes | None = None


@dataclass
class LegacyTerrainTree:
    samples: int
    height_range: float
    #: x0, z0, x1, z1 of the terrain square, in world metres.
    square: tuple[float, float, float, float]
    #: Lowest and highest terrain height the resource declares, metres.
    heights: tuple[float, float]
    nodes: list[Node] = field(default_factory=list)
    #: Where the node quadtree starts in the resource.
    quadtree_at: int = 0
    border: int = 2

    @property
    def stride(self) -> int:
        return self.samples - 2 * self.border - 1

    @property
    def side(self) -> float:
        return self.square[2] - self.square[0]

    @property
    def has_holes(self) -> bool:
        """Whether word 0 marks holes: true when the lowest point is above it."""
        return self.heights[0] * 65535.0 / self.height_range >= 0.5


def _parse_nodes(res: bytes, at: int) -> tuple[int, list[Node]]:
    nodes: list[Node] = []

    def node(at: int, depth: int, ix: int, iz: int) -> int:
        size = struct.unpack_from("<I", res, at)[0]
        chunk = res[at + 4 : at + 20]
        at += 20
        second = None
        if res[at] == 1:
            second = res[at + 5 : at + 21]
            at += 21
        elif res[at] == 0:
            at += 1
        else:
            raise ValueError
        flags, children = res[at], res[at + 1]
        if children > 1 or depth > 16:
            raise ValueError
        at += 2
        nodes.append(Node(depth, ix, iz, size, chunk, flags, second))
        if children:
            for dx, dz in ((0, 0), (1, 0), (1, 1), (0, 1)):
                at = node(at, depth + 1, 2 * ix + dx, 2 * iz + dz)
        return at

    return node(at, 0, 0, 0), nodes


def read_tree(res: bytes, name: str = "terrain", generation: str = "bf4") -> LegacyTerrainTree:
    """The heightfield's parameters and the streaming quadtree of a terrain."""
    count_at, samples_at, range_at, box_at = BF3_AT if generation == "bf3" else (
        NODE_COUNT_AT, SAMPLES_AT, HEIGHT_RANGE_AT, BOX_AT)
    if len(res) < box_at + 24:
        raise UnsupportedFrostbite(f"{name}: too short for a terrain streaming tree")
    (count,) = struct.unpack_from("<I", res, count_at)
    (samples,) = struct.unpack_from("<I", res, samples_at)
    (height_range,) = struct.unpack_from("<f", res, range_at)
    box = struct.unpack_from("<6f", res, box_at)
    side = box[3] - box[0]
    border = next((b for b in BORDERS if samples - 2 * b - 1 > 0 and not (samples - 2 * b - 2) & (samples - 2 * b - 1)), None)
    if border is None:
        raise UnsupportedFrostbite(f"{name}: {samples} samples a side is not a power of two plus a border")
    if not (height_range > 0 and side > 0 and abs((box[5] - box[2]) - side) < 1e-3):
        raise UnsupportedFrostbite(f"{name}: the heightfield header does not hold a square and a height range")

    # The quadtree runs to the last byte and follows the raster trees' end
    # marker. Searched from the back: the one start after a 0xFF byte from
    # which it parses to the end with the declared node count.
    for at in range(len(res) - 23, TREES_AT, -1):
        if res[at - 1] != END:
            continue
        try:
            end, nodes = _parse_nodes(res, at)
        except (ValueError, struct.error, IndexError, RecursionError):
            continue
        if end == len(res) and len(nodes) == count:
            break
    else:
        raise UnsupportedFrostbite(f"{name}: no node quadtree of {count} nodes ends the resource")
    return LegacyTerrainTree(
        samples, height_range, (box[0], box[2], box[3], box[5]), (box[1], box[4]), nodes, at, border
    )


def inline_pages(res: bytes, tree: LegacyTerrainTree, box_at: int = BF3_AT[3]) -> dict[tuple[int, int, int], np.ndarray]:
    """The height pages a Battlefield 3 heightfield raster tree carries, by (depth, ix, iz); see "Battlefield 3"."""
    n = tree.samples
    extra = ((n - 2 * tree.border - 1) // 8 + 1) ** 2 * 4
    x0, z0, _x1, _z1 = tree.square
    side = tree.side
    pages: dict[tuple[int, int, int], np.ndarray] = {}

    def node(at: int, depth: int, ix: int, iz: int) -> int:
        if depth > 16 or at + 25 > len(res):
            raise ValueError
        b = struct.unpack_from("<6f", res, at)
        span = side / (1 << depth)
        want = (x0 + ix * span, z0 + iz * span, x0 + (ix + 1) * span, z0 + (iz + 1) * span)
        if max(abs(b[0] - want[0]), abs(b[2] - want[1]), abs(b[3] - want[2]), abs(b[5] - want[3])) > 1e-3 * span:
            raise ValueError
        at += 24
        if res[at] == 1:
            return at + 1
        if res[at] != 0:
            raise ValueError
        if res[at + 3]:
            pages[(depth, ix, iz)] = np.frombuffer(res, "<u2", n * n, at + 4).reshape(n, n)
            at += n * n * 2 + extra
        at += 4
        children = res[at]
        if children > 1:
            raise ValueError
        at += 1
        if children:
            for dx, dz in ((0, 0), (1, 0), (1, 1), (0, 1)):
                at = node(at, depth + 1, 2 * ix + dx, 2 * iz + dz)
        return at

    try:
        node(box_at, 0, 0, 0)
    except (ValueError, struct.error, RecursionError):
        return {}
    return pages


# ---------------------------------------------------------------------------
# Finding the bytes


def _cas_raw(store, sha1: bytes) -> bytes | None:
    """A payload by hash, also when the hash ends in zero bytes."""
    keys = store.keys
    i = int(np.searchsorted(keys, np.bytes_(sha1)))
    # The table's fixed-width hashes lose trailing zero bytes; compare likewise.
    if i < len(keys) and keys[i] == sha1.rstrip(b"\x00"):
        row = store.table[i]
        path = store.folders[int(row["folder"])] / f"cas_{int(row['cas']):02d}.cas"
        with open(path, "rb") as handle:
            handle.seek(int(row["offset"]))
            return handle.read(int(row["size"]))
    return None


def _by_hash(install: LegacyInstall, sha1: bytes) -> bytes | None:
    store = install.store
    raw = _cas_raw(store, sha1)
    if raw is not None:
        return decompress_payload(raw)
    if sha1 in store.patches:
        base, delta = store.patches[sha1]
        base_raw, delta_raw = _cas_raw(store, base), _cas_raw(store, delta)
        if base_raw is not None and delta_raw is not None:
            return decompress_payload(apply_delta(base_raw, delta_raw))
    return None


def _chain_end(data: bytes, at: int, size: int) -> int:
    """Where a chain of blocks that decompresses to `size` bytes ends."""
    got = 0
    while got < size:
        block, _method, stored = struct.unpack_from(">IHH", data, at)
        at += 8 + (stored or block)
        got += block
    return at


class ChunkTable:
    """
    Every chunk the install's chunk tables list (the `...Chunks*.toc` files),
    newest layer first. A row names its chunk by hash (cas tables) or by an
    offset and size into the `.sb` beside the table.
    """

    def __init__(self, install: LegacyInstall):
        self.install = install
        self.rows: dict[bytes, list[tuple]] = {}
        for layer in install.layers:
            for toc in sorted(layer.glob("Win32/**/*.toc")):
                if "chunks" not in toc.stem.lower():
                    continue
                for item in read_toc(toc).get("chunks") or []:
                    if not isinstance(item, dict) or not isinstance(item.get("id"), bytes):
                        continue
                    if "sha1" in item:
                        row = ("sha1", item["sha1"])
                    else:
                        row = ("sb", toc.with_suffix(".sb"), int(item["offset"]), int(item["size"]))
                    self.rows.setdefault(item["id"], []).append(row)

    def __contains__(self, guid: bytes) -> bool:
        return guid in self.rows

    def get(self, guid: bytes) -> bytes | None:
        for row in self.rows.get(guid, ()):
            if row[0] == "sha1":
                data = _by_hash(self.install, row[1])
                if data is not None:
                    return data
                continue
            with open(row[1], "rb") as handle:
                handle.seek(row[2])
                data = handle.read(row[3])
            # Battlefield 3 keeps a chunk that does not shrink as it is, not as a chain of blocks.
            if getattr(self.install, "generation", "") == "bf3" and not _is_chain(data):
                return data
            return decompress_payload(data)
        return None


def chunk_table(install: LegacyInstall) -> ChunkTable:
    table = getattr(install, "_terrain_chunk_table", None)
    if table is None:
        table = ChunkTable(install)
        install._terrain_chunk_table = table
    return table


def read_binary_bundle(sb: bytes, at: int) -> dict:
    """
    A bundle stored whole in a superbundle that is not in cas mode: a
    big-endian header (its size, a magic word, the entry counts, where its
    names and metadata are), the entries' hashes, the ebx and res entries
    (name offset, size; then the res types, metadata and ids), the chunk
    entries, and after the header every payload, ebx then res then chunks,
    each a chain of blocks. Returns name -> payload getter for ebx and res.
    """
    size, _magic = struct.unpack_from(">II", sb, at)
    head = at + 4
    total, n_ebx, n_res, n_chunks, names, _meta, _meta_size = struct.unpack_from(">7I", sb, head + 4)
    p = head + 32 + 20 * total

    def name(offset: int) -> str:
        start = head + names + offset
        return sb[start : sb.index(b"\x00", start)].decode("utf-8", "replace").lower()

    entries = []
    for _ in range(n_ebx + n_res):
        offset, original = struct.unpack_from(">II", sb, p)
        entries.append([name(offset), original, 0])
        p += 8
    for entry in entries[n_ebx:]:
        entry[2] = struct.unpack_from(">I", sb, p)[0]
        p += 4
    at = head + size
    ebx: dict[str, bytes] = {}
    res: dict[str, tuple[int, bytes]] = {}
    for i, (key, original, kind) in enumerate(entries):
        end = _chain_end(sb, at, original)
        if i < n_ebx:
            ebx[key] = (at, end)
        else:
            res[key] = (kind, (at, end))
        at = end
    return {"ebx": ebx, "res": res}


class FlatLevel:
    """
    A level whose superbundle is not in cas mode (an expansion level of
    Battlefield 4): its bundles' ebx and res, read from the superbundle. A
    patch table's bundle marked `base` is read from the base superbundle at
    the offset given; one marked `delta` is read whole from the base table's
    bundle of the same name (so a patch's edits to it are not applied).
    """

    def __init__(self, install: LegacyInstall, name: str):
        tocs = install.level_tocs().get(name.lower())
        if not tocs:
            raise UnsupportedFrostbite(f"no level called {name!r}")
        self.ebx: dict[str, tuple[Path, tuple[int, int]]] = {}
        self.res: dict[str, tuple[int, Path, tuple[int, int]]] = {}
        newest = read_toc(tocs[0])
        bases = [(t, read_toc(t)) for t in tocs[1:]]
        base_bundles = {}
        for toc, tree in bases:
            for bundle in tree.get("bundles") or []:
                base_bundles.setdefault(str(bundle.get("id", "")).lower(), (toc.with_suffix(".sb"), bundle))
        cache: dict[Path, bytes] = {}

        def sb_of(path: Path) -> bytes:
            if path not in cache:
                cache[path] = path.read_bytes()
            return cache[path]

        for bundle in newest.get("bundles") or []:
            key = str(bundle.get("id", "")).lower()
            if bundle.get("delta") or bundle.get("base"):
                if key not in base_bundles:
                    continue
                path, source = base_bundles[key]
                offset = int(bundle["offset"]) if bundle.get("base") else int(source["offset"])
            else:
                path, offset = tocs[0].with_suffix(".sb"), int(bundle["offset"])
            body = read_binary_bundle(sb_of(path), offset)
            for n, span in body["ebx"].items():
                self.ebx.setdefault(n, (path, span))
            for n, (kind, span) in body["res"].items():
                self.res.setdefault(n, (kind, path, span))
        self._cache = cache

    def payload(self, path: Path, span: tuple[int, int]) -> bytes:
        return decompress_payload(self._cache[path][span[0] : span[1]])


def _streaming_tree(install: LegacyInstall, level: str) -> tuple[bytes, dict]:
    """The level's terrain streaming tree and the chunks its own bundles carry."""
    try:
        lv = install.open_level(level)
    except UnsupportedFrostbite as exc:
        if "cas mode" not in str(exc):
            raise
        flat = FlatLevel(install, level)
        trees = sorted(n for n, (kind, _p, _s) in flat.res.items() if kind == STREAMING_TREE)
        if not trees:
            raise UnsupportedFrostbite(f"{level}: no terrain streaming tree") from exc
        _kind, path, span = flat.res[trees[0]]
        return flat.payload(path, span), {}
    trees = sorted(n for n, e in lv.res.items() if e.res_type == STREAMING_TREE)
    if not trees:
        raise UnsupportedFrostbite(f"{level}: no terrain streaming tree")
    return install.payload(lv.res[trees[0]]), lv.chunks


# ---------------------------------------------------------------------------
# Height pages


def height_page(tree: LegacyTerrainTree, chunk: bytes) -> np.ndarray:
    """The raw words of a chunk's height page, (samples, samples), rows along z."""
    n = tree.samples
    return np.frombuffer(chunk, dtype="<u2", count=n * n).reshape(n, n)


@dataclass
class Pages:
    """A terrain's height pages that passed the checks, and the evidence."""

    tree: LegacyTerrainTree
    #: (depth, ix, iz) -> raw words.
    pages: dict[tuple[int, int, int], np.ndarray]
    #: Chunks that hold a page by length but contradict their parent.
    rejected: int = 0
    #: Pages checked against their parent: every second sample that is not a
    #: hole equal, at least `AGREEMENT` of them equal, and how many checked.
    #: The levels checked have no page in the second group.
    parent_agree: tuple[int, int, int] = (0, 0, 0)
    #: Shared border lines between same-depth neighbours: exact, compared.
    border_agree: tuple[int, int] = (0, 0)
    #: Pages with no page above them, accepted on their children or neighbours.
    roots: int = 0
    missing_chunks: int = 0


def _agreement(tree: LegacyTerrainTree, page: np.ndarray, above: np.ndarray, key, up: int) -> float:
    """The share of a page's samples equal to those of the page `up` levels above it."""
    _d, ix, iz = key
    b, t = tree.border, tree.stride
    step, part = 1 << up, tree.stride >> up
    r0 = b + part * (iz & (step - 1))
    c0 = b + part * (ix & (step - 1))
    mine = page[b : b + t + 1 : step, b : b + t + 1 : step]
    same = mine == above[r0 : r0 + part + 1, c0 : c0 + part + 1]
    if tree.has_holes:
        same = same[mine != HOLE]
    return float(np.mean(same)) if same.size else 0.0


def _shares_edge(tree: LegacyTerrainTree, page: np.ndarray, key, pages: dict) -> bool:
    """Whether a page's edge line equals that of a same-depth neighbour."""
    d, ix, iz = key
    b, t = tree.border, tree.stride
    for (dx, dz), axis in (((1, 0), 1), ((-1, 0), 1), ((0, 1), 0), ((0, -1), 0)):
        other = pages.get((d, ix + dx, iz + dz))
        if other is None:
            continue
        mine, theirs = (b + t, b) if dx + dz > 0 else (b, b + t)
        if np.array_equal(np.take(page, mine, axis=axis), np.take(other, theirs, axis=axis)):
            return True
    return False


def _border_lines(tree: LegacyTerrainTree, pages: dict) -> tuple[int, int]:
    exact = compared = 0
    b, t = tree.border, tree.stride
    for (d, ix, iz), a in pages.items():
        for other, axis in (((d, ix + 1, iz), 1), ((d, ix, iz + 1), 0)):
            c = pages.get(other)
            if c is None:
                continue
            for k in range(-b, b + 1):
                compared += 1
                exact += np.array_equal(np.take(a, b + t + k, axis=axis), np.take(c, b + k, axis=axis))
    return exact, compared


def read_pages(install: LegacyInstall, level: str) -> Pages:
    """
    The level's height pages, each checked against the page above it: a
    chunk long enough to hold a page is taken only if at least `AGREEMENT` of
    its every-second samples equal its parent's page there (all of them, but
    for pages edited after their parent was made). A page with no page above it is taken
    if a child agrees with it, or, having no child page, if an edge of it
    equals a neighbour's. Pages below a rejected one are checked against the
    nearest page above them, at every 2**k-th sample.
    """
    res, own = _streaming_tree(install, level)
    tree = read_tree(res, level, install.generation)
    table = chunk_table(install)
    need = tree.samples * tree.samples * 2
    candidates: dict[tuple[int, int, int], np.ndarray] = {}
    if install.generation == "bf3":
        candidates.update(inline_pages(res, tree))
    missing = 0
    for node in tree.nodes:
        if not any(node.chunk) or node.size < need:
            continue
        data = table.get(node.chunk) if node.chunk in table else None
        if data is None and node.chunk in own:
            data = install.payload(own[node.chunk])
        if data is None:
            missing += 1
            continue
        if len(data) >= need:
            candidates.setdefault((node.depth, node.ix, node.iz), height_page(tree, data))

    pages: dict[tuple[int, int, int], np.ndarray] = {}
    pending: dict[tuple[int, int, int], np.ndarray] = {}
    rejected = exact = near = checked = roots = 0
    for key in sorted(candidates):
        d, ix, iz = key
        up = next((k for k in range(1, d + 1) if (d - k, ix >> k, iz >> k) in pages), 0)
        page = candidates[key]
        if up:
            checked += 1
            share = _agreement(tree, page, pages[(d - up, ix >> up, iz >> up)], key, up)
            if share >= AGREEMENT:
                exact += share == 1.0
                near += share < 1.0
                pages[key] = page
            else:
                rejected += 1
            continue
        kids = [(d + 1, 2 * ix + a, 2 * iz + b) for a in (0, 1) for b in (0, 1)]
        kids = [k for k in kids if k in candidates]
        if any(_agreement(tree, candidates[k], page, k, 1) >= AGREEMENT for k in kids):
            pages[key] = page
            roots += 1
        elif not kids:
            pending[key] = page
        else:
            rejected += 1
    # A page with nothing above or below it to check against is taken when an
    # edge of it equals a neighbour's.
    while pending:
        taken = [k for k, page in pending.items() if _shares_edge(tree, page, k, {**pages, **pending})]
        rejected += len(pending) - len(taken)
        for k in taken:
            pages[k] = pending[k]
            roots += 1
        break
    if not pages:
        raise UnsupportedFrostbite(f"{level}: no streaming node carries a height page")
    return Pages(tree, pages, rejected, (exact, near, checked), _border_lines(tree, pages), roots, missing)


# ---------------------------------------------------------------------------
# The grid


def _sample(page: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Bilinear samples of a page at fractional (column u, row v)."""
    n = page.shape[0]
    u0 = np.clip(np.floor(u).astype(np.int64), 0, n - 2)
    v0 = np.clip(np.floor(v).astype(np.int64), 0, n - 2)
    fu = (u - u0)[None, :]
    fv = (v - v0)[:, None]
    p = page.astype(np.float64)
    a = p[np.ix_(v0, u0)]
    b = p[np.ix_(v0, u0 + 1)]
    c = p[np.ix_(v0 + 1, u0)]
    e = p[np.ix_(v0 + 1, u0 + 1)]
    return (a * (1 - fu) + b * fu) * (1 - fv) + (c * (1 - fu) + e * fu) * fv


def heightfield_from_pages(found: Pages, max_size: int = 4096, holes: bool = True):
    """See `read_heightfield`."""
    tree = found.tree
    x0, z0, _x1, _z1 = tree.square
    side = tree.side
    finest = max(d for d, _ix, _iz in found.pages)
    spacing = side / (1 << finest) / tree.stride
    while side / spacing > max_size:
        spacing *= 2
    n = int(round(side / spacing))
    grid = np.full((n, n), np.nan, dtype=np.float32)
    scale = tree.height_range / 65535.0
    for key in sorted(found.pages):
        d, ix, iz = key
        span = side / (1 << d)
        cell = span / tree.stride
        lo_c = int(np.ceil(ix * span / spacing - 1e-9))
        hi_c = min(n - 1, int(np.floor((ix + 1) * span / spacing + 1e-9)))
        lo_r = int(np.ceil(iz * span / spacing - 1e-9))
        hi_r = min(n - 1, int(np.floor((iz + 1) * span / spacing + 1e-9)))
        if hi_c < lo_c or hi_r < lo_r:
            continue
        u = tree.border + (np.arange(lo_c, hi_c + 1) * spacing - ix * span) / cell
        v = tree.border + (np.arange(lo_r, hi_r + 1) * spacing - iz * span) / cell
        page = found.pages[key]
        values = _sample(page, u, v) * scale
        if tree.has_holes:
            # A sample touched by a hole sample is a hole.
            cut = _sample((page == HOLE).astype(np.float32), u, v) > 0
            if holes:
                values[cut] = np.nan
            else:
                values[cut] = grid[lo_r : hi_r + 1, lo_c : hi_c + 1][cut]
        grid[lo_r : hi_r + 1, lo_c : hi_c + 1] = values
    return grid, x0, z0, spacing


def read_heightfield(install: LegacyInstall, level: str, max_size: int = 4096, holes: bool = True):
    """
    A level's terrain as one grid: `(heights, x0, z0, spacing)`.

    `heights[r, c]` is the height in metres (y up) at world x = x0 + c *
    spacing, z = z0 + r * spacing; rows run along z, columns along x. The grid
    spans the terrain square from its low corner, `side / spacing` samples a
    side (the far edge's samples are left out). Each sample comes from the
    finest verified page that covers it; `spacing` is that page's sample
    distance, doubled until a side has at most `max_size` samples. NaN where
    no page covers the square, and in holes (`holes=False` keeps the next
    coarser page's height there instead).
    """
    return heightfield_from_pages(read_pages(install, level), max_size, holes)


def height_at(grid: np.ndarray, x0: float, z0: float, spacing: float, x, z) -> np.ndarray:
    """Bilinear heights of a `read_heightfield` grid at world (x, z); NaN outside."""
    x = np.asarray(x, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    u = (x - x0) / spacing
    v = (z - z0) / spacing
    n_r, n_c = grid.shape
    inside = (u >= 0) & (v >= 0) & (u <= n_c - 1) & (v <= n_r - 1)
    u0 = np.clip(np.floor(u).astype(np.int64), 0, n_c - 2)
    v0 = np.clip(np.floor(v).astype(np.int64), 0, n_r - 2)
    fu, fv = u - u0, v - v0
    g = grid.astype(np.float64)
    h = (g[v0, u0] * (1 - fu) + g[v0, u0 + 1] * fu) * (1 - fv) + (g[v0 + 1, u0] * (1 - fu) + g[v0 + 1, u0 + 1] * fu) * fv
    return np.where(inside, h, np.nan)


# ---------------------------------------------------------------------------
# The colormap (Battlefield 1)

#: A colormap page: BC3 (DXT5), 260 x 260 texels, the node's 256 and a border
#: of two, 67,600 bytes; the last bytes of its node's chunk, or the whole chunk.
COLOUR_SIDE = 260
COLOUR_BORDER = 2
COLOUR_BYTES = (COLOUR_SIDE // 4) ** 2 * 16
#: Battlefield 3's: the same side in BC1 (DXT1), 33,800 bytes, the last of a chunk that holds the height page, then
#: mask layers of 66 x 66 bytes (half the page's samples and a border of one), then the colours - a chunk carries
#: them when what follows the page is that many bytes and a whole number of masks; one with masks alone does not.
BF3_COLOUR_BYTES = (COLOUR_SIDE // 4) ** 2 * 8
#: Battlefield 4's are the same, with one more raster of this many bytes between the height page and the masks
#: (`legacymasks`), or in a chunk without a height page. Read as BC3 they came out black.
BF4_RASTER = 1225
#: Brightest channel at or below which a Battlefield 3 texel counts as unpainted (black).
BLACK = 3
#: Mean difference (0..255) under which two pages are taken to agree: on a
#: shared edge (the borders are copies of the neighbour's texels) and between
#: a page halved and its parent's quadrant. Pages that are colormaps meet
#: these at 0 to 1 and 2 to 8; other bytes read as one at 37 and more.
SEAM_AGREES = 1.0
PARENT_AGREES = 8.0
#: From this difference on the page above says that the bytes are no colours, whatever the neighbours' edges are.
PARENT_REFUSES = 45.0


def _bc3_rgb(data: bytes, side: int, block: int = 16) -> np.ndarray:
    """The colour of a BC3 image (or BC1, `block` 8), (side, side, 3) uint8; alpha is ignored."""
    blocks = np.frombuffer(data, dtype=np.uint8).reshape(-1, block)[:, block - 8 :]
    ends = blocks[:, :4].copy().view("<u2")
    bits = blocks[:, 4:].copy().view("<u4")[:, 0]

    def rgb565(c):
        c = c.astype(np.int32)
        return np.stack([(c >> 11 & 31) * 255 // 31, (c >> 5 & 63) * 255 // 63, (c & 31) * 255 // 31], -1)

    c0, c1 = rgb565(ends[:, 0]), rgb565(ends[:, 1])
    palette = np.stack([c0, c1, (2 * c0 + c1) // 3, (c0 + 2 * c1) // 3], 1)
    if block == 8:
        # BC1's three-colour blocks (first end not above the second): the half-way colour, then black.
        three = ends[:, 0] <= ends[:, 1]
        palette[three, 2] = (c0[three] + c1[three]) // 2
        palette[three, 3] = 0
    index = (bits[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3
    texels = np.take_along_axis(palette, index[:, :, None].astype(np.int64), 1)
    n = side // 4
    return texels.reshape(n, n, 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(side, side, 3).astype(np.uint8)


def _colour_agrees(pages: dict, key) -> bool:
    d, ix, iz = key
    a = pages[key].astype(np.float32)
    b, n = COLOUR_BORDER, COLOUR_SIDE - 2 * COLOUR_BORDER
    h = n // 2

    def off_by(child, ckey, parent):
        q = parent[b:-b, b:-b][h * (ckey[2] & 1) : h * (ckey[2] & 1) + h, h * (ckey[1] & 1) : h * (ckey[1] & 1) + h]
        small = child[b:-b, b:-b].astype(np.float32).reshape(h, 2, h, 2, 3).mean((1, 3))
        return np.abs(small - q).mean()

    above = pages.get((d - 1, ix >> 1, iz >> 1))
    above = off_by(a, key, above.astype(np.float32)) if above is not None else None
    if above is not None and above > PARENT_REFUSES:
        return False
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        other = pages.get((d, ix + dx, iz + dz))
        if other is None:
            continue
        lo, hi = (a, other.astype(np.float32)) if dx + dz > 0 else (other.astype(np.float32), a)
        if dx:
            mine, theirs = lo[b : b + n, n : n + b], hi[b : b + n, 0:b]
        else:
            mine, theirs = lo[n : n + b, b : b + n], hi[0:b, b : b + n]
        # Two black edges say nothing: other bytes read as a page have them too.
        if np.abs(mine - theirs).mean() <= SEAM_AGREES and mine.max() > BLACK:
            return True
    if above is not None and above <= PARENT_AGREES:
        return True
    kids = [(d + 1, 2 * ix + p, 2 * iz + q) for p in (0, 1) for q in (0, 1)]
    return any(k in pages and off_by(pages[k], k, a) <= PARENT_AGREES for k in kids)


def is_ground_colour(rgb: np.ndarray) -> bool:
    """
    Whether a map holds the ground's colours and not something else that is kept in the same place: which paint lies
    where, a channel each, in Battlefield 1's Tsaritsyn and five Battlefield V levels (their ground was drawn in neon
    yellow, red and magenta), or empty pages, black, in seven Battlefield 4 levels. No ground is black, or bright with
    no blue or no green at all, or a clear violet: of a colour map 6 % at most is, of the others 85 % and more.
    """
    step = max(1, max(rgb.shape[:2]) // 1024)
    t = rgb[::step, ::step].astype(np.int16)
    return bool(((t.max(2) <= BLACK) | mask_colours(t)).mean() < 0.5)


def read_colormap(install: LegacyInstall, level: str, max_size: int = 4096):
    """
    The terrain's colormap as one image, `(rgb, x0, z0, spacing)`, or None
    when the level's chunks carry none in the form described above, or when
    what they carry is not colours (`is_ground_colour`). A chunk's last bytes
    are taken for its node's colormap page when they agree with a neighbour's
    page on their shared edge, or with the page above or below them; see
    `SEAM_AGREES`.

    Battlefield 4's is not the ground's colour but what the colour of its
    layers is multiplied by, half grey changing nothing (`tinted`), as are
    some levels' maps in the other games: `ground_map` tells.

    `rgb[r, c]` (uint8) is the colour of the texel centred on world x = x0 +
    (c + 0.5) * spacing, z = z0 + (r + 0.5) * spacing, rows along z. Finer
    pages over coarser ones; pages coarser than `spacing` are stretched (bilinear),
    finer ones averaged; zero where no page covers the square.
    """
    read = _painted(install, level, max_size)
    if read is None:
        return None
    image, covered, x0, z0, spacing = read
    if install.generation == "bf4":
        # What no page covers changes nothing.
        image[~covered] = NEUTRAL
    elif install.generation == "bf3" and covered.any():
        # Ground no page paints: the painted ground's mean colour, not black.
        image[~covered] = image[covered].mean(0).round().astype(np.uint8)
    if install.generation != "bf4" and not is_ground_colour(image):
        return None
    return image, x0, z0, spacing


def ground_map(install: LegacyInstall, level: str, layers=None, max_size: int = 4096):
    """
    `(colour map, whether it is a tint)`, the map as `read_colormap` gives it, or None. `layers`, the ground's layers
    as such a picture, lie where the map does not hold the ground's colour: unpainted in Battlefield 3, paints in
    Battlefield 1 and V (`without_paints`). A tint is what the layers' colour is multiplied by (`tinted`): every map of
    Battlefield 4, and of the others where `is_tint` or `is_middle_grey` says so.
    """
    if install.generation != "bf3":
        found = read_colormap(install, level, max_size)
        if found is None or layers is None or install.generation == "bf4":
            return None if found is None else (found, install.generation == "bf4")
        found = without_paints(found, layers)
        return found, is_tint(found[0])
    read = _painted(install, level, max_size)
    if read is None or not read[1].any():
        return None
    image, covered, x0, z0, spacing = read
    tint = is_middle_grey(image[covered])
    if tint:
        image[~covered] = NEUTRAL
        image = _without_water(image)
    elif layers is None:
        image[~covered] = image[covered].mean(0).round().astype(np.uint8)
    elif not covered.all():
        image[~covered] = _filling(_resized(layers, x0 + spacing / 2, z0 + spacing / 2, spacing, len(image)), covered,
                                   image[covered].mean(0))
    return ((image, x0, z0, spacing), tint) if tint or is_ground_colour(image) else None


def _painted(install: LegacyInstall, level: str, max_size: int):
    """(the colour map's texels, which of them a page paints, x0, z0, spacing) for `read_colormap`, or None."""
    res, own = _streaming_tree(install, level)
    tree = read_tree(res, level, install.generation)
    table = chunk_table(install)
    bf3, bf4 = install.generation == "bf3", install.generation == "bf4"
    size, block = (BF3_COLOUR_BYTES, 8) if bf3 or bf4 else (COLOUR_BYTES, 16)
    page = tree.samples ** 2 * 2 + ((tree.samples - 2 * tree.border - 1) // 8 + 1) ** 2 * 4
    mask = ((tree.samples - 2 * tree.border - 1) // 2 + 2) ** 2
    found: dict[tuple[int, int, int], np.ndarray] = {}
    for node in tree.nodes:
        if not any(node.chunk) or node.size < size:
            continue
        data = table.get(node.chunk) if node.chunk in table else None
        if data is None and node.chunk in own:
            data = install.payload(own[node.chunk])
        if data is None or len(data) < size:
            continue
        if bf3 and (len(data) - page - size < 0 or (len(data) - page - size) % mask):
            continue
        if bf4 and (len(data) - size) % mask and (len(data) - page - BF4_RASTER - size) % mask:
            continue
        found[(node.depth, node.ix, node.iz)] = _bc3_rgb(data[-size:], COLOUR_SIDE, block)
    found = {k: v for k, v in found.items() if _colour_agrees(found, k)}
    if not found:
        return None
    x0, z0, _x1, _z1 = tree.square
    side = tree.side
    inner = COLOUR_SIDE - 2 * COLOUR_BORDER
    finest = max(d for d, _ix, _iz in found)
    spacing = side / (1 << finest) / inner
    while side / spacing > max_size:
        spacing *= 2
    n = int(round(side / spacing))
    image = np.zeros((n, n, 3), dtype=np.uint8)
    covered = np.zeros((n, n), dtype=bool)
    for key in sorted(found):
        d, ix, iz = key
        page = found[key][COLOUR_BORDER:-COLOUR_BORDER, COLOUR_BORDER:-COLOUR_BORDER]
        # Battlefield 3 leaves unpainted texels black (the shader's layers colour the ground there): those keep
        # the coarser page's colour.
        painted = page.max(2) > BLACK if bf3 else np.ones(page.shape[:2], bool)
        cells = int(round(side / (1 << d) / spacing))
        if cells < inner:
            f = inner // cells
            page = page.reshape(cells, f, cells, f, 3).mean((1, 3)).round().astype(np.uint8)
            painted = painted.reshape(cells, f, cells, f).all((1, 3))
        elif cells > inner:
            # Stretched smoothly: a page repeated texel by texel showed its texels as blocks tens of metres wide
            # once the map was laid on the ground as a texture.
            from PIL import Image

            page = np.asarray(Image.fromarray(np.ascontiguousarray(page)).resize((cells, cells), Image.BILINEAR))
            painted = np.asarray(Image.fromarray(painted).resize((cells, cells), Image.NEAREST))
        target = image[iz * cells : (iz + 1) * cells, ix * cells : (ix + 1) * cells]
        target[painted] = page[painted]
        covered[iz * cells : (iz + 1) * cells, ix * cells : (ix + 1) * cells] |= painted
    return image, covered, x0, z0, spacing


#: The value of a Battlefield 4 colour map that leaves the ground's colour as it is.
NEUTRAL = 128


def _filling(layers: np.ndarray, covered: np.ndarray, mean: np.ndarray) -> np.ndarray:
    """The layers' colours where the colour map is unpainted. Where the map paints most of the ground they are brought
    to its shade: a level's map stops at an edge far out, and beyond it the ground was a pale stripe."""
    out = layers[~covered]
    if covered.mean() > 0.5:
        shade = np.clip(mean / np.maximum(layers[covered].mean(0), 1), 0.5, 1.5)
        out = np.clip(np.round(out * shade), 0, 255).astype(np.uint8)
    return out


def _resized(picture, x0: float, z0: float, spacing: float, n: int) -> np.ndarray:
    """`picture` (texel (r, c) at its x0 + c x spacing) at n x n places from (x0, z0), the nearest texels."""
    rgb, px, pz, ps = picture
    cols = np.round((x0 + np.arange(n) * spacing - px) / ps).astype(np.int64).clip(0, rgb.shape[1] - 1)
    rows = np.round((z0 + np.arange(n) * spacing - pz) / ps).astype(np.int64).clip(0, rgb.shape[0] - 1)
    return rgb[np.ix_(rows, cols)]


#: The share of a colour map that is pure grey from which it is a tint over the layers and not the ground's colour: a
#: photograph from the air has next to none (0 to 0.3 %), Battlefield V's Crete has 22 % and paints on it.
GREY_SHARE = 0.1
#: Battlefield 3's maps that are tints: the least share of pure grey, and that grey's least median. Tints have 22 % and
#: more, about 100 to 163; pictures from the air 21 % and less, 30 to 69 (bright only where there is next to none).
GREY_TINT = (0.2, 90)
#: Texels a side of the blocks in which paints are looked for, and the share of a block they must be.
PAINT_BLOCK, PAINT_SHARE = 16, 0.015
#: Blocks with paints a place must have: a yellow field without any blue has a few, the play areas 30 and more.
PAINT_PLACE = 12


def is_tint(rgb: np.ndarray) -> bool:
    """Whether a colour map of Battlefield 1 or V is a tint over the layers, as Battlefield 4's are (`GREY_SHARE`)."""
    step = max(1, max(rgb.shape[:2]) // 1024)
    t = rgb[::step, ::step].astype(np.int16)
    grey = (t.max(2) - t.min(2) <= 3) & (t.max(2) > BLACK)
    return bool(grey.mean() >= GREY_SHARE)


def is_middle_grey(painted: np.ndarray) -> bool:
    """Whether the painted texels (n, 3) of a Battlefield 3 colour map are a tint over the layers: a fifth and more of
    them pure grey, about as bright as what changes nothing (`GREY_TINT`). The grey of a picture from the air is its
    black rock."""
    t = painted[:: max(1, len(painted) // 1_000_000)].astype(np.int16)
    grey = t[t.max(1) - t.min(1) <= 3]
    return bool(len(grey) >= GREY_TINT[0] * len(t) and np.median(grey) >= GREY_TINT[1])


def _without_water(tint: np.ndarray) -> np.ndarray:
    """A tint without what it does to the ground under water, which it paints for the water's colour (cyan, violet)."""
    much = np.zeros(tint.shape[:2], np.float32)
    for top in range(0, len(tint), 512):
        r, g, b = (tint[top : top + 512, :, k].astype(np.float32) for k in range(3))
        much[top : top + 512] = np.clip((np.maximum(b - r, np.minimum(r, b) - g) - 6) / 20, 0, 1)
    return np.round(tint + (NEUTRAL - tint.astype(np.float32)) * much[..., None]).astype(np.uint8)


def _places(wide: np.ndarray, paints: np.ndarray) -> np.ndarray:
    """The connected parts of `wide` with at least `PAINT_PLACE` of `paints` in them."""
    out = np.zeros_like(wide)
    left = wide.copy()
    for start in zip(*np.nonzero(paints)):
        if not left[start]:
            continue
        left[start] = False
        part, todo = [start], [start]
        while todo:
            r, c = todo.pop()
            for at in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                if 0 <= at[0] < len(left) and 0 <= at[1] < len(left) and left[at]:
                    left[at] = False
                    part.append(at)
                    todo.append(at)
        rows, cols = np.array(part).T
        if paints[rows, cols].sum() >= PAINT_PLACE:
            out[rows, cols] = True
    return out


def without_paints(colour_map, layers):
    """
    A colour map with the ground's layers where it holds a map of paints: in some levels of Battlefield 1 and V the
    picture from the air stops at the play area, and inside it the same texels say which paint lies where; other maps
    are black where nothing is painted.
    """
    from PIL import Image

    rgb, x0, z0, spacing = colour_map
    n, b = rgb.shape[0], PAINT_BLOCK
    if n % b:
        return colour_map
    share = lambda which: which.reshape(n // b, b, n // b, b).mean((1, 3))
    # No meadow from the air is as green as the marks in Battlefield 1's trenches. Black is ground no one painted (the
    # sea off its beaches).
    green = (rgb[..., 1] > 100) & (rgb[..., 1] > 1.7 * np.maximum(rgb[..., 0], rgb[..., 2]))
    paints = ((share(mask_colours(rgb.astype(np.int16)) | green) >= PAINT_SHARE) |
              (share(rgb.max(2) <= BLACK) > 0.5))
    if not paints.any():
        return colour_map
    # Three blocks more on every side, then a soft edge.
    wide = np.pad(paints, 3)
    wide = np.max([np.roll(wide, (dz, dx), (0, 1)) for dz in range(-3, 4) for dx in range(-3, 4)], axis=0)[3:-3, 3:-3]
    wide = _places(wide, paints)
    much = np.asarray(Image.fromarray(wide.astype(np.uint8) * 255).resize((n, n), Image.BILINEAR))
    out = rgb.copy()
    lower = _resized(layers, x0 + spacing / 2, z0 + spacing / 2, spacing, n)
    for top in range(0, n, 512):
        share = much[top : top + 512, :, None].astype(np.float32) / 255
        part = rgb[top : top + 512] + (lower[top : top + 512].astype(np.float32) - rgb[top : top + 512]) * share
        out[top : top + 512] = np.round(part)
    return out, x0, z0, spacing


def tinted(picture, tint):
    """A ground picture (texel (r, c) at x0 + c x spacing) multiplied by a colour map that is a tint (Battlefield 4's),
    at the finer of the two's steps. The game multiplies light, not the stored values, which are its root."""
    scale = (np.arange(256, dtype=np.float32) / NEUTRAL) ** (1 / 2.2)
    rgb, x0, z0, spacing = picture
    by, bx, bz, bs = tint
    if bs < spacing:
        rgb = _resized(picture, bx + bs / 2, bz + bs / 2, bs, by.shape[0])
        x0, z0, spacing = bx + bs / 2, bz + bs / 2, bs
    by = _resized((by, bx + bs / 2, bz + bs / 2, bs), x0, z0, spacing, rgb.shape[0])
    out = np.empty_like(rgb)
    for top in range(0, len(rgb), 512):
        part = rgb[top : top + 512].astype(np.float32) * scale[by[top : top + 512]]
        out[top : top + 512] = np.clip(np.round(part), 0, 255)
    return out, x0, z0, spacing
