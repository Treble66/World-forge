"""
export_meshpack.py - write the look of a PC prefab (its meshes, skinning, materials and textures) to one .meshpack file,
so a mod can give that look back to a copy of the game that lacks it (e.g. the Quest build, where the unfinished
Greater Gotera has its skeleton and colliders but no meshes).

    py export_meshpack.py "--root=Greater Gotera"

Finds the root GameObject with exactly that name in the PC game's main files and writes cache/meshpack/<name>.meshpack
(and a small <name>.txt listing what is inside). Uses build_cache.py's game path and helpers.

File format (little-endian; str = int32 byte length + UTF-8):
    "TUMP" int32 version(2) str rootName
    int32 nodeCount   { str path, 3f localPos, 4f localRot(xyzw), 3f localScale }      every transform under the root ("" = root)
    int32 texCount    { str name, int32 len, bytes png }
    int32 matCount    { str name, str shader, 4f colour, int32 texIndex(-1 none) }
    int32 rendCount   { str path, byte skinned, int32 n, n*int32 materialIndex,
                        str meshName, int32 vCount, v*3f pos, byte hasN [v*3f], byte hasUV [v*2f], byte hasCol [v*4f], byte extraUvCount { byte channel(1-7), byte dims(2-4), v*dims f },
                        int32 subCount { int32 n, n*int32 index },
                        if skinned: v*(4f weights, 4i bone indices), int32 bpCount bp*16f (column-major),
                                    int32 boneCount bones*str path, str rootBonePath, 3f boundsCentre, 3f boundsExtent }
"""
import io, os, re, sys, struct, traceback
import build_cache as bc

ROOT = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--root=")), "Greater Gotera")
OUT = os.path.join(bc.CACHE, "meshpack")
TEX_MAX = 1024


class W:
    def __init__(self): self.b = io.BytesIO()
    def i(self, v): self.b.write(struct.pack("<i", int(v)))
    def by(self, v): self.b.write(struct.pack("<B", 1 if v else 0))
    def f(self, *vs): self.b.write(struct.pack("<%df" % len(vs), *[float(x) for x in vs]))
    def s(self, t): d = (t or "").encode("utf-8"); self.i(len(d)); self.b.write(d)
    def raw(self, d): self.i(len(d)); self.b.write(d)


def tr_of(go, with_reader=False):
    r = next((c for c in bc.comps(go) if c.type.name in ("Transform", "RectTransform")), None)
    t = bc.parse(r) if r is not None else None
    return (r, t) if with_reader else t


