"""
WorldForge Desktop - cache builder. Reads YOUR copy of A Township Tale and saves what the editor shows into .\\cache\\
(nothing is uploaded anywhere). Run it once, and again after a game update:

    py build_cache.py                      (game folder next to this one: ..\\A Township Tale)
    py build_cache.py "D:\\Games\\A Township Tale"
    py build_cache.py --no-textures        (faster, much less memory: flat colours only)
    py build_cache.py --prefabs-only       (just the placeable things, keeps the world you already have)

Needs:  py -m pip install UnityPy

Writes
  cache\\terrain.bin              the overworld ground, 4097 x 4097 heights 1 m apart ("ATTH")
  cache\\terrain_material.txt     what the ground's MegaSplat material uses
  cache\\ground\\                   the ground's paint layers and real colours, for the paint brush  (only this: --ground-only)
  cache\\world\\index.json        scenery tiles (128 m) and their detail levels
  cache\\world\\t_X_Z_lK.glb       scenery for one tile at detail level K (0 = full, 1 = medium, 2 = far)
  cache\\prefabs\\*.glb           every placeable thing at full detail (for the lists, previews and placed objects)
  cache\\scenery\\index.json      every piece of the map (name, position, rotation, size) and each kind of piece
  cache\\scenery\\types\\*.glb     each kind of map piece once, at full detail, for placing copies
  cache\\tex\\*.jpg|png           every texture the scenery uses, once (max 1024 px)
  cache\\bundles.json             which game file holds what (makes the next run quicker)
  cache\\log.txt
"""
import json, os, re, struct, sys, time, traceback, hashlib
from array import array

HERE = os.path.dirname(os.path.abspath(__file__))
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
FLAGS = {a for a in sys.argv[1:] if a.startswith("--")}
TEXTURES = "--no-textures" not in FLAGS
GAME = ARGS[0] if ARGS else next((p for p in (os.path.join(HERE, "..", "A Township Tale"), os.path.join(HERE, "A Township Tale")) if os.path.isdir(p)), os.path.join(HERE, "..", "A Township Tale"))
DATA = os.path.join(GAME, "A Township Tale_Data")
AA = os.path.join(DATA, "StreamingAssets", "aa", "StandaloneWindows64")
CACHE = os.path.join(HERE, "cache")
TILE = 128
TEX_MAX = 1024
LEVELS = 3
MIN_SIZE = [0.0, 0.5, 1.5]          # objects without their own detail levels: smallest size kept at each level
SKIP_NAME = re.compile(r"(^|[^a-z])(grass|grass lo group|collider|collision|trigger|impostor|imposter|shadow ?caster|volume|nav ?mesh|occluder|probe)([^a-z]|$)", re.I)

lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); lines.append(s)
def save_log():
    os.makedirs(CACHE, exist_ok=True)
    open(os.path.join(CACHE, "log.txt"), "w", encoding="utf-8").write("\n".join(lines))

def parse(o):
    for n in ("parse_as_object", "read"):
        f = getattr(o, n, None)
        if f:
            try: return f()
            except TypeError: continue
    raise RuntimeError("can't parse")
def reader(p):
    try:
        if getattr(p, "m_PathID", 0) == 0: return None
        return p.deref()
    except Exception:
        return None
def deref(p):
    r = reader(p)
    if r is None: return None
    try: return parse(r)
    except Exception: return None
def comps(go):
    for c in getattr(go, "m_Component", None) or []:
        p = getattr(c, "component", None) or (c[-1] if isinstance(c, (tuple, list)) else c)
        r = reader(p)
        if r is not None: yield r
def pairs(lst):
    for p in lst or []:
        yield (p[0], p[1]) if isinstance(p, (tuple, list)) else (getattr(p, "first", None), getattr(p, "second", None))
def safe(s): return re.sub(r"[^A-Za-z0-9_.-]+", "_", s or "x")[:60]

# ---------------------------------------------------------------- maths (row-major 3x4 affine as nested lists)
def trs(p, q, s):
    x, y, z, w = q
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], p[i]] for i in range(3)]
def mul(a, b):
    return [[a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] + (a[i][3] if j == 3 else 0) for j in range(4)] for i in range(3)]
def v3(v):
    try: return [float(v.x), float(v.y), float(v.z)]
    except Exception: return [float(x) for x in list(v)[:3]]
def v4(v):
    try: return [float(v.x), float(v.y), float(v.z), float(v.w)]
    except Exception: return [float(x) for x in list(v)[:4]]
def normal_matrix(M):
    a, b, c = M[0][:3], M[1][:3], M[2][:3]
    det = a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])
    if abs(det) < 1e-12: return None, det
    inv = [[(b[1] * c[2] - b[2] * c[1]) / det, (a[2] * c[1] - a[1] * c[2]) / det, (a[1] * b[2] - a[2] * b[1]) / det],
           [(b[2] * c[0] - b[0] * c[2]) / det, (a[0] * c[2] - a[2] * c[0]) / det, (a[2] * b[0] - a[0] * b[2]) / det],
           [(b[0] * c[1] - b[1] * c[0]) / det, (a[1] * c[0] - a[0] * c[1]) / det, (a[0] * b[1] - a[1] * b[0]) / det]]
    return [[inv[j][i] for j in range(3)] for i in range(3)], det     # inverse transpose

def affine_inverse(M):
    nm, det = normal_matrix(M)
    if nm is None: return None
    R = [[nm[j][i] for j in range(3)] for i in range(3)]          # normal_matrix is the inverse transposed
    t = [M[0][3], M[1][3], M[2][3]]
    return [[R[i][0], R[i][1], R[i][2], -(R[i][0] * t[0] + R[i][1] * t[1] + R[i][2] * t[2])] for i in range(3)]
def decompose(M):
    cols = [[M[0][j], M[1][j], M[2][j]] for j in range(3)]
    sc = [max(1e-9, (c[0] ** 2 + c[1] ** 2 + c[2] ** 2) ** 0.5) for c in cols]
    _, det = normal_matrix(M)
    if det < 0: sc[0] = -sc[0]
    r = [[cols[j][i] / sc[j] for j in range(3)] for i in range(3)]
    tr = r[0][0] + r[1][1] + r[2][2]
    if tr > 0:
        S = (tr + 1) ** 0.5 * 2; w = S / 4; x = (r[2][1] - r[1][2]) / S; y = (r[0][2] - r[2][0]) / S; z = (r[1][0] - r[0][1]) / S
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        S = (1 + r[0][0] - r[1][1] - r[2][2]) ** 0.5 * 2; w = (r[2][1] - r[1][2]) / S; x = S / 4; y = (r[0][1] + r[1][0]) / S; z = (r[0][2] + r[2][0]) / S
    elif r[1][1] > r[2][2]:
        S = (1 + r[1][1] - r[0][0] - r[2][2]) ** 0.5 * 2; w = (r[0][2] - r[2][0]) / S; x = (r[0][1] + r[1][0]) / S; y = S / 4; z = (r[1][2] + r[2][1]) / S
    else:
        S = (1 + r[2][2] - r[0][0] - r[1][1]) ** 0.5 * 2; w = (r[1][0] - r[0][1]) / S; x = (r[0][2] + r[2][0]) / S; y = (r[1][2] + r[2][1]) / S; z = S / 4
    return [M[0][3], M[1][3], M[2][3]], [x, y, z, w], sc
