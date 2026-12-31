# Changelog

## 0.17.0

- **The older Battlefields draw their scenery the way the games do.** Battlefield V, 4, 3, 1, 2142, 2, 1942,
  Vietnam and Bad Company 2 come with several versions of most objects, coarser ones for the distance. 3DHeat now
  uses those instead of simplified ones of its own, and changes from one to the next where the game does.
- **The older Battlefields have their real ground.** Battlefield V, 4, 3 and 1 show their grass, snow, sand, fields,
  roads and tracks where the game has them, Bad Company 2 its roads, fields, rivers and lakes, Battlefield 1942 and
  Vietnam the game's own ground pictures. Before, much of it was one pale colour, and on some maps black or neon.
- **It tells you when a ground looks wrong.** After each map the program looks at the colours of the ground and warns if
  it is black, white or in false colours.
- **Extract your maps again to get this.** The program offers it by itself.
- **Coming from 0.12.0 or older:** updating inside the old program does not work on Windows. Close it, click the
  file that ends in `windows-x64.zip` under **Assets** on this page, unpack it into a new folder and start it from
  there. Your settings stay. You do this only once: after that, updates install themselves. If you use the 3DHeat
  app, it updates its tools for you.

### Details

- A mesh placed often, or one with coarser levels of its own, is written once in each of the game's own levels of
  detail with its copies as placements (`legacykinds`), as Battlefield 6's are since 0.15.0; what stands once in one
  shape is still melted and gets the simplified steps. `level --no-lod-steps` melts everything as before.
- How far each level is drawn is the game's: from the lod group the mesh names in Battlefield V, 4, 3 and 1 (most name
  one that only a shared superbundle holds, read once), from its lod settings in Bad Company 2, from the scripts'
  `setLodDistance` in Battlefield 1942 and Vietnam. A level that is switched off, has no distance beside others that
  do, or starts kilometres away is left out. Battlefield 2, 2142 and Heroes say no distances for scenery: 3DHeat goes
  by the size on the screen.
- Battlefield 1942 and Vietnam: every level of a StandardMesh file is read, not the first alone.
- Battlefield 1: the far levels of its houses, drawn by a graph of their own, are drawn in the near ones' colour maps.
- Battlefield 3, 4, 1 and V: the ground is mixed from its surface layers by their painted masks (`legacymasks`), each
  layer in the mean colour of the maps its shader graph samples (`shaderdb`, `legacyground`), under the game's colour
  map where the level has one, with the terrain's roads and marks laid on it (`legacydecals`). A layer's map that keeps
  something else in its channels gives its lightness, in the colour of what it is named for. Battlefield 4's colour
  map is read (BC1, a tint over the layers); it was taken for a black one.
  Some levels' maps of the other three are such tints too (`ground_map`): of Battlefield 3 those of the later packs, whose
  ground was plain grey.
- Battlefield V: mud under a snow's relief map is drawn as the snowfield it is (Fjell 652's play area was brown).
- The fine ground of the play area and the coarse ground round it close: a row of black teeth ran along one side.
- What lies where the other levels keep the ground's colours is not taken for colours when it is black or a map of
  paints, a channel each (`is_ground_colour`).
- Bad Company 2: the terrain's material map gives each spot its surface, and the water surfaces are read
  (`frostbite15`). The sea bed has one colour in and round
  the play area, and the terrain's pieces meet: strips 8 m wide were missing between them.
- Battlefield 1942 and Vietnam: a level of detail that is far off the finest one's shape comes in later than the
  scripts say (`legacykinds.seen_alike`): they go for small screens and fog, and from above a town was made of houses
  with fallen-in roofs.
- The last check of an extraction (`groundcheck`, all Battlefields) reads the ground's colours out of the written file at
  40,000 points: the share that is black, white or of a map of paints, the mean colour, and whether it is all one colour.
- Battlefield 1942 and Vietnam: the terrain's picture is put together from its tiles (`refractor1.ground_picture`).
- Levels of these games extracted before are outdated.

## 0.15.0

- **Battlefield 6 buildings have their real walls.** Many were boxes in one flat colour. Leaves and bushes are cut
  out properly too.
