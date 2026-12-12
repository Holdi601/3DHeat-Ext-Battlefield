"""
Refractor 2 meshes: `.staticmesh` and `.bundledmesh` (Battlefield 2, Battlefield 2142).

The layout, little-endian, as the public format notes of the Battlefield 2
modding community describe it and as read off the shipped meshes::

    header          five u32: 0, the version, 0, 0, 0
    u8              0
    u32 geoms       then per geom a u32: its levels of detail (LODs)
    u32 attributes  then per attribute four u16: flag (255: the list's end
                    marker), offset in the vertex, Direct3D type (2 float3,
                    1 float2, 4 colour, 17 unused), usage (0 position,
                    3 normal, 2 blend indices, 6 tangent, 5 + 256 k texture
                    coordinate set k)
    u32 4           the size of a vertex word
    u32 stride      bytes a vertex
    u32 vertices    then the vertices
    u32 indices     then the u16 indices
    u32 8
    per geom, per LOD:
        six f32     its bounding box (low corner, high corner)
        three f32   a pivot, in versions up to 6 only
        u32 nodes   static meshes: then a 4x4 f32 matrix each;
                    bundled meshes: the parts, without matrices
    per geom, per LOD:
        u32 materials, then per material:
            u32       alpha mode (0 opaque, 1 blended, 2 alpha tested)
            string    the shader (`StaticMesh.fx`), a u32 length and the bytes
            string    its technique (`BaseDetailDirtNDetail`)
            u32 maps  then that many strings: the texture files
            u32 x 4   first vertex, first index, index count, vertex count
            u32 x 2   (not read)
            six f32   the material's bounding box, in version 11 only

Static meshes come in versions 4, 10 and 11, bundled meshes in 6 and 10.
Checked on every static and bundled mesh of both games' archives (2,162
files): each parses to its last byte exactly with this layout; in 4,754 of
the 4,755 LODs the materials' first vertex and first index are the running
sums of the counts before them; and a material's indices count from its
first vertex (none reaches past its vertex count).

Which texture a material shows: a static mesh's technique names its layers
in the order of its maps - `Base`, `Detail`, `Dirt`, `Crack`, then the normal
maps (`NDetail`, `NCrack`) and the specular lookup table - and each colour
layer has its own texture coordinates: Base the first set, Detail the second,
Dirt the third, Crack the fourth (the fifth is the lightmap's). The Base map
of most buildings is a shared plain sheet; the Detail map is the surface's
look, so a static mesh's colour map is its Detail map where it has one.
A bundled mesh's first map is its colour map, on the first set.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

from .frostbite import UnsupportedFrostbite

KINDS = ("staticmesh", "bundledmesh")
#: Direct3D vertex element types: bytes and (numpy type, count).
_TYPES = {0: ("<f4", 1), 1: ("<f4", 2), 2: ("<f4", 3), 3: ("<f4", 4), 4: ("u1", 4), 5: ("u1", 4)}
POSITION, BLEND_INDICES, NORMAL, TEXCOORD = 0, 2, 3, 5
#: The static mesh technique's colour layers, in map order, and the texture coordinate set each uses.
LAYERS = (("base", 0), ("detail", 1), ("dirt", 2), ("crack", 3))


class MeshError(UnsupportedFrostbite):
    pass


@dataclass
class Attribute:
    offset: int
    type: int
    usage: int


@dataclass
class Material:
    alpha: int
    shader: str
    technique: str
    maps: list[str]
    first_vertex: int
    first_index: int
    index_count: int
    vertex_count: int

    def colour_map(self, bundled: bool) -> tuple[str | None, int]:
        """(the colour map's path, its texture coordinate set), see the module's notes."""
        if not self.maps:
            return None, 0
        if bundled:
            return self.maps[0], 0
        tech = self.technique.lower()
        # The technique's colour layers in order; the normal-map layers follow them.
        found, at, k = [], 0, 0
        while at < len(tech):
            if tech.startswith("n", at) and any(tech.startswith(n, at + 1) for n, _ in LAYERS):
                break
            for name, uv in LAYERS:
                if tech.startswith(name, at):
                    found.append((name, uv, k))
                    k += 1
                    at += len(name)
                    break
            else:
                at += 1
        if not found:
            return self.maps[0], 0
        for want in ("detail", "base"):
            for name, uv, index in found:
                if name == want and index < len(self.maps):
                    return self.maps[index], uv
        return self.maps[0], 0


@dataclass
class Lod:
    low: np.ndarray
    high: np.ndarray
    nodes: int
    materials: list[Material] = field(default_factory=list)

    @property
    def triangles(self) -> int:
        return sum(m.index_count // 3 for m in self.materials)


@dataclass
class Mesh:
    kind: str
    version: int
    attributes: list[Attribute]
    stride: int
    vertex_bytes: bytes
    vertex_count: int
    indices: np.ndarray
    geoms: list[list[Lod]]

    def _column(self, usage: int) -> np.ndarray | None:
        attr = next((a for a in self.attributes if a.usage == usage), None)
        if attr is None or attr.type not in _TYPES:
            return None
        dtype, count = _TYPES[attr.type]
        raw = np.frombuffer(self.vertex_bytes, np.uint8).reshape(self.vertex_count, self.stride)
        width = np.dtype(dtype).itemsize * count
        cols = np.ascontiguousarray(raw[:, attr.offset : attr.offset + width])
        return cols.view(dtype).reshape(self.vertex_count, count)

    def positions(self) -> np.ndarray:
        p = self._column(POSITION)
        if p is None or p.shape[1] < 3:
            raise MeshError("no float3 positions")
        return p[:, :3].astype(np.float32)

    def uvs(self, index: int = 0) -> np.ndarray | None:
        uv = self._column(TEXCOORD + 256 * index)
        return None if uv is None else uv[:, :2].astype(np.float32)

    def parts(self) -> np.ndarray | None:
        """A bundled mesh's part of each vertex (its first blend index)."""
        b = self._column(BLEND_INDICES)
        return None if b is None else b[:, 0].astype(np.int32)

    def lod(self, geom: int = 0, lod: int = 0) -> Lod:
        return self.geoms[geom][lod]

    def sections(self, geom: int = 0, lod: int = 0):
        """Per material of one LOD: (material, vertex indices into the whole buffer, faces into those)."""
        out = []
        for m in self.geoms[geom][lod].materials:
            if m.index_count < 3:
                continue
            idx = self.indices[m.first_index : m.first_index + m.index_count - m.index_count % 3].astype(np.int64)
            if len(idx) and idx.max() >= m.vertex_count:
                raise MeshError(f"an index past the material's {m.vertex_count} vertices")
            used, faces = np.unique(idx, return_inverse=True)
            out.append((m, used + m.first_vertex, faces.reshape(-1, 3)))
        return out


class _Reader:
    def __init__(self, data: bytes, name: str):
        self.data, self.at, self.name = data, 0, name

    def need(self, n: int) -> None:
        if self.at + n > len(self.data):
            raise MeshError(f"{self.name}: ends at {len(self.data)}, {n} bytes wanted at {self.at}")

    def u32(self) -> int:
        self.need(4)
        v = struct.unpack_from("<I", self.data, self.at)[0]
        self.at += 4
        return v

    def u32s(self, n: int) -> tuple[int, ...]:
        self.need(4 * n)
        v = struct.unpack_from(f"<{n}I", self.data, self.at)
        self.at += 4 * n
        return v

    def floats(self, n: int) -> np.ndarray:
        self.need(4 * n)
        v = np.frombuffer(self.data, "<f4", n, self.at).astype(np.float64)
        self.at += 4 * n
        return v

    def string(self) -> str:
        n = self.u32()
        if n > 4096:
            raise MeshError(f"{self.name}: a string of {n} bytes at {self.at}")
        self.need(n)
        s = self.data[self.at : self.at + n].decode("latin-1")
        self.at += n
        return s

    def skip(self, n: int) -> None:
        self.need(n)
        self.at += n


def read_mesh(data: bytes, kind: str, name: str = "mesh") -> Mesh:
    """A `.staticmesh` or `.bundledmesh` file (`kind` its extension, lower case)."""
    kind = kind.lower().lstrip(".")
    if kind not in KINDS:
        raise MeshError(f"{name}: {kind} is not read")
    r = _Reader(data, name)
    head = r.u32s(5)
    version = head[1]
    if head[0] != 0 or version not in (4, 6, 10, 11):
        raise MeshError(f"{name}: version {version} is not read")
    r.skip(1)
    geom_count = r.u32()
    if not 0 < geom_count < 64:
        raise MeshError(f"{name}: {geom_count} geoms")
    lods = r.u32s(geom_count)
    if any(not 0 < n < 64 for n in lods):
        raise MeshError(f"{name}: {lods} LODs")
    attributes = []
    for _ in range(r.u32()):
        r.need(8)
        flag, offset, typ, usage = struct.unpack_from("<4H", data, r.at)
        r.at += 8
        if flag != 255:
            attributes.append(Attribute(offset, typ, usage))
    word, stride, vertex_count = r.u32s(3)
    if word != 4 or not 0 < stride <= 256:
        raise MeshError(f"{name}: vertices of {stride} bytes in words of {word}")
    r.need(stride * vertex_count)
    vertex_bytes = data[r.at : r.at + stride * vertex_count]
    r.at += stride * vertex_count
    index_count = r.u32()
    r.need(2 * index_count)
    indices = np.frombuffer(data, "<u2", index_count, r.at)
    r.at += 2 * index_count
    r.u32()
    geoms: list[list[Lod]] = []
    for g in range(geom_count):
        row = []
        for _ in range(lods[g]):
            box = r.floats(6)
            if version <= 6:
                r.skip(12)
            nodes = r.u32()
            if nodes > 4096:
                raise MeshError(f"{name}: {nodes} nodes")
            if kind == "staticmesh":
                r.skip(64 * nodes)
            row.append(Lod(box[:3], box[3:], nodes))
        geoms.append(row)
    for g in range(geom_count):
        for lod in geoms[g]:
            count = r.u32()
            if count > 1024:
                raise MeshError(f"{name}: {count} materials")
            for _ in range(count):
                alpha = r.u32()
                shader, technique = r.string(), r.string()
                maps = [r.string() for _ in range(r.u32())]
                first_vertex, first_index, n_index, n_vertex = r.u32s(4)
                r.skip(8)
                if version == 11:
                    r.skip(24)
                if first_index + n_index > index_count or first_vertex + n_vertex > vertex_count:
                    raise MeshError(f"{name}: a material past the buffers")
                lod.materials.append(Material(alpha, shader, technique, maps, first_vertex, first_index, n_index,
                                              n_vertex))
    if r.at != len(data):
        raise MeshError(f"{name}: {len(data) - r.at} bytes after the materials")
    return Mesh(kind, version, attributes, stride, vertex_bytes, vertex_count, indices, geoms)
