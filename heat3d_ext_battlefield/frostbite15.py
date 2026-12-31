"""
Battlefield: Bad Company 2 (Frostbite 1.5): its `.fbrb` archives, its binary
DBX partitions, and a level built from them.

Written from public format notes - the format documentation published with
the BC2_Blender importer (`docs/formats`: fbrb, terrain-and-dbx,
levels-and-maps, meshes), read as documentation - and checked against the
game's own files; where the game differs from the notes, the layout below is
the game's. `tools/probe_bc2_ground.py` checks placement against the terrain.

The install
-----------
Level folders sit in two layers, the newer first: `Package/levels/<level>`
(patches and the levels added later: the Bad Company 1 maps, Vietnam and
more modes) and `Dist/win32/levels/<level>`. A folder holds `level-00.fbrb`
(partitions and meshes), `terrain-00.fbrb` (heightfields), `ingame-00` and
`loader-00` (menus, loading screens). A level is a folder whose `level-00`
holds `Levels/<Name>.dbx` - `Name` in the game's spelling (`MP_001`,
`BC1_Oasis_CQ`, `NAM_MP_002CQ`); `*_common` folders (`mp_common`,
`mp2_common`, `nam_common`, `sp_common`) hold what levels share, and `SP_`
levels are the campaign.

A level lists far more entries than it holds: an entry with flags 0 is not
in that archive (the notes call it deleted). Its content is live in a
common folder or, for a mode added later, in its map's base level
(`mp_001sdm` reads `mp_001`'s). `Bc2Install.archives` orders the archives a
name is looked up in: the level's own folder (newest layer first), the
common folders (the one sharing the level's prefix first), then every other
level folder, the most alike first.

FbRB archives
-------------
All integers big-endian::

    "FbRB"          magic
    u32             the length of the metadata that follows
    metadata        gzip-compressed
    payload         the rest of the file: raw, or one gzip stream

The metadata, decompressed::

    u32             2
    u32             the string table's length, then the strings, NUL-ended
    u32             entry count, then 24 bytes an entry:
                    path (string offset), flags (0x10000 live, 0 not here),
                    offset into the decompressed payload, size, a second
                    size (equal to the first), type (string offset:
                    `<non-resource>` for a `.dbx`, else the resource type)
    u8              1 when the payload is gzip-compressed
    u32             the payload's decompressed size

A compressed payload is not random access: `FbrbArchive.read_many` inflates
it once for a batch of entries. The notes saw one archive whose payload was
declared 64 bytes shorter than its last entry's end; up to max(1 MiB, size /
1000) of that is accepted.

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
                    (numbers of every kind: floats, integers, enumerations,
                    stored the same way; the field says which)
    other           a marker byte and one value byte (booleans in the
                    game's partitions; `DbxElement.guessed`)

The document is one `partition` container (`guid`, `primaryInstance`) of
`instance` elements (`guid`, `type`) holding `field`, `array`, `item` and
`complex` elements, told apart by their `name` attribute. References are
`ref` attributes: `<partition path>/<instance GUID>` in lower case for
another partition, a bare GUID for one in the same partition, `null` for
none.

What a level places
-------------------
From the level's `Levels/<Name>` partition, its primary `LevelData`'s
`Objects`, followed through `ReferencedObject`, a blueprint's `Object` and
`Objects`, and the `ObjectSets` a reference turns on (GUIDs of `ObjectSet`s
in the blueprint's partition; their `Components` are more objects). Every
entity's `Transform` (sixteen numbers: right, up, forward and translation as
rows, the fourth number of each uninitialised) is applied in turn; an entity
with a `Mesh` (`StaticModelEntityData`, `RigidMeshEntityData`, ...) places
that mesh. `AmbientModelEntityData` (models flying a path), meshes under
`fx/` and effect cards (smoke pillars, distant fires) are left out.

The four model groups (`Forest`, `Middlegrowth`, `RigidModelGroup` and
`StaticModelGroupEntityData`): `MemberDatas` items name member instances in
the level partition, each with `SpawnDatas` (one `Enumeration` a copy) and a
`MeshEntityType` whose `Mesh` is the member's. `PhysicsData` names a
`PhysicsEntityData` whose `Asset` names a `HavokAsset` stub whose `Name` is
the partition (`Levels/MP_001/StaticModelGroupEntity_HavokAsset`) holding the
`Transforms` (sixteen numbers a copy, laid out as above) and `Enums`; the
spawns, member after member, pair with them in order, and each spawn's
`Enumeration` equals its `Enums` entry (checked: a group that disagrees is
reported, not placed).

A mesh is drawn from its `MeshData` resource, found by name:
`<mesh partition>_lod<n>_data`, the finest that fits the budget.

MeshData (PC, little-endian): mesh type (u32: 0 rigid, 2 composite), u16,
subset count (u8), then each subset: a NUL-ended name, primitive and vertex
counts, first index, the vertex offset in bytes, stride, primitive type (3 a
triangle list, 5 a strip), two counts and the bone palette (u16 each). A
subset may index past its own vertex count into the vertices of the range it
starts (subsets of a composite mesh share theirs). Then data not laid out
here, then the vertex and index buffer sizes and the index format (0 16-bit,
1 32-bit) as three u32 immediately before the two buffers, found as the
notes find them: the three that make the buffers end the resource. The
position is the first field of a vertex: four halves (x, y, z and +1 or -1)
in the game's meshes with compressed positions, else three floats; told
apart per stride by that fourth half. Subsets named `ZOnly` are depth-only
and skipped.

Terrain
-------
The level's `TerrainEntityData` names its `TerrainData` partition
(`Terrains/MP_001/MP_001`); its heightfields are the resources
`<that path>.Heightfield-<nnn>` (in the level's `terrain-00` or a common
folder's: the Bad Company 1 maps keep theirs in `mp2_common`). The entity's
transform is not applied (see `terrain_fields`).

TerrainHeightfield (PC, little-endian): bounds (six floats: min x, y, z, max
x, y, z), the side in samples (u32), five words, one byte, then side x side
u16 heights from 0x31, row after row along z, each row along x; trailing
data (coarser copies) is not read. x = min x + column * (max x - min x) /
side, z likewise by row, height = min y + raw * (max y - min y) / 65535. A
level has one fine central heightfield (1 m a sample) and, on most levels,
12 to 48 coarser ones round it; all are drawn.

Textures
--------
ITexture (PC, little-endian): see `ITEXTURE_HEADER`; `decode_itexture`
reads its colour formats. With `--textures` the ground is drawn as a
texture. The play area shows what it is made of, half a metre a cell: its
TerrainMaterialMap (`read_material_map`) names each cell's material, and a
material has the mean colour of the terrain's maps that go by its name
(`material_colours`). The ground around it is in the colour of the play
area's rim, tinted by slope. The layers the game itself draws are blended by
masks and compiled shaders, which are not read.

Water
-----
WaterMesh: the surfaces of the sea, the lakes and the rivers
(`read_water_mesh`).

Not read: the placed meshes' textures (a mesh's shaders name them, and the
shaders are compiled into the level's `shaders/dx9_single.res`, which is not
read; the vertex layout past the position is the shader's too, so texture
coordinates are not found reliably), destruction states. The level's report says which.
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
#: The finest terrain side drawn, in samples (central heightfields are 1024 or 2048 samples at 1 m).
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
    """
    Whether positions of this stride are four halves or three floats. A
    compressed position is x, y, z and a fourth half of +1 or -1 (bits 0x3C00
    or 0xBC00) in every vertex, which three floats never give the game's
    meshes; anything else is floats, if they are finite and of a sane size.
    """
    if stride < 8:
        return None
    marks, floats_ok = [], stride >= 12
    for vertex_offset, count, _faces in subsets:
        raw = np.frombuffer(vb, np.uint8, count * stride, vertex_offset).reshape(count, stride)
        w = raw[:, 6:8].copy().view("<u2")[:, 0]
        marks.append(float(np.mean((w & 0x7FFF) == 0x3C00)) if count else 1.0)
        if floats_ok:
            pts = raw[:, :12].copy().view("<f4")
            floats_ok = bool(np.isfinite(pts).all()) and float(np.abs(pts).max(initial=0)) < 100_000
    if min(marks, default=0.0) >= 0.99:
        return "<f2"
    return "<f4" if floats_ok else None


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
        # Subsets may share their vertices: a later one indexes into the range an earlier one starts.
        count = max(verts, int(faces.max()) + 1 if len(faces) else 0)
        if stride < 8 or voffset + count * stride > len(vb):
            raise UnsupportedFrostbite(f"{name}: subset {sub_name}'s vertices run past the buffer")
        parsed.append((sub_name, voffset, count, stride, faces))
    out = []
    for stride in sorted({p[3] for p in parsed}):
        group = [p for p in parsed if p[3] == stride]
        kind = _half_or_float(vb, [(p[1], p[2], p[4]) for p in group], stride)
        if kind is None:
            raise UnsupportedFrostbite(f"{name}: positions of stride {stride} decode neither as floats nor halves")
        width = 12 if kind == "<f4" else 6
        for sub_name, voffset, count, _s, faces in group:
            raw = np.frombuffer(vb, np.uint8, count * stride, voffset).reshape(count, stride)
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


def heightfield_mesh(field_: Heightfield, max_side: int = GROUND_MAX, others=()) -> tuple[np.ndarray, np.ndarray]:
    """Points and triangles of a heightfield, at most `max_side` samples a side (its first and last rows kept);
    each cell split along its low-x, low-z to high-x, high-z diagonal, as the notes say the game does. With `others`,
    the level's other heightfields, the ground goes on to the far edges, where the next one begins, at its height there:
    a field's last samples lie one step short of them, a gap 8 m wide."""
    side = field_.side
    n = min(side, max_side)
    pick = np.unique(np.round(np.linspace(0, side - 1, n)).astype(np.int64))
    step = (field_.hi[[0, 2]] - field_.lo[[0, 2]]) / side
    heights = field_.heights[np.ix_(pick, pick)]
    if others:
        pick = np.append(pick, side)
        heights = np.pad(heights, (0, 1), mode="edge")
        xs, zs = field_.lo[0] + pick * step[0], field_.lo[2] + pick * step[1]
        for at, x, z in ((np.s_[:-1, -1], np.full(len(pick) - 1, xs[-1]), zs[:-1]),
                         (np.s_[-1, :], xs, np.full(len(pick), zs[-1]))):
            beyond = _heights_at(others, x, z)
            heights[at] = np.where(np.isnan(beyond), heights[at], beyond)
    gx, gz = np.meshgrid(field_.lo[0] + pick * step[0], field_.lo[2] + pick * step[1])
    points = np.stack([gx.ravel(), heights.ravel(), gz.ravel()], 1).astype(np.float32)
    m = len(pick)
    r, c = np.meshgrid(np.arange(m - 1), np.arange(m - 1), indexing="ij")
    a = (r * m + c).ravel()
    b, d, e = a + 1, a + m, a + m + 1
    faces = np.concatenate([np.stack([a, d, e], 1), np.stack([a, e, b], 1)])
    return points, faces


