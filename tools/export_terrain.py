"""
Exports A Township Tale's overworld terrain for the map editor. Run on the PC:
    py export_terrain.py
(or  py export_terrain.py "C:\\path\\to\\A Township Tale")

Writes WorldExport\\ next to this script:
  terrain_<name>.bin   raw heightmap: "ATTH", version, width, height, then uint16 heights row by row (0..32766 like Unity)
  terrain_<name>.json  size in metres, position, resolution, layers (textures), alphamap files
  splat_<name>_<i>.png the paint maps (which ground texture goes where), max 2048 px
  layer_<texture>.png  each ground texture, max 512 px
  terrain_log.txt
Only reads the game files.
"""
import json, os, struct, sys, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "WorldExport")
lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); lines.append(s)
def save_log():
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "terrain_log.txt"), "w", encoding="utf-8").write("\n".join(lines))

def parse(o):
    for n in ("parse_as_object", "read"):
        f = getattr(o, n, None)
        if f:
            try: return f()
            except TypeError: continue
    raise RuntimeError("can't parse")
def deref(p):
    try:
        if getattr(p, "m_PathID", 0) == 0: return None
    except Exception: pass
    for n in ("deref_parse_as_object", "read"):
        f = getattr(p, n, None)
        if f:
            try: return f()
            except Exception: pass
    try: return parse(p.deref())
    except Exception: return None
def vec(v, n=3):
    try: return [float(getattr(v, k)) for k in "xyzw"[:n]]
    except Exception: return [float(x) for x in list(v)[:n]]
def get(o, *names):
    for n in names:
        if hasattr(o, n): return getattr(o, n)
    return None
def safe(s): return "".join(c if c.isalnum() or c in "_-" else "_" for c in (s or "x"))[:60]

def save_tex(tex, path, maxside):
    img = tex.image
    if img is None: return None
    w, h = img.size; sc = min(1.0, maxside / max(w, h))
    if sc < 1: img = img.resize((max(1, int(w * sc)), max(1, int(h * sc))))
    img.save(path); return [w, h]

def main():
    game = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "A Township Tale")
    data = os.path.join(game, "A Township Tale_Data")
    if not os.path.isdir(data):
        log("Can't find", data); save_log(); return
    import UnityPy
    log("UnityPy", getattr(UnityPy, "__version__", "?"))
    names = sorted(os.listdir(data))
    # the overworld is a built scene (ForestPort found it in level4); load every scene and its shared assets
    files = [os.path.join(data, f) for f in names if (f.startswith("level") and "." not in f) or (f.startswith("sharedassets") and f.endswith(".assets"))
             or f in ("globalgamemanagers", "globalgamemanagers.assets")]
    files += [f + ".resS" for f in list(files) if os.path.exists(f + ".resS")]
    files += [f + ".resource" for f in list(files) if os.path.exists(f + ".resource")]
    log("Loading", [os.path.basename(f) for f in files])
    t0 = time.time(); env = UnityPy.load(*files); log("Loaded in %.0f s" % (time.time() - t0))
    os.makedirs(OUT, exist_ok=True)

    # Terrain components (in the scene) -> which TerrainData, where
    placed = {}
    for obj in env.objects:
        if obj.type.name != "Terrain": continue
        try:
            t = parse(obj)
            td = get(t, "m_TerrainData")
            go = deref(get(t, "m_GameObject"))
            pos = None
            if go is not None:
                for c in get(go, "m_Component", "m_Components") or []:
                    p = getattr(c, "component", None) or (c[-1] if isinstance(c, (tuple, list)) else c)
                    o = deref(p)
                    if o is not None and type(o).__name__ == "Transform":
                        pos = vec(o.m_LocalPosition)
            placed[getattr(td, "m_PathID", 0)] = {"go": getattr(go, "m_Name", "?"), "pos": pos}
            log("Terrain component on", getattr(go, "m_Name", "?"), "at", pos)
        except Exception as e:
            log("Terrain component failed:", e)

    count = 0
    for obj in env.objects:
        if obj.type.name != "TerrainData": continue
        try:
            td = parse(obj)
            name = getattr(td, "m_Name", "terrain") or "terrain"
            hm = td.m_Heightmap
            res = int(get(hm, "m_Resolution", "m_Width") or 0)
            heights = list(hm.m_Heights)
            if not res:
                res = int(round(len(heights) ** 0.5))
            scale = vec(hm.m_Scale)
            fn = "terrain_" + safe(name)
            with open(os.path.join(OUT, fn + ".bin"), "wb") as f:
                f.write(b"ATTH"); f.write(struct.pack("<iii", 1, res, res))
                f.write(struct.pack("<%dH" % len(heights), *[max(0, int(h)) for h in heights]))
            info = {"name": name, "resolution": res, "heightmapScale": scale,
                    "sizeMetres": [scale[0] * (res - 1), scale[1], scale[2] * (res - 1)],
                    "heightNote": "world height = heights[i] / 32766 * (2 * heightmapScale.y) for Unity's packed heights; check against a known spot",
                    "placed": placed.get(obj.path_id), "layers": [], "splats": []}
            # paint maps and ground textures
            sd = get(td, "m_SplatDatabase")
            if sd is not None:
                for i, p in enumerate(get(sd, "m_AlphaTextures") or []):
                    tex = deref(p)
                    if tex is None: continue
                    sfn = "splat_%s_%d.png" % (safe(name), i)
                    try:
                        sz = save_tex(tex, os.path.join(OUT, sfn), 2048)
                        info["splats"].append({"file": sfn, "size": sz})
                    except Exception as e:
                        log("  splat", i, "failed:", e)
                layers = get(sd, "m_TerrainLayers") or []
                for p in layers:
                    L = deref(p)
                    if L is None: continue
                    entry = {"name": getattr(L, "m_Name", "?")}
                    try:
                        entry["tileSize"] = vec(get(L, "m_TileSize"), 2)
                        entry["tileOffset"] = vec(get(L, "m_TileOffset"), 2)
                    except Exception: pass
                    tex = deref(get(L, "m_DiffuseTexture"))
                    if tex is not None:
                        lfn = "layer_" + safe(getattr(tex, "m_Name", "tex")) + ".png"
                        try:
                            save_tex(tex, os.path.join(OUT, lfn), 512); entry["texture"] = lfn
                        except Exception as e:
                            log("  layer texture failed:", e)
                    info["layers"].append(entry)
                if not layers:   # older format: splat prototypes
                    for sp in get(sd, "m_Splats") or []:
                        tex = deref(get(sp, "texture"))
                        entry = {"name": getattr(tex, "m_Name", "?")}
                        if tex is not None:
                            lfn = "layer_" + safe(entry["name"]) + ".png"
                            try: save_tex(tex, os.path.join(OUT, lfn), 512); entry["texture"] = lfn
                            except Exception: pass
                        try: entry["tileSize"] = vec(get(sp, "tileSize"), 2)
                        except Exception: pass
                        info["layers"].append(entry)
            json.dump(info, open(os.path.join(OUT, fn + ".json"), "w"), indent=1)
            lo, hi = min(heights), max(heights)
            log(f"TerrainData {name}: {res}x{res}, scale {scale}, heights {lo}..{hi}, {len(info['splats'])} paint maps, {len(info['layers'])} ground textures -> {fn}.bin")
            count += 1
        except Exception as e:
            log("TerrainData failed:", e); log(traceback.format_exc())
    log("Done:", count, "terrains ->", OUT)
    save_log()

if __name__ == "__main__":
    try: main()
    except Exception:
        log(traceback.format_exc()); save_log(); raise