- **Battlefield V houses have their real walls, and the ground in Battlefield 4 and Bad Company 2 has its colours.**
  The ground was white.
- **No more giant walls around the map.** Painted backdrops and scenery far outside the play area are left out.
- **Very large maps work.** They ran out of memory or failed at the end. Maps also stay smooth from far away.
- **Extract your maps again to get all this.** The program offers it by itself.
- **Coming from 0.12.0 or older:** updating inside the old program does not work on Windows. Close it, click the
  file that ends in `windows-x64.zip` under **Assets** on this page, unpack it into a new folder and start it from
  there. Your settings stay. You do this only once: after that, updates install themselves. If you use the 3DHeat
  app, it updates its tools for you.

### Details

- Battlefield 6: a mesh placed often, or one with coarser levels of its own, is written once in each of the game's own
  levels of detail with its copies as placements, instead of melted into the level copy by copy (3DHeat-GameFiles
  1.8.1 `placedkinds`). How far each level is drawn is the game's too, from the lod group the mesh refers to
  (`frostbitelevel.lod_groups`); a tree ends in the three crossed pictures the game draws it as from afar. Object
  variations, tints, facades, overlays and destructible meshes are as before; what stands once and has one shape is
  still melted and gets the simplified steps of 0.14.0. A level holds more detail in less: a mesh costs its triangles
  once, however many copies stand there. `level --no-lod-steps` writes one melted mesh as before; so do
  `--clamped-uvs` and `--by-mesh`.
- Battlefield 6: leaves and bushes are cut out by the opacity map beside their colour map (`..._a` beside `..._cu`),
  not by the colour map's own alpha, which there says leaf or wood: trees were ragged sheets, some with no cut at all.
- Battlefield 6 levels extracted before are outdated (`BF6_LEVELS_OUTPUT_VERSION`).
- Everything since 0.12.0 is in this version too; the changes of 0.13.0 to 0.14.1 are listed in `CHANGELOG.md`.

## 0.14.1 (unreleased)

- A very large level no longer runs out of memory while it is built. The test level (a whole city, the one its
  portal levels are cut from) took more than 24 GB and was stopped. Now:
  - decal batches that use the same maps share one array, and the maps stay bytes until they are drawn;
  - a level's triangle indices are kept as u32, as the file stores them, not int64;
  - a level is fitted to 1.5 GiB of geometry (was 3.5 GiB). The levels checked all stay under 1.4 GB, so only
    the largest steps to coarser levels of detail.
  Same pictures and same files for every other level.
- A check for new maps reads a game's item lists and hashes its big archives again only when the game or the tool changed,
  and no longer holds the PC up while it runs.

## 0.14.0 (unreleased)

- Detail steps: every level written (all games) has its structures cut into cells of the map, each a placed kind
  whose finest shape is the level exactly as before and whose coarser shapes (about 1/4, 1/16, 1/64 of the
  triangles) are drawn with distance (3DHeat-GameFiles 1.7.0 `lod-steps`). 3DHeat's Level detail now has real
  steps: Full is the level as before, triangle for triangle; Auto draws far cells coarser; Simplified the coarsest.
  `level --no-lod-steps` keeps one mesh. Levels written before keep working (not outdated);
  `python -m heat3d_gamefiles lod-steps <level.glb>` gives them steps.

## 0.13.4 (unreleased)

- Battlefield 6: palette buildings are coloured as the game's shader colours them, in every layout of facade and
  roof arrays, not only the five-slice facades of 0.13.2. The pixel shader all these blocks share was read: a
  wall's first vertex byte picks a palette column and through it the facade slice (a one-slice array, an atlas of
  windows and wall strips, is its slice 0); a facade texel's alpha picks one of two surfaces, each coloured from
  the palette at the column plus the block's shift, in a band chosen by the vertex's index byte (usage 0x33) and
  shaded by the texel; the third byte weathers walls and roofs and darkens a wall's top, carried in the vertex tint.
  The block's sixteen parameters are read by their name hashes (`frostbitefacade`). Rural houses, suburbs and
  town blocks whose arrays the earlier rule refused were flat palette colours; their building surface drawn flat
  through the palette went from up to 30% of a level's to none. Blocks without these parameters keep the 0.13.2
  rule.