def base_name(n): return re.sub(r"\s*\(\d+\)$", "", re.sub(r"\(Clone\)", "", n or "")).strip() or "?"

# ---------------------------------------------------------------- ground paint (what the terrain is painted with), for the paint brush
# Writes cache/ground/: index.json (the paint layers with their colours and pictures), colors.png (the ground's real colours,
# 1024 x 1024, row 0 = the south edge z -2048), and the raw textures the terrain material uses, so we can see what it is.
def export_ground(UnityPy):
    try: from PIL import Image
    except Exception as e: log("ground: Pillow missing, skipped:", e); return
    gdir = os.path.join(CACHE, "ground"); os.makedirs(gdir, exist_ok=True)
    files = [os.path.join(DATA, f) for f in ("level4", "level4.resS", "sharedassets4.assets", "sharedassets4.assets.resS") if os.path.exists(os.path.join(DATA, f))]
    env = UnityPy.load(*files)
    info = {"source": None, "layers": [], "colors": None, "textures": [], "alphamaps": [], "control": None}
    def mean_col(img):
        sm = img.convert("RGB").resize((16, 16)); px = list(sm.getdata())
        return [round(sum(p[i] for p in px) / len(px) / 255, 4) for i in range(3)]
    def tex_image(tx):
        try: return tx.image
        except Exception as e: log("ground: couldn't decode", getattr(tx, "m_Name", "?"), e); return None
    def array_slices(tx):
        imgs = None
        for attr in ("images",):
            try: imgs = list(getattr(tx, attr)); break
            except Exception: pass
        if imgs is None:
            try:
                from UnityPy.export import Texture2DConverter as TC
                data = bytes(tx.image_data); d = int(tx.m_Depth); step = len(data) // max(1, d)
                imgs = []
                for k in range(d):
                    part = data[k * step:(k + 1) * step]
                    try: imgs.append(TC.parse_image_data(part, tx.m_Width, tx.m_Height, tx.m_Format, tx.object_reader.version, tx.object_reader.platform, 0))
                    except TypeError: imgs.append(TC.parse_image_data(part, tx.m_Width, tx.m_Height, tx.m_Format, tx.object_reader.version, tx.object_reader.platform))
            except Exception as e:
                log("ground: couldn't split the texture array", getattr(tx, "m_Name", "?"), e); return []
        return imgs
    alpha_imgs, alpha_layers = [], []
    mat_textures = {}
    for obj in env.objects:
        tn = obj.type.name
        if tn == "TerrainData":
            try:
                td = parse(obj)
                if getattr(td, "m_Name", "") != "MasterTerrainData": continue
                sd = getattr(td, "m_SplatDatabase", None)
                for k, p in enumerate(getattr(sd, "m_AlphaTextures", None) or []):
                    tx = deref(p); img = tex_image(tx) if tx is not None else None
                    if img is None: continue
                    fn = f"alpha_{k}.png"; img.save(os.path.join(gdir, fn)); alpha_imgs.append(img); info["alphamaps"].append({"file": fn, "size": list(img.size)})
                lay = []
                for p in getattr(td, "m_TerrainLayers", None) or getattr(sd, "m_TerrainLayers", None) or []:
                    tl = deref(p)
                    if tl is None: lay.append(None); continue
                    lay.append((getattr(tl, "m_Name", "layer"), deref(getattr(tl, "m_DiffuseTexture", None))))
                if not lay:
                    for sp in getattr(sd, "m_Splats", None) or []:
                        lay.append((None, deref(getattr(sp, "texture", None) or getattr(sp, "m_Texture", None))))
                for k, l in enumerate(lay):
                    if l is None: alpha_layers.append(None); continue
                    name, dtx = l; img = tex_image(dtx) if dtx is not None else None
                    entry = {"index": k, "name": name or getattr(dtx, "m_Name", f"Layer {k}"), "color": mean_col(img) if img else [0.5, 0.5, 0.5]}
                    if img: t = img.convert("RGB"); t.thumbnail((128, 128)); fn = f"layer_a{k}.png"; t.save(os.path.join(gdir, fn)); entry["file"] = fn
                    alpha_layers.append(entry)
                log("ground: terrain alphamaps", len(alpha_imgs), "layers", len(alpha_layers))
            except Exception as e:
                log("ground: terrain data read failed:", e)
        elif tn == "Terrain":
            try:
                t = parse(obj); mt = deref(t.m_MaterialTemplate)
                if mt is None: continue
                for prop, te in pairs(mt.m_SavedProperties.m_TexEnvs):
                    r = reader(te.m_Texture)
                    if r is None: continue
                    tx = parse(r); kind = r.type.name
                    entry = {"prop": prop, "name": getattr(tx, "m_Name", ""), "kind": kind, "w": getattr(tx, "m_Width", 0), "h": getattr(tx, "m_Height", 0), "depth": getattr(tx, "m_Depth", 1)}
                    if kind == "Texture2D":
                        img = tex_image(tx)
                        if img is not None:
                            fn = "tex_" + safe(prop) + ".png"; img.save(os.path.join(gdir, fn)); entry["file"] = fn; mat_textures[prop] = (img, entry)
                    elif kind == "Texture2DArray":
                        sl = array_slices(tx); entry["slices"] = []
                        for k, img in enumerate(sl):
                            fn = f"slice_{safe(prop)}_{k}.png"; tt = img.convert("RGB"); tt.thumbnail((128, 128)); tt.save(os.path.join(gdir, fn))
                            entry["slices"].append({"file": fn, "color": mean_col(img)})
                        mat_textures[prop] = (sl, entry)
                    info["textures"].append(entry)
                    log("ground: material texture", prop, kind, entry["name"], f'{entry["w"]}x{entry["h"]}x{entry["depth"]}', "slices" if kind == "Texture2DArray" else "", len(entry.get("slices", [])))
            except Exception as e:
                log("ground: terrain material read failed:", e)
    S = 1024
    def finish(img, source):
        img.transpose(Image.FLIP_TOP_BOTTOM).save(os.path.join(gdir, "colors.png")); info["colors"] = "colors.png"; info["source"] = source
    # 1) MegaSplat: a control texture (R = layer number, G = second layer, B = blend) into an array of layer pictures
    arrays = [(p, v) for p, v in mat_textures.items() if v[1]["kind"] == "Texture2DArray" and v[1].get("slices")]
    diffuse = next((v for p, v in arrays if re.search(r"diff|albedo|main|tex", p, re.I)), arrays[0][1] if arrays else None)
    control = next(((p, v) for p, v in mat_textures.items() if v[1]["kind"] == "Texture2D" and re.search(r"control|splat|index", p + " " + v[1]["name"], re.I) and v[1]["w"] >= 256), None)
    if diffuse and diffuse[1].get("slices"):
        info["layers"] = [{"index": k, "name": f"Layer {k}", "color": s_["color"], "file": s_["file"]} for k, s_ in enumerate(diffuse[1]["slices"])]
    if control and info["layers"]:
        SM = max(S, min(2048, int(control[1][1]["w"] or S)))      # keep the control texture's own detail (up to 2048)
        cimg = control[1][0].convert("RGBA").resize((SM, SM), Image.NEAREST)
        cols = [l["color"] for l in info["layers"]]; n = len(cols)
        out = Image.new("RGB", (SM, SM)); px = []
        for (r, g, b, a) in cimg.getdata():
            i1, i2, w = min(n - 1, r), min(n - 1, g), b / 255
            c1, c2 = cols[i1], cols[i2]
            px.append(tuple(int(255 * (c1[q] * (1 - w) + c2[q] * w)) for q in range(3)))
        out.putdata(px); finish(out, "megasplat"); info["control"] = control[0]
        log("ground: ground colours from the MegaSplat control texture", control[0], "with", n, "layers")
    # 2) Unity terrain layers: weights in the alphamaps (4 layers per picture)
    elif alpha_imgs and any(alpha_layers):
        info["layers"] = [l for l in alpha_layers if l]
        acc = [[0.0, 0.0, 0.0] for _ in range(S * S)]
        for k, img in enumerate(alpha_imgs):
            bands = img.convert("RGBA").resize((S, S), Image.BILINEAR).split()
            for c in range(4):
                li = k * 4 + c
                if li >= len(alpha_layers) or not alpha_layers[li]: continue
                col = alpha_layers[li]["color"]
                for idx, w in enumerate(bands[c].getdata()):
                    if w: a_ = acc[idx]; f = w / 255; a_[0] += col[0] * f; a_[1] += col[1] * f; a_[2] += col[2] * f
        out = Image.new("RGB", (S, S)); out.putdata([tuple(int(min(1, v) * 255) for v in a_) for a_ in acc]); finish(out, "alphamap")
        log("ground: ground colours from", len(alpha_imgs), "alphamaps and", len(info["layers"]), "layers")
    else:
        log("ground: couldn't work out how the ground is painted; the paint brush will use plain colours. See ground/index.json and send it along.")
    json.dump(info, open(os.path.join(gdir, "index.json"), "w"), indent=1)

