"""
dump_assets.py - dump EVERYTHING the game has under a name: models, textures and sprites, plus the settings inside its
scripts (ScriptableObjects and MonoBehaviours, e.g. how a mould is defined), and whatever those settings point at.

    python3 dump_assets.py --find=mould|mold                   (regex on the object's name, case-insensitive)

Writes cache/dump/<search>/ :
    index.txt          every match: type, name, game file
    objects/*.json     the fields of every matching script/ScriptableObject/GameObject (components and children)
    models/*.glb       matching prefabs (whole object, with materials) and loose meshes
    textures/*.png     matching textures and sprites, and any a matching script points at
and zips it all into cache/dump_<search>.zip, ready to send.
Uses build_cache.py's game path and helpers, so it sits next to that file.
"""
import os, re, sys, json, time, zipfile, traceback, subprocess
import build_cache as bc
import find_models as fm

FIND = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--find=")), r"mould|mold")
# "chain+rope+joint" = any of them ("+" because PowerShell/cmd treat "|" as a pipe, and cmd splits arguments at commas)
FIND = "|".join(x.strip() for x in re.split(r"[,+]", FIND) if x.strip()) or r"mould|mold"
PAT = re.compile(FIND, re.I)
TAG = re.sub(r"[^A-Za-z0-9]+", "_", FIND).strip("_")[:40] or "dump"
OUT = os.path.join(bc.CACHE, "dump", TAG)
MAX_OBJ = 4000
seen, index = set(), []


def safe(n): return re.sub(r"[^A-Za-z0-9_.-]+", "_", n or "unnamed")[:80]


def typetree_gen(UnityPy):
    """Script fields need the game's script layouts. Newer UnityPy can read them from the game's own DLLs with
    TypeTreeGeneratorAPI; install it on first use (into the same private Python WorldForge uses)."""
    try:
        from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
    except Exception:
        bc.log("this UnityPy is too old to read script fields; updating it")
        subprocess.call([sys.executable, "-m", "pip", "install", "-q", "--upgrade", "UnityPy"])
        bc.log("  please run the command again (UnityPy was updated)"); return None
    try:
        import TypeTreeGeneratorAPI  # noqa
    except Exception:
        bc.log("installing TypeTreeGeneratorAPI (one time, lets UnityPy read script fields)")
        subprocess.call([sys.executable, "-m", "pip", "install", "-q", "TypeTreeGeneratorAPI"])
    try:
        ver = None
        env = UnityPy.load(os.path.join(bc.DATA, "globalgamemanagers"))
        for f in env.files.values(): ver = ver or getattr(f, "unity_version", None)
        gen = TypeTreeGenerator(ver or "2020.3.23f1")
        gen.load_local_game(bc.GAME)
        bc.log("script fields: reading layouts from the game's DLLs (Unity", ver, ")")
        return gen
    except Exception as e:
        bc.log("script fields unavailable:", repr(e)[:200], "- dumping raw bytes for scripts instead"); return None


def tree_of(obj):
    try: return obj.read_typetree()
    except Exception:
        try:
            raw = obj.get_raw_data(); return {"_raw_hex": raw.hex(), "_size": len(raw)}
        except Exception as e: return {"_error": repr(e)[:200]}


def refs_of(obj, limit=60):
    """Everything a script's fields point at (sprites, meshes, other assets), read through UnityPy's own pointers."""
    out, seen_ids = [], set()
    try: root = bc.parse(obj)
    except Exception: return out
    def walk(v, d):
        if len(out) >= limit or d > 8: return
        if hasattr(v, "m_PathID") and hasattr(v, "deref"):
            if v.m_PathID and v.m_PathID not in seen_ids:
                seen_ids.add(v.m_PathID); r = bc.reader(v)
                if r is not None: out.append(r)
            return
        if isinstance(v, (list, tuple)):
            for x in v: walk(x, d + 1)
        elif isinstance(v, dict):
            for x in v.values(): walk(x, d + 1)
        elif hasattr(v, "__dict__") and not isinstance(v, (str, bytes, int, float)):
            for k, x in vars(v).items():
                if k in ("m_GameObject", "assets_file", "reader", "object_reader"): continue
                walk(x, d + 1)
    walk(root, 0); return out


def _all_files(env):
    """Every serialized file the environment holds, including those inside bundles, by lower-case name."""
    out = {}
    def walk(f, name):
        sub = getattr(f, "files", None)
        if isinstance(sub, dict):
            for k, v in sub.items(): walk(v, k)
        if hasattr(f, "objects") and isinstance(getattr(f, "objects"), dict): out[os.path.basename(str(name)).lower()] = f
    for k, v in getattr(env, "files", {}).items(): walk(v, k)
    return out