def main():
    import UnityPy
    os.makedirs(OUT, exist_ok=True)
    files = [os.path.join(bc.DATA, f) for f in os.listdir(bc.DATA)
             if f == "resources.assets" or (f.startswith("sharedassets") and f.endswith(".assets")) or f.startswith("globalgamemanagers") or re.fullmatch(r"level\d+", f)]
    files += [f + ".resS" for f in list(files) if os.path.exists(f + ".resS")]
    bc.log(f"export_meshpack: looking for '{ROOT}' in {os.path.abspath(bc.GAME)}")
    env = UnityPy.load(*sorted(set(files)))
    root = None
    for o in env.objects:
        if o.type.name != "GameObject": continue
        try:
            if o.peek_name() != ROOT: continue
        except Exception: continue
        go = bc.parse(o); t = tr_of(go)
        if t is not None and getattr(t.m_Father, "m_PathID", 0) == 0: root = go; break
    if root is None: bc.log("not found:", ROOT); return

    nodes, rends = [], []                     # nodes: (path, tr); rends: (path, go)
    tr_path = {}                              # (file, path_id) of Transform -> path
    def walk(go, path):
        r, t = tr_of(go, True)
        if t is None: return
        nodes.append((path, t)); tr_path[(r.assets_file.name, r.path_id)] = path
        rends.append((path, go))
        for ch in t.m_Children:
            ct = bc.deref(ch); cg = bc.deref(ct.m_GameObject) if ct is not None else None
            if cg is not None: walk(cg, (path + "/" if path else "") + cg.m_Name)
    walk(root, "")

    def path_of_transform(pptr):
        r = bc.reader(pptr)
        if r is None: return None
        return tr_path.get((r.assets_file.name, r.path_id))

    w = W(); w.b.write(b"TUMP"); w.i(2); w.s(ROOT)
    w.i(len(nodes))
    for p, t in nodes:
        w.s(p); w.f(*bc.v3(t.m_LocalPosition)); w.f(*bc.v4(t.m_LocalRotation)); w.f(*bc.v3(t.m_LocalScale))

    texs, tex_idx, mats, mat_idx = [], {}, [], {}
    def texture(tr):
        k = (tr.assets_file.name, tr.path_id)
        if k in tex_idx: return tex_idx[k]
        try:
            tx = bc.parse(tr); img = tx.image
            sc = min(1.0, TEX_MAX / max(img.size))
            if sc < 1: img = img.resize((max(1, int(img.size[0] * sc)), max(1, int(img.size[1] * sc))))
            buf = io.BytesIO(); img.save(buf, "PNG"); texs.append((tx.m_Name, buf.getvalue())); tex_idx[k] = len(texs) - 1
        except Exception as e:
            bc.log("  texture failed:", repr(e)[:100]); tex_idx[k] = -1
        return tex_idx[k]
    def material(mp):
        r = bc.reader(mp)
        if r is None: return -1
        k = (r.assets_file.name, r.path_id)
        if k in mat_idx: return mat_idx[k]
        m = bc.parse(r); sh = bc.deref(m.m_Shader)
        shader = str(getattr(getattr(sh, "m_ParsedForm", None), "m_Name", getattr(sh, "m_Name", "")) or "")
        col = [1, 1, 1, 1]; ti = -1
        for n, c in bc.pairs(m.m_SavedProperties.m_Colors):
            if n in ("_Color", "_BaseColor"):
                try: col = [float(c.r), float(c.g), float(c.b), float(c.a)]
                except Exception: pass
        for n, te in bc.pairs(m.m_SavedProperties.m_TexEnvs):
            if n in ("_MainTex", "_BaseMap", "_Albedo") and ti < 0:
                tr = bc.reader(te.m_Texture)
                if tr is not None and tr.type.name == "Texture2D": ti = texture(tr)
        mats.append((m.m_Name, shader, col, ti)); mat_idx[k] = len(mats) - 1
        return mat_idx[k]

    out_r, listing = [], []
    from UnityPy.helpers.MeshHelper import MeshHandler
    for path, go in rends:
        mr = mf = smr = None
        for c in bc.comps(go):
            t = c.type.name
            if t == "MeshRenderer": mr = bc.parse(c)
            elif t == "MeshFilter": mf = bc.parse(c)
            elif t == "SkinnedMeshRenderer": smr = bc.parse(c)
        rend = smr or mr
        if rend is None or not getattr(rend, "m_Enabled", 1): continue
        if bc.LOD_NAME.search(go.m_Name): continue
        mesh_r = bc.reader(smr.m_Mesh) if smr is not None else (bc.reader(mf.m_Mesh) if mf is not None else None)
        if mesh_r is None: continue
        try:
            mesh = bc.parse(mesh_r); h = MeshHandler(mesh); h.process()
            V = [tuple(map(float, v[:3])) for v in h.m_Vertices]
            nv = len(V)
            N = [tuple(map(float, v[:3])) for v in (getattr(h, "m_Normals", None) or [])]
            U = [tuple(map(float, v[:2])) for v in (getattr(h, "m_UV0", None) or [])]
            C = getattr(h, "m_Colors", None) or []
            C = [tuple((list(map(float, c)) + [1, 1, 1, 1])[:4]) for c in C] if len(C) == nv else []
            if C and max(max(c[:3]) for c in C[:64]) > 1.5: C = [tuple(x / 255 for x in c) for c in C]
            subs = h.get_triangles()
            ms = [material(m) for m in (rend.m_Materials or [])]
            skinned = smr is not None
            if skinned and len(getattr(h, "m_BoneWeights", None) or []) != nv:
                skinned = False                           # a skinned renderer with no weights: draw it as a plain mesh where it sits
            rw = W(); rw.s(path); rw.by(skinned); rw.i(len(ms)); [rw.i(x) for x in ms]
            rw.s(getattr(mesh, "m_Name", "")); rw.i(nv); [rw.f(*v) for v in V]
            rw.by(len(N) == nv); [rw.f(*v) for v in N] if len(N) == nv else None
            rw.by(len(U) == nv); [rw.f(*v) for v in U] if len(U) == nv else None
            rw.by(bool(C)); [rw.f(*v) for v in C]
            extra = []                                   # uv1..uv7 (the atlas shaders read each part's atlas rectangle from uv3)
            for ch in range(1, 8):
                E = getattr(h, f"m_UV{ch}", None) or []
                if len(E) == nv and len(E[0]) >= 2: extra.append((ch, min(4, len(E[0])), E))
            rw.b.write(struct.pack("<B", len(extra)))
            for ch, dims, E in extra:
                rw.b.write(struct.pack("<BB", ch, dims))
                for e in E: rw.f(*[float(x) for x in list(e)[:dims]])
            rw.i(len(subs))
            for tri in subs:
                flat = [int(i) for t in tri for i in t]; rw.i(len(flat)); rw.b.write(struct.pack("<%di" % len(flat), *flat))
            if skinned:
                BW = getattr(h, "m_BoneWeights", None) or []; BI = getattr(h, "m_BoneIndices", None) or []
                if len(BW) != nv or len(BI) != nv: raise RuntimeError(f"no skin weights ({len(BW)}/{len(BI)} for {nv} verts)")
                for wt, bi in zip(BW, BI):
                    wt = (list(map(float, wt)) + [0, 0, 0, 0])[:4]; bi = (list(map(int, bi)) + [0, 0, 0, 0])[:4]
                    rw.f(*wt); rw.b.write(struct.pack("<4i", *bi))
                bps = list(getattr(mesh, "m_BindPose", None) or [])
                rw.i(len(bps))
                for m4 in bps:
                    e = lambda r, c: float(getattr(m4, f"e{r}{c}"))
                    rw.f(*[e(r, c) for c in range(4) for r in range(4)])        # column-major, as Unity's Matrix4x4 stores it
                bones = [path_of_transform(b) for b in smr.m_Bones]
                if any(b is None for b in bones): raise RuntimeError("a bone is outside the prefab")
                rw.i(len(bones)); [rw.s(b) for b in bones]
                rw.s(path_of_transform(smr.m_RootBone) or "")
                aabb = smr.m_AABB; rw.f(*bc.v3(aabb.m_Center)); rw.f(*bc.v3(aabb.m_Extent))
            out_r.append(rw.b.getvalue())
            listing.append(f"{'skinned' if skinned else 'mesh   '}  {path}  verts {nv}  uv channels {[0] + [e[0] for e in extra]}  materials {[mats[i][0] if i >= 0 else '-' for i in ms]}")
        except Exception as e:
            listing.append(f"FAILED   {path}: {repr(e)[:160]}"); bc.log("  ", path, "failed:", repr(e)[:160])

    w.i(len(texs))
    for n, d in texs: w.s(n); w.raw(d)
    w.i(len(mats))
    for n, sh, col, ti in mats: w.s(n); w.s(sh); w.f(*col); w.i(ti)
    w.i(len(out_r))
    for d in out_r: w.b.write(d)
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", ROOT)
    dst = os.path.join(OUT, name + ".meshpack")
    open(dst, "wb").write(w.b.getvalue())
    txt = [f"{ROOT}: {len(nodes)} transforms, {len(out_r)} renderers, {len(mats)} materials, {len(texs)} textures", ""] + listing + [""] + \
          [f"material {n}  shader {sh}  texture {texs[ti][0] if ti >= 0 else '-'}" for n, sh, col, ti in mats]
    open(os.path.join(OUT, name + ".txt"), "w", encoding="utf-8").write("\n".join(txt) + "\n")
    bc.log(f"wrote {dst} ({os.path.getsize(dst) // 1024} KB): {len(out_r)} renderers, {len(mats)} materials, {len(texs)} textures")


if __name__ == "__main__":
    try: main()
    except Exception: bc.log(traceback.format_exc())
    os.makedirs(bc.CACHE, exist_ok=True)
    open(os.path.join(bc.CACHE, "meshpack_log.txt"), "w", encoding="utf-8").write("\n".join(bc.lines))
