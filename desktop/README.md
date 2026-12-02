# WorldForge Desktop

The full-detail version of the WorldForge editor. It reads **your own copy of A Township Tale**, so nothing from the game is downloaded or shared.

- The ground at the game's own resolution (1 m), getting coarser with distance so it stays fast.
- The world's buildings, trees, rocks and cliffs with their real textures, switching between three detail levels as you move closer.
- A 3D preview of anything before you place it.
- **Paint** the ground with the game's own ground layers (grass, dirt, rock and so on, read from your copy of the game), and see the ground in its real colours.
- **Expand the map** ("Expand map" above the view): add new land around the edge in 512 m tiles, starting flat at the height of the land next to it, with the old drop at the edge filled in. Shape and paint it like the rest.
- Maps save straight into the `maps` folder.
- **Dungeons** (the "Dungeons…" button, or open `/dungeon.html`): build shrine dungeons under the map. Draw rooms on a grid, stamp ready-made theme rooms for each shrine, open doorways, place game pieces and guardians, link floors with stairs, and see it in 3D from inside. Walls, floors and corners are the game's own ruins objects (the ruins floor slab, sliding wall block and crystal pillar), which the server spawns as they are so everyone sees them; or, if you pick them instead, copies of the world's map pieces stretched to fit (those need the client mod). Each dungeon sits 120 m below its shrine and is saved into the map file's `dungeons` section.
- **Buildings** (the "Buildings…" button, or open `/buildings.html`): take the game's buildings apart and build new ones from their pieces. Pick any building from your cache under "Game buildings" and it splits into the pieces the game's designers put together (each stone wall section, post, beam, plank and roof sheet), found by joining triangles that share corners. Click pieces (or Shift-drag an area, or "Select same shape") and keep them, one by one or as a single piece (a whole wall, or the whole building). Kept pieces go into "My pieces" (saved as `buildings/_library.wfpieces.json`), grouped by surface (sandstone, roof, planks, dark wood...). Then build: click a piece and click in the view to place it (it sits on the ground or on top of what's under it, snaps to the grid and lines its edges up with pieces nearby), R to turn, the handle to move or turn, Shift-drag to select several, arrows and PgUp/PgDn to nudge, Ctrl+D copy, Delete, Ctrl+Z/Y. Buildings save to `buildings/<name>.wfbuild.json`; "Export model" writes a .glb with the game's atlas texture coordinates.

If you can't get this running, the web version at https://treble66.github.io/world-forge/ does the same editing with a lighter view of the world.

## Windows

1. Install Python 3 from https://www.python.org/downloads/ (tick **Add python.exe to PATH**).
2. Put this `desktop` folder next to your game folder, so that `A Township Tale` and `desktop` sit side by side. (Or pass the game folder: `py build_cache.py "D:\Games\A Township Tale"`.)
3. Double-click **WorldForge.bat**.
   The first time, it installs UnityPy and reads your game files into `cache\`. That takes a while and uses a few GB of memory. After that it starts straight away.
4. Your browser opens the editor. Keep the black window open while you work; close it to stop WorldForge.

## Linux / SteamOS

```
./worldforge.sh "/path/to/A Township Tale"
```

## After a game update

Delete the `cache` folder (or run `py build_cache.py` again).

## Options

- `py build_cache.py --no-textures`: much quicker and lighter; scenery gets flat colours.
- `py serve.py --port 9000 --no-browser`
- `./worldforge.sh --find "player|avatar"` (or `py find_models.py --find=player`): searches all the game's files, not only the Resources prefabs, for models whose name matches, and exports each one to `cache/found/` with a list in `found.txt`. Skinned meshes are exported in their bind pose; by default only matches with a skinned mesh are kept (`--all` keeps all of them). `./worldforge.sh --bundle <file id>` writes every mesh and texture inside one game file (one that `found.txt` names) to `cache/found/<id>/`, for assets that are only meshes, such as the player's body types.
- `./worldforge.sh --dump "mould|mold"` (or `py dump_assets.py --find=mould`): dumps everything with a matching name, not only models: prefabs (as GLB, with their components and children as JSON), loose meshes, textures and sprites (PNG), and the settings inside scripts and ScriptableObjects (JSON), following what those settings point at. Script fields are read from the game's own DLLs with TypeTreeGeneratorAPI, which it installs on first use. Results go to `cache/dump/<search>/` and are zipped as `cache/dump_<search>.zip`.

## What's in the cache

- `terrain.bin`: the overworld ground, 4097 × 4097 heights, 1 m apart.
- `world/t_X_Z_lK.glb`: scenery for each 128 m tile at detail level K (0 = full, 1 = medium, 2 = far), standard glTF files.
- `scenery/index.json` + `scenery/types/*.glb`: every piece of the world (name, position, rotation, size) and each kind of piece once at full detail, for removing, moving and copying them.
- `prefabs/*.glb`: every placeable thing at full detail, used for the list pictures, the preview and placed objects.
- `tex/`: the textures they use.
- `terrain_material.txt`: what the ground's paint system (MegaSplat) uses.
- `ground/`: the ground's paint layers (`index.json`, a picture of each layer), `colors.png` (the ground's real colours, 1024 × 1024, first row = the south edge) and the raw textures the ground material uses. Older caches get this added once when you start WorldForge (or run `build_cache.py --ground-only`).
- `log.txt`: what happened; send it along if something looks wrong.

WorldForge only listens on your own computer (127.0.0.1). Fan-made, not affiliated with Alta.

## Dungeons in the map file

Each entry in `dungeons` keeps what the dungeon maker needs to reopen it (`floors`: squares, doorways and things) and what the mods build (`build`):

- `scenery`: copies of map pieces (`copyOf` names the piece to clone), with position, rotation and scale in game coordinates. `role` is floor, wall or pillar; ceilings are floors turned upside down.
- `objects`: game prefabs to spawn, as in the map's own `objects` list. Building pieces made of game objects are here too, with `role` (floor, wall, pillar, ceiling), a full `rot` quaternion and an even `scale`.
- `creatures`: guardians (`model` observer, roller or boss, plus `variant`), for the server mod to spawn once they have a brain.
- `links`: teleports. `enter` goes from the shrine on the surface (`y` null means on the ground) to the entry hall, `leave` goes back, `down`/`up` join stairs between floors.
- `blessings`: where the blessing altar is and which shrine's buff it gives.
- `shrine`: the surface spot, the teleporter prefab to put there, and the key item for tier II and III.

The guardian models in `app/guardians` are by guillaume.biju-duval (Sketchfab), CC-BY-4.0, restyled for the game. See `app/guardians/CREDITS.txt`.

## Ground paint in the map file

`terrain.paint` holds `layers` (the ground layers: `id`, `name`, `index` in the game's own list, `color`), `source` (`megasplat`, `alphamap` or `generic` when the cache had no layers) and `strokes` [{`layer`, `r`, `s`, `pts`}]. The grid is 2 m. Each dab with falloff f = (1 - (d/r)²)² adds a = s·f: a point already showing that layer gains a, any other layer loses a and is replaced once it drops below zero, and `clear` only takes away.

## Expanded land in the map file

`terrain.extend` = {`tile`: 512, `tiles`: [{`x`, `z`, `height`}]}. Tile (x, z) covers game x from -2048 + 512·x to -2048 + 512·(x + 1), the same for z; the game's own terrain is tiles 0-7. All heights form one 1 m grid: a point inside the game's terrain belongs to it, any other point to the tile it falls in, which starts flat at its `height`. Height strokes run over that whole grid (the smooth brush treats missing neighbours as the point itself). For the game, each tile is a 513 × 513 Unity terrain read from the grid, placed next to the original.

### Building files (`buildings/*.wfbuild.json`)
`{format: "worldforge-building", version: 1, name, parts: [...], items: [...]}`
- `parts`: `{id, name, mat, src, pieces, tris, size}`. `src` is the scenery file in `cache/scenery/types/` the piece came from and `pieces` the piece numbers in it. Pieces are numbered in the order their first triangle appears in that mesh, after joining triangles that share a corner (positions rounded to 1 mm), so the same game files always give the same numbers.
- `items`: `{id, part, p: [x, y, z] metres, r: [x, y, z] degrees (XYZ order), s: [x, y, z]}`. A part's own frame is centred on its pieces in x and z and sits on y = 0.