- Battlefield V: house shells are drawn from their texture arrays (`legacyhouse`). Each house shader graph draws
  the level's `ta_<region>_house<part>_01_cs` and `_n` arrays of the part its preset is named for (exterior,
  interior, roof, LOD), as the graphs' records in the level's shader database show; the material's vector arrays
  (`_ExteriorSlice`, `_ExteriorTilebreakerSlice`, `_ExteriorTint1`, `_ExteriorTint2`, now read) give each entry's
  slice and tints, and each triangle's entry is its first vertex's index byte. A slice is drawn as twice its colour
  times its tints mixed by the normal array's blue channel, as the pixel shaders do. 2D array textures of
  Battlefield V are read (`texture_array`; the header's slice count). LOD slices of 100 and more stay flat.
- Battlefield 6 and Battlefield V levels extracted before are outdated (`BF6_LEVELS_OUTPUT_VERSION`,
  `BFV_LEVELS_OUTPUT_VERSION`).

## 0.13.3 (unreleased)

- Battlefield 6: a level whose detail budget would make a .glb over 4 GiB (the format's limit; one level came to
  100 million triangles) is fitted to about 3.5 GiB: before its geometry is read, its placed meshes' bytes are
  estimated from their levels of detail, and the meshes costing most step to coarser levels (if even the coarsest
  do not fit, the smallest copies are left out), and the log says by how much. The file is checked again before
  writing; a level still too large is extracted once more with less detail rather than failing.
  It used to fail with "'I' format requires 0 <= number <= 4294967295".

## 0.13.2 (unreleased)

- Battlefield 6: the backdrop buildings drawn through a palette are no longer flat-coloured boxes. Their blocks name
  the palette and two texture arrays, facades and roofs; each wall's vertices pick a palette column (and through it
  a facade slice), each facade texel's alpha one of six surfaces (plaster, trim, glass, frames ...), whose colour is
  the column's swatch in that surface's row, shaded by the texel's detail channel. One image is baked per column
  used and one per roof slice, drawn through the meshes' own tiling coordinates. Roofs are drawn in their array's
  grey; the swatch they name (a black-to-white ramp, picked per roof) only varies their brightness, so no roof is
  black any more. 2D array textures are read (`decode_texture_array`; the header's slice count).
- Battlefield 6: a block's tint on a grey map is carried in the vertices (`COLOR_0`, the material flagged
  `extras.tintByVertexColor`) instead of baked into a copy of the map for every tint: one image per map. Tints
  brighter than the map (up to 2) use one brightened copy per map, by the largest such tint in the level, with the
  rest of each tint in the vertices. Parts are named `... (tinted)` and `... (tinted bright)`.
- Battlefield 6 levels extracted before are outdated (`BF6_LEVELS_OUTPUT_VERSION`).

## 0.13.1 (unreleased)

- Bad Company 2: the ground is drawn through a texture (with `--textures`, which the standalone program now passes):
  each heightfield's slope tint baked into a colour map, the flat ground in the median colour of the level's
  terrain layers, rather than by vertex colours alone, which the viewer drew white. The game's `ITexture`
  resources are read (`read_itexture`, `decode_itexture`: BC1, BC2, BC3, BGRA and grey). The placed meshes keep
  their flat colours: their colour maps are named only in the level's compiled shaders, which are not read.
- Bad Company 2 levels extracted before are outdated (`BC2_OUTPUT_VERSION`).

## 0.13.0

- An extract that writes an empty or broken .glb (or any other empty file) is no longer recorded as
  installed: the map fails with "<file>: empty or broken glTF, not installed", and the status shows such a
  file already in the levels folder as `changed`, so the program offers to extract it again.
- Levels of Battlefield 6, V, 4 and 1 lose the walls round their play area: pictures on cards (skyline planes,
  matte paintings, smoke plumes, billboards) are left out by name or by shape (triangles averaging over 20,000 m²,
  mostly upright), where they stood as flat walls hundreds of metres high; so are a terrain backdrop's upright
  skirts, and everything more than 2 km beyond the play area and the heightfield (distant backdrops of 37 to 210 km,
  copies standing 15 km out), so a level's bounds are its play area's, not tens of kilometres.
