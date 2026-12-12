"""
Battlefield: Bad Company 2 (Frostbite 1.5): its `.fbrb` archives, its binary
DBX partitions, and a level built from them.

Untested: everything here was written from public format notes - the format
documentation published with the BC2_Blender importer (`docs/formats`: fbrb,
terrain-and-dbx, levels-and-maps, meshes), read as documentation - and is
not yet checked against the game. The tests run on files built to the same
notes. Where the notes stop, the level says what it could not read rather
than guessing.

The install
-----------
The game's folder holds `Levels/<level>/level-00.fbrb` (the level's
partitions and meshes) and `terrain-00.fbrb` (its heightfields) for each
level, and `Levels/mp_common/level-00.fbrb` (`sp_common` for the campaign)
with the blueprints and meshes the levels share. A level is a folder with a
`level-00.fbrb`; the common folders are not levels.

FbRB archives
-------------
All integers big-endian::

    "FbRB"          magic
    u32             the length of the metadata that follows
    metadata        gzip-compressed
    payload         the rest of the file: raw, or one gzip stream

The metadata, decompressed::

    u32             a version-like word (2 in the archives the notes saw)
    u32             the string table's length, then the strings, NUL-ended
    u32             entry count, then 24 bytes an entry:
                    path (string offset), flags, offset into the
                    decompressed payload, size, a second size (equal to the
                    first where the notes saw it), type (string offset)
    u8              1 when the payload is gzip-compressed
    u32             the payload's decompressed size

An entry with flags 0 is deleted. A compressed payload is not random
access: `FbrbArchive.read_many` inflates it once for a batch of entries.
The notes saw one archive whose payload was declared 64 bytes shorter than
its last entry's end; up to max(1 MiB, size / 1000) of that is accepted.

Binary DBX
----------
A partition, big-endian::

    "{binary}"      marker
    u32, u32        two words of unknown meaning
    u32             the string offsets' and strings' length together
    u32             string count, then that many u32 offsets, each from the
                    start of the string table (a string runs to the next)
    strings         string 0 is empty
    elements        to the end of the file

An element is an unsigned LEB128 string index (its tag; 0 closes the open
container and is the whole record), a byte whose high four bits are the
value type and low four the attribute count, that many (name, value) pairs
of LEB128 string indices, and its value:

    0xA             one marker byte; a container: the elements up to its
                    close are its children
    0x2             a LEB128 string index (0: no value)
    0x7             LEB128 count, LEB128 width (2, 4 or 8), then the values
    other           a marker byte and one value byte - the notes' fallback,
                    whose real type is not known (`DbxElement.guessed`)

The document is one `partition` container of `instance` elements (`guid`,
`type` attributes) holding `field`, `array`, `item` and `complex` elements,
told apart by their `name` attribute. References are `ref` attributes; this
reader takes `<partition path>/<instance GUID>` as an external one and a
bare GUID as one inside the partition (the notes name the attribute and the
path/GUID pair, not its spelling).

What a level places
-------------------
From the level's `Levels/<level>` partition, its primary `LevelData`'s
`Objects`:

- `Entity.ReferenceObjectData`: `Transform` (sixteen numbers: right, up,
  forward and translation, four each, the fourth of each unused) and
  `ReferencedObject`, a blueprint whose `Object` is the entity; an entity
  with a `Mesh` places that mesh, one with `Objects` is followed in turn;
- the four model groups (`Forest`, `Middlegrowth`, `RigidModelGroup` and
  `StaticModelGroupEntityData`): each member's `SpawnDatas` (in order, member
  after member) pair with the `Transforms`, `Assets` and `Enums` arrays of
  the Havok partition their `PhysicsData` names. The notes give the pairing
  and that each spawn's `Enumeration` equals the Havok `Enums` entry, which
  is checked; how a group transform's sixteen numbers are laid out they do
  not give, and the ones read as above are used only when there are exactly
  sixteen per spawn and the enumerations agree, else the group is reported.

A mesh is drawn from its `MeshData` resource, found by name as the notes
find it: `<mesh>_lod<n>_data`, the finest that fits the budget.

MeshData (PC, little-endian): mesh type (u32), u16, subset count (u8), then
each subset: a NUL-ended name, primitive and vertex counts, first index, the
vertex offset in bytes, stride, primitive type (3 a triangle list, 5 a
strip), two counts and the bone palette (u16 each). Then data the notes do
not lay out, then the vertex and index buffer sizes and the index format (0
16-bit, 1 32-bit) as three u32 immediately before the two buffers, found as
the notes find them: the three that make the buffers end the resource. The
position is the first field of a vertex, three floats or three halves; which
is chosen per stride for the whole resource, as the decoding whose triangles
are small against the mesh's size (the notes score plausibility in the same
spirit). Subsets named `ZOnly` are depth-only and skipped.

TerrainHeightfield (PC, little-endian): bounds (six floats: min x, y, z, max
x, y, z), the side in samples (u32), five words, one byte, then side x side
u16 heights from 0x31; x = min x + column * (max x - min x) / side, z
likewise by row, height = min y + raw * (max y - min y) / 65535. A level has
one fine central heightfield and coarser ones round it; all are drawn.

Not read: textures (the `ITexture` resource), water (`WaterMesh`), terrain
materials, destruction states. The level's report says which.
"""

from __future__ import annotations

import gzip
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .frostbite import UnsupportedFrostbite

FBRB_MAGIC = b"FbRB"
DBX_MARKER = b"{binary}"

#: The game, as `games.GAMES` names it.
GAME_KEY = "bc2"

#: The four compact model groups the notes name.
GROUP_TYPES = (
    "ForestEntityData",
    "MiddlegrowthModelGroupEntityData",
    "RigidModelGroupEntityData",
    "StaticModelGroupEntityData",
)

#: Default triangle budget for the placed meshes, as the other Frostbite levels.
BUDGET = 3_000_000
#: The finest terrain side drawn, in samples (the notes' central heightfield is 1024).
GROUND_MAX = 1024
#: Levels of detail a mesh may have (`_lod0_data` .. `_lod3_data` in the notes).
LODS = 4
#: How deep blueprints and prefabs are followed.
DEPTH = 8

