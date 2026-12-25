# WorldForge

A map editor for **A Township Tale** servers. Reshape the overworld, place objects and enemy spawners, and save a small map file that the WorldForge server mod loads.

**Open the editor:** https://treble66.github.io/World-forge/ (once GitHub Pages is turned on for this repository).

There's also **[WorldForge Desktop](desktop/)**: the full-detail version that reads your own game files (1 m ground, textured buildings and trees that sharpen as you get closer, 3D previews). This web version stays as the no-install backup.

## Using the editor

- **Raise, Lower, Flatten, Smooth**: drag on the map with the left mouse button. Right-drag moves the view, scroll zooms.
- **Moving around**: WASD or the arrow keys fly across the map, Q/E go down/up, hold Shift to go faster.
- **Objects**: pick a spawner, a creature or any spawnable thing on the left, then click the map. Drag a pin to move it; click it to turn, resize or set what a spawner spawns. You can also paste a [String Forge](https://treble66.github.io/string-forge/) spawn string to place that exact item.
- **Map pieces** (WorldForge Desktop): place copies of the world's own buildings, rocks and trees; click any piece of the world to remove it, move it or copy it. Removed pieces are listed under *Removed from the map* with a *Put back* button.
- **Modded** things are built in game by the Tales Untold mod: the enchanting station, teleport shrines, and 58 **structures** (ruins, a climbing tower, Hebios towers and halls, timber scaffolds and bridges, windmill, lighthouse, MRK machines). Search works on their names and kinds. They need Tales Untold 0.62.0 or newer on the server and for every player.
- **Show changes** tints raised ground orange and lowered ground blue. **Chunk grid** shows the game's 64 m chunks. **Buildings & trees** shows the world's own scenery as low-detail models.
- Placed things show as their real models (from String Forge), with a pin above them.
- **Save map file** gives you a `.wfmap.json` file. Your work is also kept in your browser until you press *Start over*.

Terrain edits are stored as brush strokes, so the mod repeats them on the game's full-detail ground (1 m apart; the editor preview is 4 m apart).

## Sharing a map

Put the map file somewhere players can download it, for example the `maps/` folder of a GitHub repository, and paste its *raw* link into **Where players download it** before saving. Players with the WorldForge mod download it automatically when they join your server.

## Map file format (`worldforge-map`, version 1)

```json
{
  "format": "worldforge-map", "version": 1, "name": "…", "url": "…",
  "terrain": { "base": "MasterTerrainData", "origin": [-2048, -2048], "size": 4096, "heightMax": 1000,
               "strokes": [ { "op": "raise", "r": 30, "s": 0.38, "k": 0.18, "t": 128.6, "pts": [[x, z], …] } ] },
  "objects": [ { "prefab": "…", "hash": 0, "pos": [x, y, z], "ground": true, "dy": 0, "yaw": 0, "scale": 1,
                 "string": "optional spawn string", "creature": "", "max": 3, "respawnMinutes": 10 } ],
  "structures": [ { "name": "climbtower", "pos": [x, y, z], "ground": true, "dy": 0, "yaw": 90 } ],
  "remove":  [ { "name": "Large_Tree_01 (12)", "pos": [x, y, z] } ],
  "scenery": [ { "name": "Large_Tree_01", "type": "Large_Tree_01|5120", "pos": [x, y, z], "ground": false, "dy": 0,
                 "rot": [qx, qy, qz, qw], "scale": [sx, sy, sz],
                 "copyOf": { "name": "Large_Tree_01 (3)", "pos": [x, y, z] },
                 "from":   { "name": "Large_Tree_01 (12)", "pos": [x, y, z] } } ]
}
```

- `objects` are network things the server spawns (anything the spawn command can make).
- `remove` lists pieces of the game world to hide. A piece is found by its object name and position (within 0.5 m), which is how the mods find it in the loaded world.
- `scenery` lists copies of world pieces (buildings, rocks, trees…). `copyOf` names a piece of that kind that's already in the world, which the mods clone; `rot` and `scale` are the copy's full rotation and size. `from` is set when the copy is a moved original (that original is also in `remove`).
- Positions, rotations and scales are in the game's own coordinates (Unity, left-handed).

Brush maths, in world metres (each point in the brush, dabs applied in order):

- falloff `f = (1 - (d/r)^2)^2`
- raise / lower: `h ± s·f`
- flatten: `h + (t - h)·min(1, k·f)`
- smooth: `h + (b - h)·min(1, k·f)`, where `b` is the mean of the 9 heights at −4, 0, +4 m around the point, read before the dab
- heights are clamped to 0–1000 m

## The game's terrain

The overworld ground is one Unity terrain, 4097 × 4097 points 1 m apart, placed at (−2048, 0, −2048), heights 0–1000 m. `tools/export_terrain.py` reads it from the game files (needs `py -m pip install UnityPy`). `tools/export_world.py` exports the lowest level of detail of every map piece, and `tools/pack_world.py` packs that into the 256 m tiles in `world/`.

## Status

- Editor: working.
- Server mod and player mod (PC and Quest): in progress.

Fan-made, not affiliated with Alta.