# ---------------------------------------------------------------- terrain
def export_terrain(UnityPy):
    files = [os.path.join(DATA, f) for f in ("level4", "level4.resS", "sharedassets4.assets", "sharedassets4.assets.resS") if os.path.exists(os.path.join(DATA, f))]
    env = UnityPy.load(*files)
    done = False
    for obj in env.objects:
        if obj.type.name == "TerrainData" and not done:
            td = parse(obj)
            if getattr(td, "m_Name", "") != "MasterTerrainData": continue
            hm = td.m_Heightmap
            heights = list(hm.m_Heights)
            res = int(getattr(hm, "m_Resolution", 0) or round(len(heights) ** 0.5))
            with open(os.path.join(CACHE, "terrain.bin"), "wb") as f:
                f.write(b"ATTH"); f.write(struct.pack("<iii", 1, res, res))
                f.write(array("H", [max(0, int(h)) for h in heights]).tobytes())
            log("terrain:", res, "x", res, "scale", v3(hm.m_Scale)); done = True
        elif obj.type.name == "Terrain":
            try:
                t = parse(obj); mt = deref(t.m_MaterialTemplate)
                if mt is None: continue
                out = [f"material {mt.m_Name}"]
                sh = deref(mt.m_Shader)
                out.append("shader " + str(getattr(getattr(sh, "m_ParsedForm", None), "m_Name", getattr(sh, "m_Name", "?"))))
                p = mt.m_SavedProperties
                for n, te in pairs(p.m_TexEnvs):
                    tx = deref(te.m_Texture)
                    out.append(f"tex {n}: {getattr(tx, 'm_Name', None)} {type(tx).__name__ if tx is not None else ''} "
                               f"{getattr(tx, 'm_Width', '')}x{getattr(tx, 'm_Height', '')} depth {getattr(tx, 'm_Depth', '')} "
                               f"scale {[float(getattr(te.m_Scale, 'x', 0)), float(getattr(te.m_Scale, 'y', 0))] if hasattr(te, 'm_Scale') else ''}")
                for n, v in pairs(p.m_Floats): out.append(f"float {n} = {v}")
                for n, c in pairs(p.m_Colors): out.append(f"color {n} = {v4(c) if hasattr(c, 'x') else [c.r, c.g, c.b, c.a]}")
                out.append("keywords " + str(getattr(mt, "m_ShaderKeywords", "")))
                open(os.path.join(CACHE, "terrain_material.txt"), "a", encoding="utf-8").write("\n".join(out) + "\n\n")
            except Exception as e:
                log("terrain material probe failed:", e)
    if not done: log("terrain: MasterTerrainData not found!")

# ---------------------------------------------------------------- bundle index: which file holds which internal file (CAB), and which are map pieces
def cab_names(env):
    out = []
    for name, f in getattr(env, "files", {}).items():
        for inner in (getattr(f, "files", {}) or {}).keys():
            out.append(inner.lower())
    return out
def externals(env):
    out = set()
    for obj_file in {id(o.assets_file): o.assets_file for o in env.objects}.values():
        for e in getattr(obj_file, "externals", []) or []:
            p = getattr(e, "path", "") or getattr(e, "pathName", "")
            out.add(os.path.basename(p).lower())
    return sorted(out)
def map_content(env):
    trs_root, batched = 0, False
    for o in env.objects:
        t = o.type.name
        if t == "Mesh" and not batched:
            try:
                nm = parse(o).m_Name
                if "_batched_mesh" in nm or nm.startswith("Combined Mesh"): batched = True
            except Exception: pass
        elif t == "Transform":
            try:
                d = parse(o)
                if not getattr(d.m_Father, "m_PathID", 0):
                    p = v3(d.m_LocalPosition)
                    if abs(p[0]) + abs(p[2]) > 30 and abs(p[0]) < 2100 and abs(p[2]) < 2100: trs_root += 1
            except Exception: pass
    return batched or trs_root > 0

def build_index(UnityPy):
    path = os.path.join(CACHE, "bundles.json")
    files = sorted(f for f in os.listdir(AA) if f.endswith(".bundle"))
    sig = [f"{f}:{os.path.getsize(os.path.join(AA, f))}" for f in files]
    try:
        old = json.load(open(path))
        if old.get("sig") == sig: log("bundle index: up to date"); return old
    except Exception: pass
    idx = {"sig": sig, "cab": {}, "deps": {}, "map": []}
    t0 = time.time()
    for i, fn in enumerate(files):
        try:
            env = UnityPy.load(os.path.join(AA, fn))
            for c in cab_names(env): idx["cab"][c] = fn
            idx["deps"][fn] = externals(env)
            if map_content(env): idx["map"].append(fn)
        except Exception as e:
            log("  can't open", fn, e)
        if i % 50 == 0: log(f"  indexing game files {i}/{len(files)}, {time.time() - t0:.0f} s")
    json.dump(idx, open(path, "w"))
    log(f"bundle index: {len(files)} files, {len(idx['map'])} with map pieces")
    return idx