- Battlefield 4, 1 and V: backdrop terrain (distant ground and mountains) is `ground:terrain backdrop`, with the
  colour map beside its mesh where its material names none (its shader graph keeps it); without one, in the
  ground's colour. Backdrop terrain maps are read up to 2,048 pixels a side (Battlefield 6 too).
- Battlefield 4's terrain, which keeps no colour map, is drawn through a texture of its slope tint, the flat ground
  in the middle colour of the terrain's surface maps, rather than by vertex colours alone (drawn white by the viewer).
- Levels extracted before are outdated (`LEVELS_OUTPUT_VERSION`).
- Shrunk textures keep their colour where alpha is 0 or low (DDS textures, model pack pictures, resized maps):
  each channel is resized on its own (Pillow weights an RGBA picture's colour by its alpha, which darkened
  textures that keep spec in their alpha).

## 0.12.0

- `models` writes the soldiers of Battlefield 6 (every operator), Battlefield 4 (US, RU, CN by class) and Battlefield 1
  (every army by class) beside the vehicles, `models --soldiers` only them: body, head, headgear, vest and pack with
  the game's colours and camouflage, a weapon of the class in the hands, posed as the game holds it, simulated cloth
  (Battlefield 1's greatcoats, capes, scarves) hung with the clothes next to it, three levels of
  detail and a `rig`, so the viewer makes them walk, crouch, lie and aim. `catalog` lists them (kind `man`).
  Battlefield 6's operators without a face mesh of their own wear the one their level's table names; eyes have
  their iris.
  Readers: the animation banks and skeletons (`frostbitepose.py`, `legacyanim.py`), the characters
  (`frostbitepeople.py`, `legacypeople.py`).
- The app's "Vehicle models" are "Vehicle and soldier models"; a pack or catalogue from before is outdated, and the
  normal extract adds the soldiers.
- `check-new` (the look for new content while you play or work) no longer holds itself to 32 MB of memory: it spent
  most of its time fetching its own pages again. It runs at idle priority with low disk priority instead.
- The items an install holds (vehicles, weapons) are read again only when the game's build, its files or this tool
  changed: a look that finds nothing new takes well under a second instead of twelve.

## 0.11.0

- Battlefield V levels (`levels --game`, `level <name>|all --game`): its install keeps no table per level, so the
  bundle manifest `Data/layout.toc` names is read (`manifest.py`): every file of the install, every bundle by the hash
  of its name, the shared chunks. A level's bundles are its superbundle's and those of the sub-levels its
  partitions name. Partitions, meshes, terrain (with its colour map) and textures as Battlefield 1's; the multiplayer
  levels and Firestorm's are listed, the weekly and faction-swap copies are not.
- Battlefield 1942 (with its expansions) and Battlefield Vietnam levels (`refractor1.py`): the `.rfa` archives
  (LZO1X segments, `rfa.py`), the levels' and objects' scripts run (`refractorcon.py`), the StandardMesh files with
  their colour maps, the heightmap and the sea; trees as cones the size of the tree.
  `tools/probe_refractor1_ground.py` checks the terrain's layout against the placed objects.
- Battlefield 2 and Battlefield 2142 levels (`refractor2.py`, `staticmesh.py`): the zip archives the mod mounts, the
  static and bundled meshes with their colour maps, the 3 x 3 cluster of heightmaps with the level's colour map, the
  sea. `tools/probe_refractor2_ground.py` checks the terrain against the spawns and the placed objects.
- Battlefield Heroes is read as Battlefield 2 is, untested.
- The app finds Battlefield V (as it finds 4 and 1) and Battlefield 2142, 2, Vietnam and 1942 where their installers
  put them, and extracts their levels with their colour maps (levels only: no catalogue or vehicle models for them).
- Battlefield: Bad Company 2 levels (`frostbite15.py`), checked on the game's files: the `Dist/win32/levels` and
  newer `Package/levels` folders (the Bad Company 1 maps, Vietnam and the later game modes included), what a level's
  `.fbrb` archives list but leave to the `*_common` folders or its map's base level, the binary DBX partitions
  (object references, blueprints, object sets, model groups paired with their Havok partition's transforms),
  MeshData with half-float positions and shared vertex ranges, and the heightfields of the level's terrain. The 61
  multiplayer levels are listed in the game's own spelling; flat colours, no textures or water.
  `tools/probe_bc2_ground.py` checks the placed objects against the terrain. The app finds the game and extracts it.
- Battlefield Hardline and Battlefield 2042 in `levels` and `level`, untested (written from public format notes;
  the tool prints `untested - needs the game installed`): Hardline on Battlefield 4's readers, 2042 on Battlefield
  6's. `games.describe_install` names the game in a folder, its level folder and whether it is untested.
- Battlefield 3 levels, checked against the game's own files: its XOR-obfuscated tables, its expansion levels' bundles
  stored whole in the `.sb` in a form of their own (`read_flat_bundle`), the chunks the tables beside the levels list
  outside any bundle (`any_chunk`), payloads stored with no block header, its MeshSet layout and meshes with their
  buffers in the resource itself (`legacymesh.LAYOUTS["bf3"]`, `INLINE_ALIGN`), static model group copies from the collision's extended mesh shape (`legacyhavok`), the height pages in the
  streaming tree itself and the BC1 colour map after the layer masks (`legacyterrain.inline_pages`,
  `read_colormap`), its texture header and formats, and material variations stored as objects (`legacytexture`).
  `tools/probe_legacy_ground.py` checks the placed meshes against the terrain (bases on the ground, collision copies
  turned the right way).
- The signed table magics: `00 D1 CE 03` is Battlefield 4's signed form with an empty key (read in the clear, as
  `legacy` always did); `00 D1 CE 00` is the obfuscated one.

## 0.10.1

- The app's `extract` says when an id names no map or content instead of only "nothing to extract" (map ids
  already match in any case since 0.10.0). Outputs unchanged (no new extract needed).

