---
title: Battlefield V, 4 and 1 levels
---

# Battlefield V, Battlefield 4 and Battlefield 1 levels

`levels` and `level` also read Battlefield V, Battlefield 4 and Battlefield 1.
Give the game's folder with `--game` (or set `HEAT3D_BATTLEFIELD_GAME`); the
command line does not look for these games by itself (the standalone program
does). Battlefield 1942, Vietnam, 2 and 2142 have
[their own page](level-battlefield-refractor.md).

```bash
heat3d-battlefield-maps levels --game "<the Battlefield 4 folder>"
heat3d-battlefield-maps level MP_Prison --game "<the Battlefield 4 folder>"
heat3d-battlefield-maps level all --game "<the Battlefield 1 folder>" -o levels/battlefield-1
```

- `levels` lists the multiplayer levels, with the layer each comes from
  (`Data`, `Patch`, `Update/<pack>`). Battlefield V's include the Firestorm
  level (`DK_Norway`); its weekly and faction-swap copies of levels are left
  out.
- `level <name>` writes one level as `<Level>.glb`, named as the game names the
  level (`MP_Prison.glb`, `XP1_001.glb`). Without `-o` it goes to
  `$HEAT3D_LEVELS/battlefield-4/` (or `battlefield-1`, `battlefield-v`) when
  that is set.
- `level all` writes every multiplayer level; `-o` is then a folder. With
  `--order FILE`, the names listed in the file (one a line; the last word of
  each line counts) go first, in that order.
- `--detail-budget N` caps the placed meshes' triangles (default 3,000,000).
- `--textures [PIXELS]` writes each placed mesh's colour map (at most PIXELS a
  side, 512 without a size) with its texture coordinates, alpha-tested where
  the map's alpha cuts the surface out (fences, foliage); and in Battlefield 1
  and V the ground carries the game's colour map as one texture (up to 4,096 pixels,
  about 2 m a pixel). A map the level's bundles do not hold leaves its surface
  in the flat colour of its kind.

Expect 20 to 60 seconds and 100 to 130 MB a level (Battlefield V: 30 to 50
seconds and 130 to 170 MB); a level whose meshes keep
their buffers in other parts of the install takes a couple of minutes more
the first time it needs them.

## What is in the file

| Part | What |
|---|---|
| `ground:terrain` | the heightfield: the play area at 1 to 3 m, the rest of the terrain square coarser; coloured by the game's colour map in Battlefield 1 and V (with `--textures`: that map as its texture; `ground:terrain outside the colour map` for any of it the map does not cover), by slope in Battlefield 4 and where a level has no colour map |
| `structure:buildings`, `structure:props`, `structure:rocks`, `structure:trees`, `structure:infrastructure`, `water:water` | every mesh the level places, by what its asset path says it is, in flat colours; with `--textures`, one part per colour map, `<kind> t_<texture>` |

Every part name ends in ` @battlefield-4/<Level>`, ` @battlefield-1/<Level>` or ` @battlefield-v/<Level>`.
The 3DHeat viewer reads that: a level loaded once is kept in its level
library, and a table whose `map` column names that level is offered it, and
gets it by itself when no level is loaded.

Positions are the game's own: x and z across, y up, metres. Positions recorded
in the game's coordinates lie on the level as they are. The levels were checked against
recorded positions.

## How it is read

The older Frostbite keeps each level in a superbundle: a `.toc` naming the
bundles and a `.sb` holding them, each bundle a tree listing its partitions
(`ebx`), resources (`res`) and chunks by SHA-1, and `cas.cat` files saying
which `cas_NN.cas` blob holds each hash. Patches ship their own tables;
payloads a patch changed can be stored as an edit of the old ones, which is
applied. Expansion levels of Battlefield 4 keep their bundles whole in the
`.sb`.

- **Partitions** describe themselves: each carries its type and field names,
  so the level's layout reads as named objects (`legacyebx.py`).
- **What is placed**: the walk starts at the level's own partition and follows
  sub-levels, world parts, layers, prefabs and object references, composing
  their transforms; static model groups place most of the scenery
  (`legacylevel.py`).
- **Where a static model group's copies stand**: for most members not in the
  partition but in the group's collision resource, a Havok packfile; its
  static compound shape has a record per copy or per physics part
  (`legacyhavok.py`).
- **Meshes**: the MeshSet layout of each game (`legacymesh.py`); the costliest
  meshes drop to coarser levels of detail until the budget holds, and if even
  the coarsest do not fit, the smallest meshes are left out.
- **Terrain**: the streaming tree's quadtree of height pages
  (`legacyterrain.py`); every page is checked against its neighbours and its
  parent before it is used.

Nothing is decrypted: none of these files is encrypted. The payloads of
Battlefield 4 and 1 are LZ4 blocks or stored as they are, Battlefield V's
ZStandard blocks; no Oodle library is needed.

**Battlefield V** keeps no table per level: `Data/layout.toc` names a bundle
manifest in one of the install's packages, which lists every file of the
install (package, blob, offset, size), every bundle by the hash of its name,
and the shared chunks (`manifest.py`). A level's superbundle is a bundle of
that name; its sub-levels' bundles are found by the names its partitions
carry. The bundles are binary (big-endian), their entries named by SHA-1 and
found through `cas.cat`. Partitions, meshes and terrain are read as
Battlefield 1's; a chunk list stores the first three fields of each GUID
big-endian, and a texture's header is four bytes longer.

## What is left out

- Destruction states, vehicles, soldiers, effects, sound and logic.
- Copies of a static model group without collision, where the group keeps
  their transforms nowhere else.
- Battlefield 4 expansion levels: where a patch stores a bundle as an edit,
  the unpatched bundle is read, and meshes whose buffers only the patch has
  are left out.
- Two Battlefield 1 levels have no terrain resource; they are written without
  ground.
- Battlefield V's campaign, co-op, weekly and faction-swap levels.

## Untested: Battlefield 3, Hardline, 2042 and Bad Company 2

`levels` and `level` also take these four games' folders with `--game`. Their
readers were written from public format notes and have not been run on the
games' own files yet, so `levels` and `level` print
`untested - needs the game installed` beside the game's name. Levels go to
`battlefield-3`, `battlefield-hardline`, `battlefield-2042` and
`battlefield-bad-company-2`.

- **Battlefield 3** and **Battlefield Hardline** are read as Battlefield 4 is.
  Battlefield 3's tables carry a key in their header and are XOR-decoded with
  it. Mesh and texture layouts are Battlefield 4's until checked.
- **Battlefield 2042** is read as Battlefield 6 is. The level types it looks
  for are Battlefield 6's, so placed meshes may not be found; the output says
  what was placed.
- **Battlefield: Bad Company 2** reads the `Levels/<level>/*.fbrb` archives:
  the placed meshes (flat colours) and the heightfields. Textures and water are
  not read. When a level's pieces cannot be read, `level` names what is
  missing instead of writing a file.

This tool is not affiliated with EA or DICE; trademarks belong to their owners.