# ---------------------------------------------------------------- materials and textures
tex_files, mat_info = {}, {}
def save_texture(tx_reader):
    k = (getattr(tx_reader.assets_file, "name", ""), tx_reader.path_id)
    if k in tex_files: return tex_files[k]
    fn = None
    try:
        tx = parse(tx_reader)
        img = tx.image
        if img is not None:
            w, h = img.size; sc = min(1.0, TEX_MAX / max(w, h))
            if sc < 1: img = img.resize((max(1, int(w * sc)), max(1, int(h * sc))))
            tag = hashlib.md5(repr(k).encode()).hexdigest()[:8]
            alpha = img.mode in ("RGBA", "LA") and img.getchannel("A").getextrema()[0] < 250
            fn = f"{safe(getattr(tx, 'm_Name', 'tex'))}_{tag}." + ("png" if alpha else "jpg")
            dst = os.path.join(CACHE, "tex", fn)
            if not os.path.exists(dst):
                (img if alpha else img.convert("RGB")).save(dst, **({} if alpha else {"quality": 88}))
    except Exception as e:
        fn = None
    tex_files[k] = fn
    return fn
GUESS = [(r"leaf|leaves|bush|tree|fern|vine|foliage|hedge|moss|grass", [0.30, 0.45, 0.20]),
         (r"trunk|bark|log|stump|root", [0.38, 0.29, 0.20]),
         (r"roof", [0.45, 0.25, 0.20]),
         (r"wood|plank|fence|house|building|hall|tavern|shop|door|table|chair|bench|crate|barrel|cart|bridge|stair|post|beam|deck|shelf", [0.55, 0.42, 0.28]),
         (r"metal|iron|anvil|forge|pipe|gear|chain", [0.45, 0.46, 0.48]),
         (r"sand|dirt|path|mound", [0.55, 0.47, 0.34]),
         (r"water|river|pond|lake", [0.25, 0.42, 0.55]),
         (r"crystal|gem", [0.55, 0.45, 0.75]),
         (r"rock|stone|boulder|cliff|terrain|wall|arch|slope|spire|ruin|brick|pillar|statue|mountain", [0.47, 0.46, 0.43])]
def guess_colour(*names):
    n = " ".join(x or "" for x in names).lower()
    for rx, c in GUESS:
        if re.search(rx, n): return c + [1]
    return None
SKIP_SHADER = re.compile(r"(particle|transparent|fade|additive|multiply|decal|shadow|depthfade|panning|skybox|impostor)", re.I)
SKIP_MAT = re.compile(r"(shadow|decal|blob|darkness|light ?shaft|godray|nebula|beamwarp)", re.I)
VERTEX_COLOUR = re.compile(r"(vertcolor|vertexcolor|vertexlit)", re.I)
ROCKY = re.compile(r"(megasplat|caves)", re.I)
mat_lines = []
def material(mp):
    r = reader(mp)
    if r is None: return None
    k = (getattr(r.assets_file, "name", ""), r.path_id)
    if k in mat_info: return mat_info[k]
    m = None
    try: m = parse(r)
    except Exception: pass
    info = {"key": f"{k[0]}:{k[1]}", "name": getattr(m, "m_Name", "?"), "color": None, "tex": None, "cutout": False, "atlas": False, "shader": "", "skip": False, "ramp": None}
    if m is not None:
        sh = deref(m.m_Shader)
        info["shader"] = str(getattr(getattr(sh, "m_ParsedForm", None), "m_Name", getattr(sh, "m_Name", "")) or "")
        props = m.m_SavedProperties
        cols, floats, texnames = {}, {}, {}
        for n, c in pairs(props.m_Colors):
            try: cols[n] = [float(c.r), float(c.g), float(c.b), float(c.a)]
            except Exception: pass
        for n, v in pairs(props.m_Floats):
            try: floats[n] = float(v)
            except Exception: pass
        main_tr = None
        for n, te in pairs(props.m_TexEnvs):
            tr = reader(te.m_Texture)
            if tr is None: continue
            try: texnames[n] = getattr(parse(tr), "m_Name", "?")
            except Exception: texnames[n] = "?"
            if main_tr is None and n in ("_MainTex", "_BaseMap", "_Albedo", "_MainTex_Atlas", "_Sampler", "_GreyTex", "_RampTex") and tr.type.name == "Texture2D": main_tr = tr
        sl = info["shader"].lower(); nl = info["name"].lower()
        info["skip"] = bool(SKIP_SHADER.search(info["shader"]) or SKIP_MAT.search(info["name"]))
        info["color"] = cols.get("_Color") or cols.get("_BaseColor") or cols.get("_ColorB") or cols.get("_ColorA")
        tex_name = (texnames.get("_MainTex") or texnames.get("_Sampler") or "").lower()
        info["vcol"] = bool(VERTEX_COLOUR.search(info["shader"]))
        # colour ramps: a greyscale texture recoloured by 2 or 3 colours (rocks, leather, rope, cloth...)
        if "ramp" in sl or "grey" in tex_name or "metal" in sl:
            if "_Color1" in cols and "_Color2" in cols and "_Color" in cols:
                info["ramp"] = {"mode": 3, "a": cols["_Color"], "b": cols["_Color1"], "c": cols["_Color2"], "p": floats.get("_Color1Position", 0.5), "ch": 0}
            elif "metal" in sl and "_ColorA" in cols and "_ColorB" in cols:
                info["ramp"] = {"mode": 2, "a": cols["_ColorA"], "b": cols["_ColorB"], "ch": 1}
            elif "_ColorA" in cols and "_Color" in cols:          # RampLerp: dark end _ColorA, light end _Color
                info["ramp"] = {"mode": 2, "a": cols["_ColorA"], "b": cols["_Color"], "ch": 0}
            elif "_ColorA" in cols and "_ColorB" in cols:
                info["ramp"] = {"mode": 2, "a": cols["_ColorA"], "b": cols["_ColorB"], "ch": 0}
        if TEXTURES and main_tr is not None:
            info["tex"] = save_texture(main_tr)
        # holes only for materials that really cut out (leaves, grass cards...), not because a texture happens to carry alpha
        info["cutout"] = bool(info["tex"]) and (any(w in sl for w in ("cutout", "foliage", "alphatest", "leaves", "leaf", "grass")) or
                                                 (floats.get("_Mode", 0) == 1 and "standard" in sl))
        info["atlas"] = "atlas" in sl or "atlas" in nl
        if ROCKY.search(info["shader"]):          # cliff and cave meshes painted by texture arrays: one rock colour
            info["tex"] = None; info["ramp"] = None
            c = cols.get("_A_Color") if "caves" in sl else None
            info["color"] = (c[:3] + [1]) if c and min(c[:3]) < 0.9 else [0.46, 0.44, 0.41, 1]
        if info["ramp"]: info["color"] = [1, 1, 1, 1]
        elif not info["tex"] and (info["color"] is None or min(info["color"][:3]) > 0.9):
            info["color"] = guess_colour(info["name"], info["shader"], tex_name) or info["color"]
        mat_lines.append(f"{info['name']} | {info['shader']} | tex {texnames} | colors {cols} | floats {{{', '.join(f'{a}: {round(b, 3)}' for a, b in floats.items())}}} | "
                         f"skip {info['skip']} cutout {info['cutout']} atlas {info['atlas']} ramp {bool(info['ramp'])} vertexcolour {info['vcol']}")
    mat_info[k] = info
    return info

