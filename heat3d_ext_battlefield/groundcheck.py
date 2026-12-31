"""
What colour a written level's ground really is: the last check of an extraction.

Seven Battlefield 4 levels once came out with black ground, six of Battlefield 1 and V in the neon colours of their
paint masks and all of Battlefield 1942's in one pale colour, and nothing said so. `check` reads the finished file the way a
viewer does (texture, vertex colour, material colour), at points spread evenly over the ground, and says so when much
of it is a colour no ground has, or all of it the same. It knows nothing of the games: any `.glb` whose ground nodes are called `ground:...`
can be looked at.

    python -m heat3d_ext_battlefield.groundcheck <file.glb> ...
"""

from __future__ import annotations

import io
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

#: Points looked at, and triangles read of one mesh (every n-th beyond that).
POINTS = 40_000
MOST_TRIANGLES = 400_000
#: A colour is black up to this, and white from this on (of 255, every channel).
BLACK, WHITE = 10, 250
#: The share of the ground from which on a colour counts as a fault. A little of each is on many a level: tar, a burnt
#: patch, a painted line; and a snow map can be white over two thirds (War Thunder's winter Stalingrad).
FAULT = {"black": 0.3, "white": 0.8, "mask colours": 0.2}
#: A ground whose colours stray less than this from their mean (of 255) is one plain colour: no picture of it was found.
PLAIN = 6.0

_TYPES = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


@dataclass(frozen=True)
class Ground:
    #: Of the ground's area seen from above, the share in each colour of `FAULT`.
    shares: dict[str, float]
    #: The mean colour (sRGB, 0 to 255), and how far the colours spread about it.
    average: tuple[int, int, int]
    spread: float

    @property
    def faults(self) -> list[str]:
        return [name for name, share in self.shares.items() if share >= FAULT[name]]

    @property
    def plain(self) -> bool:
        return self.spread < PLAIN

    def line(self) -> str:
        """One line for the log; begins with `Warning` when the ground has a colour no ground has."""
        shares = ", ".join(f"{share:.0%} {name}" for name, share in self.shares.items())
        said = f"average colour {self.average[0]}, {self.average[1]}, {self.average[2]}; {shares}"
        if not self.faults:
            plain = " The ground is one plain colour: no picture of it was found in the game's files." if self.plain else ""
            return f"Ground colour: {said}.{plain}"
        return f"Warning: the ground looks wrong, much of it is {' and '.join(self.faults)} ({said}). Please report this level."


def mask_colours(t: np.ndarray) -> np.ndarray:
    """Which colours (... x 3, 0 to 255, signed) are those of a map of paints, a channel each: bright with no blue or
    no green at all, or a clear violet."""
    r, g, b = t[..., 0], t[..., 1], t[..., 2]
    top = t.max(-1)
    return ((b <= 6) & (top > 90)) | ((g <= 6) & (top > 40)) | (b - np.maximum(r, g) > 80)


def odd_shares(rgb: np.ndarray) -> dict[str, float]:
    """The share of colours (n x 3, 0 to 255) that are black, white, or those of a map of paints."""
    t = np.asarray(rgb).reshape(-1, 3).astype(np.int16)
    if not len(t):
        return dict.fromkeys(FAULT, 0.0)
    return {
        "black": float((t.max(1) <= BLACK).mean()),
        "white": float((t.min(1) >= WHITE).mean()),
        "mask colours": float(mask_colours(t).mean()),
    }


def _linear(srgb: np.ndarray) -> np.ndarray:
    c = np.asarray(srgb, np.float32) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _srgb(linear: np.ndarray) -> np.ndarray:
    c = np.clip(linear, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055) * 255.0