def script_name(obj):
    """The MonoBehaviour's class name. Works without script layouts too: the m_Script pointer sits at a fixed place
    at the start of every MonoBehaviour (after m_GameObject and m_Enabled), and the MonoScript it points at is plain."""
    try:
        s = bc.deref(bc.parse(obj).m_Script)
        n = getattr(s, "m_ClassName", None)
        if n: return (getattr(s, "m_Namespace", "") + "." if getattr(s, "m_Namespace", "") else "") + n
    except Exception: pass
    try:
        import struct
        raw = obj.get_raw_data(); big = getattr(obj.reader, "endian", "<") == ">"
        e = ">" if big else "<"
        fid, pid = struct.unpack(e + "iq", raw[16:28])
        af = obj.assets_file
        if fid == 0: target = af
        else:
            ext = os.path.basename(af.externals[fid - 1].path).lower()
            env = getattr(af, "environment", None) or getattr(getattr(af, "parent", None), "environment", None)
            files = _all_files(env) if env is not None else {}
            target = files.get(ext) or next((v for k, v in files.items() if k.endswith(ext) or ext.endswith(k)), None)
        if target is None: return f"?script {fid}:{pid}"
        ms = target.objects.get(pid)
        if ms is None: return f"?script {fid}:{pid}"
        d = ms.read()
        ns = getattr(d, "m_Namespace", "") or ""
        return (ns + "." if ns else "") + (getattr(d, "m_ClassName", None) or getattr(d, "m_Name", "?"))
    except Exception as ex:
        return f"?script ({repr(ex)[:60]})"


def dump_obj(obj, fn, why, depth=0):
    key = (getattr(obj.assets_file, "name", ""), obj.path_id)
    if key in seen or len(seen) > MAX_OBJ: return
    seen.add(key)
    t = obj.type.name; n = fm.name_of(obj) or f"{t}_{obj.path_id}"
    try:
        if t in ("Texture2D", "Sprite"):
            img = bc.parse(obj).image
            p = os.path.join(OUT, "textures", f"{safe(n)}_{obj.path_id % 100000}.png"); img.save(p)
            index.append(f"{t:16} {n}  ({fn}){why}  -> textures/{os.path.basename(p)}"); return
        if t == "Mesh":
            md = bc.mesh_data(obj)
            if md:
                V, Nn, U, R, subs, Cc = md; I = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]; nmat, det = bc.normal_matrix(I); prims = {}
                for si, tri in enumerate(subs):
                    tri = [tuple(x) for x in tri]; got = bc.add_piece(0, None, V, Nn, U, R, tri, I, nmat, False)
                    if not got: continue
                    P, used, size, cx, cz = got; p = prims.setdefault(f"sub{si}", (None, bc.Prim())); bc.put_piece(p[1], P, used, Nn, U, R, tri, nmat, False, None)
                g = f"{safe(n)}_{obj.path_id % 100000}.glb"
                if prims and bc.write_glb(os.path.join(OUT, "models", g), prims, "../../../tex/"): index.append(f"{t:16} {n}  ({fn}){why}  -> models/{g}"); return
            index.append(f"{t:16} {n}  ({fn}){why}  [unreadable mesh]"); return
        if t == "GameObject":
            go = bc.parse(obj); info = {"name": n, "file": fn, "components": [], "children": []}
            def walk(g, d, node):
                for c in bc.comps(g):
                    tree = tree_of(c); entry = {"type": c.type.name}
                    if c.type.name == "MonoBehaviour": entry["script"] = script_name(c)
                    entry["fields"] = tree; node["components"].append(entry)
                    if c.type.name == "MonoBehaviour" and depth == 0:
                        for r in refs_of(c, 40):
                            if r.type.name in ("Texture2D", "Sprite", "Mesh", "MonoBehaviour"): dump_obj(r, fn, f"   <- {n}", depth + 1)
                tr = next((bc.parse(c) for c in bc.comps(g) if c.type.name in ("Transform", "RectTransform")), None)
                if tr is None or d > 12: return
                for ch in tr.m_Children:
                    ct = bc.deref(ch); cg = bc.deref(ct.m_GameObject) if ct is not None else None
                    if cg is not None:
                        sub = {"name": getattr(cg, "m_Name", ""), "components": [], "children": []}; node["children"].append(sub); walk(cg, d + 1, sub)
            walk(go, 0, info)
            j = f"{safe(n)}_{obj.path_id % 100000}.json"
            json.dump(info, open(os.path.join(OUT, "objects", j), "w", encoding="utf-8"), indent=1, default=str)
            res = None
            try:
                tr = next((bc.parse(c) for c in bc.comps(go) if c.type.name in ("Transform", "RectTransform")), None)
                if tr is not None and getattr(tr.m_Father, "m_PathID", 0) == 0:
                    bc.mesh_cache.clear(); old = fm.OUT; fm.OUT = os.path.join(OUT, "models"); res = fm.export_root(n, go, fn); fm.OUT = old
            except Exception: res = None
            index.append(f"{t:16} {n}  ({fn}){why}  -> objects/{j}" + (f" + models/{res[0]}" if res else "")); return
        if t == "MonoBehaviour":
            tree = tree_of(obj); sc = script_name(obj)
            j = f"{safe(n)}_{obj.path_id % 100000}.json"
            json.dump({"name": n, "script": sc, "file": fn, "fields": tree}, open(os.path.join(OUT, "objects", j), "w", encoding="utf-8"), indent=1, default=str)
            index.append(f"{t:16} {n}  [{sc}]  ({fn}){why}  -> objects/{j}")
            if depth < 2:
                for r in refs_of(obj, 60):
                    if r.type.name in ("Texture2D", "Sprite", "Mesh", "MonoBehaviour", "GameObject"): dump_obj(r, fn, f"   <- {n}", depth + 1)
            return
        if t in ("Material", "TextAsset", "AnimationClip"):
            j = f"{safe(n)}_{obj.path_id % 100000}.json"
            json.dump({"name": n, "type": t, "file": fn, "fields": tree_of(obj)}, open(os.path.join(OUT, "objects", j), "w", encoding="utf-8"), indent=1, default=str)
            index.append(f"{t:16} {n}  ({fn}){why}  -> objects/{j}")
    except Exception as e:
        index.append(f"{t:16} {n}  ({fn}){why}  failed: {repr(e)[:120]}")