# ---------------------------------------------------------------- meshes
mesh_cache = {}
def mesh_data(mr):
    k = (getattr(mr.assets_file, "name", ""), mr.path_id)
    if k in mesh_cache: return mesh_cache[k]
    out = None
    try:
        mesh = parse(mr)
        from UnityPy.helpers.MeshHelper import MeshHandler
        h = MeshHandler(mesh); h.process()
        V = [tuple(map(float, v[:3])) for v in (h.m_Vertices or [])]
        Nn = [tuple(map(float, v[:3])) for v in (getattr(h, "m_Normals", None) or [])]
        U = [tuple(map(float, v[:2])) for v in (getattr(h, "m_UV0", None) or [])]
        Cc = getattr(h, "m_Colors", None) or []
        Cc = [tuple((list(map(float, c)) + [1, 1, 1, 1])[:4]) for c in Cc] if len(Cc) == len(V) else []
        if Cc and max(max(c[:3]) for c in Cc[:64]) > 1.5: Cc = [tuple(x / 255 for x in c) for c in Cc]
        R = getattr(h, "m_UV3", None) or []
        R = [tuple(map(float, (list(v) + [0, 0, 0, 0])[:4])) for v in R] if R and len(R) == len(V) and len(R[0]) >= 4 else []
        out = (V, Nn if len(Nn) == len(V) else [], U if len(U) == len(V) else [], R, h.get_triangles(), Cc)
    except Exception:
        out = None
    mesh_cache[k] = out
    return out

# ---------------------------------------------------------------- tiles: per tile, per level, per material: vertex lists
class Prim:
    __slots__ = ("p", "n", "uv", "rect", "col", "inst", "idx", "count")
    def __init__(self): self.p, self.n, self.uv, self.rect, self.col, self.inst, self.idx, self.count = array("f"), array("f"), array("f"), array("f"), array("f"), array("f"), array("I"), 0
tiles = {}           # (tx, tz, level) -> {material key: Prim}
materials_used = {}
stats = {"objects": 0, "tris": [0, 0, 0], "skipped": 0, "bundles": 0, "errors": 0}

def add_piece(level, mat, V, Nn, U, R, tri_idx, M, nmat, flip):
    # gather vertices used by this submesh
    used = sorted({i for t in tri_idx for i in t})
    if not used: return None
    P = []
    for i in used:
        x, y, z = V[i]
        if M is not None:
            x, y, z = (M[0][0] * x + M[0][1] * y + M[0][2] * z + M[0][3], M[1][0] * x + M[1][1] * y + M[1][2] * z + M[1][3], M[2][0] * x + M[2][1] * y + M[2][2] * z + M[2][3])
        P.append((x, y, z))
    xs = [p[0] for p in P]; ys = [p[1] for p in P]; zs = [p[2] for p in P]
    size = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
    if abs(cx) > 2100 or abs(cz) > 2100: return None
    return P, used, size, cx, cz