_GUID = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")


def _norm(path: str) -> str:
    return path.replace("\\", "/").strip("/").lower()


def _stem(path: str) -> str:
    """A path without its extension (`levels/mp_001.dbx` -> `levels/mp_001`)."""
    path = _norm(path)
    tail = path.rsplit("/", 1)[-1]
    return path[: len(path) - len(tail)] + tail.rsplit(".", 1)[0] if "." in tail else path


# ---------------------------------------------------------------------------
# FbRB archives


@dataclass
class FbrbEntry:
    path: str
    type: str
    flags: int
    offset: int
    size: int
    alt_size: int

    @property
    def deleted(self) -> bool:
        return self.flags == 0


class FbrbArchive:
    """One `.fbrb`: its entries, and their bytes."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        with open(self.path, "rb") as handle:
            head = handle.read(8)
            if len(head) < 8 or head[:4] != FBRB_MAGIC:
                raise UnsupportedFrostbite(f"{self.path.name} is not an FbRB archive")
            (meta_size,) = struct.unpack_from(">I", head, 4)
            packed = handle.read(meta_size)
        if len(packed) != meta_size:
            raise UnsupportedFrostbite(f"{self.path.name} ends inside its metadata")
        try:
            meta = gzip.decompress(packed)
        except (OSError, EOFError, zlib.error) as exc:
            raise UnsupportedFrostbite(f"{self.path.name}: the metadata is not a gzip stream ({exc})") from exc
        self.payload_at = 8 + meta_size
        self.version, self.entries, self.compressed, self.payload_size = parse_metadata(meta, self.path.name)
        file_size = self.path.stat().st_size
        if not self.compressed and self.payload_at + self.payload_size > file_size + _slack(self.payload_size):
            raise UnsupportedFrostbite(f"{self.path.name}: its payload is declared longer than the file")

    def files(self) -> list[FbrbEntry]:
        """The entries that are not deleted."""
        return [e for e in self.entries if not e.deleted]

    def read(self, entry: FbrbEntry) -> bytes:
        return self.read_many([entry])[0]

    def read_many(self, entries: list[FbrbEntry]) -> list[bytes]:
        """The bytes of each entry, in the order given; a compressed payload is inflated once for all of them."""
        wanted = [(e.offset, e.offset + e.size) for e in entries]
        if not self.compressed:
            out = []
            with open(self.path, "rb") as handle:
                for start, end in wanted:
                    handle.seek(self.payload_at + start)
                    data = handle.read(end - start)
                    if len(data) != end - start:
                        raise UnsupportedFrostbite(f"{self.path.name} ends inside an entry")
                    out.append(data)
            return out
        return self._inflate(wanted)

    def _inflate(self, wanted: list[tuple[int, int]]) -> list[bytes]:
        out: list[bytes | None] = [None] * len(wanted)
        pending = sorted((s, e, i) for i, (s, e) in enumerate(wanted))
        k = 0
        buf = bytearray()
        at = 0
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        with open(self.path, "rb") as handle:
            handle.seek(self.payload_at)
            while k < len(pending):
                chunk = handle.read(1 << 20)
                try:
                    buf += inflater.decompress(chunk) if chunk else inflater.flush()
                except zlib.error as exc:
                    raise UnsupportedFrostbite(f"{self.path.name}: the payload is not a gzip stream ({exc})") from exc
                while k < len(pending) and pending[k][1] <= at + len(buf):
                    start, end, i = pending[k]
                    out[i] = bytes(buf[start - at : end - at])
                    k += 1
                keep = pending[k][0] if k < len(pending) else at + len(buf)
                cut = min(max(keep - at, 0), len(buf))
                del buf[:cut]
                at += cut
                if not chunk or inflater.eof:
                    if k < len(pending):
                        raise UnsupportedFrostbite(
                            f"{self.path.name}: the payload inflates to {at + len(buf)} bytes, "
                            f"short of an entry ending at {pending[k][1]}"
                        )
                    break
        return out  # type: ignore[return-value]


def _slack(size: int) -> int:
    """How far an entry may run past the declared payload (the notes' tolerance)."""
    return max(1 << 20, size // 1000)


def parse_metadata(meta: bytes, name: str = "fbrb") -> tuple[int, list[FbrbEntry], bool, int]:
    """(version word, entries, payload compressed, payload size) of decompressed FbRB metadata."""
    if len(meta) < 12:
        raise UnsupportedFrostbite(f"{name}: the metadata is too short")
    version, string_size = struct.unpack_from(">II", meta, 0)
    strings = meta[8 : 8 + string_size]
    at = 8 + string_size
    if len(strings) != string_size or at + 4 > len(meta):
        raise UnsupportedFrostbite(f"{name}: the string table runs past the metadata")
    (count,) = struct.unpack_from(">I", meta, at)
    at += 4
    if at + 24 * count + 5 > len(meta):
        raise UnsupportedFrostbite(f"{name}: {count} entries do not fit the metadata")

    def string(offset: int) -> str:
        if offset >= string_size:
            raise UnsupportedFrostbite(f"{name}: a string offset {offset} is past the table ({string_size})")
        end = strings.find(b"\x00", offset)
        return strings[offset : end if end >= 0 else string_size].decode("utf-8", "replace")

    entries = []
    for i in range(count):
        path_at, flags, offset, size, alt, type_at = struct.unpack_from(">6I", meta, at + 24 * i)
        entries.append(FbrbEntry(string(path_at), string(type_at), flags, offset, size, alt))
    at += 24 * count
    compressed = meta[at]
    (payload_size,) = struct.unpack_from(">I", meta, at + 1)
    if compressed not in (0, 1):
        raise UnsupportedFrostbite(f"{name}: the payload flag is {compressed}, not 0 or 1")
    limit = payload_size + _slack(payload_size)
    for entry in entries:
        if not entry.deleted and entry.offset + entry.size > limit:
            raise UnsupportedFrostbite(f"{name}: {entry.path} ends past the payload")
    return version, entries, bool(compressed), payload_size


def list_fbrb(path: str | Path) -> list[tuple[str, str, int]]:
    """(path, type, size) of every entry of an archive that is not deleted."""
    return [(e.path, e.type, e.size) for e in FbrbArchive(path).files()]


def extract_fbrb(path: str | Path, out: str | Path, log=print) -> int:
    """
    Every entry of an archive written under `out`, at its path (with `.<type>`
    added when the path has no extension). Returns how many were written.
    """
    archive = FbrbArchive(path)
    out = Path(out).resolve()
    files = archive.files()
    written = 0
    for entry, data in zip(files, archive.read_many(files)):
        rel = _norm(entry.path)
        if "." not in rel.rsplit("/", 1)[-1] and entry.type:
            rel += "." + entry.type.lower()
        target = (out / rel).resolve()
        if out not in target.parents:
            log(f"  skipped {entry.path}: it would land outside {out}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written += 1
    return written


# ---------------------------------------------------------------------------
# Binary DBX


@dataclass
class DbxNumbers:
    """A numeric array as stored: big-endian values of one width."""

    width: int
    raw: bytes

    def __len__(self) -> int:
        return len(self.raw) // self.width

    def floats(self) -> np.ndarray:
        kind = {2: ">f2", 4: ">f4", 8: ">f8"}[self.width]
        return np.frombuffer(self.raw, kind).astype(np.float64)

    def ints(self) -> np.ndarray:
        kind = {2: ">u2", 4: ">i4", 8: ">i8"}[self.width]
        return np.frombuffer(self.raw, kind).astype(np.int64)


@dataclass
class DbxElement:
    tag: str
    attributes: dict = field(default_factory=dict)
    #: A string (None for none), `DbxNumbers`, or the fallback's one byte.
    value: object = None
    children: list = field(default_factory=list)
    container: bool = False
    #: The value came from the fallback whose type the notes do not know.
    guessed: bool = False

    @property
    def name(self) -> str | None:
        return self.attributes.get("name")

    @property
    def ref(self) -> str | None:
        return self.attributes.get("ref")

    def child(self, name: str) -> "DbxElement | None":
        for c in self.children:
            if c.name == name:
                return c
        return None

    def find(self, name: str) -> "DbxElement | None":
        """The first element named `name` at any depth below this one."""
        for c in self.children:
            if c.name == name:
                return c
            hit = c.find(name)
            if hit is not None:
                return hit
        return None

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


@dataclass
class DbxPartition:
    root: DbxElement
    instances: dict
    primary: DbxElement | None
    guessed: int = 0

    @property
    def guid(self) -> str:
        return str(self.root.attributes.get("guid", ""))


def _uleb(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if at >= len(data):
            raise UnsupportedFrostbite("a DBX number runs past the end")
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, at
        shift += 7
        if shift > 63:
            raise UnsupportedFrostbite("a DBX number does not end")


def read_dbx(data: bytes, name: str = "dbx") -> DbxPartition:
    """A binary DBX partition as a tree (see the module notes)."""
    if data[:8] != DBX_MARKER:
        raise UnsupportedFrostbite(f"{name}: no {{binary}} marker; not a binary DBX")
    if len(data) < 0x18:
        raise UnsupportedFrostbite(f"{name}: too short for a DBX header")
    _w0, _w1, span, count = struct.unpack_from(">4I", data, 8)
    if count > 1_000_000 or 4 * count > span or 0x18 + span > len(data):
        raise UnsupportedFrostbite(f"{name}: a string table of {count} strings in {span} bytes does not fit")
    offsets = struct.unpack_from(f">{count}I", data, 0x18)
    table_at = 0x18 + 4 * count
    table = data[table_at : 0x18 + span]
    strings = []
    for i, start in enumerate(offsets):
        end = offsets[i + 1] if i + 1 < count else len(table)
        if not start <= end <= len(table):
            raise UnsupportedFrostbite(f"{name}: string {i} spans {start}..{end} of a {len(table)}-byte table")
        raw = table[start:end]
        if raw.endswith(b"\x00"):
            raw = raw[:-1]
        strings.append(raw.decode("utf-8", "replace"))

    def text(index: int) -> str:
        if index >= count:
            raise UnsupportedFrostbite(f"{name}: string index {index} of {count}")
        return strings[index]

    roots: list[DbxElement] = []
    stack: list[DbxElement] = []
    guessed = 0
    at = 0x18 + span
    while at < len(data):
        prefix, at = _uleb(data, at)
        if prefix == 0:
            if not stack:
                raise UnsupportedFrostbite(f"{name}: a close with no open container at {at - 1}")
            stack.pop()
            continue
        if at >= len(data):
            raise UnsupportedFrostbite(f"{name}: an element ends after its tag")
        kind, n_attr = data[at] >> 4, data[at] & 0x0F
        at += 1
        attributes = {}
        for _ in range(n_attr):
            key, at = _uleb(data, at)
            value, at = _uleb(data, at)
            attributes[text(key)] = text(value)
        element = DbxElement(text(prefix), attributes)
        if kind == 0xA:
            at += 1
            element.container = True
        elif kind == 0x2:
            index, at = _uleb(data, at)
            element.value = text(index) or None
        elif kind == 0x7:
            n, at = _uleb(data, at)
            width, at = _uleb(data, at)
            if width not in (2, 4, 8) or n > 10_000_000 or at + n * width > len(data):
                raise UnsupportedFrostbite(f"{name}: a numeric array of {n} x {width} bytes does not fit")
            element.value = DbxNumbers(width, data[at : at + n * width])
            at += n * width
        else:
            if at + 2 > len(data):
                raise UnsupportedFrostbite(f"{name}: an element ends inside its value")
            element.value = data[at + 1]
            element.guessed = True
            guessed += 1
            at += 2
        (stack[-1].children if stack else roots).append(element)
        if element.container:
            stack.append(element)
    if stack:
        raise UnsupportedFrostbite(f"{name}: {len(stack)} containers are not closed")
    if len(roots) != 1 or roots[0].tag != "partition":
        raise UnsupportedFrostbite(f"{name}: the document is not one `partition`")
    root = roots[0]
    instances = {}
    for c in root.children:
        if c.tag == "instance" and "guid" in c.attributes:
            instances[c.attributes["guid"].lower()] = c
    primary = instances.get(str(root.attributes.get("primaryInstance", "")).lower())
    return DbxPartition(root, instances, primary, guessed)


def split_ref(ref: str | None) -> tuple[str | None, str | None]:
    """(partition path or None for this partition, instance GUID or None for its primary instance)."""
    if not ref:
        return None, None
    ref = ref.replace("\\", "/").strip()
    if "/" not in ref:
        return (None, ref.lower()) if _GUID.match(ref) else (ref.lower(), None)
    path, last = ref.rsplit("/", 1)
    if _GUID.match(last):
        return _norm(path), last.lower()
    return _norm(ref), None


def transform_rows(numbers: DbxNumbers | None) -> np.ndarray | None:
    """
    A `Transform` as a (4, 4) row-vector matrix: right, up, forward and
    translation, the fourth number of each ignored (the notes find it unused).
    """
    if not isinstance(numbers, DbxNumbers) or len(numbers) != 16 or numbers.width != 4:
        return None
    v = numbers.floats().reshape(4, 4).copy()
    if not np.isfinite(v[:, :3]).all():
        return None
    v[:, 3] = (0, 0, 0, 1)
    return v


# ---------------------------------------------------------------------------
# MeshData


@dataclass
class Bc2Subset:
    name: str
    positions: np.ndarray
    faces: np.ndarray


def _half_or_float(vb: bytes, subsets: list[tuple], stride: int) -> str | None:
    """Whether positions of this stride are floats or halves: of the decodings that give finite coordinates of a
    sane size, the one whose triangles are smaller against the mesh's size; floats unless halves are clearly so
    (a heuristic, as the notes' own scoring is)."""
    best = None
    for kind, width in (("<f4", 12), ("<f2", 6)):
        if stride < width:
            continue
        ratios = []
        for vertex_offset, count, faces in subsets:
            raw = np.frombuffer(vb, np.uint8, count * stride, vertex_offset).reshape(count, stride)
            pts = raw[:, :width].copy().view(kind).astype(np.float64)
            # Not finite, absurdly large, or collapsing distinct vertices onto each other: not positions.
            if not np.isfinite(pts).all() or np.abs(pts).max(initial=0) > 20_000 or \
                    len(np.unique(pts, axis=0)) < 0.5 * len(pts):
                ratios = None
                break
            if len(faces):
                edges = np.linalg.norm(pts[faces[:, 0]] - pts[faces[:, 1]], axis=1)
                size = np.linalg.norm(pts.max(0) - pts.min(0)) or 1.0
                ratios.append(float(np.median(edges)) / size)
        if ratios is None:
            continue
        score = float(np.median(ratios)) if ratios else 0.0
        if best is None or score * 1.5 < best[0]:
            best = (score, kind)
    return None if best is None else best[1]


def _strip(indices: np.ndarray) -> np.ndarray:
    tris = []
    for i in range(len(indices) - 2):
        a, b, c = int(indices[i]), int(indices[i + 1]), int(indices[i + 2])
        if a == b or b == c or a == c:
            continue
        tris.append((a, c, b) if i % 2 else (a, b, c))
    return np.array(tris, np.int64).reshape(-1, 3)


def read_meshdata(data: bytes, name: str = "mesh") -> list[Bc2Subset]:
    """A PC MeshData resource's drawn subsets (positions and triangles), as the module notes lay it out."""
    if len(data) < 7:
        raise UnsupportedFrostbite(f"{name}: too short for MeshData")
    n_sub = data[6]
    at = 7
    heads = []
    for k in range(n_sub):
        end = data.find(b"\x00", at)
        if end < 0:
            raise UnsupportedFrostbite(f"{name}: subset {k}'s name does not end")
        sub_name = data[at:end].decode("latin-1")
        at = end + 1
        if at + 22 > len(data):
            raise UnsupportedFrostbite(f"{name}: subset {k} runs past the resource")
        prims, verts, first, voffset = struct.unpack_from("<4I", data, at)
        stride, ptype, _bones, palette = struct.unpack_from("<4B", data, at + 16)
        (palette2,) = struct.unpack_from("<H", data, at + 20)
        if palette2 != palette:
            raise UnsupportedFrostbite(f"{name}: subset {k}'s two palette counts differ ({palette}, {palette2})")
        at += 22 + 2 * palette
        heads.append((sub_name, prims, verts, first, voffset, stride, ptype))
    # The buffer sizes and index format: the three words that make the buffers end the resource.
    limit = min(len(data) - 12, at + (1 << 20))
    if limit < at:
        raise UnsupportedFrostbite(f"{name}: nothing after the subsets")
    b = np.frombuffer(data, np.uint8).astype(np.uint64)

    cands = np.arange(at, limit + 1)

    def words(shift: int) -> np.ndarray:
        idx = cands + shift
        return b[idx] | b[idx + 1] << 8 | b[idx + 2] << 16 | b[idx + 3] << 24

    vb_size, ib_size, fmt = words(0), words(4), words(8)
    hit = np.nonzero((fmt <= 1) & (cands.astype(np.uint64) + 12 + vb_size + ib_size == len(data)))[0]
    if not len(hit):
        raise UnsupportedFrostbite(f"{name}: no buffer sizes make the buffers end the resource")
    c = int(cands[hit[0]])
    vb_len, ib_len, index_format = int(vb_size[hit[0]]), int(ib_size[hit[0]]), int(fmt[hit[0]])
    vb = data[c + 12 : c + 12 + vb_len]
    ib = np.frombuffer(data, "<u4" if index_format else "<u2", ib_len // (4 if index_format else 2), c + 12 + vb_len)
    parsed = []
    for sub_name, prims, verts, first, voffset, stride, ptype in heads:
        if "zonly" in sub_name.lower() or not prims or not verts:
            continue
        if stride < 6 or voffset + verts * stride > len(vb):
            raise UnsupportedFrostbite(f"{name}: subset {sub_name}'s vertices run past the buffer")
        if ptype == 3:
            idx = ib[first : first + 3 * prims]
            if len(idx) != 3 * prims:
                raise UnsupportedFrostbite(f"{name}: subset {sub_name}'s indices run past the buffer")
            faces = idx.astype(np.int64).reshape(-1, 3)
        elif ptype == 5:
            idx = ib[first : first + prims + 2]
            if len(idx) != prims + 2:
                raise UnsupportedFrostbite(f"{name}: subset {sub_name}'s strip runs past the buffer")
            faces = _strip(idx)
        else:
            raise UnsupportedFrostbite(f"{name}: subset {sub_name} has primitive type {ptype}")
        if len(faces) and faces.max() >= verts:
            raise UnsupportedFrostbite(f"{name}: subset {sub_name} indexes past its {verts} vertices")
        parsed.append((sub_name, voffset, verts, stride, faces))
    out = []
    for stride in sorted({p[3] for p in parsed}):
        group = [p for p in parsed if p[3] == stride]
        kind = _half_or_float(vb, [(p[1], p[2], p[4]) for p in group], stride)
        if kind is None:
            raise UnsupportedFrostbite(f"{name}: positions of stride {stride} decode neither as floats nor halves")
        width = 12 if kind == "<f4" else 6
        for sub_name, voffset, verts, _s, faces in group:
            raw = np.frombuffer(vb, np.uint8, verts * stride, voffset).reshape(verts, stride)
            pts = raw[:, :width].copy().view(kind).astype(np.float32)
            out.append(Bc2Subset(sub_name, pts, faces))
    return out


# ---------------------------------------------------------------------------
# Terrain


@dataclass
class Heightfield:
    name: str
    lo: np.ndarray
    hi: np.ndarray
    side: int
    heights: np.ndarray

    @property
    def spacing(self) -> float:
        return float(self.hi[0] - self.lo[0]) / self.side


def read_heightfield(data: bytes, name: str = "heightfield") -> Heightfield:
    """A PC TerrainHeightfield resource (see the module notes)."""
    if len(data) < 0x31:
        raise UnsupportedFrostbite(f"{name}: too short for a heightfield")
    bounds = np.array(struct.unpack_from("<6f", data, 0), np.float64)
    (side,) = struct.unpack_from("<I", data, 0x18)
    lo, hi = bounds[:3], bounds[3:]
    if not np.isfinite(bounds).all() or not (lo <= hi).all() or hi[0] == lo[0] or hi[2] == lo[2]:
        raise UnsupportedFrostbite(f"{name}: its bounds are not a box")
    if not 2 <= side <= 8192 or 0x31 + 2 * side * side > len(data):
        raise UnsupportedFrostbite(f"{name}: a side of {side} samples does not fit {len(data)} bytes")
    raw = np.frombuffer(data, "<u2", side * side, 0x31).reshape(side, side)
    heights = (lo[1] + raw.astype(np.float64) * (hi[1] - lo[1]) / 65535.0).astype(np.float32)
    return Heightfield(name, lo, hi, side, heights)


def heightfield_mesh(field_: Heightfield, max_side: int = GROUND_MAX) -> tuple[np.ndarray, np.ndarray]:
    """Points and triangles of a heightfield, at most `max_side` samples a side (its first and last rows kept);
    each cell split along its low-x, low-z to high-x, high-z diagonal, as the notes say the game does."""
    side = field_.side
    n = min(side, max_side)
    pick = np.unique(np.round(np.linspace(0, side - 1, n)).astype(np.int64))
    step = (field_.hi[[0, 2]] - field_.lo[[0, 2]]) / side
    gx, gz = np.meshgrid(field_.lo[0] + pick * step[0], field_.lo[2] + pick * step[1])
    heights = field_.heights[np.ix_(pick, pick)]
    points = np.stack([gx.ravel(), heights.ravel(), gz.ravel()], 1).astype(np.float32)
    m = len(pick)
    r, c = np.meshgrid(np.arange(m - 1), np.arange(m - 1), indexing="ij")
    a = (r * m + c).ravel()
    b, d, e = a + 1, a + m, a + m + 1
    faces = np.concatenate([np.stack([a, d, e], 1), np.stack([a, e, b], 1)])
    return points, faces


# ---------------------------------------------------------------------------
# The install


def _child(folder: Path, name: str) -> Path | None:
    """`folder/name`, whatever the case of `name` on disk."""
    direct = folder / name
    if direct.exists():
        return direct
    try:
        for p in folder.iterdir():
            if p.name.lower() == name.lower():
                return p
    except OSError:
        pass
    return None


def _levels_folder(root: Path) -> Path | None:
    levels = _child(root, "Levels")
    return levels if levels is not None and levels.is_dir() else None


def is_bc2_install(root: str | Path) -> bool:
    """Whether `root` holds Bad Company 2's levels: `Levels/<level>/level-00.fbrb`."""
    levels = _levels_folder(Path(root))
    if levels is None:
        return False
    try:
        return any(p.is_dir() and _child(p, "level-00.fbrb") is not None for p in levels.iterdir())
    except OSError:
        return False


class Bc2Install:
    """A Bad Company 2 install: its levels and the shared archives."""

    generation = GAME_KEY
    untested = True

    def __init__(self, root: str | Path):
        from .games import GAMES

        self.root = Path(root)
        if not is_bc2_install(self.root):
            raise UnsupportedFrostbite(f"no Levels\\<level>\\level-00.fbrb in {self.root}: not a Bad Company 2 install")
        game = GAMES[GAME_KEY]
        self.title, self.folder = game.title, game.folder
        self.levels_folder = _levels_folder(self.root)

    def levels(self) -> dict[str, Path]:
        """Every level, by its folder's name in lower case: a folder with a `level-00.fbrb`, not a `*_common` one."""
        found = {}
        for p in sorted(self.levels_folder.iterdir()):
            if p.is_dir() and not p.name.lower().endswith("_common") and _child(p, "level-00.fbrb") is not None:
                found[p.name.lower()] = p
        return found

    def multiplayer_levels(self) -> dict[str, Path]:
        """The levels not of the campaign (`sp_`)."""
        return {k: v for k, v in self.levels().items() if not k.startswith("sp_")}

    def archives(self, name: str) -> tuple[list[Path], list[str]]:
        """The archives a level is read from, level first, and what is missing of the ones it needs."""
        folder = self.levels().get(name.lower())
        if folder is None:
            raise UnsupportedFrostbite(f"no level called {name!r} in {self.levels_folder}; `levels` lists them")
        found, missing = [], []
        for file in ("level-00.fbrb", "terrain-00.fbrb"):
            path = _child(folder, file)
            (found.append(path) if path is not None else missing.append(f"{folder.name}/{file}"))
        common = ["mp_common"] if not name.lower().startswith("sp_") else ["sp_common", "mp_common"]
        for family in common:
            shared = _child(self.levels_folder, family)
            path = _child(shared, "level-00.fbrb") if shared is not None else None
            (found.append(path) if path is not None else missing.append(f"{family}/level-00.fbrb"))
        return found, missing


class Bc2Files:
    """The entries of a level's archives by name (the first archive listing a name wins), read in batches."""

    def __init__(self, archives: list[FbrbArchive]):
        self.archives = archives
        self.by_name: dict[str, tuple[FbrbArchive, FbrbEntry]] = {}
        self.by_stem: dict[str, list[tuple[FbrbArchive, FbrbEntry]]] = {}
        for archive in archives:
            for entry in archive.files():
                key = _norm(entry.path)
                self.by_name.setdefault(key, (archive, entry))
                self.by_stem.setdefault(_stem(key), []).append((archive, entry))
        self._dbx: dict[str, DbxPartition | None] = {}
        self.unreadable: dict[str, str] = {}

    def find(self, path: str, kind: str | None = None):
        """The entry named `path` (with or without its extension), of type `kind` if given (case ignored)."""
        key = _norm(path)
        hits = []
        if key in self.by_name:
            hits.append(self.by_name[key])
        hits += self.by_stem.get(_stem(key), [])
        for archive, entry in hits:
            if kind is None or kind.lower() in (entry.type.lower(), entry.path.rsplit(".", 1)[-1].lower()):
                return archive, entry
        return None

    def read(self, items: list[tuple[FbrbArchive, FbrbEntry]]) -> list[bytes]:
        out: list[bytes | None] = [None] * len(items)
        for archive in self.archives:
            mine = [i for i, (a, _e) in enumerate(items) if a is archive]
            if mine:
                for i, data in zip(mine, archive.read_many([items[i][1] for i in mine])):
                    out[i] = data
        return out  # type: ignore[return-value]

    def partitions(self, paths) -> None:
        """Read the DBX partitions named, in one pass over each archive."""
        todo, keys = [], []
        for path in paths:
            key = _norm(path)
            if key in self._dbx or key in keys:
                continue
            hit = self.find(key, "dbx")
            if hit is None:
                self._dbx[key] = None
                self.unreadable[key] = "not in the level's archives"
                continue
            todo.append(hit)
            keys.append(key)
        for key, data in zip(keys, self.read(todo)):
            try:
                self._dbx[key] = read_dbx(data, key)
            except (UnsupportedFrostbite, struct.error, IndexError) as exc:
                self._dbx[key] = None
                self.unreadable[key] = str(exc)

    def partition(self, path: str) -> DbxPartition | None:
        key = _norm(path)
        if key not in self._dbx:
            self.partitions([key])
        return self._dbx[key]


# ---------------------------------------------------------------------------
# The level


@dataclass
class Bc2Placed:
    #: MeshData base path (`<mesh>`, without `_lod<n>_data`) -> list of (4, 4) row-vector transforms.
    meshes: dict[str, list[np.ndarray]] = field(default_factory=dict)
    groups: int = 0
    group_copies: int = 0
    notes: dict[str, int] = field(default_factory=dict)

    def note(self, text: str) -> None:
        self.notes[text] = self.notes.get(text, 0) + 1


def _short_type(element: DbxElement) -> str:
    return str(element.attributes.get("type", "")).rsplit(".", 1)[-1]


def _resolve(files: Bc2Files, part_path: str, part: DbxPartition, ref: str | None):
    """(partition path, partition, instance) a reference names, or None (and the partition to fetch first)."""
    path, guid = split_ref(ref)
    if path is None:
        target_path, target = part_path, part
    else:
        target_path, target = path, files.partition(path)
        if target is None:
            return None
    inst = target.primary if guid is None else target.instances.get(guid)
    return None if inst is None else (target_path, target, inst)


def walk_level(files: Bc2Files, level_path: str) -> Bc2Placed:
    """Every mesh the level places, with its transforms (see "What a level places")."""
    placed = Bc2Placed()
    level = files.partition(level_path)
    if level is None or level.primary is None:
        raise UnsupportedFrostbite(
            f"the level partition {level_path} is {files.unreadable.get(_norm(level_path), 'without a primary instance')}"
        )
    # Breadth first, so each round's partitions are read in one pass.
    frontier = [(level_path, level, level.primary, np.eye(4), 0)]
    while frontier:
        wanted = set()
        for part_path, part, inst, _m, _d in frontier:
            for el in inst.walk():
                p, _g = split_ref(el.ref)
                if p is not None:
                    wanted.add(p)
            # A group's Havok partition is named one step further in.
            physics = inst.child("PhysicsData") if _short_type(inst) in GROUP_TYPES else None
            if physics is not None and split_ref(physics.ref)[0] is None:
                local = part.instances.get(split_ref(physics.ref)[1] or "")
                asset = local.find("Asset") if local is not None else None
                if asset is not None and split_ref(asset.ref)[0]:
                    wanted.add(split_ref(asset.ref)[0])
        files.partitions(sorted(w for w in wanted if _norm(w) not in files._dbx))
        nxt = []
        for part_path, part, inst, parent, depth in frontier:
            nxt += _visit(files, placed, part_path, part, inst, parent, depth)
        frontier = nxt
    return placed


def _visit(files, placed, part_path, part, inst, parent, depth) -> list:
    out = []
    if depth > DEPTH:
        placed.note("blueprints nested too deep, not followed")
        return out
    kind = _short_type(inst)
    if kind in GROUP_TYPES:
        _group(files, placed, part_path, part, inst, parent)
        return out
    local = None
    if kind.endswith("ReferenceObjectData"):
        local = transform_rows(inst.child("Transform").value if inst.child("Transform") else None)
        if local is None:
            placed.note("references without a sixteen-number Transform, left out")
            return out
    here = parent if local is None else local @ parent
    mesh = inst.child("Mesh")
    if mesh is not None and mesh.ref:
        path, _guid = split_ref(mesh.ref)
        if path is None:
            placed.note("meshes named inside their own partition, left out")
        else:
            placed.meshes.setdefault(path, []).append(here)
    for name in ("ReferencedObject", "Object"):
        f = inst.child(name)
        if f is not None and f.ref:
            hit = _resolve(files, part_path, part, f.ref)
            if hit is None:
                placed.note(f"{name} references to partitions not in the archives")
                continue
            out.append((hit[0], hit[1], hit[2], here, depth + 1))
    objects = inst.child("Objects")
    if objects is not None:
        for item in objects.children:
            if not item.ref:
                continue
            hit = _resolve(files, part_path, part, item.ref)
            if hit is None:
                placed.note("Objects entries naming partitions not in the archives")
                continue
            out.append((hit[0], hit[1], hit[2], here, depth + 1))
    if mesh is None and not out and objects is None and kind and not kind.endswith(("Blueprint", "LevelData")):
        placed.note(f"{kind} (not scenery this reader places)")
    return out


def _numbers_of(element: DbxElement | None) -> np.ndarray | None:
    """An element's numbers: its own array, or its items' (each a number or an array) joined."""
    if element is None:
        return None
    if isinstance(element.value, DbxNumbers):
        return element.value.floats() if element.name != "Enums" else element.value.ints().astype(np.float64)
    parts = []
    for item in element.children:
        if isinstance(item.value, DbxNumbers):
            parts.append(item.value.floats() if element.name != "Enums" else item.value.ints().astype(np.float64))
        elif isinstance(item.value, str):
            try:
                parts.append(np.array([float(item.value)]))
            except ValueError:
                return None
        else:
            sub = _numbers_of(item)
            if sub is None:
                return None
            parts.append(sub)
    return np.concatenate(parts) if parts else np.zeros(0)


def _enumeration(spawn: DbxElement) -> float | None:
    e = spawn.find("Enumeration") if spawn.name != "Enumeration" else spawn
    if e is None:
        return None
    if isinstance(e.value, DbxNumbers) and len(e.value) == 1:
        return float(e.value.ints()[0])
    if isinstance(e.value, str):
        try:
            return float(e.value)
        except ValueError:
            return None
    return None


def _group(files: Bc2Files, placed: Bc2Placed, part_path: str, part: DbxPartition, inst: DbxElement,
           parent: np.ndarray) -> None:
    placed.groups += 1
    kind = _short_type(inst)
    members = inst.child("MemberDatas")
    if members is None:
        placed.note(f"{kind} without MemberDatas, left out")
        return
    spawns: list[tuple[str | None, float | None]] = []
    for member in members.children:
        mesh = member.find("Mesh")
        path = split_ref(mesh.ref)[0] if mesh is not None and mesh.ref else None
        datas = member.find("SpawnDatas")
        for spawn in (datas.children if datas is not None else []):
            spawns.append((path, _enumeration(spawn)))
    placed.group_copies += len(spawns)
    physics = inst.child("PhysicsData")
    hit = _resolve(files, part_path, part, physics.ref) if physics is not None and physics.ref else None
    asset = hit[2].find("Asset") if hit is not None else None
    havok_path = split_ref(asset.ref)[0] if asset is not None and asset.ref else None
    havok = files.partition(havok_path) if havok_path else None
    if havok is None:
        placed.note(f"{kind}: its Havok partition (PhysicsData -> Asset) is not readable, {len(spawns)} copies left out")
        return
    transforms = _numbers_of(havok.root.find("Transforms"))
    enums = _numbers_of(havok.root.find("Enums"))
    n = len(spawns)
    if transforms is None or len(transforms) != 16 * n:
        placed.note(f"{kind}: Havok Transforms are not sixteen numbers a spawn, {n} copies left out")
        return
    ours = [e for _p, e in spawns]
    if enums is None or len(enums) != n or any(e is None for e in ours) or not np.array_equal(np.array(ours), enums):
        placed.note(f"{kind}: spawn enumerations do not match the Havok Enums, {n} copies left out")
        return
    rows = transforms.reshape(n, 4, 4).copy()
    rows[:, :, 3] = (0, 0, 0, 1)
    for (path, _e), m in zip(spawns, rows):
        if path is None or not np.isfinite(m).all():
            placed.note(f"{kind}: spawns of members without a mesh, left out")
            continue
        placed.meshes.setdefault(path, []).append(m @ parent)


def _mesh_name(base: str, lod: int) -> str:
    return f"{_norm(base)}_lod{lod}_data"


def _load_meshes(files: Bc2Files, bases: list[str], lod: int, report: dict) -> dict[str, list[Bc2Subset]]:
    items, keys = [], []
    for base in bases:
        hit = files.find(_mesh_name(base, lod))
        if hit is not None:
            items.append(hit)
            keys.append(base)
    out = {}
    for base, data in zip(keys, files.read(items)):
        try:
            out[base] = read_meshdata(data, _mesh_name(base, lod))
        except (UnsupportedFrostbite, struct.error, ValueError, IndexError) as exc:
            key = f"unread: {str(exc).split(': ', 1)[-1][:60]}"
            report[key] = report.get(key, 0) + 1
    return out


def build_bc2_level(install, name: str, textures: int = 0, budget: int = BUDGET, log=print):
    """
    A Bad Company 2 level as a `legacylevel.LegacyLevelModel`: its placed
    meshes (flat colours by kind) and its heightfields. Raises
    `UnsupportedFrostbite` saying what is missing when neither can be read.
    """
    from .frostbitelevel import CINEMATIC, COLOURS, EFFECTS, LIGHTING, category, place
    from .legacylevel import LegacyLevelModel, NOT_SURFACE

    game = install if isinstance(install, Bc2Install) else Bc2Install(install)
    paths, missing = game.archives(name)
    folder = game.levels()[name.lower()]
    if not paths or paths[0].parent != folder or paths[0].name.lower() != "level-00.fbrb":
        raise UnsupportedFrostbite(f"{game.title} level {folder.name}: no level-00.fbrb in {folder}")
    archives = []
    for path in paths:
        try:
            archives.append(FbrbArchive(path))
        except (UnsupportedFrostbite, OSError) as exc:
            missing.append(f"{path.parent.name}/{path.name} ({exc})")
    files = Bc2Files(archives)
    model = LegacyLevelModel(folder.name)
    report = model.report
    report["note"] = f"{game.title} is untested: read from public format notes only"
    for item in missing:
        report[f"missing {item}"] = "its content is left out"
    if textures:
        report["colour maps"] = "not read for this game (the ITexture resource is not implemented); flat colours"
    report["water"] = "not read (WaterMesh is not implemented)"

    problems = []
    placed = None
    level_path = f"levels/{folder.name}"
    if files.find(level_path, "dbx") is None:
        problems.append(f"the level archive holds no {level_path}.dbx (the level's own partition)")
    else:
        try:
            placed = walk_level(files, level_path)
        except UnsupportedFrostbite as exc:
            problems.append(str(exc))
    if placed is not None:
        for note, count in sorted(placed.notes.items()):
            report[note] = count
        if placed.groups:
            report["model groups"] = f"{placed.groups}, {placed.group_copies} copies"
        keep = {b: v for b, v in placed.meshes.items()
                if not (EFFECTS.search(b) or CINEMATIC.search(b) or LIGHTING.search(b) or NOT_SURFACE.search(b))}
        report["placed meshes"] = len(keep)
        report["placed copies"] = sum(len(v) for v in keep.values())
        chosen: dict[str, tuple[int, list[Bc2Subset]]] = {
            base: (0, subsets) for base, subsets in _load_meshes(files, list(keep), 0, report).items()}
        if len(chosen) < len(keep):
            report["meshes without a readable _lod0_data"] = len(keep) - len(chosen)

        def cost(base: str) -> int:
            return sum(len(s.faces) for s in chosen[base][1]) * len(keep[base])

        # While over the budget, the costliest meshes drop a level of detail.
        for lod in range(1, LODS):
            if sum(cost(b) for b in chosen) <= budget:
                break
            coarser = _load_meshes(files, [b for b, (level, _s) in chosen.items() if level == lod - 1], lod, report)
            for base in sorted(chosen, key=cost, reverse=True):
                if sum(cost(b) for b in chosen) <= budget:
                    break
                if base in coarser:
                    chosen[base] = (lod, coarser[base])

        def size(base: str) -> float:
            pts = np.concatenate([s.positions for s in chosen[base][1]]) if chosen[base][1] else np.zeros((1, 3))
            return float(np.linalg.norm(pts.max(0) - pts.min(0)))

        # Still over: the smallest meshes are left out, smallest first.
        total = dropped = 0
        for base in sorted(chosen, key=size, reverse=True):
            subsets = chosen[base][1]
            rows = np.array(keep[base])
            if total + cost(base) > budget:
                dropped += 1
                continue
            if not subsets:
                continue
            total += cost(base)
            faces, at = [], 0
            for s in subsets:
                faces.append(s.faces + at)
                at += len(s.positions)
            pts = np.concatenate([s.positions for s in subsets])
            faces = np.concatenate(faces)
            world = place(pts, rows)
            k = len(pts)
            all_faces = (faces[None, :, :] + (np.arange(len(rows)) * k)[:, None, None]).reshape(-1, 3)
            # A mirrored copy turns its triangles over.
            flip = np.linalg.det(rows[:, :3, :3]) < 0
            if flip.any():
                mask = np.repeat(flip, len(faces))
                all_faces[mask] = all_faces[mask][:, ::-1]
            part = category(base, [s.name for s in subsets])
            model.add(part, world, all_faces, np.array(COLOURS.get(part, COLOURS["structure:props"]), np.float32))
        if dropped:
            report["left out for the budget"] = dropped
        coarse = sum(1 for level, _s in chosen.values() if level)
        if coarse:
            report["meshes at a coarser level of detail"] = coarse
    # Terrain.
    fields = []
    for archive in archives:
        heights = [e for e in archive.files() if "heightfield" in e.type.lower()]
        for entry, data in zip(heights, archive.read_many(heights)):
            try:
                fields.append(read_heightfield(data, entry.path))
            except (UnsupportedFrostbite, struct.error, ValueError) as exc:
                report[f"unread heightfield {entry.path}"] = str(exc)
    if fields:
        fields.sort(key=lambda f: -f.side)
        for f in fields:
            points, faces = heightfield_mesh(f)
            model.add("ground:terrain", points, faces, np.array(COLOURS["ground:terrain"], np.float32))
        main = fields[0]
        model.heightfield = (main.heights, float(main.lo[0]), float(main.lo[2]), main.spacing)
        report["terrain"] = f"{len(fields)} heightfields, the finest {main.side}x{main.side} at {main.spacing:g} m"
    else:
        problems.append("no TerrainHeightfield resource in the level's archives")
        report["terrain"] = "none"
    if files.unreadable:
        report["partitions not read"] = len(files.unreadable)
    if not model.parts:
        raise UnsupportedFrostbite(
            f"{game.title} level {folder.name} (untested): nothing could be read - " + "; ".join(problems + [
                f"missing {m}" for m in missing])
        )
    report["triangles"] = model.triangles()
    return model