## 0.10.0

- Vehicles carry their camouflage as the game paints it (`models`): Battlefield 4 lays the pattern (`gameplay/camo/*`,
  read from the weapons superbundle) by the first texture coordinates and the colour map by the second, so the
  pattern - black the background colour, red, green and blue the three camouflage colours, at the material's tiling -
  is baked into the colour map through each triangle. Battlefield 1 does the same with the shader's
  `CamoPatternTexture` and its colours, and its `Index` shader (the paint schemes of the aircraft) paints each part by
  the paint index its vertices carry, plain or with one of two camouflage sets. The paint mask says where.
- Normal and roughness/metal maps on the full level: `normalTexture` (tangent space, green up, the two-channel maps
  rebuilt) and `metallicRoughnessTexture` (green roughness = 1 - gloss or smoothness, blue metal), at most 512 pixels
  and about 2 MB a unit; the coarse and far levels carry none. Battlefield 4's normal maps lie on the first texture
  coordinates and are baked onto the colour map's second ones, turned with each triangle.
- Faction and climate looks as glTF material variants (`KHR_materials_variants`, the default first and drawn by any
  reader): Battlefield 6's `PAX` look next to the `NATO` default, Battlefield 1's desert colouring (`env` `desert`)
  the game puts on a vehicle on desert maps, and Battlefield 4's vehicles each faction has as its own copy (`US`,
  `RU`, `CN` by the bundle). Each variant names its `faction`/`team`, `env` and `source`; `model-pack.json` lists
  them per unit (`variants`). Unlock and paid skins are left out.
- The unit files are version 3; packs written before are rewritten by the next `models`.
- The app's `status` calls a vehicle pack of an older unit file version outdated (its own output version, 0.10.0,
  beside the levels'), so the normal extract rewrites it; map ids are taken in any case (`MP_Alps` is `mp_alps`),
  in `extract <ids>` and in the record of what is extracted.

## 0.9.0