def emit(level, mat, P, used, Nn, U, R, tri_idx, nmat, cx, cz, flip, Cc=None, inst=None):
    tx, tz = int((cx + 2048) // TILE), int((cz + 2048) // TILE)
    t = tiles.setdefault((tx, tz, level), {})
    mk = mat["key"] if mat else "none"
    materials_used[mk] = mat
    pr = t.get(mk)
    if pr is None: pr = t[mk] = Prim()
    put_piece(pr, P, used, Nn, U, R, tri_idx, nmat, flip, Cc)
    pr.inst.extend([float(inst if inst is not None else -1)] * len(used))
    stats["tris"][level] += len(tri_idx)

def put_piece(pr, P, used, Nn, U, R, tri_idx, nmat, flip, Cc=None):
    base = pr.count
    remap = {v: k for k, v in enumerate(used)}
    for k, i in enumerate(used):
        pr.p.extend(P[k])
        if Nn:
            nx, ny, nz = Nn[i]
            if nmat is not None:
                nx, ny, nz = (nmat[0][0] * nx + nmat[0][1] * ny + nmat[0][2] * nz, nmat[1][0] * nx + nmat[1][1] * ny + nmat[1][2] * nz, nmat[2][0] * nx + nmat[2][1] * ny + nmat[2][2] * nz)
            l = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1
            pr.n.extend((nx / l, ny / l, nz / l))
        else:
            pr.n.extend((0.0, 1.0, 0.0))
        if U: pr.uv.extend((U[i][0], 1.0 - U[i][1]))       # glTF's texture origin is the top-left corner, Unity's the bottom-left
        else: pr.uv.extend((0.0, 0.0))
        pr.rect.extend(R[i] if R else (0.0, 0.0, 1.0, 1.0))
        if Cc: c = Cc[i]; pr.col.extend((srgb_to_linear(c[0]), srgb_to_linear(c[1]), srgb_to_linear(c[2])))
        else: pr.col.extend((1.0, 1.0, 1.0))
    for a, b, c in tri_idx:
        if flip: pr.idx.extend((base + remap[a], base + remap[c], base + remap[b]))
        else: pr.idx.extend((base + remap[a], base + remap[b], base + remap[c]))
    pr.count += len(used)

scenery_types, scenery_instances, next_piece = {}, [], [0]
def process_bundle(objs, fn=""):
    tr_data, lodgroups, renderers = {}, [], []
    for obj in objs:
        t = obj.type.name
        try:
            if t == "Transform": tr_data[obj.path_id] = parse(obj)
            elif t == "LODGroup": lodgroups.append(parse(obj))
            elif t == "MeshRenderer": renderers.append(obj)
        except Exception: pass
    if not renderers: return
    # a "piece" of the map is an object with its own detail levels (LODGroup), else the object that has the mesh
    go_of_tr = {pid: getattr(d.m_GameObject, "m_PathID", 0) for pid, d in tr_data.items()}
    lod_gos = {getattr(g.m_GameObject, "m_PathID", 0) for g in lodgroups}
    def piece_root(trp):
        t = trp
        for _ in range(5):
            if t is None or t not in tr_data: break
            if go_of_tr.get(t) in lod_gos: return t
            t = getattr(tr_data[t].m_Father, "m_PathID", 0) or None
        return trp
    pieces = {}
    def piece(root_tr):
        pc = pieces.get(root_tr)
        if pc is None:
            W = wm(root_tr)
            go = deref(tr_data[root_tr].m_GameObject) if root_tr in tr_data else None
            next_piece[0] += 1
            pc = pieces[root_tr] = {"i": next_piece[0] - 1, "name": getattr(go, "m_Name", "?"), "W": W,
                                    "inv": affine_inverse(W) if W is not None else None, "lod0": [], "lo": [1e9] * 3, "hi": [-1e9] * 3}
        return pc
    world = {}
    def wm(pid):
        if pid in world: return world[pid]
        d = tr_data.get(pid)
        if d is None: world[pid] = None; return None
        world[pid] = None      # guards against loops
        local = trs(v3(d.m_LocalPosition), v4(d.m_LocalRotation), v3(d.m_LocalScale))
        par = getattr(d.m_Father, "m_PathID", 0)
        pm = wm(par) if par else None
        m = mul(pm, local) if pm is not None else local
        world[pid] = m
        return m
    # detail levels: renderer -> set of output levels
    rby = {o.path_id: o for o in renderers}
    levels_of = {}
    for g in lodgroups:
        sets = []
        for L in list(getattr(g, "m_LODs", []) or []):
            ids = [getattr(getattr(r, "renderer", r), "m_PathID", 0) for r in getattr(L, "renderers", []) or []]
            sets.append([i for i in ids if i])
        real = []
        for s in sets:
            names = []
            for pid in s:
                try: names.append(getattr(deref(parse(rby[pid]).m_GameObject), "m_Name", "").lower())
                except Exception: pass
            if not any(("impostor" in n or "imposter" in n) for n in names): real.append(s)
            else:
                for pid in s: levels_of[pid] = set()
        if not real: continue
        for lvl in range(LEVELS):
            for pid in real[min(lvl, len(real) - 1)]: levels_of.setdefault(pid, set()).add(lvl)
        for s in real:
            for pid in s: levels_of.setdefault(pid, set())
    for ro in renderers:
        try:
            r = parse(ro)
            if not getattr(r, "m_Enabled", True): continue
            go = deref(r.m_GameObject)
            if go is None or not getattr(go, "m_IsActive", True): continue
            name = getattr(go, "m_Name", "?")
            if SKIP_NAME.search(name): stats["skipped"] += 1; continue
            in_lod = ro.path_id in levels_of
            lv = levels_of.get(ro.path_id, {0, 1, 2})
            if not lv: continue
            mf = trp = None
            for c in comps(go):
                if c.type.name == "MeshFilter" and mf is None: mf = parse(c)
                elif c.type.name == "Transform" and trp is None: trp = c.path_id
            if mf is None: continue
            mr = reader(mf.m_Mesh)
            if mr is None: continue
            md = mesh_data(mr)
            if not md: continue
            V, Nn, U, R, subs, Cc = md
            sbi = getattr(r, "m_StaticBatchInfo", None)
            first = int(getattr(sbi, "firstSubMesh", 0) or 0) if sbi is not None else 0
            count = int(getattr(sbi, "subMeshCount", 0) or 0) if sbi is not None else 0
            batched = count > 0
            use = list(range(first, first + count)) if batched else list(range(len(subs)))
            M = None if batched else wm(trp)
            nmat, det = (None, 1) if M is None else normal_matrix(M)
            if M is not None and nmat is None: continue
            mats = list(r.m_Materials or [])
            pc = piece(piece_root(trp)) if trp is not None else None
            Mloc = None
            if pc is not None and pc["inv"] is not None and 0 in lv:
                Mloc = pc["inv"] if M is None else mul(pc["inv"], M)
                nloc, dloc = normal_matrix(Mloc)
                if nloc is None: Mloc = None
            for si, smi in enumerate(use):
                if smi >= len(subs): continue
                tri = [tuple(t) for t in subs[smi]]
                got = add_piece(0, None, V, Nn, U, R, tri, M, nmat, det < 0)
                if not got: continue
                P, used, size, cx, cz = got
                mat = material(mats[min(si, len(mats) - 1)]) if mats else None
                if mat and mat.get("skip"): stats["skipped"] += 1; continue
                if not batched and abs(cx) < 15 and abs(cz) < 15: continue     # prefab content sitting at the origin, not placed in the world
                if mat and not mat.get("tex") and mat.get("color") is None:
                    g = guess_colour(name); mat = dict(mat, color=g) if g else mat
                vc = Cc if (mat and mat.get("vcol")) else None
                for level in sorted(lv):
                    if not in_lod and size < MIN_SIZE[level]: continue
                    emit(level, mat, P, used, Nn, U, R, tri, nmat, cx, cz, det < 0, vc, pc["i"] if pc else None)
                if pc is not None:
                    for k in range(3):
                        pc["lo"][k] = min(pc["lo"][k], min(p[k] for p in P)); pc["hi"][k] = max(pc["hi"][k], max(p[k] for p in P))
                    if Mloc is not None:
                        got_l = add_piece(0, None, V, Nn, U, R, tri, Mloc, nloc, dloc < 0)
                        if got_l: pc["lod0"].append((mat, got_l[0], got_l[1], Nn, U, R, tri, nloc, dloc < 0, vc))
            stats["objects"] += 1
        except Exception as e:
            if stats["errors"] < 15: log("   piece failed:", repr(e)[:200])
            stats["errors"] += 1
    # every piece goes in the list (for selecting, removing, moving); each new kind of piece is saved once at full detail
    for root_tr, pc in sorted(pieces.items(), key=lambda kv: kv[1]["i"]):
        if pc["lo"][0] > pc["hi"][0] or pc["W"] is None: continue
        tris0 = sum(len(x[6]) for x in pc["lod0"])
        tkey = None
        if tris0:
            tkey = f"{base_name(pc['name'])}|{tris0}"
            if tkey not in scenery_types:
                prims = {}
                for (mat, P, used, Nn, U, R, tri, nl, flip, vc) in pc["lod0"]:
                    mk = mat["key"] if mat else "none"
                    if mk not in prims: prims[mk] = (mat, Prim())
                    put_piece(prims[mk][1], P, used, Nn, U, R, tri, nl, flip, vc)
                fname = f"{safe(base_name(pc['name']))}_{len(scenery_types)}.glb"
                size = write_glb(os.path.join(CACHE, "scenery", "types", fname), prims, "../../tex/")
                if size:
                    lo = [min(p[k] for (_, P, *_r) in pc["lod0"] for p in P) for k in range(3)]
                    hi = [max(p[k] for (_, P, *_r) in pc["lod0"] for p in P) for k in range(3)]
                    scenery_types[tkey] = {"name": base_name(pc["name"]), "file": fname, "tris": tris0, "size": [round(hi[k] - lo[k], 2) for k in range(3)], "count": 0}
                else: tkey = None
        pos, rot, sc = decompose(pc["W"])
        c = [(pc["lo"][k] + pc["hi"][k]) / 2 for k in range(3)]
        rad = 0.5 * sum((pc["hi"][k] - pc["lo"][k]) ** 2 for k in range(3)) ** 0.5
        if tkey: scenery_types[tkey]["count"] += 1
        scenery_instances.append({"i": pc["i"], "name": pc["name"], "type": tkey, "pos": [round(v, 3) for v in pos], "rot": [round(v, 5) for v in rot],
                                  "scale": [round(v, 4) for v in sc], "c": [round(v, 2) for v in c], "r": round(rad, 2),
                                  "lo": [round(v, 2) for v in pc["lo"]], "hi": [round(v, 2) for v in pc["hi"]]})

# ---------------------------------------------------------------- glTF binary writer
def srgb_to_linear(c): return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
def write_glb(path, prims, tex_prefix=None):
    bin_ = bytearray(); views = []; accessors = []; gmats = []; textures = []; images = []; img_index = {}; prim_json = []
    def view(data, target=None):
        while len(bin_) % 4: bin_.append(0)
        off = len(bin_); bin_.extend(data)
        v = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target: v["target"] = target
        views.append(v); return len(views) - 1
    def acc(arr, comp, typ, count, target, minmax=None):
        a = {"bufferView": view(arr.tobytes(), target), "componentType": comp, "count": count, "type": typ}
        if minmax: a["min"], a["max"] = minmax
        accessors.append(a); return len(accessors) - 1
    for mk, (mat, pr) in prims.items():
        if pr.count == 0 or not pr.idx: continue
        xs = pr.p[0::3]; ys = pr.p[1::3]; zs = pr.p[2::3]
        attrs = {"POSITION": acc(pr.p, 5126, "VEC3", pr.count, 34962, ([min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)])),
                 "NORMAL": acc(pr.n, 5126, "VEC3", pr.count, 34962),
                 "TEXCOORD_0": acc(pr.uv, 5126, "VEC2", pr.count, 34962)}
        if mat and mat.get("atlas"): attrs["_RECT"] = acc(pr.rect, 5126, "VEC4", pr.count, 34962)
        if mat and mat.get("vcol") and len(pr.col) == pr.count * 3: attrs["COLOR_0"] = acc(pr.col, 5126, "VEC3", pr.count, 34962)
        if len(pr.inst) == pr.count: attrs["_INST"] = acc(pr.inst, 5126, "SCALAR", pr.count, 34962)
        ind = acc(pr.idx, 5125, "SCALAR", len(pr.idx), 34963)
        col = (mat or {}).get("color") or [0.6, 0.6, 0.58, 1]
        gm = {"name": (mat or {}).get("name", "none"), "pbrMetallicRoughness": {"baseColorFactor": [srgb_to_linear(c) for c in col[:3]] + [1.0], "metallicFactor": 0, "roughnessFactor": 1}}
        if mat and mat.get("tex"):
            if mat["tex"] not in img_index:
                images.append({"uri": (tex_prefix or "../tex/") + mat["tex"]}); textures.append({"source": len(images) - 1}); img_index[mat["tex"]] = len(textures) - 1
            gm["pbrMetallicRoughness"]["baseColorTexture"] = {"index": img_index[mat["tex"]]}
        if mat and mat.get("cutout"): gm["alphaMode"] = "MASK"; gm["alphaCutoff"] = 0.5; gm["doubleSided"] = True
        ex = {}
        if mat and mat.get("atlas"): ex["atlas"] = True
        if mat and mat.get("ramp") and mat.get("tex"):
            rp = mat["ramp"]; lin = lambda c: [srgb_to_linear(x) for x in c[:3]]
            ex["ramp"] = {"mode": rp["mode"], "a": lin(rp["a"]), "b": lin(rp["b"]), "c": lin(rp.get("c", rp["b"])), "p": rp.get("p", 0.5), "ch": rp.get("ch", 0)}
        elif mat and mat.get("ramp"):
            rp = mat["ramp"]; mid = [(rp["a"][i] + rp["b"][i]) / 2 for i in range(3)]
            gm["pbrMetallicRoughness"]["baseColorFactor"] = [srgb_to_linear(c) for c in mid] + [1.0]
        if ex: gm["extras"] = ex
        gmats.append(gm)
        prim_json.append({"attributes": attrs, "indices": ind, "material": len(gmats) - 1})
    if not prim_json: return 0
    doc = {"asset": {"version": "2.0", "generator": "WorldForge build_cache"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
           "meshes": [{"primitives": prim_json}], "materials": gmats, "accessors": accessors, "bufferViews": views,
           "buffers": [{"byteLength": len(bin_)}]}
    if images: doc["images"] = images; doc["textures"] = textures
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    while len(bin_) % 4: bin_.append(0)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<I4s", len(js), b"JSON")); f.write(js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\0")); f.write(bin_)
    return 12 + 16 + len(js) + len(bin_)

