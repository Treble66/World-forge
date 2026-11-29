"""
Exports the overworld's own scenery (buildings, trees, rocks, cliffs...) as low-detail models for the WorldForge map.
Run on the PC:   py export_world.py
Reads every map-chunk bundle in the game's StreamingAssets, keeps each object's LOWEST real level of detail, and writes
    WorldExport\\world_objects.bin   (records: name, colour, world-space vertices, triangles)
    WorldExport\\world_log.txt
Only reads the game files. Takes a while and needs a few GB of memory.
"""
import os, re, struct, sys, time, traceback, math
from array import array

HERE = os.path.dirname(os.path.abspath(__file__))
GAME = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "A Township Tale")
AA = os.path.join(GAME, "A Township Tale_Data", "StreamingAssets", "aa", "StandaloneWindows64")
OUT = os.path.join(HERE, "WorldExport")
MIN_SIZE = 1.2            # skip things smaller than this (metres, largest side): pebbles, twigs, grass tufts
SKIP_NAME = re.compile(r"(grass|twig|leaves_ground|leaf_litter|undergrowth|decal|impostor|collider|trigger|shadow|glow|particle|fx_|_fx|water_plane|volume)", re.I)

lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s, flush=True); lines.append(s)
def save_log():
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "world_log.txt"), "w", encoding="utf-8").write("\n".join(lines))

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
def key(p):
    try: return (getattr(p, "m_FileID", 0), getattr(p, "m_PathID", 0))
    except Exception: return None

# ---------------------------------------------------------------- small maths (column vectors, 4x4 as nested lists)
def trs(p, q, s):
    x, y, z, w = q
    r = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], p[i]] for i in range(3)] + [[0, 0, 0, 1]]
def mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
def v3(v):
    try: return [float(v.x), float(v.y), float(v.z)]
    except Exception: return [float(x) for x in list(v)[:3]]
def v4(v):
    try: return [float(v.x), float(v.y), float(v.z), float(v.w)]
    except Exception: return [float(x) for x in list(v)[:4]]

# ---------------------------------------------------------------- materials -> one colour each
tex_col, mat_col = {}, {}
def avg_colour(tex):
    k = (id(tex.assets_file) if hasattr(tex, "assets_file") else 0, getattr(tex, "path_id", None) or getattr(tex, "m_Name", ""))
    if k in tex_col: return tex_col[k]
    c = None
    try:
        img = tex.image.convert("RGB").resize((1, 1))
        c = [v / 255 for v in img.getpixel((0, 0))]
    except Exception:
        c = None
    tex_col[k] = c
    return c
def material_colour(mp):
    k = key(mp)
    if k in mat_col: return mat_col[k]
    col = [0.55, 0.55, 0.52]
    m = deref(mp)
    if m is not None:
        cols, texs = {}, {}
        try:
            props = m.m_SavedProperties
            for p in props.m_Colors or []:
                n, c = (p[0], p[1]) if isinstance(p, (tuple, list)) else (p.first, p.second)
                try: cols[n] = [float(c.r), float(c.g), float(c.b)]
                except Exception: pass
            for p in props.m_TexEnvs or []:
                n, t = (p[0], p[1]) if isinstance(p, (tuple, list)) else (p.first, p.second)
                texs[n] = t.m_Texture
        except Exception:
            pass
        base = None
        for n in ("_MainTex", "_BaseMap", "_Albedo", "_Sampler"):
            if n in texs:
                t = deref(texs[n])
                if t is not None:
                    base = avg_colour(t)
                    if base: break
        tint = cols.get("_Color") or cols.get("_BaseColor") or cols.get("_ColorB") or cols.get("_ColorA")
        if base and tint: col = [base[i] * tint[i] for i in range(3)]
        elif base: col = base
        elif tint: col = tint
    if m is None: col = None
    mat_col[k] = col
    return col
GUESS = [(r"leaf|leaves|bush|tree|fern|vine|foliage|hedge|moss|grass", [0.30, 0.45, 0.20]),
         (r"trunk|bark|log|stump|root", [0.38, 0.29, 0.20]),
         (r"roof", [0.45, 0.25, 0.20]),
         (r"wood|plank|fence|house|building|hall|tavern|shop|door|table|chair|bench|crate|barrel|cart|bridge|stair|post|beam|deck|shelf", [0.55, 0.42, 0.28]),
         (r"metal|iron|anvil|forge|pipe|gear|chain", [0.45, 0.46, 0.48]),
         (r"sand|dirt|path|mound", [0.55, 0.47, 0.34]),
         (r"water|river|pond|lake", [0.25, 0.42, 0.55]),
         (r"crystal|gem", [0.55, 0.45, 0.75]),
         (r"rock|stone|boulder|cliff|terrain_|wall|arch|slope|spire|ruin|brick|pillar|statue", [0.50, 0.49, 0.46])]
