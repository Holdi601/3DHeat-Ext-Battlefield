"""
The older Frostbite games' compiled shader database: which textures a shader graph draws with.

A level's `shaderdb` res (type 0x36F3F2C0) holds every shader graph the level uses, compiled: Battlefield 3, 4, 1 and
V keep the textures a graph was built with here and nowhere else, so a material that names none, and the ground,
which is drawn by graphs made for each mix of its layers, can only be coloured from it. Nothing about the file is
documented; measured on one level of each game::

    u32 version
    sections           u32 kind, u32 size, then `size` bytes
      constants        u32 count, then per block u64 size and `size - 8` bytes, among them the names of the textures
                       bound to the shader, each in a field of 128 bytes
      ...              vertex declarations and the shaders themselves (DXBC)
      solutions        u32 n, then n records of a fixed size, which name the shaders and the constant blocks
      keys             u32 n, then n keys of 32 bytes; key i belongs to record i and starts with the hash of the
                       shader graph's name (`legacyebx.name_hash` of the name in lower case)

The checks that hold the reading together: the constant blocks follow each other to the first vertex declaration; the
two tables carry the same count and nothing else in the file does at that distance; every one of the 1,600 names of
ground shader graphs in the four levels is among the keys (103, 37, 1,089 and 371), and the block their records point
to names the textures of just the layers the graph's own name lists.
"""

from __future__ import annotations

import re
import struct

import numpy as np

from .frostbite import UnsupportedFrostbite
from .legacyebx import name_hash

SHADER_DATABASE = 0x36F3F2C0
#: Per game: where in a section the count of constant blocks lies, the size of a solution and where in it the pixel
#: shader's constant block is named.
FORMS = {"bf3": (8, 64, 56), "bf4": (12, 80, 72), "bf1": (12, 136, 64), "bfv": (13, 184, 88)}
KEY = 32
_NAME = re.compile(rb"[A-Za-z0-9_][\w\-. ]*(?:/[\w\-. ]+)+")


class ShaderDatabase:
    """The textures of every shader graph of a level (`textures`)."""

    def __init__(self, data: bytes, generation: str):
        if generation not in FORMS:
            raise UnsupportedFrostbite(f"no shader database form is known for {generation}")
        count_at, record, pixel = FORMS[generation]
        self._data = data
        self._graphs: dict[int, list[int]] = {}
        self._blocks: list[tuple[int, int]] = []
        at = 4
        while at + 8 <= len(data):
            _kind, size = struct.unpack_from("<II", data, at)
            start, end = at + 8, at + 8 + size
            if end > len(data) or size < count_at + 4:
                break
            self._section(start, end, count_at, record, pixel)
            at = end
        if not self._graphs:
            raise UnsupportedFrostbite("the shader database holds no table of solutions where one should be")

    def _section(self, start: int, end: int, count_at: int, record: int, pixel: int) -> None:
        data = self._data
        (count,) = struct.unpack_from("<I", data, start + count_at)
        at = start + count_at + 4
        first = len(self._blocks)
        blocks = []
        for _ in range(count):
            if at + 8 > end:
                return
            (size,) = struct.unpack_from("<Q", data, at)
            if not 16 <= size <= end - at:
                return
            blocks.append((at, size))
            at += size
        # The tables follow the last shader within a few hundred bytes.
        last = data.rfind(b"DXBC", at, end)
        if last < 0 or last + 28 > end:
            return
        after = last + struct.unpack_from("<I", data, last + 24)[0]
        for where in range(after, min(after + 512, end - 8)):
            (n,) = struct.unpack_from("<I", data, where)
            keys = where + 4 + n * record
            if n and keys + 4 + n * KEY <= end and struct.unpack_from("<I", data, keys)[0] == n:
                break
        else:
            return
        used = np.frombuffer(data, np.uint8, n * record, where + 4).reshape(n, record)[:, pixel : pixel + 4]
        used = np.ascontiguousarray(used).view("<u4")[:, 0]
        names = np.frombuffer(data, np.uint8, n * KEY, keys + 4).reshape(n, KEY)[:, :4]
        names = np.ascontiguousarray(names).view("<u4")[:, 0]
        self._blocks += blocks
        for name, block in np.unique(np.stack([names, used], 1), axis=0).tolist():
            if block < count:
                self._graphs.setdefault(name, []).append(first + block)

    def __contains__(self, graph: str) -> bool:
        return name_hash(graph.lower().encode()) in self._graphs

    def _block_textures(self, block: int) -> list[str]:
        at, size = self._blocks[block]
        return [m.group().decode().lower() for m in _NAME.finditer(self._data, at, at + size)]

    def textures(self, graph: str) -> list[str]:
        """
        The textures a shader graph samples, in the order it binds them, by their names in lower case. A graph is
        compiled many times over (for depth alone, for each light, for each kind of mesh); this is the variant that
        binds the most. Empty for a graph the level does not hold.
        """
        best: list[str] = []
        for block in self._graphs.get(name_hash(graph.lower().encode()), ()):
            found = list(dict.fromkeys(self._block_textures(block)))
            if len(found) > len(best):
                best = found
        return best