# ---------------------------------------------------------------- main
def unload(env, before_files, before_cabs):
    for k in list(getattr(env, "files", {}).keys()):
        if k not in before_files: env.files.pop(k, None)
    cabs = getattr(env, "cabs", None)
    if isinstance(cabs, dict):
        for k in list(cabs.keys()):
            if k not in before_cabs: cabs.pop(k, None)

# ---------------------------------------------------------------- placeable things (the game's Resources prefabs), full detail with textures
LOD_NAME = re.compile(r"(_|\s|^)LOD[1-9]\d*$", re.I)
PREFAB_MAX_VERTS = 120000
def export_prefabs(UnityPy):
    names_file = os.path.join(HERE, "app", "prefabs.json")
    wanted = json.load(open(names_file)) if os.path.exists(names_file) else {}
    norm = lambda n: re.sub(r"[^a-z0-9]", "", (n or "").lower())
    want = {norm(n): n for n in wanted}
    files = [os.path.join(DATA, f) for f in os.listdir(DATA) if f == "resources.assets" or (f.startswith("sharedassets") and f.endswith(".assets")) or f.startswith("globalgamemanagers")]
    files += [f + ".resS" for f in list(files) if os.path.exists(f + ".resS")]
    t0 = time.time()
    log("placeable things: loading the game's Resources (can take a few minutes)...")
    env = UnityPy.load(*sorted(set(files)))
    found = {}
    for obj in env.objects:
        if obj.type.name != "ResourceManager": continue
        try:
            rm = parse(obj)
            for path, pptr in pairs(rm.m_Container):
                k = norm(path.rsplit("/", 1)[-1])
                if k in want and want[k] not in found:
                    r = reader(pptr)
                    if r is not None and r.type.name == "GameObject": found[want[k]] = r
        except Exception as e:
            log("  ResourceManager read failed:", e)
    log(f"placeable things: {len(found)} of {len(wanted)} found ({time.time() - t0:.0f} s)")
    out_dir = os.path.join(CACHE, "prefabs"); os.makedirs(out_dir, exist_ok=True)
    index, failed = {}, 0
    for i, (name, gor) in enumerate(sorted(found.items())):
        try:
            prims = {}; nverts = [0]
            # renderers listed in a LODGroup's lower levels are skipped; keep LOD0
            def walk(go, M):
                if not getattr(go, "m_IsActive", True) and M is not None: return
                tr = mf = mr = smr = lodg = None
                for c in comps(go):
                    t = c.type.name
                    if t in ("Transform", "RectTransform") and tr is None: tr = parse(c)
                    elif t == "MeshFilter" and mf is None: mf = parse(c)
                    elif t == "MeshRenderer" and mr is None: mr = parse(c)
                    elif t == "SkinnedMeshRenderer" and smr is None: smr = parse(c)
                    elif t == "LODGroup" and lodg is None: lodg = parse(c)
                if tr is None: return
                local = trs(v3(tr.m_LocalPosition), v4(tr.m_LocalRotation), v3(tr.m_LocalScale))
                W = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]] if M is None else mul(M, local)     # the prefab root sits at the origin
                if lodg is not None:
                    for L in list(getattr(lodg, "m_LODs", []) or [])[1:]:
                        for r in getattr(L, "renderers", []) or []:
                            skip_r.add(getattr(getattr(r, "renderer", r), "m_PathID", 0))
                rend = mr or smr
                gname = getattr(go, "m_Name", "")
                if rend is not None and getattr(rend, "m_Enabled", True) and not LOD_NAME.search(gname) and not SKIP_NAME.search(gname):
                    mesh_r = reader(smr.m_Mesh) if (mr is None and smr is not None) else (reader(mf.m_Mesh) if mf is not None else None)
                    rid = None
                    for c in comps(go):
                        if c.type.name in ("MeshRenderer", "SkinnedMeshRenderer"): rid = c.path_id; break
                    md = mesh_data(mesh_r) if mesh_r is not None and rid not in skip_r else None
                    if md:
                        V, Nn, U, R, subs, Cc = md
                        nverts[0] += len(V)
                        if nverts[0] > PREFAB_MAX_VERTS: raise RuntimeError("too big")
                        nmat, det = normal_matrix(W)
                        if nmat is not None:
                            mats = list(rend.m_Materials or [])
                            for si, tri in enumerate(subs):
                                mat = material(mats[min(si, len(mats) - 1)]) if mats else None
                                if mat and mat.get("skip"): continue
                                tri = [tuple(t) for t in tri]
                                got = add_piece(0, None, V, Nn, U, R, tri, W, nmat, det < 0)
                                if not got: continue
                                P, used, size, cx, cz = got
                                mk = mat["key"] if mat else "none"
                                pr = prims.get(mk)
                                if pr is None: pr = prims[mk] = (mat, Prim())
                                put_piece(pr[1], P, used, Nn, U, R, tri, nmat, det < 0, Cc if (mat and mat.get("vcol")) else None)
                for ch in tr.m_Children:
                    ct = deref(ch)
                    cg = deref(ct.m_GameObject) if ct is not None else None
                    if cg is not None: walk(cg, W)
            skip_r = set()
            walk(parse(gor), None)
            if not prims: continue
            fn = re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".glb"
            if write_glb(os.path.join(out_dir, fn), prims): index[name] = fn
        except Exception as e:
            failed += 1
            if failed <= 10: log("  ", name, "failed:", repr(e)[:160])
        mesh_cache.clear()
        if i % 100 == 0: log(f"  placeable things {i}/{len(found)}, {len(index)} written, {time.time() - t0:.0f} s")
    json.dump(index, open(os.path.join(out_dir, "index.json"), "w"), separators=(",", ":"))
    log(f"placeable things: {len(index)} models written, {failed} skipped ({time.time() - t0:.0f} s)")