def _heights_at(fields, x: np.ndarray, z: np.ndarray) -> np.ndarray:
    """The heights at (x, z) of the first of `fields` each place lies in, NaN outside all of them."""
    out = np.full(len(x), np.nan)
    for f in fields:
        u, v = (x - f.lo[0]) / f.spacing, (z - f.lo[2]) / f.spacing
        here = np.isnan(out) & (u >= 0) & (v >= 0) & (u < f.side) & (v < f.side)
        if not here.any():
            continue
        u, v = np.clip(u[here], 0, f.side - 1), np.clip(v[here], 0, f.side - 1)
        c, r = np.minimum(u.astype(int), f.side - 2), np.minimum(v.astype(int), f.side - 2)
        fu, fv, h = u - c, v - r, f.heights
        out[here] = ((h[r, c] * (1 - fu) + h[r, c + 1] * fu) * (1 - fv) +
                     (h[r + 1, c] * (1 - fu) + h[r + 1, c + 1] * fu) * fv)
    return out


def read_water_mesh(data: bytes, name: str = "water") -> tuple[np.ndarray, np.ndarray]:
    """A WaterMesh resource (`<terrain>.Water.Mesh`): the surfaces of a level's sea, lakes and rivers. u32 1, u32
    vertex count, the vertices (three f32 in the level's coordinates), u32 index count and the triangles (u32), which
    end the resource."""
    if len(data) < 12:
        raise UnsupportedFrostbite(f"{name}: too short for a water mesh")
    version, count = struct.unpack_from("<II", data, 0)
    at = 8 + 12 * count
    if version != 1 or at + 4 > len(data):
        raise UnsupportedFrostbite(f"{name}: not a water mesh this reads")
    (indices,) = struct.unpack_from("<I", data, at)
    if at + 4 + 4 * indices != len(data) or indices % 3:
        raise UnsupportedFrostbite(f"{name}: {indices} indices do not end the resource")
    points = np.frombuffer(data, "<f4", 3 * count, 8).reshape(-1, 3).copy()
    faces = np.frombuffer(data, "<u4", indices, at + 4).reshape(-1, 3).astype(np.int64)
    if len(faces) and faces.max() >= count or not np.isfinite(points).all():
        raise UnsupportedFrostbite(f"{name}: its triangles name vertices it does not have")
    # Seen from above; some are wound the other way.
    a, b, c = points[faces].transpose(1, 0, 2)
    down = np.cross(b - a, c - a)[:, 1] < 0
    faces[down] = faces[down][:, ::-1]
    return points, faces


# ---------------------------------------------------------------------------
# Textures

#: An ITexture resource's header (PC, little-endian), 92 bytes: version (3), type (0 2D, 1 cube), pixel format,
#: flags, width, height, depth, mip count (u32 each), then fifteen mip sizes (u32, unused ones 0); the mips follow,
#: largest first, and end the resource. Read off the game's textures: the mip sizes add up to the bytes after the
#: header in every one, and the bytes a pixel of the largest mip tell the formats apart.
ITEXTURE_HEADER = 92
#: Pixel formats read: number -> (PIL `bcn` decoder number, bytes a 4 x 4 block), or None for 32-bit BGRA and
#: 8-bit grey. 0 BC1 (colour maps, `_C`), 1 BC2, 2 BC3 (colour with alpha), 9 BGRA, 10 grey (masks). The others
#: (18, 19, 20) are normal maps.
ITEXTURE_FORMATS = {0: (1, 8), 1: (2, 16), 2: (3, 16), 9: None, 10: None}


