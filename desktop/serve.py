"""WorldForge Desktop launcher: serves the editor and your local cache on http://127.0.0.1:8777 and opens your browser.
Only listens on this computer. Map files you save go into the maps folder here.
    py serve.py            (or double-click WorldForge.bat / run ./worldforge.sh)
    py serve.py --port 9000 --no-browser
"""
import json, os, re, sys, threading, time, webbrowser
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
APP, CACHE, MAPS, BUILDS = (os.path.join(HERE, d) for d in ("app", "cache", "maps", "buildings"))
WORLDS = os.path.join(HERE, "worlds")            # big worlds for the world viewer (worldview.html): worlds/<name>/meta.json, far.bin, g_*.bin
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8777
os.makedirs(MAPS, exist_ok=True); os.makedirs(BUILDS, exist_ok=True)
TYPES = {".glb": "model/gltf-binary", ".bin": "application/octet-stream", ".json": "application/json", ".js": "text/javascript",
         ".txt": "text/plain; charset=utf-8", ".html": "text/html; charset=utf-8", ".jpg": "image/jpeg", ".png": "image/png"}

def safe_name(n):
    n = os.path.basename(unquote(n))
    n = re.sub(r"[^A-Za-z0-9._ -]+", "_", n).strip(" .") or "map"
    if not n.endswith(".wfmap.json"): n += ".wfmap.json"
    return n

def build_name(n):
    """Building designs: <name>.wfbuild.json; the kept-pieces library is _library.wfpieces.json"""
    n = os.path.basename(unquote(n))
    if n in ("_library", "_library.wfpieces.json"): return "_library.wfpieces.json"
    n = re.sub(r"[^A-Za-z0-9._ -]+", "_", n).strip(" .") or "building"
    if not n.endswith(".wfbuild.json"): n += ".wfbuild.json"
    return n

import traceback
# ---- Minecraft converter (mcimport.py): one job at a time, run in the background; the editor polls /api/mc/job
MCJOB = {"state": "idle", "msg": "", "done": 0, "total": 0}
def mc_start(kind, fn):
    if MCJOB.get("state") == "running": return False
    MCJOB.clear(); MCJOB.update(state="running", kind=kind, msg="Starting...", done=0, total=0, started=time.time())
    def prog(msg, done=None, total=None):
        MCJOB["msg"] = msg
        if done is not None: MCJOB["done"], MCJOB["total"] = done, total
        print("[Minecraft]", msg, flush=True)
    def run():
        try: MCJOB["result"] = fn(prog); MCJOB["state"] = "done"
        except Exception as e:
            traceback.print_exc(); MCJOB["state"] = "error"; MCJOB["error"] = f"{type(e).__name__}: {e}"
    threading.Thread(target=run, daemon=True).start()
    return True
def mcimport():
    try:
        import mcimport as m; return m
    except ImportError as e:
        raise RuntimeError("The Minecraft converter needs numpy. Close WorldForge and run WorldForge.bat again (it installs it), or run: py -m pip install numpy") from e

class Handler(SimpleHTTPRequestHandler):
    def log_message(self, fmt, *a): pass
    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            print("Error while answering", getattr(self, "path", "?")); traceback.print_exc()
            try: self.send_json(500, {"error": "WorldForge hit an error, see its window"})
            except Exception: pass
    def send_json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def send_file(self, path):
        if not os.path.isfile(path): return self.send_json(404, {"error": "not found"})
        ext = os.path.splitext(path)[1].lower()
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-cache")      # always the newest cache and editor after a rebuild
        self.end_headers()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk: break
                self.wfile.write(chunk)
    def resolve(self, root, rel):
        p = os.path.normpath(os.path.join(root, rel.lstrip("/")))
        return p if p.startswith(root) else None
    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/api/maps":
            out = []
            for f in sorted(os.listdir(MAPS)):
                if f.endswith(".wfmap.json"):
                    out.append({"name": f, "modified": os.path.getmtime(os.path.join(MAPS, f))})
            return self.send_json(200, sorted(out, key=lambda m: -m["modified"]))
        if path.startswith("/api/maps/"):
            return self.send_file(os.path.join(MAPS, safe_name(path[len("/api/maps/"):])))
        if path == "/api/buildings":
            out = [{"name": f, "modified": os.path.getmtime(os.path.join(BUILDS, f))} for f in os.listdir(BUILDS) if f.endswith(".wfbuild.json")]
            return self.send_json(200, sorted(out, key=lambda m: -m["modified"]))
        if path.startswith("/api/buildings/"):
            return self.send_file(os.path.join(BUILDS, build_name(path[len("/api/buildings/"):])))
        if path == "/api/worlds":
            names = os.listdir(WORLDS) if os.path.isdir(WORLDS) else []
            out = sorted({d for d in names if os.path.isfile(os.path.join(WORLDS, d, "meta.json"))} | {d[:-4] for d in names if d.endswith(".zip")})
            return self.send_json(200, out)
        if path == "/api/mc/job": return self.send_json(200, MCJOB)
        if path == "/api/mc/worlds":
            try: return self.send_json(200, mcimport().worlds())
            except Exception as e: return self.send_json(200, {"error": str(e)})
        if path.startswith("/mc/"):                      # cache/mc/<name>/overview.png, info.json
            p = self.resolve(os.path.join(CACHE, "mc"), path[len("/mc/"):])
            return self.send_file(p) if p and os.path.basename(p) in ("overview.png", "info.json") else self.send_json(403, {"error": "no"})
        if path.startswith("/worlds/"):
            rel = path[len("/worlds/"):]
            p = self.resolve(WORLDS, rel)
            if p and os.path.isfile(p): return self.send_file(p)
            # a world can also be a single zip: worlds/<name>.zip holding meta.json, far.bin, g_*.bin
            name, _, inner = rel.partition("/")
            z = self.resolve(WORLDS, name + ".zip")
            if z and os.path.isfile(z) and inner:
                import zipfile
                try:
                    with zipfile.ZipFile(z) as zf: b = zf.read(inner)
                except KeyError: return self.send_json(404, {"error": "not found"})
                self.send_response(200); self.send_header("Content-Type", TYPES.get(os.path.splitext(inner)[1].lower(), "application/octet-stream"))
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
            return self.send_json(404, {"error": "not found"})
        if path.startswith("/cache/scenery/tex/"): path = "/cache/tex/" + path[len("/cache/scenery/tex/"):]
        if path.startswith("/cache/"):
            p = self.resolve(CACHE, path[len("/cache/"):])
            return self.send_file(p) if p else self.send_json(403, {"error": "no"})
        if path in ("", "/"): path = "/index.html"
        p = self.resolve(APP, path)
        return self.send_file(p) if p else self.send_json(403, {"error": "no"})
    def do_POST(self):
        path = unquote(urlparse(self.path).path)
        if path.startswith("/api/buildings/"): return self.save_building(path[len("/api/buildings/"):])
        if path in ("/api/mc/scan", "/api/mc/build"): return self.mc_post(path)
        if not path.startswith("/api/maps/"): return self.send_json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 200_000_000: return self.send_json(413, {"error": "map file too large"})
        body = self.rfile.read(n)
        try:
            m = json.loads(body)
            if m.get("format") != "worldforge-map": raise ValueError("not a WorldForge map")
        except Exception as e:
            return self.send_json(400, {"error": str(e)})
        name = safe_name(path[len("/api/maps/"):])
        dst = os.path.join(MAPS, name)
        with open(dst + ".tmp", "wb") as f: f.write(body)
        os.replace(dst + ".tmp", dst)
        return self.send_json(200, {"ok": True, "name": name, "path": dst})

