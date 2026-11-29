"""Diagnostic: is the overworld ground drawn by the Unity Terrain, or by meshes in the chunk bundles?
Run:  py probe_ground.py      -> WorldExport\\probe_ground.txt"""
import os, sys, random, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "A Township Tale", "A Township Tale_Data")
OUT = os.path.join(HERE, "WorldExport", "probe_ground.txt")
lines = []
def log(*a):
    s = " ".join(str(x) for x in a); print(s[:200], flush=True); lines.append(s)
import UnityPy
def parse(o):
    for n in ("parse_as_object", "read"):
        f = getattr(o, n, None)
        if f:
            try: return f()
            except TypeError: continue
def deref(p):
    try:
        if getattr(p, "m_PathID", 0) == 0: return None
        return parse(p.deref())
    except Exception: return None
def tree(o):
    try: return o.read_typetree() if hasattr(o, "read_typetree") else o.parse_as_dict()
    except Exception as e: return {"error": repr(e)}

try:
    env = UnityPy.load(*[os.path.join(DATA, f) for f in ("level4", "sharedassets4.assets", "level4.resS", "sharedassets4.assets.resS") if os.path.exists(os.path.join(DATA, f))])
    for obj in env.objects:
        if obj.type.name == "Terrain":
            d = tree(obj)
            go = None
            try: go = deref(parse(obj).m_GameObject)
            except Exception: pass
            keep = {k: v for k, v in d.items() if not isinstance(v, (list, dict)) or k in ("m_MaterialTemplate", "m_TerrainData")}
            log("TERRAIN on", getattr(go, "m_Name", "?"), "active", getattr(go, "m_IsActive", "?"), keep)
            try:
                mt = deref(parse(obj).m_MaterialTemplate)
                if mt is not None:
                    sh = deref(mt.m_Shader)
                    log("   material", mt.m_Name, "shader", getattr(getattr(sh, "m_ParsedForm", None), "m_Name", getattr(sh, "m_Name", "?")))
            except Exception as e:
                log("   material?", e)
        elif obj.type.name == "GameObject":
            try:
                g = parse(obj)
                n = g.m_Name.lower()
                if any(k in n for k in ("terrain", "ground", "megasplat", "landscape")):
                    log("GO", g.m_Name, "active", g.m_IsActive)
            except Exception: pass
except Exception:
    log(traceback.format_exc())

# chunk bundles: big flat meshes = ground pieces?
aa = os.path.join(DATA, "StreamingAssets", "aa", "StandaloneWindows64")
bundles = sorted(f for f in os.listdir(aa) if f.endswith(".bundle") and os.path.getsize(os.path.join(aa, f)) < 15_000_000)
random.seed(4); pick = random.sample(bundles, min(40, len(bundles)))
seen = 0
for b in pick:
    try:
        e = UnityPy.load(os.path.join(aa, b))
        for obj in e.objects:
            if obj.type.name != "MeshRenderer": continue
            try:
                r = parse(obj); go = deref(r.m_GameObject)
                mats = [deref(m) for m in r.m_Materials]
                names = []
                for m in mats:
                    if m is None: continue
                    sh = deref(m.m_Shader)
                    names.append(f"{m.m_Name} [{getattr(getattr(sh, 'm_ParsedForm', None), 'm_Name', getattr(sh, 'm_Name', '?'))}]")
                ext = None
                try:
                    bb = r.m_AABB if hasattr(r, "m_AABB") else None
                except Exception: bb = None
                gn = getattr(go, "m_Name", "?")
                low = gn.lower() + " " + " ".join(names).lower()
                if any(k in low for k in ("terrain", "ground", "megasplat", "splat", "landscape", "dirt")):
                    log("BUNDLE", b[:12], "renderer", gn, names)
                    seen += 1
            except Exception: pass
    except Exception as ex:
        log("bundle", b, "failed", ex)
log("ground-like renderers in 40 bundles:", seen)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
open(OUT, "w", encoding="utf-8").write("\n".join(lines))
print("written", OUT)