@dataclass
class ITexture:
    name: str
    kind: int
    format: int
    width: int
    height: int
    sizes: tuple[int, ...]
    data: bytes


def read_itexture(data: bytes, name: str = "texture") -> ITexture:
    """An ITexture resource's header and mips (see `ITEXTURE_HEADER`)."""
    if len(data) < ITEXTURE_HEADER:
        raise UnsupportedFrostbite(f"{name}: too short for a texture header")
    version, kind, fmt, _flags, width, height, _depth, mips = struct.unpack_from("<8I", data, 0)
    sizes = struct.unpack_from("<15I", data, 32)
    if version != 3 or not 1 <= mips <= 15 or not 0 < width <= 16384 or not 0 < height <= 16384:
        raise UnsupportedFrostbite(f"{name}: not an ITexture this reads (version {version}, {mips} mips)")
    sizes = sizes[:mips]
    if ITEXTURE_HEADER + sum(sizes) != len(data):
        raise UnsupportedFrostbite(f"{name}: its mips ({sum(sizes)} bytes) do not end the resource")
    return ITexture(name, kind, fmt, width, height, tuple(sizes), data[ITEXTURE_HEADER:])


def decode_itexture(tex: ITexture, largest: int = 1 << 14) -> np.ndarray:
    """The largest mip no wider or taller than `largest` (or the smallest), as 8-bit RGBA."""
    from PIL import Image

    if tex.kind != 0 or tex.format not in ITEXTURE_FORMATS:
        raise UnsupportedFrostbite(f"{tex.name}: texture type {tex.kind}, format {tex.format} is not decoded")
    at = 0
    for level, size in enumerate(tex.sizes):
        w, h = max(1, tex.width >> level), max(1, tex.height >> level)
        if (w > largest or h > largest) and level < len(tex.sizes) - 1:
            at += size
            continue
        raw = tex.data[at : at + size]
        bc = ITEXTURE_FORMATS[tex.format]
        if bc is not None:
            n, block = bc
            expected = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block
            if size != expected or w % 4 or h % 4:
                raise UnsupportedFrostbite(f"{tex.name}: mip {level} holds {size} bytes, not {expected}")
            return np.asarray(Image.frombytes("RGBA", (w, h), raw, "bcn", n))
        bpp = 4 if tex.format == 9 else 1
        if size != w * h * bpp:
            raise UnsupportedFrostbite(f"{tex.name}: mip {level} holds {size} bytes, not {w * h * bpp}")
        pixels = np.frombuffer(raw, np.uint8).reshape(h, w, bpp)
        if bpp == 1:
            return np.concatenate([np.repeat(pixels, 3, axis=2), np.full((h, w, 1), 255, np.uint8)], axis=2)
        return np.ascontiguousarray(pixels[..., [2, 1, 0, 3]])
    raise UnsupportedFrostbite(f"{tex.name}: no mip to decode")


#: Maps in a terrain's `textures` folder that are no layer's colour (normal maps are told apart by their format):
#: masks, the packed `_ambientocclusion` map, the sky, the environment map and water.
NOT_TERRAIN_COLOUR = re.compile(r"_(n|nm|s|rgbm|ocrgb)$|mask|ambientocclusion|sky|envmap|water|foam", re.I)
#: ITexture formats that hold colours (`ITEXTURE_FORMATS`); 18 to 20 are normal maps.
COLOUR_FORMATS = (0, 1, 2)


#: A TerrainMaterialMap resource (`<terrain>-MaterialMap`): which material the ground is of, for the central
#: heightfield, half a metre a cell. u32 side (4096 or 2048), u16 block count; then the blocks, 512 x 256 cells each,
#: row by row along x and then z: u32 byte count of the packed rows, the rows, and 256 u16 with each row's packed
#: size. A row is 256 bytes, two cells a byte, the lower four bits first; two equal bytes one after the other are
#: followed by a count, how many more of them come but one. After the blocks u32 byte count and the materials' names,
#: each ended by a zero byte. Checked: every row of 30 terrains comes to 256 bytes and the blocks end where the names
#: start; laid along x and z like the heights (and no other way of the eight) the water lies lowest, the tarmac
#: flattest and the rock steepest (Harvest Day, Vietnam's MP_005).
BLOCK_WIDE, BLOCK_HIGH = 512, 256


