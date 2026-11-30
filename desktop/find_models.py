"""
find_models.py - search ALL of the game's files (not only the Resources prefabs) for models by name, and export them to GLB.

Use it for things the normal cache doesn't have, such as the player's body.

    python3 find_models.py --find=player|avatar|body           (regex on the object's name, case-insensitive)
    python3 find_models.py --find=player --all                 (also objects with no skinned mesh)

Writes cache/found/<name>.glb (textures in cache/tex) and cache/found/found.txt, which lists every match and the file it came from.
Uses the same game path and helpers as build_cache.py, so put it next to that file.
"""
import os, re, sys, time, json, traceback
import build_cache as bc

FIND = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--find=")), r"player|avatar|body|torso|customi[sz]")
ALL = "--all" in sys.argv
MAX_EXPORT = 60
PAT = re.compile(FIND, re.I)
OUT = os.path.join(bc.CACHE, "found")


def name_of(obj):
    try:
        n = obj.peek_name()
        if n is not None: return n
    except Exception: pass
    try: return bc.parse(obj).m_Name
    except Exception: return ""


def export_root(name, go, fn):
    """Same walk as build_cache.export_prefabs, but skinned meshes count too (they're exported in their bind pose)."""
    prims = {}; info = {"verts": 0, "skinned": 0}
    skip_r = set()
    def walk(g, M):
        tr = mf = mr = smr = lodg = None
        for c in bc.comps(g):
            t = c.type.name
            if t in ("Transform", "RectTransform") and tr is None: tr = bc.parse(c)
            elif t == "MeshFilter" and mf is None: mf = bc.parse(c)
            elif t == "MeshRenderer" and mr is None: mr = bc.parse(c)
            elif t == "SkinnedMeshRenderer" and smr is None: smr = bc.parse(c)
            elif t == "LODGroup" and lodg is None: lodg = bc.parse(c)
        if tr is None: return
        local = bc.trs(bc.v3(tr.m_LocalPosition), bc.v4(tr.m_LocalRotation), bc.v3(tr.m_LocalScale))
        W = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]] if M is None else bc.mul(M, local)
        if lodg is not None:
            for L in list(getattr(lodg, "m_LODs", []) or [])[1:]:
                for r in getattr(L, "renderers", []) or []: skip_r.add(getattr(getattr(r, "renderer", r), "m_PathID", 0))
        rend = mr or smr
        if rend is not None and not bc.LOD_NAME.search(getattr(g, "m_Name", "")):
            mesh_r = bc.reader(smr.m_Mesh) if (mr is None and smr is not None) else (bc.reader(mf.m_Mesh) if mf is not None else None)
            md = bc.mesh_data(mesh_r) if mesh_r is not None else None
            if md:
                V, Nn, U, R, subs, Cc = md
                info["verts"] += len(V); info["skinned"] += 1 if smr is not None else 0
                nmat, det = bc.normal_matrix(W)
                if nmat is not None:
                    mats = list(rend.m_Materials or [])
                    for si, tri in enumerate(subs):
                        mat = bc.material(mats[min(si, len(mats) - 1)]) if mats else None
                        tri = [tuple(t) for t in tri]
                        got = bc.add_piece(0, None, V, Nn, U, R, tri, W, nmat, det < 0)
                        if not got: continue
                        P, used, size, cx, cz = got
                        mk = mat["key"] if mat else "none"
                        pr = prims.get(mk)
                        if pr is None: pr = prims[mk] = (mat, bc.Prim())
                        bc.put_piece(pr[1], P, used, Nn, U, R, tri, nmat, det < 0, Cc if (mat and mat.get("vcol")) else None)
        for ch in tr.m_Children:
            ct = bc.deref(ch)
            cg = bc.deref(ct.m_GameObject) if ct is not None else None
            if cg is not None: walk(cg, W)
    walk(go, None)
    if not prims: return None
    out = re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".glb"
    if bc.write_glb(os.path.join(OUT, out), prims, "../tex/"): return out, info
    return None


def scan(objs, fn, found, exported):
    for obj in objs:
        if obj.type.name != "GameObject": continue
        n = name_of(obj)
        if not n or not PAT.search(n): continue
        try:
            go = bc.parse(obj)
            tr = next((bc.parse(c) for c in bc.comps(go) if c.type.name in ("Transform", "RectTransform")), None)
            if tr is None or getattr(tr.m_Father, "m_PathID", 0) != 0: continue          # roots only (whole models)
            key = n + "|" + fn
            if key in found: continue
            res = None
            if len(exported) < MAX_EXPORT:
                bc.mesh_cache.clear()
                res = export_root(n, go, fn)
            if res and (ALL or res[1]["skinned"]):
                exported.append(res[0]); found[key] = f"{n}  ({fn})  -> {res[0]}  verts {res[1]['verts']}, skinned parts {res[1]['skinned']}"
            elif res:
                os.remove(os.path.join(OUT, res[0])); found[key] = f"{n}  ({fn})  [no skinned mesh, not kept; use --all]"
            else:
                found[key] = f"{n}  ({fn})  [no mesh]"
            bc.log("  found", found[key])
        except Exception as e:
            bc.log("  ", n, "failed:", repr(e)[:160])


def main():
    import UnityPy
    os.makedirs(OUT, exist_ok=True); os.makedirs(os.path.join(bc.CACHE, "tex"), exist_ok=True)
    t0 = time.time(); found, exported = {}, []
    bc.log(f"find_models: looking for /{FIND}/ in {os.path.abspath(bc.GAME)}")
    # 1. the main game files (Resources, shared assets, scenes)
    files = [os.path.join(bc.DATA, f) for f in os.listdir(bc.DATA)
             if f == "resources.assets" or (f.startswith("sharedassets") and f.endswith(".assets")) or f.startswith("globalgamemanagers") or re.fullmatch(r"level\d+", f)]
    files += [f + ".resS" for f in list(files) if os.path.exists(f + ".resS")]
    env = UnityPy.load(*sorted(set(files)))
    scan(env.objects, "main game files", found, exported)
    del env
    bc.log(f"main game files done ({time.time() - t0:.0f} s)")
    # 2. every addressable bundle, each with the shared files it depends on
    idx = bc.build_index(UnityPy)
    names = sorted(idx["deps"].keys())
    for i, fn in enumerate(names):
        try:
            env = UnityPy.load(os.path.join(bc.AA, fn))           # quick look at the names first
            hit = any(o.type.name == "GameObject" and PAT.search(name_of(o) or "") for o in env.objects)
            del env
            if hit:                                                # then again with the shared files its materials and textures live in
                env = UnityPy.Environment()
                for cab in idx["deps"].get(fn, []):
                    dep = idx["cab"].get(cab)
                    if dep and dep != fn: env.load_file(os.path.join(bc.AA, dep))
                env.load_file(os.path.join(bc.AA, fn))
                scan(env.objects, fn, found, exported)
                del env
        except Exception as e:
            bc.log("  bundle", fn, "failed:", repr(e)[:160])
        if i % 50 == 0: bc.log(f"  bundles {i}/{len(names)}, {len(found)} matches, {time.time() - t0:.0f} s")
    open(os.path.join(OUT, "found.txt"), "w", encoding="utf-8").write("\n".join(sorted(found.values())) + "\n")
    bc.log(f"find_models: {len(found)} matches, {len(exported)} exported to {OUT} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    try: main()
    except Exception: bc.log(traceback.format_exc())
