---
title: Battlefield V, 4, 1 and 3 levels
---

# Battlefield V, Battlefield 4, Battlefield 1 and Battlefield 3 levels

`levels` and `level` also read Battlefield V, Battlefield 4, Battlefield 1 and
Battlefield 3.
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
  `$HEAT3D_LEVELS/battlefield-4/` (or `battlefield-1`, `battlefield-v`,
  `battlefield-3`) when that is set.
- `level all` writes every multiplayer level; `-o` is then a folder. With
  `--order FILE`, the names listed in the file (one a line; the last word of
  each line counts) go first, in that order.
- `--detail-budget N` caps the placed meshes' triangles (default 3,000,000).
- `--textures [PIXELS]` writes each placed mesh's colour map (at most PIXELS a
  side, 512 without a size) with its texture coordinates, alpha-tested where
  the map's alpha cuts the surface out (fences, foliage); and the ground
  carries its picture as one texture (up to 4,096 pixels, 1 to 2 m a pixel;
  see [The ground](#the-ground)). A map the level's bundles do not hold leaves
  its surface in the flat colour of its kind.

Expect 20 to 60 seconds and 100 to 130 MB a level (Battlefield V: 30 to 50
seconds and 130 to 170 MB; Battlefield 3: 5 to 35 seconds and 60 to 145 MB); a level whose meshes keep
their buffers in other parts of the install takes a couple of minutes more
the first time it needs them.

After each level the log says what the ground looks like: its mean colour and how much of it is black, white or in the
colours of a map of paints. `Warning: the ground looks wrong` means the reader took something else for the ground's
colours: please report that level. "One plain colour" means that no picture of the ground was found.

## What is in the file

| Part | What |
|---|---|
| `ground:terrain` | the heightfield: the play area at 1 to 3 m, the rest of the terrain square coarser; coloured by its layers, colour map and roads (see [The ground](#the-ground); with `--textures`: that picture as its texture; `ground:terrain outside the colour map` for any of it the picture does not cover), with `--textures` by the game's own ground pictures in Battlefield 1942 and Vietnam, by slope where a level's files say nothing about its ground |
| `ground:terrain backdrop` | the distant terrain, ground and mountains the level places round the map, with the colour map beside the mesh (named after it or its shader) where its material names none; without one, in the ground's colour |
| `structure:buildings`, `structure:props`, `structure:rocks`, `structure:trees`, `structure:infrastructure`, `water:water` | every mesh the level places, by what its asset path says it is, in flat colours; with `--textures`, one part per colour map, `<kind> t_<texture>` |

Every part name ends in ` @battlefield-4/<Level>`, ` @battlefield-1/<Level>`, ` @battlefield-v/<Level>` or
` @battlefield-3/<Level>`.

Left out: pictures on cards (skyline planes, matte paintings, smoke plumes: meshes so named, or whose triangles
average over 20,000 m² and mostly stand upright), the upright skirts of a backdrop terrain, and anything more than
2 km beyond the play area and the heightfield (distant backdrops, stray copies). The report counts each.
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
- **Meshes**: the MeshSet layout of each game (`legacymesh.py`). A mesh that is
  placed often, or that has coarser levels of its own, is written once in every
  level of detail the game has of it, with its copies as placements
  (`legacykinds.py`); the others are melted together, the costliest dropping to
  coarser levels of detail until the budget holds, and if even the coarsest do
  not fit, the smallest are left out.
- **How far a level of detail is drawn**: the mesh's asset names a
  `MeshLodGroup` whose `Lod1Distance` to `Lod6Distance` are the metres at which
  the second level and the ones after it start. Most meshes name the group
  `lodgroups/world`, which no level's own bundles hold: it is looked up in the
  shared superbundles, once a run. A distance of kilometres means never.
- **Battlefield 1's far houses** are drawn by a graph of their own (one plain
  brick tinted by a picture of the whole wall, which is not read); here they are
  drawn in the colour maps of the near ones.
- **Terrain**: the streaming tree's quadtree of height pages
  (`legacyterrain.py`); every page is checked against its neighbours and its
  parent before it is used.

### The ground

The game draws the ground of these four from surface layers (grass, mud, snow,
rock, asphalt ...), each with a painted mask that says where it lies and how
much. 3DHeat lays them over each other the same way, in one picture:

- **Which maps a layer has** is in the level's compiled shader database: the
  terrain has one shader for each mix of layers, named for them, and the
  database lists the maps each samples (`shaderdb.py`, `legacyground.py`). A
  layer is drawn in the mean colour of its colour maps. Where a map keeps
  something else in its channels, only its lightness is used, in the usual
  colour of what it is named for.
- **Where each layer lies** is in the terrain's streaming tree and its chunks
  (`legacymasks.py`). Every mask page's edge is checked against its
  neighbour's; when they do not fit, the masks are not used.
- **The colour map**, where a level has one, is the ground's colour in
  most levels of Battlefield 3, 1 and V, and a tint over the layers in
  Battlefield 4 and the others (told by how much of it is plain grey). Where it is unpainted, or holds paints instead of colours as it does
  in the play area of a few levels, the layers show.
- **Roads, tracks and marks** are triangles laid on the ground, each with a
  shader graph that names its maps (`legacydecals.py`).

Not exact: the shaders also tint and vary their layers by numbers of their
own, which are not read. A layer with no colour map (much of the snow and
the wide grass) gets the usual colour of what its other maps are named for,
and a cliff's layer, painted over whole mountains, is drawn on steep ground
only, from a slope of about 27 to 42 degrees on. From close by the ground is
smooth: the picture has one colour every metre or two, not the maps' grain.

Nothing is decrypted: none of these files is encrypted. The payloads of
Battlefield 4 and 1 are LZ4 blocks or stored as they are, Battlefield V's
ZStandard blocks, Battlefield 3's zlib blocks or stored as they are; no Oodle
library is needed.

**Battlefield V** keeps no table per level: `Data/layout.toc` names a bundle
manifest in one of the install's packages, which lists every file of the
install (package, blob, offset, size), every bundle by the hash of its name,
and the shared chunks (`manifest.py`). A level's superbundle is a bundle of
that name; its sub-levels' bundles are found by the names its partitions
carry. The bundles are binary (big-endian), their entries named by SHA-1 and
found through `cas.cat`. Partitions, meshes and terrain are read as
Battlefield 1's; a chunk list stores the first three fields of each GUID
big-endian, and a texture's header is four bytes longer.

**Battlefield V's houses** are drawn by shader graphs that keep their own
textures: each graph draws one pair of 2D texture arrays the level holds,
`ta_<region>_house<part>_01_cs` (colour) and `_n`, the part its preset is
named for (exterior, interior, roof, LOD), as the graphs' records in the
level's shader database show. The material gives vector arrays: per entry
a slice (`_ExteriorSlice`, and `_ExteriorTilebreakerSlice` where the overlay
texture's alpha is above 0.7) and two tints (`_ExteriorTint1`, `_2`); each
triangle's entry is its first vertex's index byte (usage `0x33`). With
`--textures` each entry is drawn as its slice times twice its tints, mixed
by the normal array's blue channel, in linear light (`legacyhouse.py`), one
part per slice and tint pair (`<kind> t_<array> slice <n> tints ...`).

**Battlefield 3** is read as Battlefield 4 is, with these differences:

- Its tables carry a key in their header and are XOR-decoded with it.
- Its partitions have a header of their own, and their objects are not
  padded to sixteen bytes.
- Its expansion levels keep their bundles whole in the `.sb`, in a form of
  their own: no block chain for a payload that does not shrink, every payload
  starting on sixteen bytes, chunk GUIDs with their first fields big-endian.
- Most mesh buffers and textures sit in the chunk tables beside the levels
  (`Chunks0.toc`, `Xp<n>Chunks.toc`), outside any bundle.
- Its MeshSet layout is its own, and a mesh's buffers may follow its header in
  the resource itself.
- Static model group copies stand in the collision's extended mesh shape, one
  record per copy.
- The terrain's height pages are mostly in the streaming tree itself, in a
  tree of its own before the quadtree of chunks; a level's colour map, where
  it has one, ends the chunks after the layer masks (BC1, 260 texels a page).
- Texture headers and format codes are its own; material variations are
  objects of their own.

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
- Battlefield V's houses: the overlay texture's light and dark over the
  slice, and a roof's wet and ash mask (its tint mix is taken as one half);
  a house's far LOD slices of 100 and more, which its shader remaps by
  constants of its own, stay in their kind's flat colour.
- Battlefield 3: meshes whose shader keeps its textures in the level's
  compiled shader database stay in their kind's flat colour (a third to a
  half of a level's sections are textured). Five levels (the four Close Quarters levels and MP_011)
  have no terrain resource; they are written without ground.

## Battlefield: Bad Company 2

`levels` and `level` also read Bad Company 2 from the folder given with
`--game` (the standalone program finds it in the EA, Origin and Steam
folders).

```bash
heat3d-battlefield-maps levels --game "<the Bad Company 2 folder>"
heat3d-battlefield-maps level MP_001 --game "<the Bad Company 2 folder>"
heat3d-battlefield-maps level all --game "<the Bad Company 2 folder>" -o levels/battlefield-bad-company-2
```

- `levels` lists the 61 multiplayer levels in the game's own spelling: each
  game mode of a map is its own level (`MP_001`, `MP_001SR`, `MP_001SDM`),
  with the Bad Company 1 maps (`BC1_Oasis_CQ`) and the Vietnam levels
  (`NAM_MP_002CQ`). The campaign's `SP_` levels are not listed; `level`
  still writes one by name.
- `level <name>` writes `<Level>.glb` to `battlefield-bad-company-2`: the
  terrain (the play area at 1 m, coarser rings round it) and every placed
  mesh, in flat colours by kind. With `--textures` (the standalone program
  passes it) the ground is a texture: the terrain's material map says which
  surface each spot has, and each surface is drawn in the mean colour of its
  maps, so roads, fields and river beds show; lakes and rivers have their
  water. The placed meshes' textures are not read: a mesh's colour maps are named
  only in the level's compiled shaders, and past the position a vertex's
  layout belongs to its shader, so texture coordinates cannot be found
  reliably.
- Meshes that repeat are written in the game's own levels of detail
  (`_lod0_data` to `_lod3_data`), drawn as far as the settings partition their
  asset names says: `LodDistance0` is where the first one ends;
  `Lod<n>Enabled` switches one off.
- Expect 10 to 40 seconds and 100 to 220 MB a level (4 to 7 million triangles).

How it is read (`frostbite15.py`): a level folder sits in
`Dist/win32/levels` and, for patches and the levels added later, in
`Package/levels`; the newer copy of a file wins. A level's archives list much
that they do not hold; that is read from the shared `*_common` folders or, for
a game mode added later, from its map's base level. The level's partition
(binary DBX) is followed through object references, blueprints and object
sets; model groups pair their copies with the transforms of their Havok
partition. Meshes are drawn from their `MeshData`, positions stored as half
floats. `tools/probe_bc2_ground.py` checks every level's placed objects
against its terrain.

## Untested: Hardline and 2042

`levels` and `level` also take these two games' folders with `--game`. Their
readers were written from public format notes and have not been run on the
games' own files yet, so `levels` and `level` print
`untested - needs the game installed` beside the game's name. Levels go to
`battlefield-hardline` and `battlefield-2042`.

- **Battlefield Hardline** is read as Battlefield 4 is, with Battlefield 4's
  mesh and texture layouts until checked.
- **Battlefield 2042** is read as Battlefield 6 is. The level types it looks
  for are Battlefield 6's, so placed meshes may not be found; the output says
  what was placed.

This tool is not affiliated with EA or DICE; trademarks belong to their owners.
