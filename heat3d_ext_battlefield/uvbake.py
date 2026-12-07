"""
Values laid into a texture's own space: what a vehicle's shader works out per pixel from a second set of texture
coordinates or from its vertices, baked into one image the colour map's coordinates lay on.

`raster` finds, for every texel of a `width` x `height` image, the triangle that covers it in texture space (its
coordinates as glTF has them: u to the right, v down from the top) and its barycentric weights there, so any
per-vertex value - a second set of coordinates (the camouflage's on Battlefield 4 vehicles), a paint index (the
`Index` shader of Battlefield 1's aircraft) - is interpolated across the image as the game does across the surface.
A texel no triangle covers takes its nearest covered neighbour's value (`grow`), so a filtered read at a seam does
not pull in a wrong colour.

The triangles are drawn by Pillow (each filled with its own number), the weights worked out for all texels at once.
"""

from __future__ import annotations

import numpy as np


def raster(uv: np.ndarray, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """(triangle index per texel, -1 where none; barycentric weights per texel (h, w, 3)) of triangles whose texture
    coordinates are `uv` (N, 3, 2). A triangle beyond 0..1 is moved by whole tiles to where its centre falls in."""
    from PIL import Image, ImageDraw

    uv = np.asarray(uv, np.float64).reshape(-1, 3, 2)
    ok = np.isfinite(uv).all(axis=(1, 2))
    shift = np.floor(uv.mean(1))
    uv = uv - shift[:, None, :]
    px = uv * np.array([width, height], np.float64)
    ids = Image.new("I", (width, height), -1)
    draw = ImageDraw.Draw(ids)
    # Larger triangles first so that small details drawn later win where two overlap (mirrored halves share texels).
    area = 0.5 * np.abs((px[:, 1, 0] - px[:, 0, 0]) * (px[:, 2, 1] - px[:, 0, 1])
                        - (px[:, 2, 0] - px[:, 0, 0]) * (px[:, 1, 1] - px[:, 0, 1]))
    for t in np.argsort(-area, kind="stable"):
        if ok[t]:
            draw.polygon([tuple(p) for p in px[t] - 0.5], fill=int(t))
    tid = np.asarray(ids, np.int64).copy()
    bary = np.zeros((height, width, 3), np.float32)
    hit = tid >= 0
    if hit.any():
        ys, xs = np.nonzero(hit)
        t = tid[ys, xs]
        p = np.stack([xs + 0.5, ys + 0.5], 1) - 0.5
        a, b, c = px[t, 0] - 0.5, px[t, 1] - 0.5, px[t, 2] - 0.5
        v0, v1, v2 = b - a, c - a, p - a
        d00 = (v0 * v0).sum(1)
        d01 = (v0 * v1).sum(1)
        d11 = (v1 * v1).sum(1)
        d20 = (v2 * v0).sum(1)
        d21 = (v2 * v1).sum(1)
        den = d00 * d11 - d01 * d01
        den = np.where(np.abs(den) < 1e-12, 1.0, den)
        w1 = (d11 * d20 - d01 * d21) / den
        w2 = (d00 * d21 - d01 * d20) / den
        w = np.clip(np.stack([1 - w1 - w2, w1, w2], 1), 0, 1)
        w /= np.maximum(w.sum(1, keepdims=True), 1e-9)
        bary[ys, xs] = w
    return tid, bary


def interpolate(tid: np.ndarray, bary: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Per-vertex `values` (N, 3, k) of the triangles `raster` drew, interpolated per texel (h, w, k); 0 where none."""
    values = np.asarray(values, np.float32)
    out = np.zeros(tid.shape + (values.shape[-1],), np.float32)
    hit = tid >= 0
    t = tid[hit]
    out[hit] = (values[t] * bary[hit][:, :, None]).sum(1)
    return out


def flat(tid: np.ndarray, values: np.ndarray, fill=0) -> np.ndarray:
    """A per-triangle value (N, ...) per texel; `fill` where no triangle covers it."""
    values = np.asarray(values)
    out = np.full(tid.shape + values.shape[1:], fill, values.dtype)
    hit = tid >= 0
    out[hit] = values[tid[hit]]
    return out


def grow(image: np.ndarray, covered: np.ndarray, steps: int = 8) -> np.ndarray:
    """Texels outside `covered` take a covered neighbour's value, `steps` texels out from the covered ones."""
    image = image.copy()
    have = covered.copy()
    for _ in range(steps):
        if have.all():
            break
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            src = np.roll(np.roll(have, dy, 0), dx, 1)
            take = src & ~have
            if take.any():
                image[take] = np.roll(np.roll(image, dy, 0), dx, 1)[take]
                have = have | take
    return image


def sample_wrap(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """A repeating image read at texture coordinates `uv` (..., 2), nearest texel."""
    h, w = image.shape[:2]
    x = np.floor(np.mod(uv[..., 0], 1.0) * w).astype(np.int64) % w
    y = np.floor(np.mod(uv[..., 1], 1.0) * h).astype(np.int64) % h
    return image[y, x]