class _File:
    def __init__(self, path: Path):
        with open(path, "rb") as f:
            head = f.read(20)
            if len(head) < 20 or head[:4] != b"glTF":
                raise ValueError(f"{path} is not a .glb file")
            size = struct.unpack_from("<I", head, 12)[0]
            self.doc = json.loads(f.read(size))
        self.start = 20 + size + 8
        self.bytes = np.memmap(path, np.uint8, "r")
        self._images: dict[int, np.ndarray] = {}

    def accessor(self, index: int, rows=None) -> np.ndarray:
        """An accessor's rows as they mean (normalised ones between 0 and 1 or -1 and 1), only `rows` when given."""
        a = self.doc["accessors"][index]
        kind = np.dtype(_TYPES[a["componentType"]])
        width = _WIDTH[a["type"]]
        rows = np.arange(a["count"]) if rows is None else rows
        if "bufferView" not in a:
            return np.zeros((len(rows), width), np.float32)
        view = self.doc["bufferViews"][a["bufferView"]]
        base = self.start + view.get("byteOffset", 0) + a.get("byteOffset", 0)
        step = view.get("byteStride") or kind.itemsize * width
        raw = self.bytes[base : base + step * (a["count"] - 1) + kind.itemsize * width]
        table = np.lib.stride_tricks.as_strided(raw, (a["count"], kind.itemsize * width), (step, 1), writeable=False)
        out = np.ascontiguousarray(table[rows]).view(kind)
        if a.get("normalized"):
            return np.maximum(out.astype(np.float32) / np.iinfo(kind).max, -1.0)
        return out

    def image(self, texture: int) -> np.ndarray | None:
        """A texture's picture as linear colours, a quarter as fine as it is when large."""
        source = self.doc["textures"][texture].get("source")
        if source is None:
            return None
        if source not in self._images:
            from PIL import Image

            view = self.doc["bufferViews"][self.doc["images"][source]["bufferView"]]
            at = self.start + view.get("byteOffset", 0)
            limit, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, None
            try:
                picture = Image.open(io.BytesIO(self.bytes[at : at + view["byteLength"]].tobytes()))
                picture.draft("RGB", (2048, 2048))  # a JPEG is read coarser at once
                picture = picture.convert("RGB")
            finally:
                Image.MAX_IMAGE_PIXELS = limit
            step = max(1, max(picture.size) // 2048)
            self._images[source] = np.asarray(picture)[::step, ::step]
        return self._images[source]

    def places(self) -> list[tuple[dict, np.ndarray]]:
        """Every node with a mesh and where it stands (4 x 4, columns as glTF has them)."""
        nodes = self.doc.get("nodes", [])
        scene = self.doc.get("scenes", [{}])[self.doc.get("scene", 0)]
        todo = [(i, np.eye(4)) for i in scene.get("nodes", range(len(nodes)))]
        out = []
        while todo:
            i, above = todo.pop()
            node = nodes[i]
            here = above @ _matrix(node)
            if "mesh" in node:
                out.append((node, here))
            todo += [(k, here) for k in node.get("children", [])]
        return out


def _matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    turn = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    out = np.eye(4)
    out[:3, :3] = turn * np.array(node.get("scale", (1, 1, 1)), float)
    out[:3, 3] = node.get("translation", (0, 0, 0))
    return out


def _pieces(file: _File):
    """The ground's meshes: primitive, some of its triangles (n x 3 vertices) and the area of each from above."""
    for node, place in file.places():
        if not str(node.get("name", "")).startswith("ground:"):
            continue
        for primitive in file.doc["meshes"][node["mesh"]]["primitives"]:
            material = file.doc["materials"][primitive["material"]] if "material" in primitive else {}
            if primitive.get("mode", 4) != 4 or material.get("alphaMode", "OPAQUE") != "OPAQUE":
                continue
            position = primitive["attributes"]["POSITION"]
            count = file.doc["accessors"][primitive.get("indices", position)]["count"] // 3
            if not count:
                continue
            every = max(1, count // MOST_TRIANGLES)
            corners = np.arange(0, count, every)[:, None] * 3 + np.arange(3)
            if "indices" in primitive:
                corners = file.accessor(primitive["indices"], corners.ravel()).reshape(-1, 3).astype(np.int64)
            at = file.accessor(position, corners.ravel()).astype(np.float64) @ place[:3, :3].T
            a, b, c = at.reshape(-1, 3, 3).transpose(1, 0, 2)
            area = np.abs((b - a)[:, 0] * (c - a)[:, 2] - (b - a)[:, 2] * (c - a)[:, 0]) / 2 * every
            yield primitive, material, corners, area


def check(path: str | Path) -> Ground | None:
    """The ground's colours in a written level, or None when it has no ground seen from above."""
    file = _File(Path(path))
    pieces = [p for p in _pieces(file) if p[3].sum() > 0]
    whole = sum(float(area.sum()) for *_, area in pieces)
    if not whole:
        return None
    rng = np.random.default_rng(1)
    colours = []
    for primitive, material, corners, area in pieces:
        wanted = POINTS * float(area.sum()) / whole
        points = int(wanted) + int(rng.random() < wanted % 1)  # a small mesh now and then, as often as its area says
        if not points:
            continue
        picked = corners[rng.choice(len(area), points, p=area / area.sum())]
        weights = rng.dirichlet((1, 1, 1), points)[:, :, None]

        def inside(name: str) -> np.ndarray:
            rows = file.accessor(primitive["attributes"][name], picked.ravel()).astype(np.float64)
            return (rows.reshape(points, 3, -1) * weights).sum(1)

        look = material.get("pbrMetallicRoughness", {})
        colour = np.tile(np.array(look.get("baseColorFactor", (1, 1, 1, 1)), float)[:3], (points, 1))
        if "COLOR_0" in primitive["attributes"]:
            colour *= inside("COLOR_0")[:, :3]
        texture = look.get("baseColorTexture")
        name = f"TEXCOORD_{texture.get('texCoord', 0)}" if texture else ""
        if name in primitive["attributes"]:
            picture = file.image(texture["index"])
            if picture is not None:
                uv = inside(name)
                moved = texture.get("extensions", {}).get("KHR_texture_transform")
                if moved:
                    uv = uv * moved.get("scale", (1, 1)) + moved.get("offset", (0, 0))
                h, w = picture.shape[:2]
                colour *= _linear(picture[(uv[:, 1] % 1 * h).astype(int) % h, (uv[:, 0] % 1 * w).astype(int) % w])
        colours.append(_srgb(colour))
    seen = np.concatenate(colours)
    mean = seen.mean(0)
    return Ground(odd_shares(seen), tuple(int(round(v)) for v in mean), float(np.abs(seen - mean).mean()))


def tell(path: str | Path) -> None:
    """Print what `check` says of a level just written. A file it cannot read is no reason to fail the extraction."""
    try:
        ground = check(path)
    except Exception as exc:  # the level is written and good; only this look at it failed
        print(f"The ground's colours could not be checked: {exc}", file=sys.stderr, flush=True)
        return
    if ground is not None:
        print(ground.line(), file=sys.stderr if ground.faults else sys.stdout, flush=True)


if __name__ == "__main__":
    for name in sys.argv[1:]:
        print(name)
        tell(name)