def read_material_map(data: bytes, name: str = "material map") -> tuple[list[str], np.ndarray]:
    """The materials' names and, for each cell, the material's number (rows along z, columns along x)."""
    if len(data) < 10:
        raise UnsupportedFrostbite(f"{name}: too short for a material map")
    side, blocks = struct.unpack_from("<IH", data, 0)
    wide, high = side // BLOCK_WIDE, side // BLOCK_HIGH
    if not 512 <= side <= 16384 or side % BLOCK_WIDE or blocks != wide * high:
        raise UnsupportedFrostbite(f"{name}: {blocks} blocks do not make a side of {side}")
    rows = np.empty((blocks * BLOCK_HIGH, BLOCK_WIDE // 2), np.uint8)
    at = 6
    for block in range(blocks):
        (size,) = struct.unpack_from("<I", data, at)
        packed = data[at + 4 : at + 4 + size]
        sizes = struct.unpack_from(f"<{BLOCK_HIGH}H", data, at + 4 + size)
        at += 4 + size + 2 * BLOCK_HIGH
        if sum(sizes) != size:
            raise UnsupportedFrostbite(f"{name}: a block's rows are not as long as it says")
        start = 0
        for r, length in enumerate(sizes):
            row, i, end = bytearray(), start, start + length
            while i < end:
                if i + 2 < end and packed[i + 1] == packed[i]:
                    row += packed[i : i + 1] * (packed[i + 2] + 1)
                    i += 3
                else:
                    row.append(packed[i])
                    i += 1
            if len(row) != BLOCK_WIDE // 2:
                raise UnsupportedFrostbite(f"{name}: a row of {2 * len(row)} cells, not {BLOCK_WIDE}")
            rows[block * BLOCK_HIGH + r] = row
            start = end
    (size,) = struct.unpack_from("<I", data, at)
    names = [n.decode("latin-1") for n in data[at + 4 : at + 4 + size].split(b"\0") if n]
    cells = np.stack([rows & 15, rows >> 4], 2).reshape(high, wide, BLOCK_HIGH, BLOCK_WIDE)
    cells = cells.transpose(0, 2, 1, 3).reshape(side, side)
    if not names or cells.max() >= len(names):
        raise UnsupportedFrostbite(f"{name}: cells of material {cells.max()}, but {len(names)} names")
    return names, cells


#: Which of a terrain's colour maps show a material: the first pattern that some of them match. The game's own choice
#: is in its compiled shaders.
MATERIAL_MAPS = {
    "tarmac": ("asph|apsh|asp_?road", "concrete|cobble"),
    "concrete": ("concrete|tiles", "asph|apsh|asp_?road", "gravel|rubble"),
    "gravel": ("gravel(?!rock)", "stones|rubble", "dirt|soil"),
    "sand": ("sand|dunes", "gravel", "dirt|soil"),
    "dirt": ("dirt|soil", "mud", "gravel"),
    "mud": ("mud", "dirt|soil"),
    "grass": ("grass(?!_?mud)", "jungle", "moss"),
    "field": ("field", "grass", "dirt|soil"),
    "forest": ("forest|jungle|leaf|leaves", "moss", "grass"),
    "jungle": ("jungle", "forest|leaf|leaves", "grass"),
    "rock": ("cliff|rock|mountain", "stone"),
    "stone": ("cliff|rock|mountain", "stone"),
    "snow": ("snow(?!_?road|_?grass)", "snow"),
    "seabed": ("river|waterbed|seafloor", "mud", "sand", "gravel"),
}
#: Of those never: what lies on the ground here and there, or stands for what is far away.
NOT_A_MATERIAL = re.compile(r"distan|far|backdrop|surround|decal|trash|burn|scorch|occ|sharp|track|variation", re.I)
#: Where no colour map goes by a material's name. Water has its own always: its surface is not read.
MATERIAL_COLOURS = {
    "tarmac": (0.33, 0.33, 0.33), "concrete": (0.50, 0.49, 0.46), "gravel": (0.47, 0.43, 0.36),
    "sand": (0.66, 0.57, 0.43), "dirt": (0.42, 0.34, 0.25), "mud": (0.34, 0.28, 0.21), "grass": (0.34, 0.37, 0.20),
    "field": (0.50, 0.45, 0.27), "forest": (0.29, 0.30, 0.18), "jungle": (0.26, 0.29, 0.16),
    "rock": (0.47, 0.46, 0.44), "stone": (0.47, 0.46, 0.44), "snow": (0.86, 0.88, 0.92), "seabed": (0.38, 0.36, 0.28),
    "water": (0.20, 0.27, 0.29),
}


#: How much of the water's colour the sea bed shows under it.
SEEN_DEEP = 0.6


def material_colours(names: list[str], means: dict[str, np.ndarray], flat) -> np.ndarray:
    """The colour (sRGB, 0 to 1) of each material of a material map: the median of the mean colours of the colour maps
    its name goes with (`MATERIAL_MAPS`; `means` by the maps' names), `MATERIAL_COLOURS` without one, the ground's
    `flat` colour for a material not known."""
    # A clearly blue one is no ground: a mask or a packed map named like a colour map (Panama Canal's asphalt).
    usable = {n: c for n, c in means.items() if not NOT_A_MATERIAL.search(n) and c[2] - max(c[0], c[1]) < 0.06}
    out = []
    for name in names:
        key = name.lower().split("_")[0]
        colour = None
        for pattern in MATERIAL_MAPS.get(key, ()):
            hits = [c for n, c in usable.items() if re.search(pattern, n, re.I)]
            if hits:
                colour = np.median(np.array(hits), 0)
                break
        if colour is None:
            colour = MATERIAL_COLOURS.get(key, flat or MATERIAL_COLOURS["gravel"])
        out.append(np.array(colour, np.float32))
    return np.array(out, np.float32)


def terrain_colour(files, folder: str, side: int = 64) -> tuple[float, float, float] | None:
    """
    The colour of a level's ground where nothing says what it is made of: the median of its terrain layers' mean
    colours (`layer_colours`); None without one.
    """
    means = layer_colours(files, folder, side)
    return tuple(float(c) for c in np.median(np.array(list(means.values())), 0)) if means else None


def layer_colours(files, folder: str, side: int = 64) -> dict[str, np.ndarray]:
    """
    The mean colour of each of a terrain's layers, by the name of its colour map: the maps in `folder`, the terrain's
    `textures`, of a colour format and not `NOT_TERRAIN_COLOUR` (named `_c` on some levels, not on others), each
    decoded no larger than `side`.
    """
    items = [(a, e) for a, e in files.with_prefix(folder, "ITexture")
             if "/" not in _norm(e.path)[len(_norm(folder)):].strip("/")
             and not NOT_TERRAIN_COLOUR.search(_stem(_norm(e.path)).rsplit("/", 1)[-1])]
    means = {}
    for (_archive, entry), data in zip(items, files.read(items)):
        try:
            texture = read_itexture(data, entry.path)
            if texture.format not in COLOUR_FORMATS:
                continue
            pixels = decode_itexture(texture, side)
        except (UnsupportedFrostbite, ValueError, struct.error):
            continue
        means[_stem(_norm(entry.path)).rsplit("/", 1)[-1]] = pixels[..., :3].reshape(-1, 3).mean(0) / 255.0
    return means


# ---------------------------------------------------------------------------
# The install


#: Where an install keeps its level folders, newest layer first: the patches
#: and added levels, then the shipped game.
LAYERS = (("Package", ("Package", "levels")), ("Dist", ("Dist", "win32", "levels")))
#: The archives of a level folder that hold scenery and terrain.
LEVEL_FILES = ("level-00.fbrb", "terrain-00.fbrb")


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


def _walk(root: Path, parts: tuple[str, ...]) -> Path | None:
    for part in parts:
        root = _child(root, part)
        if root is None or not root.is_dir():
            return None
    return root


def level_folders(root: str | Path) -> dict[str, list[tuple[str, Path]]]:
    """Every level folder with a `level-00.fbrb`, by its name in lower case: [(layer, folder)], newest layer first."""
    found: dict[str, list[tuple[str, Path]]] = {}
    for layer, parts in LAYERS:
        levels = _walk(Path(root), parts)
        try:
            folders = sorted(levels.iterdir()) if levels is not None else []
        except OSError:
            folders = []
        for p in folders:
            if p.is_dir() and _child(p, "level-00.fbrb") is not None:
                found.setdefault(p.name.lower(), []).append((layer, p))
    return found


def is_bc2_install(root: str | Path) -> bool:
    """Whether `root` holds Bad Company 2's levels: `Dist/win32/levels/<level>/level-00.fbrb` or `Package/levels/...`."""
    return bool(level_folders(root))


def _shared_prefix(a: str, b: str) -> int:
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


@dataclass
class Bc2Level:
    #: The game's own spelling (`MP_001`, `BC1_Oasis_CQ`), from its partition's path.
    name: str
    #: Its folder's name in lower case.
    key: str
    #: [(layer, folder)], newest layer first.
    folders: list

    @property
    def campaign(self) -> bool:
        return self.key.startswith("sp_")


class Bc2Install:
    """A Bad Company 2 install: its levels and the archives they are read from."""

    generation = GAME_KEY
    untested = False

    def __init__(self, root: str | Path):
        from .games import GAMES

        self.root = Path(root)
        self.folders = level_folders(self.root)
        if not self.folders:
            raise UnsupportedFrostbite(
                f"no Dist\\win32\\levels\\<level>\\level-00.fbrb in {self.root}: not a Bad Company 2 install")
        game = GAMES[GAME_KEY]
        self.title, self.folder = game.title, game.folder
        self._levels: dict[str, Bc2Level] | None = None
        self._archives: dict[Path, FbrbArchive | None] = {}

    def archive(self, path: Path) -> FbrbArchive | None:
        """The archive at `path` (its metadata read once), or None when it cannot be read."""
        if path not in self._archives:
            try:
                self._archives[path] = FbrbArchive(path)
            except (UnsupportedFrostbite, OSError):
                self._archives[path] = None
        return self._archives[path]

    def all_levels(self) -> dict[str, Bc2Level]:
        """
        Every level, campaign too, by the game's spelling: a folder (not a
        `*_common` one) whose `level-00.fbrb` holds `Levels/<folder>.dbx`.
        """
        if self._levels is None:
            self._levels = {}
            for key, folders in sorted(self.folders.items()):
                if key.endswith("_common"):
                    continue
                wanted = f"levels/{key}.dbx"
                for _layer, folder in folders:
                    archive = self.archive(_child(folder, "level-00.fbrb"))
                    entry = next((e for e in archive.files() if _norm(e.path) == wanted), None) if archive else None
                    if entry is not None:
                        spelled = entry.path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
                        self._levels[spelled] = Bc2Level(spelled, key, folders)
                        break
        return self._levels

    def levels(self) -> dict[str, Bc2Level]:
        """The multiplayer levels (not the campaign's `SP_` ones), by the game's spelling."""
        return {k: v for k, v in self.all_levels().items() if not v.campaign}

    def multiplayer_levels(self) -> dict[str, Bc2Level]:
        return self.levels()

    def level(self, name: str) -> Bc2Level:
        levels = self.all_levels()
        hit = levels.get(name) or next((v for k, v in levels.items() if k.lower() == name.lower()), None)
        if hit is None:
            raise UnsupportedFrostbite(f"no level called {name!r} in {self.root}; `levels` lists them")
        return hit

    def archives(self, level: Bc2Level | str) -> tuple[list[Path], list[str]]:
        """
        The archives a level is read from, in the order a name is looked up,
        and the level's own archives that are missing. Its own folder's
        `level-00` and `terrain-00` (newest layer first), then the `*_common`
        folders (those sharing the level's prefix first: `nam_common` for the
        Vietnam levels), then every other level folder (the most alike first:
        a mode's level builds on its map's base level).
        """
        level = level if isinstance(level, Bc2Level) else self.level(level)
        own, missing = [], []
        for file in LEVEL_FILES:
            paths = [p for p in (_child(folder, file) for _layer, folder in level.folders) if p is not None]
            own += paths
            if not paths:
                missing.append(f"{level.key}/{file}")
        rank = {layer: i for i, (layer, _parts) in enumerate(LAYERS)}

        def order(key: str) -> list[tuple]:
            return [(-_shared_prefix(key.split("_", 1)[0], level.key.split("_", 1)[0]) if key.endswith("_common")
                     else -_shared_prefix(key, level.key), rank[layer], key, folder)
                    for layer, folder in self.folders[key]]

        common = sorted(t for k in self.folders if k.endswith("_common") for t in order(k))
        others = sorted(t for k in self.folders if k != level.key and not k.endswith("_common") for t in order(k))
        rest = []
        for *_r, folder in common + others:
            for file in LEVEL_FILES:
                path = _child(folder, file)
                if path is not None:
                    rest.append(path)
        return own + rest, missing


class Bc2Files:
    """
    The entries of a level's archives by name, read in batches. The first
    archive (in the order given) holding a name live wins; an entry with flags
    0 says the archive does not hold it.
    """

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

    def with_prefix(self, prefix: str, kind: str) -> list[tuple[FbrbArchive, FbrbEntry]]:
        """The entries of type `kind` whose names start with `prefix`, each name once (the first archive's)."""
        prefix = _norm(prefix)
        out = {}
        for key, (archive, entry) in self.by_name.items():
            if key.startswith(prefix) and entry.type.lower() == kind.lower():
                out[key] = (archive, entry)
        return [out[k] for k in sorted(out)]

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
                self.unreadable[key] = "not in the install's level archives"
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
    #: Entities that are not scenery (spawns, triggers, sounds, effects), by type.
    other: dict[str, int] = field(default_factory=dict)
    #: The level's terrain: (TerrainData partition path, (4, 4) transform), the first found.
    terrain: tuple[str, np.ndarray] | None = None

    def note(self, text: str) -> None:
        self.notes[text] = self.notes.get(text, 0) + 1


def _short_type(element: DbxElement) -> str:
    return str(element.attributes.get("type", "")).rsplit(".", 1)[-1]


#: Entities with a mesh that are not standing scenery: ambient models fly a path.
NOT_SCENERY = ("AmbientModelEntityData",)
#: Meshes that are effect cards outside `fx/`: smoke pillars and distant fires, flat squares up to a kilometre wide.
EFFECT_CARDS = re.compile(r"smokepillar|bdsmoke|vistasmoke|vista_?fire", re.I)


def _resolve(files: Bc2Files, part_path: str, part: DbxPartition, ref: str | None):
    """(partition path, partition, instance) a reference names, or None."""
    path, guid = split_ref(ref)
    if path is None and guid is None:
        return None
    if path is None:
        target_path, target = part_path, part
    else:
        target_path, target = path, files.partition(path)
        if target is None:
            return None
    inst = target.primary if guid is None else target.instances.get(guid)
    return None if inst is None else (target_path, target, inst)


def _local(part: DbxPartition, element: DbxElement | None) -> DbxElement | None:
    """The instance of this partition an element is or names (an inline `complex`, or a bare-GUID reference)."""
    if element is None:
        return None
    if element.children:
        return element
    path, guid = split_ref(element.ref)
    return part.instances.get(guid) if path is None and guid else None


def _havok_ref(part: DbxPartition, group: DbxElement) -> tuple[str | None, DbxElement | None]:
    """
    Where a model group's Havok asset is: (partition path, None) or (None, the
    asset instance). `PhysicsData` names a `PhysicsEntityData` in the same
    partition, whose `Asset` names a `HavokAsset` there whose `Name` is the
    partition holding the transforms (`Levels/MP_001/StaticModelGroupEntity_HavokAsset`);
    an `Asset` naming another partition directly is taken as that partition.
    """
    physics = group.child("PhysicsData")
    if physics is None or not physics.ref:
        return None, None
    path, guid = split_ref(physics.ref)
    holder = part.instances.get(guid) if path is None and guid else None
    if holder is None:
        return path, None
    asset = holder.find("Asset")
    if asset is None or not asset.ref:
        return None, None
    path, guid = split_ref(asset.ref)
    if path is not None:
        return path, None
    inst = part.instances.get(guid or "")
    if inst is None:
        return None, None
    if inst.child("Transforms") is not None:
        return None, inst
    name = inst.child("Name")
    return (_norm(name.value) if name is not None and isinstance(name.value, str) else None), None


def _follows(part: DbxPartition, inst: DbxElement) -> list[tuple[str, str]]:
    """(what, reference) of the objects an instance places: its blueprint, its object, its objects."""
    out = []
    for name in ("ReferencedObject", "Object"):
        f = inst.child(name)
        if f is not None and f.ref and f.ref != "null":
            out.append((name, f.ref))
    objects = inst.child("Objects")
    if objects is not None:
        out += [("Objects", item.ref) for item in objects.children if item.ref and item.ref != "null"]
    return out


def walk_level(files: Bc2Files, level_path: str) -> Bc2Placed:
    """Every mesh the level places, with its transforms (see "What a level places")."""
    placed = Bc2Placed()
    level = files.partition(level_path)
    if level is None or level.primary is None:
        raise UnsupportedFrostbite(
            f"the level partition {level_path} is {files.unreadable.get(_norm(level_path), 'without a primary instance')}"
        )
    # Breadth first, so each round's partitions are read in one pass.
    frontier = [(level_path, level, level.primary, np.eye(4), 0, ())]
    while frontier:
        wanted = set()
        for _p, part, inst, _m, _d, _s in frontier:
            for _what, ref in _follows(part, inst):
                p, _g = split_ref(ref)
                if p is not None:
                    wanted.add(p)
            if _short_type(inst) in GROUP_TYPES:
                p, _a = _havok_ref(part, inst)
                if p is not None:
                    wanted.add(p)
        files.partitions(sorted(w for w in wanted if _norm(w) not in files._dbx))
        nxt = []
        for part_path, part, inst, parent, depth, sets in frontier:
            nxt += _visit(files, placed, part_path, part, inst, parent, depth, sets)
        frontier = nxt
    return placed


def _visit(files, placed, part_path, part, inst, parent, depth, sets=()) -> list:
    out = []
    if depth > DEPTH:
        placed.note("blueprints nested too deep, not followed")
        return out
    kind = _short_type(inst)
    if kind in GROUP_TYPES:
        _group(files, placed, part_path, part, inst, parent)
        return out
    if kind in NOT_SCENERY:
        placed.note(f"{kind} (moving, left out)")
        return out
    transform = inst.child("Transform")
    local = transform_rows(transform.value if transform is not None else None)
    if local is None and kind.endswith("ReferenceObjectData"):
        placed.note("references without a sixteen-number Transform, left out")
        return out
    here = parent if local is None else local @ parent
    if kind.endswith("TerrainEntityData"):
        asset = inst.child("TerrainAsset")
        path = split_ref(asset.ref)[0] if asset is not None and asset.ref else None
        if path is not None and placed.terrain is None:
            placed.terrain = (path, here)
        return out
    mesh = inst.child("Mesh")
    if mesh is not None and mesh.ref and mesh.ref != "null":
        path, _guid = split_ref(mesh.ref)
        if path is None:
            placed.note("meshes named inside their own partition, left out")
        else:
            placed.meshes.setdefault(path, []).append(here)
    # A reference's object sets: GUIDs of `ObjectSet`s in the blueprint's partition, whose components it adds.
    object_sets = inst.child("ObjectSets")
    chosen = tuple(split_ref(i.ref)[1] for i in object_sets.children if i.ref and i.ref != "null") \
        if object_sets is not None else ()
    for what, ref in _follows(part, inst):
        hit = _resolve(files, part_path, part, ref)
        if hit is None:
            placed.note(f"{what} references to partitions not in the archives")
            continue
        out.append((hit[0], hit[1], hit[2], here, depth + 1, chosen if what == "ReferencedObject" else ()))
    for guid in sets:
        object_set = part.instances.get(guid or "")
        components = object_set.child("Components") if object_set is not None else None
        for item in components.children if components is not None else []:
            target = _local(part, item)
            if target is not None:
                out.append((part_path, part, target, here, depth + 1, ()))
    if mesh is None and not out and kind and not kind.endswith(("Blueprint", "LevelData")):
        placed.other[kind] = placed.other.get(kind, 0) + 1
    return out


def _numbers_of(element: DbxElement | None, ints: bool = False) -> np.ndarray | None:
    """An element's numbers: its own array, or its items' (each a number or an array) joined."""
    if element is None:
        return None
    if isinstance(element.value, DbxNumbers):
        return element.value.ints().astype(np.float64) if ints else element.value.floats()
    parts = []
    for item in element.children:
        if isinstance(item.value, DbxNumbers):
            parts.append(item.value.ints().astype(np.float64) if ints else item.value.floats())
        elif isinstance(item.value, str):
            try:
                parts.append(np.array([float(item.value)]))
            except ValueError:
                return None
        else:
            sub = _numbers_of(item, ints)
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


def _member_mesh(part: DbxPartition, member: DbxElement) -> str | None:
    """A group member's mesh partition: its `MeshEntityType`'s `Mesh` (or a `Mesh` of its own)."""
    entity = _local(part, member.child("MeshEntityType"))
    mesh = entity.child("Mesh") if entity is not None else None
    if mesh is None:
        mesh = member.find("Mesh")
    return split_ref(mesh.ref)[0] if mesh is not None and mesh.ref and mesh.ref != "null" else None


def _group(files: Bc2Files, placed: Bc2Placed, part_path: str, part: DbxPartition, inst: DbxElement,
           parent: np.ndarray) -> None:
    placed.groups += 1
    kind = _short_type(inst)
    members = inst.child("MemberDatas")
    if members is None:
        placed.note(f"{kind} without MemberDatas, left out")
        return
    spawns: list[tuple[str | None, float | None]] = []
    for item in members.children:
        member = _local(part, item)
        if member is None:
            placed.note(f"{kind}: members not in the level partition, left out")
            continue
        path = _member_mesh(part, member)
        datas = member.child("SpawnDatas")
        for spawn in (datas.children if datas is not None else []):
            spawns.append((path, _enumeration(spawn)))
    placed.group_copies += len(spawns)
    havok_path, asset = _havok_ref(part, inst)
    if asset is None and havok_path:
        havok = files.partition(havok_path)
        asset = havok.primary if havok is not None else None
    if asset is None:
        placed.note(f"{kind}: its Havok asset (PhysicsData -> Asset) is not readable, {len(spawns)} copies left out")
        return
    transforms = _numbers_of(asset.find("Transforms"))
    enums = _numbers_of(asset.find("Enums"), ints=True)
    n = len(spawns)
    if transforms is None or len(transforms) != 16 * n:
        placed.note(f"{kind}: Havok Transforms are not sixteen numbers a spawn, {n} copies left out")
        return
    ours = [e for _p, e in spawns]
    if enums is None or len(enums) != n or any(e is None for e in ours) or not np.array_equal(np.array(ours), enums):
        placed.note(f"{kind}: spawn enumerations do not match the Havok Enums, {n} copies left out")
        return
    own = transform_rows(inst.child("Transform").value if inst.child("Transform") is not None else None)
    base = parent if own is None else own @ parent
    rows = transforms.reshape(n, 4, 4).copy()
    rows[:, :, 3] = (0, 0, 0, 1)
    for (path, _e), m in zip(spawns, rows):
        if path is None or not np.isfinite(m).all():
            placed.note(f"{kind}: spawns of members without a mesh, left out")
            continue
        placed.meshes.setdefault(path, []).append(m @ base)


def _mesh_name(base: str, lod: int) -> str:
    return f"{_norm(base)}_lod{lod}_data"


def _load_meshes(files: Bc2Files, bases: list[str], lod: int, report: dict) -> dict[str, list[Bc2Subset]]:
    items, keys = [], []
    for base in bases:
        hit = files.find(_mesh_name(base, lod), "MeshData")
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


def _lod_settings(files: Bc2Files, base: str) -> str | None:
    """The settings partition a mesh's asset names."""
    part = files.partition(base)
    named = next((e for e in part.root.walk() if e.name == "LodSettings" and e.ref), None) if part is not None else None
    return split_ref(named.ref)[0] if named is not None else None


def lod_distances(files: Bc2Files, base: str) -> list[float] | None:
    """
    Where a mesh's second, third ... level of detail starts, metres: its asset names a settings partition
    (`LodSettings`, `systems/mesh/objectslodsettings_1` for one), whose `LodDistance<n>` is where level n ends.
    Levels it switches off (`Lod<n>Enabled` 0) are the last ones: the run ends before them.
    """
    path = _lod_settings(files, base)
    settings = files.partition(path) if path else None
    if settings is None:
        return None
    values: dict[str, float] = {}
    for e in settings.root.walk():
        if e.name and e.name.startswith("Lod"):
            v = e.value.floats() if isinstance(e.value, DbxNumbers) else (e.value,)
            if len(v) == 1 and isinstance(v[0], (int, float, np.number)):
                values.setdefault(e.name, float(v[0]))
    run: list[float] = []
    for n in range(1, LODS):
        at = values.get(f"LodDistance{n - 1}", 0.0)
        if not values.get(f"Lod{n}Enabled", 1.0) or at <= (run[-1] if run else 0.0):
            break
        run.append(at)
    return run or None


def _own_kinds(files: Bc2Files, model, chosen: dict, keep: dict, budget: int, report: dict) -> int:
    """
    Take the meshes better kept as themselves out of `chosen` (their finest level of detail each) and into
    `model.kinds`, with every level the game has of them; the triangles left of `budget` for the others.
    """
    from . import legacykinds
    from .frostbitelevel import COLOURS, category

    levels = {b: [subsets] for b, (_l, subsets) in chosen.items()
              if subsets and legacykinds.may_be_kept(category(b, [s.name for s in subsets]))}
    for lod in range(1, LODS):
        # A level of detail is only taken where the one before it was.
        coarser = _load_meshes(files, [b for b, have in levels.items() if len(have) == lod], lod, {})
        for base, subsets in coarser.items():
            if sum(len(s.faces) for s in subsets):
                levels[base].append(subsets)
    triangles = {b: [sum(len(s.faces) for s in subsets) for subsets in have] for b, have in levels.items()}
    own = legacykinds.own_meshes({b: (len(keep[b]), each) for b, each in triangles.items()}, budget)
    # In two passes over the archives, not one for every mesh.
    files.partitions(list(own))
    files.partitions(sorted({path for path in (_lod_settings(files, base) for base in own) if path}))
    for base, first in sorted(own.items()):
        part = category(base, [s.name for s in chosen.pop(base)[1]])
        colour = np.array(COLOURS.get(part, COLOURS["structure:props"]), np.float32)
        run = lod_distances(files, base)
        # A level of detail its settings say no distance of is not drawn.
        last = max(len(run), first) + 1 if run else len(levels[base])
        drawn = levels[base][first:last]
        distances, count = legacykinds.fit_distances(run, list(range(first, first + len(drawn))))
        model.kinds.append(legacykinds.LegacyKind(
            base, part,
            [[legacykinds.KindPiece(s.positions, s.faces, colour) for s in subsets if len(s.faces)]
             for subsets in drawn[:count]],
            np.array(keep[base]), distances))
    return max(budget - sum(sum(triangles[b][i:]) for b, i in own.items()), budget // 4) if own else budget


def terrain_fields(files: Bc2Files, placed: Bc2Placed | None, report: dict) -> list[Heightfield]:
    """
    The level's heightfields, finest first: the `<terrain>.Heightfield-<n>`
    resources of the `TerrainData` its `TerrainEntityData` names (without
    one: every heightfield of its first archive). They lie in the level's
    coordinates as they are; the entity's transform (a height offset of 3 to
    90 m on the levels checked) is not applied, since placed copies stand on
    the heightfields only without it (`tools/probe_bc2_ground.py`).
    """
    if placed is not None and placed.terrain is not None:
        items = files.with_prefix(f"{placed.terrain[0]}.heightfield-", "TerrainHeightfield")
    else:
        items = [(a, e) for a in files.archives[:1] for e in a.files() if e.type.lower() == "terrainheightfield"]
    fields = []
    for (_archive, entry), data in zip(items, files.read(items)):
        try:
            fields.append(read_heightfield(data, entry.path))
        except (UnsupportedFrostbite, struct.error, ValueError) as exc:
            report[f"unread heightfield {entry.path}"] = str(exc)
    return sorted(fields, key=lambda f: -f.side)


def level_water(files, placed, report: dict) -> list[tuple[np.ndarray, np.ndarray]]:
    """The (points, triangles) of the level's water surfaces (`read_water_mesh`), none when it has none."""
    out = []
    if placed is not None and placed.terrain is not None:
        items = files.with_prefix(f"{placed.terrain[0]}.water.mesh", "WaterMesh")[:1]
        for (_archive, entry), data in zip(items, files.read(items)):
            try:
                points, faces = read_water_mesh(data, entry.path)
            except (UnsupportedFrostbite, struct.error, ValueError) as exc:
                report["water"] = f"not read ({exc})"
                continue
            if len(faces):
                out.append((points, faces))
    return out


def ground_materials(files, placed, main: Heightfield) -> tuple[list[str], np.ndarray] | None:
    """The central heightfield's material map (`read_material_map`), or None without one that can be read."""
    if placed is None or placed.terrain is None:
        return None
    items = files.with_prefix(f"{placed.terrain[0]}-materialmap", "TerrainMaterialMap")[:1]
    for (_archive, entry), data in zip(items, files.read(items)):
        try:
            names, cells = read_material_map(data, entry.path)
        except (UnsupportedFrostbite, struct.error, ValueError):
            return None
        if cells.shape[0] % main.side == 0:
            return names, cells
    return None


def painted_heightfield(f: Heightfield, points: np.ndarray, flat=None, cells=None,
                        colours=None) -> tuple[str, np.ndarray, np.ndarray]:
    """
    (part, image, uvs) for a heightfield's mesh (`heightfield_mesh`): its slope tint baked into a colour map
    (`legacylevel.baked_colour_map`, flat ground in `flat`), laid over it as the other Battlefield games lay their
    ground's. Drawn by vertex colours alone, the viewer showed the ground white. With `cells` (`ground_materials`)
    each cell is in its material's colour of `colours`, as fine as the map is, shaded by the slope.
    """
    from .legacylevel import _normals_y, baked_colour_map

    x0, z0, s = float(f.lo[0]), float(f.lo[2]), f.spacing
    if cells is not None:
        k = cells.shape[0] // f.side
        # Steeper ground a little darker, so that the relief is still seen where the ground is all of one material.
        shade = 0.72 + 0.28 * np.clip(_normals_y(f.heights.astype(np.float32), s), 0, 1) ** 2
        rgb = colours[cells] * np.repeat(np.repeat(shade, k, 0), k, 1)[..., None]
        rgb = np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)
        s /= k
        # A cell is painted round its sample, the first of each k; `u` below has texel 0 at x0.
        x0, z0 = x0 - s * (k - 1) / 2, z0 - s * (k - 1) / 2
    else:
        rgb, x0, z0, s = baked_colour_map(f.heights.astype(np.float32), x0, z0, s, flat)
    h, w = rgb.shape[:2]
    # Not past the outermost texels' middles: the strip to the next heightfield would show the picture's other side.
    u = np.clip((points[:, 0] - x0) / s + 0.5, 0.5, w - 0.5) / w
    v = np.clip((points[:, 2] - z0) / s + 0.5, 0.5, h - 0.5) / h
    return "ground:terrain", rgb, np.stack([u, v], 1).astype(np.float32)


def under_water(names: list[str], colours: np.ndarray, water: list, rim: int, fields: list) -> tuple:
    """
    (colours, a cell map for each of the coarse `fields`): the sea bed as seen through water (`SEEN_DEEP` of the
    water's own colour), and round the play area, which has no material map, that sea bed wherever the ground lies below
    the level's lowest water, else the rim's material. Dry sand under the water's thin surface made a harbour white
    beside a green sea.
    """
    beds = [k for k, name in enumerate(names) if name.lower().startswith("seabed")]
    if not water or not beds:
        return colours, [None] * len(fields)
    colours = colours.copy()
    colours[beds] += (np.array(MATERIAL_COLOURS["water"], np.float32) - colours[beds]) * SEEN_DEEP
    level = min(float(points[:, 1].min()) for points, _faces in water)
    return colours, [np.where(f.heights < level, beds[0], rim) for f in fields]


def build_bc2_level(install, name: str, textures: int = 0, budget: int = BUDGET, log=print, kinds: bool = False):
    """
    A Bad Company 2 level as a `legacylevel.LegacyLevelModel`: its placed
    meshes (flat colours by kind) and its heightfields. Raises
    `UnsupportedFrostbite` saying what is missing when neither can be read.
    `kinds`: meshes kept as themselves in the game's own levels of detail (`legacykinds`).
    """
    from .frostbitelevel import CINEMATIC, COLOURS, EFFECTS, LIGHTING, category, place
    from .legacylevel import LegacyLevelModel, NOT_SURFACE

    game = install if isinstance(install, Bc2Install) else Bc2Install(install)
    level = game.level(name)
    paths, missing = game.archives(level)
    archives = []
    for path in paths:
        archive = game.archive(path)
        if archive is not None:
            archives.append(archive)
        elif path.parent.name.lower() == level.key:
            missing.append(f"{level.key}/{path.name} (not readable)")
    files = Bc2Files(archives)
    model = LegacyLevelModel(level.name)
    report = model.report
    for item in missing:
        report[f"missing {item}"] = "its content is left out"
    if textures:
        report["colour maps"] = ("the placed meshes' are not read (their shaders name them, and the shaders are "
                                 "compiled); flat colours by kind")

    problems = []
    placed = None
    level_path = f"levels/{level.name}"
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
        if placed.other:
            report["entities that are not scenery"] = f"{sum(placed.other.values()):,} of {len(placed.other)} kinds"
        if placed.groups:
            report["model groups"] = f"{placed.groups}, {placed.group_copies} copies"
        keep = {b: v for b, v in placed.meshes.items()
                if not (EFFECTS.search(b) or CINEMATIC.search(b) or LIGHTING.search(b) or NOT_SURFACE.search(b)
                        or EFFECT_CARDS.search(b))}
        report["placed meshes"] = len(keep)
        report["placed copies"] = sum(len(v) for v in keep.values())
        chosen: dict[str, tuple[int, list[Bc2Subset]]] = {
            base: (0, subsets) for base, subsets in _load_meshes(files, list(keep), 0, report).items()}
        if len(chosen) < len(keep):
            report["meshes without a readable _lod0_data"] = len(keep) - len(chosen)

        if kinds and chosen:
            budget = _own_kinds(files, model, chosen, keep, budget, report)

        def cost(base: str) -> int:
            return sum(len(s.faces) for s in chosen[base][1]) * len(keep[base])

        # While over the budget, the costliest meshes drop a level of detail.
        for lod in range(1, LODS):
            if sum(cost(b) for b in chosen) <= budget:
                break
            coarser = _load_meshes(files, [b for b, (level_, _s) in chosen.items() if level_ == lod - 1], lod, report)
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
        coarse = sum(1 for level_, _s in chosen.values() if level_)
        if coarse:
            report["meshes at a coarser level of detail"] = coarse
    # Terrain.
    fields = terrain_fields(files, placed, report)
    water = level_water(files, placed, report)
    if fields:
        flat = ground = colours = None
        cells = [None] * len(fields)
        if textures:
            folder = placed.terrain[0].rsplit("/", 1)[0] if placed is not None and placed.terrain else "terrains"
            flat = terrain_colour(files, f"{folder}/textures/")
            ground = ground_materials(files, placed, fields[0])
            if ground is not None:
                colours = material_colours(ground[0], layer_colours(files, f"{folder}/textures/"), flat)
                # The rings round the play area carry on in what its rim is mostly made of.
                main = ground[1]
                rim = int(np.bincount(np.concatenate([main[0], main[-1], main[:, 0], main[:, -1]])).argmax())
                flat = tuple(float(c) for c in colours[rim])
                colours, around = under_water(ground[0], colours, water, rim, fields[1:])
                cells = [main, *around]
        for n, f in enumerate(fields):
            points, faces = heightfield_mesh(f, others=[o for o in fields if o is not f])
            if not textures:
                model.add("ground:terrain", points, faces, np.array(COLOURS["ground:terrain"], np.float32))
                continue
            part, image, uvs = painted_heightfield(f, points, flat, cells[n], colours)
            part = part if n == 0 else f"{part} {n + 1}"
            model.textures[part] = image
            model.add(part, points, faces, np.array(flat or COLOURS["ground:terrain"], np.float32), uvs)
        main = fields[0]
        model.heightfield = (main.heights, float(main.lo[0]), float(main.lo[2]), main.spacing)
        report["terrain"] = f"{len(fields)} heightfields, the finest {main.side}x{main.side} at {main.spacing:g} m"
        if textures:
            report["terrain"] += (f", coloured by its material map ({', '.join(ground[0][1:])})" if ground else
                                  ", tinted by slope as a texture, in the colour of the level's terrain layers"
                                  if flat else ", tinted by slope as a texture (no terrain layer's colour map read)")
    else:
        problems.append("no TerrainHeightfield resource in the level's archives")
        report["terrain"] = "none"
    for points, faces in water:
        model.add("water:water", points, faces, np.array(COLOURS["water:water"], np.float32))
    report.setdefault("water", f"{sum(len(faces) for _points, faces in water)} triangles" if water else "none")
    if files.unreadable:
        report["partitions not read"] = len(files.unreadable)
    if not model.parts:
        raise UnsupportedFrostbite(
            f"{game.title} level {level.name}: nothing could be read - " + "; ".join(problems + [
                f"missing {m}" for m in missing])
        )
    report["triangles"] = model.triangles()
    return model
