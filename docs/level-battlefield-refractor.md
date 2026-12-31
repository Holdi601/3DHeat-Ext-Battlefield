---
title: Battlefield 1942, Vietnam, 2 and 2142 levels
---

# Battlefield 1942, Vietnam, 2 and 2142 levels

`levels` and `level` also read the four Refractor games: Battlefield 1942
(with its expansions), Battlefield Vietnam, Battlefield 2 and Battlefield
2142. Give the game's installed folder with `--game`; the tool knows the game
by what is in it.

```bash
heat3d-battlefield-maps levels --game "C:\Program Files (x86)\EA GAMES\Battlefield 1942"
heat3d-battlefield-maps level Wake --game "C:\Program Files (x86)\EA GAMES\Battlefield 1942" --textures
heat3d-battlefield-maps level all --game "C:\Program Files (x86)\EA GAMES\Battlefield 2" -o levels\battlefield-2 --textures
```

- `levels` lists every level of the game, the expansions' too.
- `level <name>` writes one level as `<Level>.glb`, named as the game's level
  folder is. Without `-o` it goes to `$HEAT3D_LEVELS/<game>/` when that is
  set: `battlefield-1942`, `battlefield-vietnam`, `battlefield-2`,
  `battlefield-2142`.
- `level all` writes every level; `-o` is then a folder. `--order FILE` puts
  the levels the file names first.
- `--textures [PIXELS]` lays each placed mesh's colour map on it (at most
  PIXELS a side, 512 without a size); in Battlefield 2 and 2142 the ground
  carries the level's colour map too. Without it, every surface is in the
  flat colour of its kind.
- `--detail-budget N` caps the placed meshes' triangles (default 3,000,000).

The standalone program finds these games where their installers put them
(`C:\Program Files (x86)\EA GAMES\<game>`, `C:\Games\<game>`), or in the
folder you give it.

Expect a few seconds and 10 to 40 MB a level for Battlefield 1942 and
Vietnam, and up to a minute and 60 to 180 MB for Battlefield 2 and 2142.

## What is in the file

| Part | What |
|---|---|
| `ground:terrain` | the level's heightmap at its own spacing (Battlefield 1942 and Vietnam: one square; Battlefield 2 and 2142: the play area and the coarser terrain round it) |
| `water:water` | the sea at the level's water height |
| `structure:buildings`, `structure:props`, `structure:rocks`, `structure:trees`, `structure:infrastructure` | every mesh the level places, by what its name says it is; with `--textures`, one part per colour map |

Every part name ends in ` @<game folder>/<Level>` (`@battlefield-1942/Wake`), which the 3DHeat viewer matches as it
does the other games' levels.

Positions are the game's own: x and z across, y up, metres, with the terrain
square starting at the origin.

## How it is read

**Battlefield 1942 and Vietnam** keep everything in `.rfa` archives under
`Mods/<mod>/Archives`: a directory of files, each stored as it is or in LZO1X
segments (`rfa.py`). Patches add archives of the same name with `_001`
behind it, which win. The expansions are read over the game's own mod.

- **What is placed**: the level's scripts are run (`refractorcon.py`): the
  object templates defined under `objects/`, then the level's `init/terrain.con`
  and `staticobjects.con`, with their `if` blocks, `run` and `include` lines and
  variables. A level-of-detail object draws its finest child; a bundle draws
  every child at its offset.
- **Meshes**: a placed geometry's `StandardMesh` file (`.sm`): its visible
  meshes, one after another from the finest, per material the vertices and
  16-bit indices (`refractor1.py`). A mesh that repeats is written in every
  level of detail the scripts give a distance (`GeometryTemplate.setLodDistance
  <level> <metres>`), or in all of them where they give none
  (`legacykinds.py`); the others in their finest. Its colour maps come from the
  `.rs` shader file beside it.
- **Trees**: drawn as a cone over a trunk, the size of the tree's own
  bounding box.
- **Terrain**: the 16-bit heightmap the terrain geometry names, scaled by
  the level's `yScale` and laid over its `worldSize`
  (`tools/probe_refractor1_ground.py` checks the layout against the placed
  objects).

**Battlefield 2 and 2142** keep their content in zip archives the mod's
`ServerArchives.con`/`ClientArchives.con` mount, each level in its own
`server.zip` and `client.zip` (`refractor2.py`).

- **What is placed**: the level's `StaticObjects.con` and
  `Overgrowth/OvergrowthCollision.con` (the trees that have collision), run as
  above; a template's script is found by its name under
  `objects/`.
- **Meshes**: the static and bundled mesh files (`staticmesh.py`), with the
  colour map their materials name: a mesh that repeats in every level of detail
  it has (`legacykinds.py`), the others in their finest. The files say no
  distances for scenery (2142's scripts do for vehicles), so 3DHeat goes by the
  size on the screen.
- **Terrain**: the 3 x 3 cluster of heightmaps the level's `Heightdata.con`
  sets up (the primary one under the play area, the secondary ones round it), coloured by the
  level's colour map tiles (`tools/probe_refractor2_ground.py` checks the
  layout against the spawn points and the placed objects).

## What is left out

- Vehicles, soldiers, effects, sound, game modes' objects and logic.
- Grass, and the leaves of trees in Battlefield 1942 and Vietnam (cones stand
  in for them).
- Destroyed states of buildings.

## Untested: Battlefield Heroes

A Battlefield Heroes client folder is read as Battlefield 2 is (its levels to
`battlefield-heroes`), but has not been tried on the game's own files, so
`levels` and `level` print `untested - needs the game installed` beside it.

This tool is not affiliated with EA or DICE; trademarks belong to their owners.