def guess_colour(name):
    n = (name or "").lower()
    for rx, c in GUESS:
        if re.search(rx, n): return c
    return [0.55, 0.53, 0.50]

# ---------------------------------------------------------------- meshes
mesh_cache = {}
def mesh_data(mr):
    k = (id(mr.assets_file), mr.path_id)
    if k in mesh_cache: return mesh_cache[k]
    out = None
    try:
        mesh = parse(mr)
        from UnityPy.helpers.MeshHelper import MeshHandler
        h = MeshHandler(mesh); h.process()
        verts = [tuple(map(float, v[:3])) for v in h.m_Vertices]
        subs = h.get_triangles()
        out = (verts, subs)
    except Exception as e:
        out = None
    mesh_cache[k] = out
    return out

# ---------------------------------------------------------------- output
os.makedirs(OUT, exist_ok=True)
fout = open(os.path.join(OUT, "world_objects.bin"), "wb")
fout.write(b"ATTW"); fout.write(struct.pack("<i", 1))
stats = {"objects": 0, "verts": 0, "tris": 0, "skipped_small": 0, "skipped_name": 0, "bundles": 0}
def emit(name, colour, verts, tris):
    if not tris: return
    nb = name.encode("utf-8")[:120]
    fout.write(struct.pack("<H", len(nb))); fout.write(nb)
    fout.write(struct.pack("<3f", *colour))
    fout.write(struct.pack("<ii", len(verts), len(tris)))
    a = array("f"); [a.extend(v) for v in verts]; fout.write(a.tobytes())
    b = array("I", tris); fout.write(b.tobytes())
    stats["objects"] += 1; stats["verts"] += len(verts); stats["tris"] += len(tris) // 3

def process_bundle(env_objects):
    # index the bundle's objects
    tr_of_go, go_of_tr, tr_data, lodgroups, renderers = {}, {}, {}, [], []
    for obj in env_objects:
        t = obj.type.name
        try:
            if t == "Transform":
                d = parse(obj)
                tr_data[obj.path_id] = d
            elif t == "LODGroup":
                lodgroups.append(parse(obj))
            elif t == "MeshRenderer":
                renderers.append(obj)
        except Exception:
            pass
    if not renderers: return 0
    rby = {o.path_id: o for o in renderers}
    # world matrices
    world = {}
    def wm(pid):
        if pid in world: return world[pid]
        d = tr_data.get(pid)
        if d is None: world[pid] = None; return None
        local = trs(v3(d.m_LocalPosition), v4(d.m_LocalRotation), v3(d.m_LocalScale))
        par = getattr(d.m_Father, "m_PathID", 0)
        m = local if not par else (mul(wm(par), local) if wm(par) is not None else local)
        world[pid] = m
        return m
    # which renderers to keep: in a LODGroup only the lowest real LOD
    keep, drop = set(), set()
    for g in lodgroups:
        lods = list(getattr(g, "m_LODs", []) or [])
        sets = []
        for L in lods:
            ids = []
            for r in getattr(L, "renderers", []) or []:
                rp = getattr(r, "renderer", r)
                pid = getattr(rp, "m_PathID", 0)
                if pid: ids.append(pid)
            sets.append(ids)
        for ids in sets: drop.update(ids)
        for ids in reversed(sets):
            if not ids: continue
            names = []
            for pid in ids:
                try:
                    go = deref(parse(rby[pid]).m_GameObject)
                    names.append(getattr(go, "m_Name", ""))
                except Exception: pass
            if any("impostor" in n.lower() for n in names): continue
            keep.update(ids); break
    n = 0
    for ro in renderers:
        if ro.path_id in drop and ro.path_id not in keep: continue
        try:
            r = parse(ro)
            if not getattr(r, "m_Enabled", True): continue
            go = deref(r.m_GameObject)
            name = getattr(go, "m_Name", "?")
            if go is not None and not getattr(go, "m_IsActive", True): continue
            if SKIP_NAME.search(name): stats["skipped_name"] += 1; continue
            mats = list(r.m_Materials or [])
            sbi = getattr(r, "m_StaticBatchInfo", None)
            first = int(getattr(sbi, "firstSubMesh", 0) or 0) if sbi is not None else 0
            count = int(getattr(sbi, "subMeshCount", 0) or 0) if sbi is not None else 0
            # the mesh: static batches use the combined mesh from the renderer's own batch, already in world space
            mesh_ptr = None; batched = False
            if count > 0:
                mesh_ptr = getattr(r, "m_StaticBatchRoot", None)
                # combined mesh hangs off the MeshFilter as usual
            mf = None
            for c in getattr(go, "m_Component", None) or []:
                p = getattr(c, "component", None) or (c[-1] if isinstance(c, (tuple, list)) else c)
                rr = reader(p)
                if rr is not None and rr.type.name == "MeshFilter":
                    mf = parse(rr); break
            if mf is None: continue
            mr = reader(mf.m_Mesh)
            if mr is None: continue
            md = mesh_data(mr)
            if not md: continue
            verts, subs = md
            if count > 0:
                batched = True
                use = list(range(first, first + count))
            else:
                use = list(range(len(subs)))
            # transform
            trp = None
            for c in getattr(go, "m_Component", None) or []:
                p = getattr(c, "component", None) or (c[-1] if isinstance(c, (tuple, list)) else c)
                rr = reader(p)
                if rr is not None and rr.type.name == "Transform": trp = rr.path_id; break
            M = None if batched else (wm(trp) if trp is not None else None)
            for si, smi in enumerate(use):
                if smi >= len(subs): continue
                tri = subs[smi]
                idx = sorted({i for t in tri for i in t})
                if not idx: continue
                remap = {v: k for k, v in enumerate(idx)}
                vs = []
                for i in idx:
                    x, y, z = verts[i]
                    if M is not None:
                        x, y, z = (M[0][0] * x + M[0][1] * y + M[0][2] * z + M[0][3],
                                   M[1][0] * x + M[1][1] * y + M[1][2] * z + M[1][3],
                                   M[2][0] * x + M[2][1] * y + M[2][2] * z + M[2][3])
                    vs.append((x, y, z))
                xs = [v[0] for v in vs]; ys = [v[1] for v in vs]; zs = [v[2] for v in vs]
                if max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)) < MIN_SIZE:
                    stats["skipped_small"] += 1; continue
                mat = mats[min(si, len(mats) - 1)] if mats else None
                col = material_colour(mat) if mat is not None else None
                if col is None or col == [0.55, 0.55, 0.52]: col = guess_colour(name)
                flat = [remap[i] for t in tri for i in t]
                emit(name, col, vs, flat)
                n += 1
        except Exception as e:
            if stats.get("errors", 0) < 10: log("   renderer failed:", repr(e)[:200])
            stats["errors"] = stats.get("errors", 0) + 1
    return n

