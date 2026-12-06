"""
Textures and materials of Battlefield 4 and Battlefield 1: which colour map a mesh section is drawn with, and the
map itself.

Textures
--------
A texture res (type `TEXTURE_RES`) is a 128-byte header; the pixels are in a chunk::

    +8   type (0 a 2D texture)        +12  pixel format
    +18  width, height, depth, slices (u16)
    +26  mip count, first mip (u8)    +28  the chunk's GUID
    +44  fifteen mip sizes (u32)

The chunk is the mip chain, largest first, or its tail (as in the later form `frostbitematerial` reads). The pixel
formats were identified by the bytes a pixel the largest mip takes and by decoding and looking: Battlefield 4 numbers
BC1 0 (colour maps `_d`, masks `_rgb`), BC3 3 (colour with alpha), BC4 4, BC5 19 and BC1 normals 20; Battlefield 1
uses the later numbering (BC1 54/55, BC3 60/61, BC4 62, BC5 63, BC7 66/67).

Materials
---------
A mesh asset's partition lists its materials (`MeshMaterial`), in the order a MeshSet section's material index
counts. A material's textures are named three ways, the first that gives a colour map wins:

1. Battlefield 4: the bundle's `MeshVariationDatabase` - for each mesh (and variation; 0 is the default look) its
   materials' texture parameters (`Diffuse`, `Camo`, `Specular`, ...);
2. the material's own shader parameters (`Shader.TextureParameters`, Battlefield 1: `BaseColor`);
3. Battlefield 1: the shader it names when that is a `SurfaceShaderPreset` partition: the preset's texture
   parameters (`CS_Texture`).

The colour map is the parameter named `Diffuse`, `CS_Texture` (a preset's `BaseColor` can be a leftover of the
preset it was copied from), `BaseColor`, `Color...` or `Albedo`, else a texture
whose name ends in `_d`, `_cs` or `_c`.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

import numpy as np

from .frostbite import UnsupportedFrostbite
from .frostbitematerial import TextureInfo, decode_texture

#: The texture res type in both games' bundles.
TEXTURE_RES = {"bf4": 0x5C4954A6, "bf1": 0x6BDE20BA}

#: Pixel formats as `frostbitematerial.BC_FORMATS` numbers them (the later games' numbering).
FORMATS = {
    "bf4": {0: 57, 3: 61, 4: 62, 20: 55},
    "bf1": {54: 55, 55: 55, 56: 56, 57: 57, 60: 60, 61: 61, 62: 62, 66: 66, 67: 67},
}

#: Texture parameters that are a surface's colour map, best first.
COLOUR_PARAMS = ("diffuse", "cs_texture", "basecolor", "color", "colour", "albedo", "colormap", "colourmap")
COLOUR_NAME = re.compile(r"_(d|cs|c|ca|cu|diffuse|basecolor)$", re.I)
#: Maps never a surface's own colour.
NOT_COLOUR = re.compile(r"_(n|nm|nma|nrm|rgb|s|sm|srm|masks?|matr|nta|op|a)$|normal|detail|decal|dirt|mud|burn|wreck",
                        re.I)


def read_header(res: bytes, generation: str, name: str = "texture") -> TextureInfo:
    """A texture res header as `frostbitematerial.TextureInfo` (its format in the later numbering, 0 when the
    format is not one this reads)."""
    if len(res) < 104:
        raise UnsupportedFrostbite(f"{name}: too short for a texture header")
    kind, fmt = struct.unpack_from("<II", res, 8)
    width, height = struct.unpack_from("<HH", res, 18)
    mips = res[26]
    sizes = struct.unpack_from("<15I", res, 44)[: max(1, min(mips, 15))]
    return TextureInfo(name, kind, FORMATS[generation].get(fmt, 0), width, height, mips, res[28:44], sizes)


@dataclass
class Material:
    """One material of a mesh: its colour map's texture asset name (or None), every texture parameter (lower-case
    name -> texture asset name) and vector parameter (lower-case name -> values) its shader is given, and the name
    of that shader."""

    name: str
    texture: str | None = None
    textures: dict = field(default_factory=dict)
    vectors: dict = field(default_factory=dict)
    shader: str = ""


def _params(values) -> list[tuple[str, object]]:
    out = []
    for t in values or []:
        if isinstance(t, dict) and "ParameterName" in t:
            out.append((str(t["ParameterName"]), t.get("Value")))
    return out


def _vectors(values) -> dict[str, np.ndarray]:
    out = {}
    for t in values or []:
        if isinstance(t, dict) and "ParameterName" in t and t.get("Value") is not None:
            try:
                out[str(t["ParameterName"]).lower()] = np.asarray(t["Value"], np.float64).reshape(-1)
            except (TypeError, ValueError):
                continue
    return out


def colour_param(params: list[tuple[str, str | None]]) -> str | None:
    """The colour map among (parameter name, texture name) pairs."""
    named = {p.lower(): v for p, v in params if v}
    for want in COLOUR_PARAMS:
        if named.get(want):
            return named[want]
    for p, v in params:
        if v and COLOUR_NAME.search(v.rsplit("/", 1)[-1]) and not NOT_COLOUR.search(v.rsplit("/", 1)[-1]):
            return v
    return None


@dataclass
class LegacyMaterials:
    """Resolves the materials of mesh assets in one set of bundles (`Vehicles` or a level's `World`)."""

    #: partition(name) -> Partition | None, name_of(guid) -> name | None.
    source: object
    generation: str
    #: Mesh asset (lower case) -> {variation hash: [texture params per material]} from the variation databases.
    variations: dict[str, dict[int, list[list[tuple[str, str | None]]]]] = field(default_factory=dict)
    _dbs: set = field(default_factory=set)

    def read_variation_db(self, db_name: str) -> None:
        if db_name in self._dbs:
            return
        self._dbs.add(db_name)
        part = self.source.partition(db_name)
        if part is None:
            return
        for db in part.of_type("MeshVariationDatabase"):
            for e in db.get("Entries") or []:
                if not isinstance(e, dict):
                    continue
                mesh = self._name(e.get("Mesh"))
                if not mesh:
                    continue
                mats = []
                for m in e.get("Materials") or []:
                    mats.append([(p, self._name(v)) for p, v in _params(m.get("TextureParameters") if isinstance(m, dict) else None)])
                self.variations.setdefault(mesh.lower(), {}).setdefault(int(e.get("VariationAssetNameHash") or 0), mats)

    def _name(self, value) -> str | None:
        if value is None or not hasattr(value, "partition"):
            return None
        return self.source.name_of(value.partition)

    def materials(self, mesh: str) -> list[Material]:
        """The materials of a mesh asset, in its order."""
        part = self.source.partition(mesh)
        if part is None:
            return []
        out = []
        variation = self.variations.get(mesh.lower(), {}).get(0, [])
        listed = part.primary.get("Materials") if part.primary is not None else None
        # The asset's own list is the order a section's index counts; the partition may hold them in another.
        order = [part.resolve(r) for r in listed or []] if listed else part.of_type("MeshMaterial")
        for k, mm in enumerate(order):
            if not hasattr(mm, "get") or getattr(mm, "type", "MeshMaterial") != "MeshMaterial":
                out.append(Material(name=f"{k}"))
                continue
            sh = mm.get("Shader") or {}
            shader_name = self._name(sh.get("Shader")) or ""
            params = [(p, self._name(v)) for p, v in _params(sh.get("TextureParameters"))]
            vectors = _vectors(sh.get("VectorParameters"))
            if k < len(variation) and variation[k]:
                params = variation[k] + params
            if shader_name:
                preset = self.source.partition(shader_name)
                if preset is not None and preset.primary is not None and preset.primary.type == "SurfaceShaderPreset":
                    sp = preset.primary.get("ShaderPreset") or {}
                    params = params + [(p, self._name(v)) for p, v in _params(sp.get("TextureParameters"))]
                    vectors = {**_vectors(sp.get("VectorParameters")), **vectors}
            textures: dict = {}
            for p, v in params:
                # Kept when the texture is not in these bundles too: that the shader takes one says what it does.
                if v or p.lower() not in textures:
                    textures[p.lower()] = v or textures.get(p.lower())
            out.append(Material(name=f"{k}", texture=colour_param(params), textures=textures, vectors=vectors,
                                shader=shader_name))
        return out


def texture_image(install, res_table: dict, chunks: dict, generation: str, name: str, largest: int,
                  alpha: bool = False) -> np.ndarray:
    """A texture asset's largest mip no wider or taller than `largest`, as 8-bit RGB (RGBA with `alpha`)."""
    entry = res_table.get(name.lower())
    if entry is None:
        raise UnsupportedFrostbite(f"{name}: no texture res in these bundles")
    info = read_header(install.payload(entry), generation, name)
    if info.kind != 0 or not info.format:
        raise UnsupportedFrostbite(f"{name}: not a 2D texture of a format this reads")
    ce = chunks.get(info.chunk) or install.any_chunk(info.chunk)
    if ce is None:
        raise UnsupportedFrostbite(f"{name}: its chunk is in no table the install has")
    return decode_texture(info, install.payload(ce), largest, alpha)


#: Shaders and maps whose alpha cuts the surface out (Battlefield 1 keeps smoothness in a colour map's alpha
#: otherwise; Battlefield 4's `_d` maps carry alpha only where it cuts).
CUTOUT_HINT = re.compile(r"alpha|cutout|foliage|vegetation|leaf|leaves|grass|fence|net|grill|grate|_c[au]$|_d$", re.I)


def cutout(texture: str, shader: str, rgba: np.ndarray) -> bool:
    """Whether a colour map's alpha cuts its surface out: the shader or the map is named for it, and the alpha is
    mostly near 0 or 1 with some of it below the cutoff and more above - an opacity mask, not a gradient."""
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        return False
    if not (CUTOUT_HINT.search(shader or "") or CUTOUT_HINT.search(texture.rsplit("/", 1)[-1])):
        return False
    a = rgba[:, :, 3].astype(np.float32) / 255.0
    return bool(((a < 0.1) | (a > 0.9)).mean() >= 0.75 and (a < 0.5).mean() >= 0.01 and (a >= 0.5).mean() >= 0.05)