def main():
    import UnityPy
    os.makedirs(os.path.join(CACHE, "world"), exist_ok=True); os.makedirs(os.path.join(CACHE, "tex"), exist_ok=True)
    if "--prefabs-only" not in FLAGS and "--ground-only" not in FLAGS:
        import shutil; shutil.rmtree(os.path.join(CACHE, "scenery"), ignore_errors=True)
    os.makedirs(os.path.join(CACHE, "scenery", "types"), exist_ok=True)
    log("WorldForge cache builder | UnityPy", getattr(UnityPy, "__version__", "?"), "| game:", os.path.abspath(GAME), "| textures:", TEXTURES)
    if not os.path.isdir(AA):
        log("Can't find the game's map files at", AA)
        log("Pass the game folder (the one with \"A Township Tale_Data\" in it), e.g.  py build_cache.py \"C:\\Games\\A Township Tale\"")
        save_log(); sys.exit(1)
    t0 = time.time()
    if "--prefabs-only" in FLAGS:
        export_prefabs(UnityPy); save_log(); return
    if "--ground-only" in FLAGS:
        export_ground(UnityPy); save_log(); return
    try: open(os.path.join(CACHE, "terrain_material.txt"), "w").close()
    except Exception: pass
    export_terrain(UnityPy)
    try: export_ground(UnityPy)
    except Exception as e: log("ground: failed:", e)
    idx = build_index(UnityPy)
    env = UnityPy.Environment()
    loaded_shared = set()
    for i, fn in enumerate(idx["map"]):
        try:
            if TEXTURES:     # shared files this piece needs (materials, textures) stay loaded for the next pieces
                for cab in idx["deps"].get(fn, []):
                    dep = idx["cab"].get(cab)
                    if dep and dep != fn and dep not in loaded_shared:
                        env.load_file(os.path.join(AA, dep)); loaded_shared.add(dep)
            bf, bc = set(getattr(env, "files", {}).keys()), set((getattr(env, "cabs", None) or {}).keys())
            env.load_file(os.path.join(AA, fn))
            new = [f for k, f in env.files.items() if k not in bf]
            objs = []
            for f in new:
                for inner in (getattr(f, "files", {}) or {}).values():
                    objs.extend(getattr(inner, "objects", {}).values() if isinstance(getattr(inner, "objects", None), dict) else [])
            if not objs: objs = [o for o in env.objects if getattr(o.assets_file, "name", "").lower() in {c.lower() for c in cab_names_for(env, new)}]
            mesh_cache.clear()
            process_bundle(objs, fn)
            stats["bundles"] += 1
            unload(env, bf, bc)
        except Exception as e:
            log("  map file", fn, "failed:", repr(e)[:200])
        if i % 20 == 0:
            log(f"  map pieces {i}/{len(idx['map'])}: {stats['objects']} objects, triangles per level {stats['tris']}, {len(tex_files)} textures, {time.time() - t0:.0f} s")
    # write tiles
    for f in os.listdir(os.path.join(CACHE, "world")):
        if f.endswith(".glb"): os.remove(os.path.join(CACHE, "world", f))
    scenery_instances.sort(key=lambda e: e["i"])
    json.dump({"types": scenery_types, "instances": scenery_instances}, open(os.path.join(CACHE, "scenery", "index.json"), "w"), separators=(",", ":"))
    log(f"scenery: {len(scenery_instances)} pieces on the map, {len(scenery_types)} kinds")
    index = {"tile": TILE, "origin": -2048, "levels": LEVELS, "tiles": []}
    bykey = {}
    for (tx, tz, lvl), prims in tiles.items():
        fn = f"t_{tx}_{tz}_l{lvl}.glb"
        size = write_glb(os.path.join(CACHE, "world", fn), {mk: (materials_used.get(mk), pr) for mk, pr in prims.items()})
        if not size: continue
        e = bykey.setdefault((tx, tz), {"x": tx, "z": tz, "levels": [None] * LEVELS})
        e["levels"][lvl] = {"file": fn, "tris": sum(len(p.idx) // 3 for p in prims.values()), "bytes": size}
    index["tiles"] = sorted(bykey.values(), key=lambda e: (e["z"], e["x"]))
    json.dump(index, open(os.path.join(CACHE, "world", "index.json"), "w"), separators=(",", ":"))
    log(f"World done in {time.time() - t0:.0f} s: {len(index['tiles'])} tiles, {stats}")
    del env
    if "--no-prefabs" not in FLAGS:
        try: export_prefabs(UnityPy)
        except Exception: log("placeable things failed:", traceback.format_exc())
    open(os.path.join(CACHE, "materials.txt"), "w", encoding="utf-8").write("\n".join(sorted(mat_lines)))
    log(f"Done in {time.time() - t0:.0f} s")
    save_log()

def cab_names_for(env, files):
    out = []
    for f in files:
        for inner in (getattr(f, "files", {}) or {}).keys(): out.append(inner)
    return out

if __name__ == "__main__":
    try: main()
    except Exception:
        log(traceback.format_exc()); save_log(); raise