def scan(env, fn):
    for obj in env.objects:
        if obj.type.name not in ("GameObject", "MonoBehaviour", "Texture2D", "Sprite", "Mesh", "Material", "TextAsset"): continue
        n = fm.name_of(obj)
        if n and PAT.search(n): dump_obj(obj, fn, "")


def main():
    import UnityPy
    for d in ("objects", "models", "textures"): os.makedirs(os.path.join(OUT, d), exist_ok=True)
    os.makedirs(os.path.join(bc.CACHE, "tex"), exist_ok=True)
    gen = typetree_gen(UnityPy); t0 = time.time()
    bc.log(f"dump_assets: everything named /{FIND}/ in {os.path.abspath(bc.GAME)}")
    files = [os.path.join(bc.DATA, f) for f in os.listdir(bc.DATA)
             if f == "resources.assets" or (f.startswith("sharedassets") and f.endswith(".assets")) or f.startswith("globalgamemanagers") or re.fullmatch(r"level\d+", f)]
    files += [f + ".resS" for f in list(files) if os.path.exists(f + ".resS")]
    env = UnityPy.load(*sorted(set(files)))
    if gen: env.typetree_generator = gen
    scan(env, "main game files"); del env
    bc.log(f"main game files done: {len(index)} so far ({time.time() - t0:.0f} s)")
    idx = bc.build_index(UnityPy); names = sorted(idx["deps"].keys())
    for i, fn in enumerate(names):
        try:
            env = UnityPy.load(os.path.join(bc.AA, fn))
            hit = any(PAT.search(fm.name_of(o) or "") for o in env.objects if o.type.name in ("GameObject", "MonoBehaviour", "Texture2D", "Sprite", "Mesh", "Material", "TextAsset"))
            del env
            if hit:
                env = UnityPy.Environment()
                if gen: env.typetree_generator = gen
                for cab in idx["deps"].get(fn, []):
                    dep = idx["cab"].get(cab)
                    if dep and dep != fn: env.load_file(os.path.join(bc.AA, dep))
                env.load_file(os.path.join(bc.AA, fn)); scan(env, fn); del env
        except Exception as e:
            bc.log("  bundle", fn, "failed:", repr(e)[:160])
        if i % 50 == 0: bc.log(f"  bundles {i}/{len(names)}, {len(index)} things, {time.time() - t0:.0f} s")
    open(os.path.join(OUT, "index.txt"), "w", encoding="utf-8").write("\n".join(sorted(index)) + "\n")
    # the textures the prefab models use live in cache/tex; copy the ones referenced so the zip is complete
    zp = os.path.join(bc.CACHE, f"dump_{TAG}.zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, fs in os.walk(OUT):
            for f in fs: z.write(os.path.join(root, f), os.path.relpath(os.path.join(root, f), os.path.join(bc.CACHE, "dump")))
        for root, _, fs in os.walk(os.path.join(OUT, "models")):
            for f in fs:
                if not f.endswith(".glb"): continue
                txt = open(os.path.join(root, f), "rb").read()
                for m in set(re.findall(rb"\.\./(?:\.\./)*tex/([^\"]+?\.png)", txt)):
                    p = os.path.join(bc.CACHE, "tex", m.decode())
                    if os.path.exists(p): z.write(p, os.path.join("tex", m.decode()))
        z.writestr("log.txt", "\n".join(bc.lines))
    bc.log(f"dump_assets: {len(index)} things written to {OUT} and {zp} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    try: main()
    except Exception: bc.log(traceback.format_exc())
    os.makedirs(bc.CACHE, exist_ok=True)
    open(os.path.join(bc.CACHE, "dump_log.txt"), "w", encoding="utf-8").write("\n".join(bc.lines))
