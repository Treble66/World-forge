"""world_objects.bin (from export_world.py) -> site/world/tile_X_Z.bin (256 m tiles) + site/world/index.json
Per tile: int16 positions relative to the tile box, uint8 rgb per vertex, uint16/uint32 indices."""
import sys, struct, json, os, collections
import numpy as np
SRC, OUT = sys.argv[1], sys.argv[2]
TILE = 256
b = open(SRC, 'rb').read(); assert b[:4] == b'ATTW'
o = 8; recs = []
while o < len(b):
    n = struct.unpack_from('<H', b, o)[0]; o += 2; name = b[o:o + n].decode('utf-8', 'replace'); o += n
    col = struct.unpack_from('<3f', b, o); o += 12
    nv, ni = struct.unpack_from('<ii', b, o); o += 8
    v = np.frombuffer(b, '<f4', nv * 3, o).reshape(-1, 3); o += nv * 12
    i = np.frombuffer(b, '<u4', ni, o); o += ni * 4
    recs.append((name, col, v, i))
print(len(recs), 'records')
tiles = collections.defaultdict(list); dropped = collections.Counter()
for name, col, v, i in recs:
    c = (v.min(0) + v.max(0)) / 2
    if np.abs(c[[0, 2]]).max() > 2100 or not np.isfinite(v).all(): dropped['outside'] += 1; continue
    if abs(c[0]) < 12 and abs(c[2]) < 12: dropped['at origin (prefab, not placed in the world)'] += 1; continue
    tx, tz = int((c[0] + 2048) // TILE), int((c[2] + 2048) // TILE)
    tiles[(tx, tz)].append((name, col, v, i))
print('dropped', dict(dropped))
os.makedirs(OUT, exist_ok=True)
for f in os.listdir(OUT): os.remove(os.path.join(OUT, f))
index = []
total = 0
for (tx, tz), rs in sorted(tiles.items()):
    V = np.concatenate([r[2] for r in rs]); base = 0; I = []; C = []
    for name, col, v, i in rs:
        I.append(i.astype(np.int64) + base); base += len(v)
        C.append(np.tile(np.clip(np.round(np.array(col) * 255), 0, 255).astype(np.uint8), (len(v), 1)))
    I = np.concatenate(I); C = np.concatenate(C)
    lo = V.min(0); span = np.maximum(V.max(0) - lo, 1e-3)
    Q = np.round((V - lo) / span * 65535 - 32768).astype('<i2')
    big = len(V) > 65535
    blob = Q.tobytes() + C.tobytes()
    blob += b'\0' * ((4 - len(blob) % 4) % 4)
    blob += I.astype('<u4' if big else '<u2').tobytes()
    fn = f'tile_{tx}_{tz}.bin'
    open(os.path.join(OUT, fn), 'wb').write(blob)
    total += len(blob)
    index.append({'x': tx, 'z': tz, 'file': fn, 'verts': int(len(V)), 'tris': int(len(I) // 3), 'big': bool(big),
                  'lo': [round(float(x), 3) for x in lo], 'span': [round(float(x), 3) for x in span]})
json.dump({'tile': TILE, 'origin': -2048, 'tiles': index}, open(os.path.join(OUT, 'index.json'), 'w'), separators=(',', ':'))
print(len(index), 'tiles,', total, 'bytes')