def main():
    import UnityPy
    log("UnityPy", getattr(UnityPy, "__version__", "?"), "| bundles in", AA)
    files = sorted(f for f in os.listdir(AA) if f.endswith(".bundle"))
    t0 = time.time()
    done = 0
    # one bundle at a time keeps memory low; materials stored in other (shared) bundles fall back to a colour guessed from the name
    for fn in files:
        if os.path.getsize(os.path.join(AA, fn)) > 150_000_000: continue      # the huge shared asset bundles hold no map pieces
        try:
            env = UnityPy.load(os.path.join(AA, fn))
            objs = list(env.objects)
        except Exception as e:
            log("bundle", fn, "failed to open:", e); continue
        mesh_cache.clear()
        if not objs: continue
        # map content = static-batched meshes ("Chunk x-y_batched_mesh n" / "Combined Mesh") or chunk-named objects
        fname = fn
        chunky, nrend, roots = False, 0, []
        for o in objs:
            t = o.type.name
            if t == "MeshRenderer": nrend += 1
            elif t == "Mesh" and not chunky:
                try:
                    nm = parse(o).m_Name
                    if "_batched_mesh" in nm or nm.startswith("Combined Mesh"): chunky = True
                except Exception: pass
            elif t == "GameObject" and len(roots) < 3:
                try:
                    nm = parse(o).m_Name
                    roots.append(nm)
                    if re.match(r"(Chunk|chunk)[ _-]?\d", nm): chunky = True
                except Exception: pass
        log(f"bundle {fname[:40]}: {'MAP' if chunky else 'skip'}, {nrend} renderers, e.g. {roots}")
        if not chunky: continue
        stats["bundles"] += 1
        k = process_bundle(objs)
        done += 1
        if done % 10 == 0:
            log(f"{done} chunk bundles, {stats['objects']} objects, {stats['tris']} triangles, {time.time() - t0:.0f} s")
            fout.flush()
    fout.close()
    log("Done:", stats)
    save_log()

if __name__ == "__main__":
    try: main()
    except Exception:
        log(traceback.format_exc()); save_log(); raise