- Vehicles look as in the game (`models`): every surface carries its material - the game's colour map (embedded
  JPEG, PNG where its alpha cuts the surface out: nets, grilles, as MASK), glass transparent (BLEND), lamps in their
  colour, and each material's colour as a vertex colour. One primitive per material in each part; images shared by
  the three levels of detail, at most 1,024 pixels and about 3 MB a unit. Battlefield 6: the colour map the
  vehicles table's shader blocks name, with the block's tint. Battlefield 4: the bundle's variation database's
  `Diffuse`, laid on by the second texture coordinates where the material is camouflaged; Battlefield 1: the
  shader preset's `CS_Texture`. Battlefield 4 and 1 paint the grey maps in the shader: the paint mask's third
  channel says where, the base and camouflage colours what; the paint is baked in as their average (the camouflage
  pattern itself is not laid on). `--no-textures` writes shapes only. The unit files are version 2; packs written
  before are rewritten by the next `models`.
- Battlefield 4 and 1 levels with `--textures`: each placed mesh's colour map (`<kind> t_<texture>` parts), and in
  Battlefield 1 the ground carries the game's colour map as one texture; its coarse pages are stretched smoothly
  rather than repeated texel by texel.
- Battlefield 6 levels: a glow map (`_e`) is never taken for a surface's colour (a bus drew black).
- The app extracts Battlefield 4 and 1 levels with their colour maps; levels and vehicles of those two games written
  before 0.9.0 show as outdated (Battlefield 6 levels do not).
- A mesh section's material index is read in Battlefield 4 and 1 meshes.

## 0.8.1

- A lighter far level (`models`): the game's coarsest level after the coarse one with 600 to 8,000 triangles over
  the whole vehicle; where the game has none, its smallest level above 8,000 (else the coarse one) simplified part by
  part to about 8,000 triangles, never below 600, the turret, gun and rotor kept as parts. Simplification keeps
  small separate pieces (struts, wires) whole and shares the cut among the larger ones. The full level (the
  finest, whole) and the coarse level (the game's next) are unchanged.
- `fast-simplification` is a dependency (it was used, not declared).

## 0.8.0

- Vehicle models at the game's own detail (`models`): the full level is the vehicle's finest mesh level whole (about
  24,000-80,000 triangles, was cut to 14,000-16,000), the coarse and far levels are the game's own next levels (the far
  one: the first after the coarse one with at least 600 triangles); a level is simplified only where the game files
  have none. A part over 65,000 vertices is split in pieces (`hull`, `hull.2`, ...). Each level names the game level it
  comes from (`sourceLod`, `simplified`; `sourceLods` in `model-pack.json`).