def _save_building(self, rel):
    n = int(self.headers.get("Content-Length") or 0)
    if n > 100_000_000: return self.send_json(413, {"error": "too large"})
    body = self.rfile.read(n)
    try:
        m = json.loads(body)
        if m.get("format") not in ("worldforge-building", "worldforge-pieces"): raise ValueError("not a WorldForge building")
    except Exception as e:
        return self.send_json(400, {"error": str(e)})
    name = build_name(rel); dst = os.path.join(BUILDS, name)
    with open(dst + ".tmp", "wb") as f: f.write(body)
    os.replace(dst + ".tmp", dst)
    return self.send_json(200, {"ok": True, "name": name, "path": dst})
Handler.save_building = _save_building

def _mc_post(self, path):
    n = int(self.headers.get("Content-Length") or 0)
    try: q = json.loads(self.rfile.read(min(n, 1_000_000)) or b"{}")
    except Exception: return self.send_json(400, {"error": "bad request"})
    try: m = mcimport()
    except Exception as e: return self.send_json(200, {"error": str(e)})
    if path == "/api/mc/scan":
        src = os.path.expanduser(str(q.get("path", "")).strip().strip('"'))
        if not src or not os.path.exists(src): return self.send_json(200, {"error": "That folder or zip wasn't found: " + (src or "(empty)")})
        ok = mc_start("scan", lambda prog: {k: v for k, v in m.scan(src, q.get("name") or None, prog, viewer=q.get("viewer", True) is not False).items() if k != "sites"})
    else:
        try:
            name = str(q["name"]); rect = [float(v) for v in q["rect"]][:4]
            kw = dict(file=q.get("file") or None, sea_m=float(q.get("sea", 100)), vscale=float(q.get("vscale", 1)), trees=bool(q.get("trees", True)),
                      peaks=bool(q.get("peaks", True)), peak_h=float(q.get("peakH", 220)), smooth=int(q.get("smooth", 1)))
        except Exception as e: return self.send_json(400, {"error": "bad request: " + str(e)})
        ok = mc_start("build", lambda prog: m.build(name, rect, progress=prog, **kw))
    return self.send_json(200, {"ok": ok} if ok else {"error": "The converter is still busy with the last job."})
Handler.mc_post = _mc_post

def main():
    if not os.path.exists(os.path.join(CACHE, "terrain.bin")):
        print("There's no cache yet. Run:  py build_cache.py   (it reads your game files; WorldForge.bat runs it for you)")
    srv, port = None, PORT
    for port in range(PORT, PORT + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler); break
        except OSError:
            if port == PORT:
                print(f"Port {PORT} is taken, probably by an older WorldForge window that's still open (close it to free it). Using another port.")
    if srv is None:
        print("Couldn't find a free port between", PORT, "and", PORT + 19); return
    url = f"http://127.0.0.1:{port}/"
    print("WorldForge Desktop is running at", url)
    print("Saved maps go in", MAPS)
    print("Close this window to stop it.")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass

if __name__ == "__main__":
    main()