- Nothing visible is left out any more: glass, lamps, markings and soot (a marking fills its own cut-out in the hull),
  Battlefield 4 and 1 tracks (skinned, posed as built around the wheels), antennas and stowage, and parts shown
  through a seat's view filter (a helicopter's chin gun). Left out: interiors and cockpits behind the canopy,
  damaged-state copies, shadow and water helpers, a rotor's blur disc, light beams, and unlocked kits and picked
  loadouts (Battlefield 1's packages); composite parts no component places are no longer drawn at the vehicle's origin.
- A rotor spins in the viewer (`spin`, `axis`, `diameter` beside its pivot).
- A level of a Battlefield 4 or 1 mesh whose buffers are not in the install is skipped (the next level stands in).
## 0.7.0

- The catalogue (`catalog`, `<game>/catalog.json`) lists the soldiers' weapons and gadgets beside the vehicles:
  Battlefield 4 and 1 from their weapon blueprints (class, the kill feed's name), Battlefield 6 from its weapon and
  gadget folders (launchers, grenades, explosives, tools, drones, armour ...). Items for AI, the campaign and
  cosmetics are left out.
- New content after a game update: the catalogue and the vehicle models are content entries of their own
  (`catalog`, `models`, made from the vehicle, weapon and character tables; `extract --content` /
  `extract content:<id>`), and the install's item ids by kind (vehicle, weapon, gadget) are compared with the
  extracted catalogue.
- A Battlefield 6 level extracted before under another name (`capstone_textured_ground_nav.glb` for `mp_capstone`)
  is found as extracted; a level with only its layouts (no .glb) is new, not outdated. Lobbies are not listed as maps.
- Battlefield 6 levels from the window or `extract` come with their colour maps, the terrain decals baked into the
  ground and the walkable surfaces. A level extracted for the first time keeps layouts written before.
- Maps extracted before the extract record existed are adopted when they are newer than their game files, or
  judged by their times; a game file rewritten within the same second as its record is compared by its content.

## 0.6.0

- `plugin.json`: the manifest 3DHeat's Games page reads to know what this tool does, which games it is
  for and how to call it. The release archive carries it and the tool's icon (`icon-64.png`) beside the
  program.
- The shared app (3DHeat extractor kit) with new-content detection: `status --json` reports content
  entries and the install's new items beside the maps, and `check-new [--json] [--auto-extract]` is the
  unattended check that skips the game while it runs or updates and extracts only what is new (never
  replaces files).
- Outputs made before the extract record (`.heat3d-extract.json`) existed are no longer all called
  outdated: when every output is newer than the game files it was made from it counts as current
  (`"untracked": true` in `status --json`), otherwise outdated.

## 0.5.0

- Its own icon: the 3DHeat cube with a text badge for its game (letters in 3DHeat's colours), as the
  program, window, taskbar and docs icon.
- A new window: the 3DHeat look in dark and light (follows the system, switchable), the logo and
  icon, sharp at any display scaling. Four steps: find the game (each requirement with its fix),
  choose (maps ticked when there is something to do, filters, search; jobs with their fields
  inline), work (progress, time left, cancel), done (open in 3DHeat, open the output folder, and
  for a failure what went wrong and what to do, copy details, report a problem).
- No console window on Windows: the program is a window program. From a terminal it still prints
  as before; `heat3d-battlefield-cli.cmd` beside it waits for it in a terminal and passes its exit code.
- The update offer in the same look: Update now / Later / Skip this version, and "Update
  automatically" from the dialog.
- CI draws every page and dialog of the window (on Linux under a virtual display) and checks the
  Windows build is a window program.

## 0.4.0

- A standalone program for Windows (no Python needed), built by CI with a `SHA256SUMS` file. Without arguments
  it opens a window: what is found and what is missing (Battlefield 6, 4 and 1 installs, the Oodle library from
  your own Battlefield 6 install, disk space), the levels folder, each game's levels as new / changed by a game
  update / extracted by an older version / up to date, and extraction of the picked ones one at a time into
  `<levels>/battlefield-6/`, `battlefield-4/` and `battlefield-1/` (the level and its layouts), and updates.
- Each extracted level is recorded in `<levels>/<game>/.heat3d-extract.json` (extractor version, game build,
  size and SHA-256 of its tables), so levels a game update adds or changes are found and only those extracted:
  `status --json`, `extract [--game bf6|bf4|bf1] --new` / `--changed` / `--outdated` / `<level>...`,
  `--progress-json`.
- Updates ask first (update now / later / skip this version) unless automatic updates were chosen
  (`--auto-update`, the window's checkbox, or `HEAT3D_AUTO_UPDATE=1`).
- The standalone program looks for each game by its own folder name in every Steam library and launcher folder,
  so Battlefield 6, 4 and 1 installed side by side are each found.

## 0.3.1

- `models`: Battlefield 4 and 1 vehicles carry their hit regions under a `dm` node: the surface of each
  moving part (hull, turret, gun, rotor) facing each of the blueprint's direction zones (front, rear, left,
  right, top; `<part>_<zone>`, with the zone's health, shield and angle settings), and each destructible
  piece of the model (`piece<index>`, with its health and material).

## 0.3.0

- `layouts` reads Battlefield 6 too: each mode's capture points (lettered,
  with their capture areas), HQs, combat area, Rush's M-COMs, the soldiers'
  spawn points and the vehicle spawners, from the user's own install.
- Every spawn names the capture point or HQ that owns it (`baseId`) and how
  that is known (`baseSource`: the game's links, a Battlefield 1 channel, the
  capture point's prefab, or only the nearest flag), and when it can be used
  (`rule`: `flag`, `hq`, `stage`, `team`, `free`). Capture points and HQs get
  an `id`.
- Vehicle spawns whose vehicle is given from outside (most of Battlefield 4's
  and 1's) are read, with the spawner's class and a vehicle kind; a vehicle's
  seat and alternative spawn points are folded into the vehicle.
- Spawns at the level's origin (a prefab's spare), sub-levels set up for no
  mode, and shared spawns only other modes use are left out and counted
  (`spawnsDropped`). Battlefield 1's flags and HQs own their spawns through
  their channels; Breakthrough's sector channels give stages.
- `catalog`: the vehicles of every Battlefield 6, 4 and 1 installed as `<game>/catalog.json` (name, class, side,
  the real vehicle each stands for), for the viewer's names and order.
- `models`: the same vehicles' models as a local model pack (`model-packs/<game>/`, a `.glb` per vehicle at three
  levels of detail; hull, running gear, turret, gun and rotor as the viewer moves them), drawn by the viewer in
  place of its figures.

## 0.2.1

- Battlefield 4 and Battlefield 1: `layouts <level>|all --game <folder>` writes
  what each game mode of a level is played over as `<Level>.layouts.json`
  beside the level: capture points and headquarters (letter, name, radius or
  polygon), the mode's objectives (M-COMs, telegraphs, bomb targets...), each
  team's combat area, and the soldier and vehicle spawns with the capture point
  that owns them; Rush and Breakthrough by stage. The 3DHeat viewer draws the
  layout of the data's mode on the level.

## 0.2.0

- Battlefield 4 and Battlefield 1: `levels --game <folder>` lists their
  multiplayer levels and `level <level>` (or `all`) writes each as
  `<Level>.glb` - terrain (coloured by the game's colour map in Battlefield 1),
  every placed mesh in flat colours by kind, decimated to a triangle budget.
  New readers for the older superbundle form, its self-describing partitions,
  patched payloads, the meshes and terrain of both games, and the static
  model groups' copies from their collision. Part names end in
  ` @battlefield-4/<Level>` so the viewer can match a level to tables on it.
- `--game` is another name for `--install`; `HEAT3D_BATTLEFIELD_GAME` gives
  the folder when neither is given.
- Installs with one line and no Git: `pip install` of the release's zip, which
  brings GameFiles from its own release zip. A pip install knows its version
  and updates itself with pip when a newer release is out.
- README: a quick start for new users.

## 0.1.0

- First version, moved out of 3DHeat GameFiles with its history (GameFiles'
  `levels`, `level` and the Frostbite part of `identify` now run this tool):
  a whole Battlefield 6 level from your own install as a 3DHeat level - the
  terrain heightfield and backdrop, every mesh the static model groups place
  and the objects placed one by one, on request the colour maps, the terrain
  decals baked into the ground and the soldiers' navigation mesh. The same
  options and defaults as in GameFiles.
- The game is also found in the EA app's, Origin's and the Epic Games
  launcher's default folders, not only in Steam libraries.
- `identify <file>`: a Frostbite table of contents described, exit 2 and
  `not a Battlefield file` for anything else.
- A missing Oodle library is one message and exit 2 rather than a traceback.

## Docs

Where each feature is documented
([holdi601.github.io/3DHeat-Ext-Battlefield](https://holdi601.github.io/3DHeat-Ext-Battlefield/)):

| Feature | Page |
|---|---|
| Installing, GameFiles, a first run | [Before you start](docs/before-you-start.md) |
| Listing levels and exporting one (`levels`, `level` and every option), where the game is found, sizes, parts | [Battlefield 6 levels](docs/level-battlefield.md) |
| Battlefield 4 and Battlefield 1 levels | [Battlefield 4 and Battlefield 1 levels](docs/level-battlefield-older.md) |
| Game-mode layouts (`layouts`) | [Game-mode layouts](docs/layouts.md) |
| `identify` | [Identifying a file](docs/identify.md) |
| How the tables, bundles, meshes, terrain, textures and navigation mesh are read and checked | [Frostbite](docs/reader-frostbite.md) |
| EA's game, Oodle, the format sources | [Terms and licence](docs/terms.md) |
| Every option and part name, generated | [Command reference](docs/cli-reference.md) |
| Release checklist for the docs | [Maintaining these docs](docs/maintaining.md) |
