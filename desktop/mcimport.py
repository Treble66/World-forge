"""Minecraft (Java) world -> WorldForge, for the editor's "Minecraft..." dialog (and usable on its own).
Needs numpy only (WorldForge.bat installs it).

    py mcimport.py scan  <world folder | world .zip>  <name>       read the world into cache\\mc\\<name>, make a preview and a
                                                                     world-viewer pack in worlds\\<name>
    py mcimport.py build <name> <x0> <z0> <x1> <z1> [file]           make maps\\<file>.wfmap.json from that Minecraft area

1 block = 1 m. Minecraft x -> game x, Minecraft z -> game -z (north stays north). The middle of the chosen area lands on the
middle of the game map; the 4 km square there replaces the game's own ground (terrain.main), the rest becomes added land tiles.
The Minecraft sea surface goes to the game's sea level (100 m by default).
"""
import os, re, io, sys, json, time, zlib, gzip, struct, base64, zipfile, collections, math, random
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MC_CACHE = os.path.join(HERE, "cache", "mc")
WORLDS = os.path.join(HERE, "worlds")
MAPS = os.path.join(HERE, "maps")
YMIN, YH = -64, 384

# ================================================================ reading
def nbt_read(b):
    f = io.BytesIO(b); rd = f.read
    def payload(t):
        if t == 1: return struct.unpack('>b', rd(1))[0]
        if t == 2: return struct.unpack('>h', rd(2))[0]
        if t == 3: return struct.unpack('>i', rd(4))[0]
        if t == 4: return struct.unpack('>q', rd(8))[0]
        if t == 5: return struct.unpack('>f', rd(4))[0]
        if t == 6: return struct.unpack('>d', rd(8))[0]
        if t == 7: n = struct.unpack('>i', rd(4))[0]; return rd(n)
        if t == 8: n = struct.unpack('>H', rd(2))[0]; return rd(n).decode('utf-8', 'replace')
        if t == 9:
            et = rd(1)[0]; n = struct.unpack('>i', rd(4))[0]
            return [payload(et) for _ in range(n)]
        if t == 10:
            d = {}
            while True:
                tt = rd(1)[0]
                if tt == 0: return d
                nl = struct.unpack('>H', rd(2))[0]; name = rd(nl).decode('utf-8', 'replace')
                d[name] = payload(tt)
        if t == 11: n = struct.unpack('>i', rd(4))[0]; return np.frombuffer(rd(4 * n), '>i4')
        if t == 12: n = struct.unpack('>i', rd(4))[0]; return np.frombuffer(rd(8 * n), '>i8')
        raise ValueError(t)
    t = rd(1)[0]; nl = struct.unpack('>H', rd(2))[0]; rd(nl)
    return payload(t)

def unpack(data, bits, n=4096):                       # 1.16+: values don't span longs
    per = 64 // bits
    d = np.asarray(data).astype('>i8').view('>u8').astype(np.uint64)
    shifts = np.arange(per, dtype=np.uint64) * np.uint64(bits)
    return ((d[:, None] >> shifts[None, :]) & np.uint64((1 << bits) - 1)).reshape(-1)[:n].astype(np.int32)

def unpack_span(data, bits, n=4096):                  # before 1.16: values run across longs
    b = np.unpackbits(np.asarray(data).astype('<i8').view(np.uint8), bitorder='little')[:n * bits].reshape(n, bits)
    return (b.astype(np.int64) << np.arange(bits)).sum(1).astype(np.int32)

NAT_SKIP = re.compile(r'(^air$|cave_air|void_air|^grass$|short_grass|tall_grass|fern|flower|tulip|poppy|dandelion|orchid|allium|bluet|daisy|cornflower|lily|rose_bush|^bush$|sapling|vine|kelp|seagrass|sugar_cane|mushroom$|dead_bush|sweet_berry|lichen|moss_carpet|pink_petals|leaf_litter|wildflowers|firefly_bush|cactus|bamboo$|peony|lilac|sunflower|large_fern|pitcher|torchflower|cave_vines|weeping|twisting|dripleaf|spore_blossom|hanging_roots|pointed_dripstone|bubble_column|^snow$|azalea$|cocoa|nether_sprouts|roots$|frogspawn|sea_pickle|coral_fan|coral$|cobweb|structure_void|light$|barrier)')
BUILT = re.compile(r'(planks|bricks|brick_|_brick|glass|wool|concrete|glazed|stained_terracotta|stairs|slab|door|trapdoor|fence|_wall$|wall_|stripped_|quartz|smooth_|polished_|chiseled_|cut_|bookshelf|lantern|torch|chest|barrel|furnace|smoker|crafting|bed$|carpet|iron_bars|rail|chain|cobblestone|tiles|prismarine|purpur|hay_block|packed_mud|sea_lantern|glowstone|(iron|gold|diamond|emerald|lapis|netherite|copper|redstone|hay|wart|honeycomb|resin|quartz|purpur)_block$|ladder|scaffolding|sign|banner|lectern|loom|anvil|cauldron|composter|campfire|bell|grindstone|stonecutter|cartography|fletching|smithing|enchanting|brewing|beacon|candle|pot$|potted|head$|skull|lever|button|pressure_plate|repeater|comparator|redstone|piston|observer|dispenser|dropper|hopper|note_block|jukebox|target|daylight|tnt|spawner|command_block|end_rod|lightning_rod|flower_pot|item_frame|_pane|bars|grate|bulb|crafter|vault|trial_spawner|decorated_pot|shelf)')
NATURAL_BLOCKS = re.compile(r'(_ore$|raw_|amethyst|calcite|dripstone_block|moss_block|mud$|clay$|snow_block|powder_snow|ice$|magma_block|bone_block|honey|slime|sculk|coal_block|terracotta$)')
TERRACOTTA_NATURAL = {'terracotta', 'orange_terracotta', 'yellow_terracotta', 'brown_terracotta', 'red_terracotta', 'white_terracotta', 'light_gray_terracotta'}

def classify(name):
    """0 nothing (air, plants), 1 water, 2 ground, 3 tree log, 4 leaves, 5 lava, 6 built"""
    n = name.replace('minecraft:', '')
    if n in ('water', 'bubble_column'): return 1
    if n == 'lava': return 5
    if n.endswith('leaves'): return 4
    if (n.endswith('_log') or n.endswith('_wood') or n.endswith('_stem') or n.endswith('_hyphae')) and not n.startswith('stripped_'): return 3
    if n in TERRACOTTA_NATURAL or n in ('sandstone', 'red_sandstone'): return 2
    if n.endswith('_ore') or (n.endswith('_block') and NATURAL_BLOCKS.search(n)): return 2
    if NAT_SKIP.search(n): return 0
    if BUILT.search(n) or n.endswith('terracotta'): return 6
    return 2

def chunk_list(data):
    for i in range(1024):
        off = int.from_bytes(data[i * 4:i * 4 + 3], 'big'); cnt = data[i * 4 + 3]
        if off == 0 or cnt == 0: continue
        p = off * 4096
        if p + 5 > len(data): continue
        ln = struct.unpack('>i', data[p:p + 4])[0]; ct = data[p + 4]
        raw = data[p + 5:p + 4 + ln]
        if ct & 128: continue
        try:
            if ct == 2: raw = zlib.decompress(raw)
            elif ct == 1: raw = gzip.decompress(raw)
            elif ct != 3: continue
            yield nbt_read(raw)
        except Exception:
            continue

def read_region(data, RX, RZ):
    """one region file's bytes -> per-column arrays (512 x 512, row = z from the north, col = x from the west)"""
    names, nidx = [], {}
    def nid(n):
        if n not in nidx: nidx[n] = len(names); names.append(n)
        return nidx[n]
    S = 512
    A = {k: np.full((S, S), -9999, np.int16) for k in ('ground', 'water', 'log_top', 'leaf_top', 'btop')}
    gblock = np.zeros((S, S), np.int16); logblock = np.zeros((S, S), np.int16); bblock = np.zeros((S, S), np.int16)
    bn = np.zeros((S, S), np.uint8); have = np.zeros((S, S), bool)
    built = []
    zz, xx = np.mgrid[0:16, 0:16]
    for ch in chunk_list(data):
        span = False
        if 'Level' in ch:                              # before 1.18
            lv = ch['Level']; span = ch.get('DataVersion', 0) < 2556
            secs = [{'Y': s['Y'], 'block_states': {'palette': s['Palette'], 'data': s['BlockStates']}}
                    for s in (lv.get('Sections') or []) if 'Palette' in s and 'BlockStates' in s]
            ch = {'xPos': lv['xPos'], 'zPos': lv['zPos'], 'sections': secs, 'Status': lv.get('Status', 'full')}
        if str(ch.get('Status', 'minecraft:full')).replace('minecraft:', '') not in ('full', 'postprocessed', 'spawn', 'heightmaps', 'light', 'fullchunk'): continue
        try: ox, oz = ch['xPos'] * 16 - RX * 512, ch['zPos'] * 16 - RZ * 512
        except KeyError: continue
        if not (0 <= ox < S and 0 <= oz < S): continue
        cls = np.zeros((YH, 16, 16), np.int8); nm = np.zeros((YH, 16, 16), np.int16); anyb = False
        for s in ch.get('sections') or []:
            bs = s.get('block_states')
            if not bs: continue
            pal = bs['palette']; pn = [p.get('Name') or 'minecraft:air' for p in pal]
            c = np.array([classify(n) for n in pn], np.int8)
            if (c == 0).all(): continue
            gid = np.array([nid(n) for n in pn], np.int16)
            if 'data' in bs and len(pal) > 1:
                bits = max(4, (len(pal) - 1).bit_length())
                try: idx = (unpack_span(bs['data'], bits) if span else unpack(bs['data'], bits)).reshape(16, 16, 16)
                except Exception: continue
                idx = np.minimum(idx, len(pal) - 1)
            else: idx = np.zeros((16, 16, 16), np.int32)
            y0 = s['Y'] * 16 - YMIN
            if y0 < 0 or y0 + 16 > YH: continue
            cls[y0:y0 + 16] = c[idx]; nm[y0:y0 + 16] = gid[idx]; anyb = True
        if not anyb: continue
        sl = (slice(oz, oz + 16), slice(ox, ox + 16)); have[sl] = True
        def top(mask):
            a = mask.any(0); k = YH - 1 - np.argmax(mask[::-1], 0)
            return np.where(a, k + YMIN, -9999), k, a
        g, kg, ag = top(cls == 2); A['ground'][sl] = g; gblock[sl] = np.where(ag, nm[kg, zz, xx], 0)
        w, _, aw = top(cls == 1); A['water'][sl] = np.where(aw & (w > g), w, -9999)
        lt, kl, al = top(cls == 3); A['log_top'][sl] = np.where(al & (lt > g), lt, -9999); logblock[sl] = np.where(al, nm[kl, zz, xx], 0)
        lf, _, alf = top(cls == 4); A['leaf_top'][sl] = np.where(alf & (lf > g), lf, -9999)
        bm = cls == 6
        bt, kb, ab = top(bm); A['btop'][sl] = bt; bblock[sl] = np.where(ab, nm[kb, zz, xx], 0)
        bn[sl] = np.minimum(bm.sum(0), 255)
        if bm.any():                                   # the outside of builds standing on or above the ground (for the viewer, and remaking them later)
            occ = np.pad((cls == 2) | (cls == 3) | (cls == 4) | bm, 1)
            hid = occ[:-2, 1:-1, 1:-1] & occ[2:, 1:-1, 1:-1] & occ[1:-1, :-2, 1:-1] & occ[1:-1, 2:, 1:-1] & occ[1:-1, 1:-1, :-2] & occ[1:-1, 1:-1, 2:]
            yy, z2, x2 = np.nonzero(bm & ~hid & (np.arange(YH)[:, None, None] + YMIN >= g[None] - 2))
            if len(yy): built.append(np.stack([x2 + ox, yy, z2 + oz, nm[yy, z2, x2]], 1).astype(np.uint16))
    built = np.concatenate(built) if built else np.zeros((0, 4), np.uint16)
    if len(built) > 3_000_000: built = built[np.argsort(-built[:, 1].astype(np.int32), kind='stable')[:3_000_000]]   # a giant solid build: keep its upper part
    return dict(**A, gblock=gblock, logblock=logblock, bblock=bblock, bn=bn, have=have, built=built, names=np.array(names or ['minecraft:air']))

# ================================================================ colours
DYES = {'white': (233, 236, 236), 'orange': (240, 118, 19), 'magenta': (189, 68, 179), 'light_blue': (58, 175, 217), 'yellow': (248, 197, 39),
        'lime': (112, 185, 25), 'pink': (237, 141, 172), 'light_gray': (142, 142, 134), 'gray': (62, 68, 71), 'cyan': (21, 137, 145),
        'purple': (121, 42, 172), 'blue': (53, 57, 157), 'brown': (114, 71, 40), 'green': (84, 109, 27), 'red': (160, 39, 34), 'black': (20, 21, 25)}
WOOD = {'oak': (162, 130, 78), 'spruce': (114, 84, 48), 'birch': (196, 179, 123), 'jungle': (160, 115, 80), 'acacia': (168, 90, 50),
        'dark_oak': (66, 43, 20), 'mangrove': (117, 54, 48), 'cherry': (226, 178, 172), 'bamboo': (194, 173, 80), 'crimson': (101, 48, 70),
        'warped': (43, 104, 99), 'pale_oak': (226, 218, 214)}
LEAVES = {'oak': (60, 110, 40), 'spruce': (50, 85, 55), 'birch': (100, 140, 60), 'jungle': (50, 120, 30), 'acacia': (80, 120, 30),
          'dark_oak': (45, 90, 30), 'mangrove': (60, 110, 40), 'cherry': (230, 170, 200), 'azalea': (90, 120, 40), 'flowering_azalea': (120, 120, 80),
          'pale_oak': (170, 175, 165)}
FIXED = [
    (r'grass_block', (98, 140, 62)), (r'podzol', (90, 63, 28)), (r'mycelium', (111, 99, 105)), (r'moss', (89, 109, 45)),
    (r'dirt_path', (148, 122, 65)), (r'farmland', (100, 66, 38)), (r'coarse_dirt|rooted_dirt|^dirt', (134, 96, 67)), (r'mud', (60, 57, 60)),
    (r'clay', (160, 166, 179)), (r'gravel', (131, 127, 126)), (r'red_sand', (190, 102, 33)), (r'sand', (219, 207, 163)),
    (r'snow|powder_snow', (243, 249, 250)), (r'packed_ice|blue_ice', (141, 180, 250)), (r'ice', (145, 183, 253)),
    (r'deepslate', (80, 80, 82)), (r'tuff', (108, 109, 102)), (r'calcite', (223, 224, 220)), (r'basalt|blackstone', (60, 58, 66)),
    (r'netherrack|nether_wart', (115, 32, 32)), (r'red_nether', (69, 7, 9)), (r'nether_brick', (44, 22, 26)), (r'end_stone', (220, 223, 158)),
    (r'purpur', (170, 126, 170)), (r'quartz', (235, 229, 222)), (r'prismarine', (99, 156, 151)), (r'dark_prismarine', (51, 91, 75)),
    (r'gold_block|raw_gold', (246, 208, 61)), (r'iron_block|iron_', (220, 220, 220)), (r'diamond_block', (98, 237, 228)), (r'emerald_block', (42, 203, 87)),
    (r'lapis_block', (31, 67, 140)), (r'redstone_block', (175, 24, 5)), (r'netherite', (66, 61, 63)), (r'copper', (192, 107, 79)),
    (r'oxidized', (82, 162, 132)), (r'weathered', (108, 153, 110)), (r'exposed', (161, 125, 103)), (r'amethyst', (133, 97, 191)),
    (r'obsidian', (15, 10, 24)), (r'glowstone|sea_lantern|shroomlight|froglight', (250, 230, 170)), (r'hay_block', (166, 136, 38)),
    (r'bookshelf', (117, 94, 59)), (r'brick', (150, 97, 83)), (r'mud_brick|packed_mud', (140, 106, 79)), (r'sandstone', (216, 203, 155)),
    (r'terracotta', (152, 94, 67)), (r'cobblestone', (122, 122, 122)), (r'andesite', (136, 136, 137)), (r'diorite', (188, 188, 189)),
    (r'granite', (149, 103, 85)), (r'smooth_stone|stone', (125, 125, 125)), (r'bedrock', (85, 85, 85)), (r'glass', (175, 213, 219)),
    (r'water', (63, 118, 228)), (r'lava|magma', (207, 92, 20)), (r'cactus', (85, 127, 43)), (r'pumpkin', (198, 118, 24)), (r'melon', (111, 145, 30)),
    (r'coal', (40, 40, 40)), (r'ore', (125, 125, 125)), (r'sponge', (195, 192, 74)), (r'slime', (111, 192, 91)), (r'honey', (251, 185, 52)),
    (r'bone', (209, 206, 179)), (r'sculk', (12, 29, 36)), (r'resin', (217, 99, 25)), (r'chain|anvil|cauldron|hopper|rail', (60, 64, 70)),
]
def colour(name):
    """approximate colour of a block (for the preview and the world viewer)"""
    n = name.replace('minecraft:', '')
    if n.endswith('leaves'):
        for k in sorted(LEAVES, key=len, reverse=True):
            if n.startswith(k): return LEAVES[k]
        return (60, 110, 40)
    for k in sorted(DYES, key=len, reverse=True):
        if n.startswith(k + '_'):
            base = DYES[k]
            if 'terracotta' in n: return tuple(int(c * 0.6 + 60) for c in base)
            if 'glass' in n: return tuple(int(c * 0.7 + 70) for c in base)
            return base
    for k in sorted(WOOD, key=len, reverse=True):
        if re.search(r'(^|_)' + k + r'_', n + '_'):
            if n.endswith(('_log', '_wood', '_stem', '_hyphae')) and not n.startswith('stripped'): return tuple(int(c * 0.6) for c in WOOD[k])
            return WOOD[k]
    for pat, c in FIXED:
        if re.search(pat, n): return c
    return (128, 128, 128)

# ATT ground colours and paint (control map: rgb = layer ids, as the added-land tiles use them)
KINDS = ['grass', 'snow', 'sand', 'redsand', 'dirt', 'rock', 'granite', 'diorite', 'terracotta', 'red_terracotta', 'orange_terracotta',
         'yellow_terracotta', 'brown_terracotta', 'white_terracotta', 'light_gray_terracotta', 'gravel', 'path']
def kind_of(name):
    k = name.replace('minecraft:', '')
    if k == 'grass_block' or k in ('podzol', 'mycelium', 'moss_block'): return 'grass'
    if 'snow' in k or k in ('ice', 'packed_ice', 'blue_ice'): return 'snow'
    if k in ('sand', 'sandstone', 'smooth_sandstone', 'suspicious_sand'): return 'sand'
    if k in ('red_sand', 'red_sandstone'): return 'redsand'
    if k in KINDS and 'terracotta' in k: return k
    if 'terracotta' in k: return 'terracotta'
    if k in ('gravel', 'suspicious_gravel'): return 'gravel'
    if k in ('dirt_path', 'farmland'): return 'path'
    if k in ('dirt', 'coarse_dirt', 'rooted_dirt', 'mud', 'clay'): return 'dirt'
    if k == 'granite': return 'granite'
    if k in ('diorite', 'calcite'): return 'diorite'
    return 'rock'
KCOL = {'grass': (124, 146, 58), 'snow': (236, 240, 245), 'sand': (222, 206, 150), 'redsand': (190, 104, 52), 'dirt': (122, 92, 64),
        'rock': (138, 134, 129), 'granite': (150, 116, 100), 'diorite': (190, 188, 184), 'terracotta': (152, 94, 67), 'red_terracotta': (143, 61, 46),
        'orange_terracotta': (161, 83, 37), 'yellow_terracotta': (186, 133, 35), 'brown_terracotta': (90, 60, 42), 'white_terracotta': (209, 178, 161),
        'light_gray_terracotta': (135, 107, 98), 'gravel': (128, 124, 120), 'path': (140, 112, 70)}
KCTRL = {'grass': (2, 1, 0), 'snow': (0, 1, 0), 'sand': (9, 9, 0), 'redsand': (3, 2, 80), 'dirt': (3, 2, 80), 'rock': (0, 1, 0), 'granite': (0, 1, 0),
         'diorite': (0, 1, 0), 'gravel': (0, 1, 0), 'path': (3, 2, 80)}
KCOL_A = np.array([KCOL[k] for k in KINDS], np.float32)
KCTRL_A = np.array([KCTRL.get(k, (3, 2, 80)) for k in KINDS], np.uint8)
KIDX = {k: i for i, k in enumerate(KINDS)}

TREES = {'spruce': ('Tree_Spawner_-_Any_Standard', 15738), 'oak': ('Tree_Spawner_-_Any_Oak', 48358), 'birch': ('Tree_Spawner_-_Any_Birch', 570),
         'dark_oak': ('Tree_Spawner_-_Any_Walnut', 34710), 'acacia': ('Tree_Spawner_-_Any_Ash', 50794), 'jungle': ('Tree_Spawner_-_Any_Ash', 50794),
         'cherry': ('Cherry_Tree_Spawner', 64040), 'mangrove': ('Tree_Spawner_-_Any_Oak', 48358), 'pale_oak': ('Tree_Spawner_-_Any_Birch', 570)}
REDWOOD = ('Tree_Spawner_-_Any_Redwood', 546)
WOODS = list(TREES) + ['other']
def wood_of(name):
    n = name.replace('minecraft:', '').replace('stripped_', '')
    for w in sorted(TREES, key=len, reverse=True):
        if n.startswith(w + '_'): return WOODS.index(w)
    return WOODS.index('other')

# ================================================================ small helpers (no Pillow)
def png_bytes(a):
    """uint8 HxW (grey), HxWx3 or HxWx4 -> PNG bytes; rows filtered with 'Sub' so flat colours pack small"""
    a = np.ascontiguousarray(a, np.uint8)
    if a.ndim == 2: a = a[..., None]
    h, w, c = a.shape; ct = {1: 0, 3: 2, 4: 6}[c]
    f = a.astype(np.int16); f[:, 1:] -= a[:, :-1]
    raw = np.concatenate([np.ones((h, 1), np.uint8), (f.astype(np.uint8)).reshape(h, w * c)], 1).tobytes()
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, ct, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 7)) + chunk(b'IEND', b'')

def box_blur(a, r):
    """mean over a (2r+1)^2 box, edges repeated"""
    if r <= 0: return a
    p = np.pad(a, r, mode='edge').astype(np.float64)
    c = p.cumsum(0); c = np.vstack([np.zeros((1, c.shape[1])), c]); p = c[2 * r + 1:] - c[:-2 * r - 1]
    c = p.cumsum(1); c = np.hstack([np.zeros((c.shape[0], 1)), c]); p = c[:, 2 * r + 1:] - c[:, :-2 * r - 1]
    return (p / (2 * r + 1) ** 2).astype(np.float32)

def slug(n): return re.sub(r'[^A-Za-z0-9_-]+', '_', n).strip('_') or 'world'

# ================================================================ finding the world's region files
def find_regions(src):
    """-> (list of (rx, rz, file, entry-in-zip or None), level.dat bytes or None). Overworld only."""
    pat = re.compile(r'(^|/)r\.(-?\d+)\.(-?\d+)\.mca$')
    def overworld(p):
        p = p.replace('\\', '/').lower()
        return not re.search(r'(^|/)(dim-1|dim1)/', p) and not re.search(r'dimensions/minecraft/(the_nether|the_end)/', p)
    found, level = collections.defaultdict(list), None
    if os.path.isfile(src) and src.lower().endswith('.zip'):
        z = zipfile.ZipFile(src)
        for e in z.namelist():
            m = pat.search(e)
            if m and overworld(e) and z.getinfo(e).file_size > 8192: found[e[:m.start(2) - 2]].append((int(m[2]), int(m[3]), src, e))
            if e.endswith('level.dat') and (level is None or len(e) < level[0]): level = (len(e), e)
        level = z.read(level[1]) if level else None
    elif os.path.isdir(src):
        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d.lower() not in ('dim-1', 'dim1', 'the_nether', 'the_end', 'entities', 'poi', 'playerdata', 'stats', 'advancements', 'datapacks')]
            for f in files:
                m = pat.search(f); p = os.path.join(root, f)
                if m and overworld(p) and os.path.getsize(p) > 8192: found[root].append((int(m[2]), int(m[3]), p, None))
            if 'level.dat' in files and level is None: level = open(os.path.join(root, 'level.dat'), 'rb').read()
    else:
        raise FileNotFoundError("That isn't a folder or a .zip: " + src)
    if not found: raise FileNotFoundError("No Minecraft region files (region\\r.X.Z.mca) found in " + src)
    best = max(found.values(), key=len)              # the main region folder (not a backup or a copy elsewhere in it)
    return best, level

def level_info(level):
    try:
        d = nbt_read(gzip.decompress(level))['Data']
        return {'name': d.get('LevelName', ''), 'spawn': [d.get('SpawnX', 0), d.get('SpawnY', 64), d.get('SpawnZ', 0)], 'version': d.get('DataVersion', 0)}
    except Exception:
        return {}

# ================================================================ one region (runs in a worker process)
def _region_job(args):
    rx, rz, path, entry, out = args
    try:
        data = zipfile.ZipFile(path).read(entry) if entry else open(path, 'rb').read()
        d = read_region(data, rx, rz)
        # the look from above at 2 m (top of everything: ground, water, trees, builds) for the preview and the world viewer
        names = [str(n) for n in d['names']]
        pal = np.array([colour(n) for n in names], np.float32)
        g = d['ground'].astype(np.float32)
        top = g.copy(); rgb = pal[d['gblock']]
        bt = np.where(d['bn'] > 0, d['btop'], -9999).astype(np.float32)
        def look(builds):
            top = g.copy(); rgb = pal[d['gblock']]
            for h, col in ((d['log_top'], 'log'), (d['leaf_top'], 'leaf')) + (((bt, 'build'),) if builds else ()) + ((d['water'], 'water'),):
                m = h > top
                if col == 'build': rgb[m] = pal[d['bblock']][m]
                elif col == 'water': rgb[m] = (63, 118, 228)
                elif col == 'leaf': rgb[m] = (58, 100, 40)
                else: rgb[m] = (90, 70, 45)
                top = np.where(m, h, top)
            s = np.where(d['have'] & (top > -9999), top + 1.0, np.nan)
            sb = s.reshape(256, 2, 256, 2).transpose(0, 2, 1, 3).reshape(256, 256, 4)
            sbf = np.where(np.isnan(sb), -1e9, sb); k = sbf.argmax(2)
            h = np.take_along_axis(sbf, k[..., None], 2)[..., 0]; h[h < -1e8] = np.nan
            c = np.take_along_axis(rgb.reshape(256, 2, 256, 2, 3).transpose(0, 2, 1, 3, 4).reshape(256, 256, 4, 3), k[..., None, None], 2)[:, :, 0, :]
            return h, c
        h2, c2 = look(True)                            # everything (the preview and the far view)
        h2n, c2n = look(False)                         # without builds (close up, where builds are drawn as blocks)
        surfb = (d['btop'] >= d['ground']) & (d['bn'] > 0)
        b8 = np.where(surfb, d['bn'], 0).astype(np.int32).reshape(64, 8, 64, 8).sum((1, 3))
        w = d['water']; wv = w[(w > -9999) & d['have']]
        whist = np.bincount(np.clip(wv.astype(np.int32) - YMIN, 0, YH - 1), minlength=YH).astype(np.int32)
        np.savez_compressed(out, **d, h2=h2.astype(np.float16), c2=np.clip(c2, 0, 255).astype(np.uint8),
                            h2n=h2n.astype(np.float16), c2n=np.clip(c2n, 0, 255).astype(np.uint8), b8=b8.astype(np.int32), whist=whist)
        return rx, rz, None
    except Exception as e:
        try: open(out, 'wb').close()
        except Exception: pass
        return rx, rz, f'{type(e).__name__}: {e}'

# ================================================================ scan: read the world, make the preview and the viewer pack
def scan(src, name=None, progress=print, workers=None, viewer=True):
    regs, level = find_regions(src)
    info = level_info(level) if level else {}
    name = slug(name or info.get('name') or os.path.splitext(os.path.basename(src.rstrip('\\/')))[0])
    base = os.path.join(MC_CACHE, name); rdir = os.path.join(base, 'regions'); os.makedirs(rdir, exist_ok=True)
    todo = []
    for rx, rz, p, e in regs:
        out = os.path.join(rdir, f'{rx}_{rz}.npz')
        if os.path.exists(out) and os.path.getmtime(out) >= (os.path.getmtime(p) if not e else 0): continue
        todo.append((rx, rz, p, e, out))
    keep, far = main_part([(t[0], t[1]) for t in todo] + [(r[0], r[1]) for r in regs])
    if far: progress(f'Leaving out {sum(map(len, far))} regions far from the rest of the world (places someone flew or teleported to)', 0, 1)
    regs = [r for r in regs if (r[0], r[1]) in keep]; todo = [t for t in todo if (t[0], t[1]) in keep]
    total = len(regs); done = total - len(todo); errs = 0
    progress(f'Reading {total} regions ({done} already read)', done, total)
    workers = workers or max(1, (os.cpu_count() or 2) - 1)
    t0 = time.time()
    if todo:
        if workers > 1:
            from concurrent.futures import ProcessPoolExecutor
            with ProcessPoolExecutor(workers) as ex:
                for rx, rz, err in ex.map(_region_job, todo, chunksize=1):
                    done += 1; errs += bool(err)
                    if err: print('region', rx, rz, err)
                    left = (time.time() - t0) / max(1, done - (total - len(todo))) * (total - done)
                    progress(f'Read region {rx},{rz} - {done} of {total}, about {left / 60:.0f} min left', done, total)
        else:
            for a in todo:
                rx, rz, err = _region_job(a); done += 1; errs += bool(err)
                progress(f'Read region {rx},{rz} - {done} of {total}', done, total)
    progress('Making the preview', done, total)
    meta = preview(name, info)
    meta['source'] = src; meta['errors'] = errs
    if viewer:
        progress('Packing it for the world viewer', done, total)
        viewer_pack(name, meta, lambda m: progress(m, done, total))
    json.dump(meta, open(os.path.join(base, 'info.json'), 'w'), default=int)
    return meta

def region_files(name):
    rdir = os.path.join(MC_CACHE, name, 'regions'); files = {}
    for f in os.listdir(rdir):
        m = re.match(r'(-?\d+)_(-?\d+)\.npz$', f)
        if m and os.path.getsize(os.path.join(rdir, f)) > 0: files[(int(m[1]), int(m[2]))] = os.path.join(rdir, f)
    keep, far = main_part(files)
    return {k: v for k, v in files.items() if k in keep}

def main_part(keys, gap=8, reach=32):
    """The world's main body: the biggest group of regions (neighbours up to 'gap' regions apart) plus any group within 'reach'
    regions of it. Far-off spots someone flew or teleported to (10 million blocks out) would otherwise make the world huge."""
    keys = set(keys); left = set(keys); groups = []
    cell = collections.defaultdict(list)
    for k in keys: cell[(k[0] // gap, k[1] // gap)].append(k)
    while left:
        k0 = left.pop(); g = [k0]; stack = [k0]
        while stack:
            x, z = stack.pop()
            for cx in range(x // gap - 1, x // gap + 2):
                for cz in range(z // gap - 1, z // gap + 2):
                    for k in cell.get((cx, cz), ()):
                        if k in left and abs(k[0] - x) <= gap and abs(k[1] - z) <= gap: left.discard(k); g.append(k); stack.append(k)
        groups.append(g)
    groups.sort(key=len, reverse=True)
    if not groups: return set(), []
    main = set(groups[0]); x0 = min(k[0] for k in main); x1 = max(k[0] for k in main); z0 = min(k[1] for k in main); z1 = max(k[1] for k in main)
    far = []
    for g in groups[1:]:
        gx0 = min(k[0] for k in g); gx1 = max(k[0] for k in g); gz0 = min(k[1] for k in g); gz1 = max(k[1] for k in g)
        if gx0 >= x0 - reach and gx1 <= x1 + reach and gz0 >= z0 - reach and gz1 <= z1 + reach: main.update(g)
        else: far.append(g)
    return main, far

def preview(name, info):
    """overview.png (8 m a pixel), builds list, sea level -> meta"""
    files = region_files(name)
    if not files: raise RuntimeError('No region could be read.')
    allr = [k for k in (re.match(r'(-?\d+)_(-?\d+)\.npz$', f) for f in os.listdir(os.path.join(MC_CACHE, name, 'regions'))) if k]
    left_out = len(allr) - len(files)
    RX0 = min(k[0] for k in files); RZ0 = min(k[1] for k in files); RX1 = max(k[0] for k in files); RZ1 = max(k[1] for k in files)
    W, H = (RX1 - RX0 + 1) * 64, (RZ1 - RZ0 + 1) * 64
    hh = np.full((H, W), np.nan, np.float32); cc = np.full((H, W, 3), 24, np.float32); bb = np.zeros((H, W), np.int32)
    whist = np.zeros(YH, np.int64)
    for (rx, rz), f in files.items():
        try: d = np.load(f)
        except Exception: continue
        y0, x0 = (rz - RZ0) * 64, (rx - RX0) * 64
        h2 = d['h2'].astype(np.float32).reshape(64, 4, 64, 4); c2 = d['c2'].astype(np.float32).reshape(64, 4, 64, 4, 3)
        with np.errstate(all='ignore'): hh[y0:y0 + 64, x0:x0 + 64] = np.nanmean(h2, (1, 3))
        ok = ~np.isnan(hh[y0:y0 + 64, x0:x0 + 64])
        cc[y0:y0 + 64, x0:x0 + 64][ok] = c2.mean((1, 3))[ok]
        bb[y0:y0 + 64, x0:x0 + 64] = d['b8']; whist += d['whist']
    sea = int(np.argmax(whist)) + YMIN + 1 if whist.sum() else 63     # the commonest water top: the sea surface
    hf = np.where(np.isnan(hh), sea, hh)
    gy, gx = np.gradient(hf)
    img = cc * np.clip(1.0 + (gx - gy) * 0.05, 0.6, 1.3)[..., None]
    img[np.isnan(hh)] = (24, 24, 28)
    open(os.path.join(MC_CACHE, name, 'overview.png'), 'wb').write(png_bytes(np.clip(img, 0, 255)))
    np.savez_compressed(os.path.join(MC_CACHE, name, 'mosaic8.npz'), h=hh, b=bb)
    # builds: groups of built 16 m cells
    b16 = bb.reshape(H // 2, 2, W // 2, 2).sum((1, 3))
    lab = np.zeros(b16.shape, np.int32); sites = []
    for j, i in zip(*[v.tolist() for v in np.nonzero(b16 > 2)]):
        if lab[j, i]: continue
        stack = [(j, i)]; lab[j, i] = len(sites) + 1; cnt = 0; z0 = z1 = j; x0 = x1 = i
        while stack:
            a, b = stack.pop(); cnt += int(b16[a, b]); z0, z1, x0, x1 = min(z0, a), max(z1, a), min(x0, b), max(x1, b)
            for da in (-2, -1, 0, 1, 2):
                for db in (-2, -1, 0, 1, 2):
                    p, q = a + da, b + db
                    if 0 <= p < b16.shape[0] and 0 <= q < b16.shape[1] and not lab[p, q] and b16[p, q] > 0:
                        lab[p, q] = len(sites) + 1; stack.append((p, q))
        sites.append({'blocks': cnt, 'mc_x': [RX0 * 512 + x0 * 16, RX0 * 512 + x1 * 16 + 16], 'mc_z': [RZ0 * 512 + z0 * 16, RZ0 * 512 + z1 * 16 + 16]})
    sites = sorted((s for s in sites if s['blocks'] >= 300), key=lambda s: -s['blocks'])[:400]
    land = np.argwhere(~np.isnan(hh) & (hh > sea + 1))
    return {'name': name, 'title': info.get('name') or name, 'spawn': info.get('spawn'), 'rx0': RX0, 'rz0': RZ0, 'rx1': RX1, 'rz1': RZ1,
            'px': 8, 'width': W, 'height': H, 'sea': sea, 'regions': len(files), 'leftOut': left_out, 'sites': sites,
            'land': ([int(RX0 * 512 + land[:, 1].min() * 8), int(RZ0 * 512 + land[:, 0].min() * 8),
                      int(RX0 * 512 + land[:, 1].max() * 8 + 8), int(RZ0 * 512 + land[:, 0].max() * 8 + 8)] if len(land) else None)}

BLOCK_CAP = 600_000                                     # most build blocks drawn for one region in the viewer
def viewer_pack(name, meta, progress=print):
    """worlds/<name>/: meta.json, far.bin (16 m), g_GX_GZ.bin (4 x 4 regions at 2 m) for worldview.html"""
    files = region_files(name); dst = os.path.join(WORLDS, name); os.makedirs(dst, exist_ok=True)
    G, FAR, N = 4, 16, 257
    RX0, RZ0, RX1, RZ1 = meta['rx0'], meta['rz0'], meta['rx1'], meta['rz1']
    cache = collections.OrderedDict()
    def get(k):
        if k in cache: return cache[k]
        if k not in files: return None
        try:
            d = np.load(files[k])
            v = (d['h2'].astype(np.float32), d['c2'], (d['h2n'].astype(np.float32), d['c2n']) if 'h2n' in d else None)
        except Exception: v = None
        cache[k] = v
        if len(cache) > 40: cache.popitem(last=False)
        return v
    FW, FH = (RX1 - RX0 + 1) * 32, (RZ1 - RZ0 + 1) * 32
    farH = np.full((FH, FW), np.nan, np.float32); farC = np.zeros((FH, FW, 3), np.float32); groups = {}; bgroups = {}
    for gz in range(RZ0 // G, RZ1 // G + 1):
        for gx in range(RX0 // G, RX1 // G + 1):
            parts = []
            for rz in range(gz * G, gz * G + G):
                for rx in range(gx * G, gx * G + G):
                    a = get((rx, rz))
                    if a is None: continue
                    hs, cs = a[0], a[1]
                    nr = lambda q: (q[2] or q[:2]) if q else None     # the near look: without builds when there's one
                    hn, cn = nr(a)
                    Hh = np.full((N, N), np.nan, np.float32); C = np.zeros((N, N, 3), np.uint8)
                    Hh[:256, :256] = hn; C[:256, :256] = cn
                    e, s, se = nr(get((rx + 1, rz))), nr(get((rx, rz + 1))), nr(get((rx + 1, rz + 1)))
                    Hh[:256, 256], C[:256, 256] = (e[0][:, 0], e[1][:, 0]) if e else (hn[:, -1], cn[:, -1])
                    Hh[256, :256], C[256, :256] = (s[0][0], s[1][0]) if s else (hn[-1], cn[-1])
                    Hh[256, 256], C[256, 256] = (se[0][0, 0], se[1][0, 0]) if se else (Hh[255, 255], C[255, 255])
                    hu = np.where(np.isnan(Hh), 65535, np.clip((Hh + 64) * 64, 0, 65534)).astype('<u2')
                    blob = zlib.compress(hu.tobytes() + C.tobytes(), 6)
                    parts.append(struct.pack('<iiI', rx, rz, len(blob)) + blob)
                    y0, x0 = (rz - RZ0) * 32, (rx - RX0) * 32
                    with np.errstate(all='ignore'):
                        farH[y0:y0 + 32, x0:x0 + 32] = np.nanmean(hs.reshape(32, 8, 32, 8), (1, 3))
                    farC[y0:y0 + 32, x0:x0 + 32] = cs.reshape(32, 8, 32, 8, 3).mean((1, 3))
            if parts:
                open(os.path.join(dst, f'g_{gx}_{gz}.bin'), 'wb').write(b''.join(parts)); groups[f'{gx},{gz}'] = len(parts)
                bparts = []                                      # builds as blocks: per region x, y (+64), z uint16 and colour
                for rz in range(gz * G, gz * G + G):
                    for rx in range(gx * G, gx * G + G):
                        if (rx, rz) not in files: continue
                        try: d = np.load(files[(rx, rz)]); bv = d['built']; names = [str(n) for n in d['names']]
                        except Exception: continue
                        if not len(bv): continue
                        bv = bv[np.argsort(-bv[:, 1].astype(np.int32), kind='stable')[:BLOCK_CAP]] if len(bv) > BLOCK_CAP else bv
                        pal = np.array([colour(n) for n in names], np.uint8)
                        blob = zlib.compress(np.ascontiguousarray(bv[:, :3].T).astype('<u2').tobytes() + pal[bv[:, 3]].tobytes(), 6)
                        bparts.append(struct.pack('<iiII', rx, rz, len(bv), len(blob)) + blob)
                if bparts: open(os.path.join(dst, f'b_{gx}_{gz}.bin'), 'wb').write(b''.join(bparts)); bgroups[f'{gx},{gz}'] = len(bparts)
                progress(f'World viewer: packed {sum(groups.values())} of {len(files)} regions')
    fh = np.where(np.isnan(farH), 65535, np.clip((farH + 64) * 64, 0, 65534)).astype('<u2')
    open(os.path.join(dst, 'far.bin'), 'wb').write(zlib.compress(fh.tobytes() + np.clip(farC, 0, 255).astype(np.uint8).tobytes(), 6))
    json.dump({'rx0': RX0, 'rz0': RZ0, 'rx1': RX1, 'rz1': RZ1, 'group': G, 'step': 2, 'far': FAR, 'farW': FW, 'farH': FH, 'groups': groups, 'blocks': bgroups,
               'spawn': meta.get('spawn'), 'sites': [dict(s, top=0) for s in meta.get('sites', [])], 'scale': 64, 'yoff': 64},
              open(os.path.join(dst, 'meta.json'), 'w'), default=int)

# ================================================================ build: a Minecraft area -> a WorldForge map
class Area:
    """reads any 1 m rectangle of the world from the cache (row = z from the north)"""
    def __init__(self, name):
        self.files = region_files(name); self.cache = collections.OrderedDict()
    def region(self, k):
        if k in self.cache: self.cache.move_to_end(k); return self.cache[k]
        v = None
        if k in self.files:
            try:
                d = np.load(self.files[k]); names = [str(n) for n in d['names']]
                kl = np.array([KIDX[kind_of(n)] for n in names], np.int8); wl = np.array([wood_of(n) for n in names], np.int8)
                v = {'ground': d['ground'], 'water': d['water'], 'log': d['log_top'], 'have': d['have'],
                     'kind': kl[d['gblock']], 'wood': wl[d['logblock']]}
            except Exception: v = None
        self.cache[k] = v
        if len(self.cache) > 30: self.cache.popitem(last=False)
        return v
    def grid(self, x0, z0, w, h):
        out = {'ground': np.full((h, w), -9999, np.int16), 'water': np.full((h, w), -9999, np.int16), 'log': np.full((h, w), -9999, np.int16),
               'have': np.zeros((h, w), bool), 'kind': np.zeros((h, w), np.int8), 'wood': np.zeros((h, w), np.int8)}
        for rz in range(z0 // 512, (z0 + h - 1) // 512 + 1):
            for rx in range(x0 // 512, (x0 + w - 1) // 512 + 1):
                r = self.region((rx, rz))
                if r is None: continue
                ax0, az0 = max(x0, rx * 512), max(z0, rz * 512); ax1, az1 = min(x0 + w, rx * 512 + 512), min(z0 + h, rz * 512 + 512)
                for k in out: out[k][az0 - z0:az1 - z0, ax0 - x0:ax1 - x0] = r[k][az0 - rz * 512:az1 - rz * 512, ax0 - rx * 512:ax1 - rx * 512]
        return out

def build(name, rect, file=None, sea_m=100.0, vscale=1.0, smooth=1, hstep=2, trees=True, tree_min=10, max_trees=2500, center=None, peaks=True, peak_h=220.0, peak_w=260.0, progress=print):
    """rect = [x0, z0, x1, z1] in Minecraft blocks. The middle (or center=[x, z]) goes to the middle of the game map."""
    meta = json.load(open(os.path.join(MC_CACHE, name, 'info.json')))
    sea = meta['sea']                                 # Minecraft y of the sea surface
    x0, z0, x1, z1 = [int(round(v)) for v in rect]
    if x1 < x0: x0, x1 = x1, x0
    if z1 < z0: z0, z1 = z1, z0
    cx, cz = (int(round(center[0])), int(round(center[1]))) if center else ((x0 + x1) // 2, (z0 + z1) // 2)
    area = Area(name); M = 2                          # margin, so smoothing doesn't seam at piece edges
    # ---- tops cut flat by Minecraft's height limit: raise them back into peaks (worked out over the whole area at 8 m, so tiles agree)
    lift = None
    if peaks:
        progress('Looking for mountain tops cut off by the height limit')
        C8 = 8; qx0, qz0 = (x0 // C8) * C8 - 64, (z0 // C8) * C8 - 64
        qw, qh = (x1 - qx0) // C8 + 17, (z1 - qz0) // C8 + 17
        cg = np.full((qh, qw), -9999, np.int16)
        for (rx, rz) in area.files:
            if rx * 512 + 512 < qx0 or rx * 512 > qx0 + qw * C8 or rz * 512 + 512 < qz0 or rz * 512 > qz0 + qh * C8: continue
            r = area.region((rx, rz))
            if r is None: continue
            ox, oz = rx * 512 - qx0, rz * 512 - qz0          # multiples of 8
            gs = np.where(r['have'], r['ground'], -9999)[::C8, ::C8]
            j0, i0 = oz // C8, ox // C8; a0, b0 = max(0, -j0), max(0, -i0)
            j1, i1 = min(qh, j0 + 64), min(qw, i0 + 64)
            if j1 > max(0, j0) and i1 > max(0, i0): cg[max(0, j0):j1, max(0, i0):i1] = gs[a0:a0 + j1 - max(0, j0), b0:b0 + i1 - max(0, i0)]
        top = int(cg.max())
        cap = cg >= top - 1
        if top >= 250 and cap.sum() >= 40:               # at least a few football pitches of it
            d = np.zeros(cap.shape, np.float32); m = cap.copy(); it = 0
            while m.any() and it < 600:                      # distance in from the cut's edge (octagon-ish: 4 and 8 neighbours in turn)
                d += m; it += 1; e = m.copy()
                e[1:] &= m[:-1]; e[:-1] &= m[1:]; e[:, 1:] &= m[:, :-1]; e[:, :-1] &= m[:, 1:]
                if it % 2:
                    e[1:, 1:] &= m[:-1, :-1]; e[:-1, :-1] &= m[1:, 1:]; e[1:, :-1] &= m[:-1, 1:]; e[:-1, 1:] &= m[1:, :-1]
                m = e
            rng = np.random.default_rng(11)
            def soft(r):                                     # smooth noise (three box passes ~ gaussian), std 1
                a = rng.standard_normal(cap.shape).astype(np.float32)
                for _ in range(3): a = box_blur(a, r)
                return a / max(1e-6, a.std())
            ridge = lambda a: 1 - np.minimum(1, np.abs(a) * 0.8)       # sharp crests where the noise crosses zero
            rough = 0.5 * ridge(soft(14)) + 0.3 * ridge(soft(6)) + 0.2 * ridge(soft(2))
            dm = d * C8                                      # metres in from the edge
            rise = peak_h * (1 - np.exp(-dm / max(1.0, peak_w))) * (0.35 + 0.65 * rough) + 6 * soft(1)
            lift = (box_blur(np.where(cap, np.maximum(rise, 0), 0).astype(np.float32), 2), qx0, qz0, C8, top)
            progress(f'Raising {int(cap.sum()) * 64 / 1e6:.1f} km2 of cut-off mountain tops (cut at y {top})')
    def lifted(mx0, mz0, w, h):
        if lift is None: return 0
        L, qx0, qz0, C8, _ = lift
        fx = (np.arange(mx0, mx0 + w) - qx0) / C8; fz = (np.arange(mz0, mz0 + h) - qz0) / C8
        ix = np.clip(np.floor(fx).astype(int), 0, L.shape[1] - 2); iz = np.clip(np.floor(fz).astype(int), 0, L.shape[0] - 2)
        tx = np.clip(fx - ix, 0, 1)[None, :]; tz = np.clip(fz - iz, 0, 1)[:, None]
        a = L[iz][:, ix]; b = L[iz][:, ix + 1]; c = L[iz + 1][:, ix]; e = L[iz + 1][:, ix + 1]
        return (a * (1 - tx) + b * tx) * (1 - tz) + (c * (1 - tx) + e * tx) * tz
    gx0, gx1, gzS, gzN = x0 - cx, x1 - cx, cz - z1, cz - z0   # the area in game coordinates
    floor = sea - 12
    def piece(mx0, mz0, size):
        """heights (game m, row 0 = north) every 1 m over size+1 blocks, ground kinds, water, logs"""
        g = area.grid(mx0 - M, mz0 - M, size + 1 + 2 * M, size + 1 + 2 * M)
        inside = np.zeros(g['have'].shape, bool)
        zs = np.arange(mz0 - M, mz0 - M + inside.shape[0])[:, None]; xs = np.arange(mx0 - M, mx0 - M + inside.shape[1])[None, :]
        inside = (xs >= x0) & (xs <= x1) & (zs >= z0) & (zs <= z1)
        ok = g['have'] & (g['ground'] > -9999) & inside
        surf = np.where(ok, g['ground'] + 1.0, floor).astype(np.float32)
        if lift is not None: surf += np.where(ok & (g['ground'] >= lift[4] - 3), lifted(mx0 - M, mz0 - M, surf.shape[1], surf.shape[0]), 0)
        hm = sea_m + (box_blur(surf, smooth) - sea) * vscale
        sl = (slice(M, M + size + 1), slice(M, M + size + 1))
        return {'h': np.clip(hm[sl], 0, 1000), 'ok': ok[sl], 'kind': g['kind'][sl], 'water': g['water'][sl], 'ground': g['ground'][sl],
                'log': g['log'][sl], 'wood': g['wood'][sl]}
    def paint(p, step):
        """macro colours and control (layer ids) at 'step' m, row 0 = north"""
        k = p['kind'][:-1, :-1]; h = p['h'][:-1, :-1]; n = k.shape[0] // step
        col = KCOL_A[k]; ctrl = np.concatenate([KCTRL_A[k], np.full(k.shape + (1,), 255, np.uint8)], 2)
        gy, gx = np.gradient(h); slope = np.degrees(np.arctan(np.hypot(gx, gy)))
        steep = (k == KIDX['grass']) & (slope > 38)
        col[steep] = col[steep] * 0.55 + KCOL_A[KIDX['rock']] * 0.45; ctrl[steep] = (0, 2, 67, 255)
        wet = (p['water'][:-1, :-1] > p['ground'][:-1, :-1]) | ~p['ok'][:-1, :-1]
        col[wet] = col[wet] * 0.4 + np.array((96, 84, 64)) * 0.6; ctrl[wet] = (3, 2, 60, 255)
        rng = np.random.default_rng(7); nz = box_blur(rng.standard_normal(k.shape).astype(np.float32), 3); nz /= max(1e-6, nz.std())
        col *= (1 + 0.05 * nz)[..., None]
        mac = col[:n * step, :n * step].reshape(n, step, n, step, 3).mean((1, 3))
        return np.clip(mac, 0, 255).astype(np.uint8), ctrl[:n * step:step, :n * step:step]
    cells = collections.defaultdict(list)
    def tree_cells(p, mx0, mz0):
        zz, xx = np.nonzero((p['log'] > p['ground']) & p['ok'])
        for z, x, t, w, hh in zip(zz, xx, (p['log'] - p['ground'])[zz, xx], p['wood'][zz, xx], p['h'][zz, xx]):
            gx, gz = mx0 + x - cx + 0.5, cz - (mz0 + z) - 0.5
            cells[(int(gx // 30), int(gz // 30))].append((gx, gz, float(hh), int(t), int(w)))
    b64 = lambda b: base64.b64encode(b).decode()
    enc = lambda h: b64(np.clip(np.round(h / 1000 * 65535), 0, 65535).astype('<u2').tobytes())
    # ---- the main 4 km: heights every hstep m (row 0 = game z -2048 = Minecraft south), colours every 2 m (top = north)
    progress('Building the main 4 km of ground')
    p = piece(cx - 2048, cz - 2048, 4096)
    main = {'hstep': hstep, 'heights': enc(p['h'][::-1][::hstep, ::hstep]), 'paint': {'macro': b64(png_bytes(paint(p, 2)[0]))}}
    if trees: tree_cells(p, cx - 2048, cz - 2048)
    del p
    # ---- added land beyond it: 512 m tiles (heights every 2 m), skipping open sea
    tiles = []
    ex0, ex1 = int(math.floor((gx0 + 2048) / 512)), int(math.floor((gx1 + 2048 - 1) / 512))
    ez0, ez1 = int(math.floor((gzS + 2048) / 512)), int(math.floor((gzN + 2048 - 1) / 512))
    todo = [(ex, ez) for ez in range(ez0, ez1 + 1) for ex in range(ex0, ex1 + 1) if not (0 <= ex < 8 and 0 <= ez < 8)]
    for i, (ex, ez) in enumerate(todo):
        progress(f'Added land: tile {i + 1} of {len(todo)}')
        tx0, tz0 = -2048 + ex * 512, -2048 + ez * 512          # game west / south edge
        mx0, mz0 = cx + tx0, cz - (tz0 + 512)                  # Minecraft west / north edge
        p = piece(mx0, mz0, 512)
        if not p['ok'].any() or p['h'][p['ok']].max() < sea_m - 1: continue
        mac, ctrl = paint(p, 2)
        tiles.append({'x': ex, 'z': ez, 'height': round(float(np.median(p['h'])), 1), 'hstep': 2, 'heights': enc(p['h'][::-1][::2, ::2]),
                      'paint': {'size': 256, 'control': b64(png_bytes(ctrl)), 'macro': b64(png_bytes(mac))}})
        if trees: tree_cells(p, mx0, mz0)
    # ---- trees: one spawner per patch of forest, the commonest wood there
    objects = []
    if trees:
        progress('Placing trees')
        rnd = random.Random(1)
        for key, ks in sorted(cells.items(), key=lambda kv: -len(kv[1])):
            if len(ks) < tree_min or len(objects) >= max_trees: break
            gx, gz, hh, t, w = max(ks, key=lambda q: q[3])
            if hh < sea_m + 0.5: continue
            sp = WOODS[collections.Counter(q[4] for q in ks).most_common(1)[0][0]]
            pf, hs = TREES.get(sp, TREES['oak'])
            if sp == 'spruce' and t > 22: pf, hs = REDWOOD
            objects.append({'prefab': pf, 'hash': hs, 'pos': [round(gx, 2), round(hh - 0.2, 2), round(gz, 2)], 'ground': False, 'dy': 0,
                            'yaw': round(rnd.uniform(0, 360), 1), 'scale': 1, 'group': 'Minecraft: trees'})
    sites = []
    for s in meta.get('sites', []):
        mx, mz = (s['mc_x'][0] + s['mc_x'][1]) / 2, (s['mc_z'][0] + s['mc_z'][1]) / 2
        if x0 <= mx <= x1 and z0 <= mz <= z1:
            sites.append({'name': f"Build ({s['blocks']} blocks, {s['mc_x'][1] - s['mc_x'][0]} x {s['mc_z'][1] - s['mc_z'][0]} m)", 'pos': [round(mx - cx, 1), None, round(cz - mz, 1)]})
    pad = 3000
    m = {'format': 'worldforge-map', 'version': 1, 'name': meta.get('title', name), 'url': '',
         'terrain': {'base': 'MasterTerrainData', 'origin': [-2048, -2048], 'size': 4096, 'heightMax': 1000, 'strokes': [],
                     'sea': {'level': sea_m}, 'main': main, 'extend': {'tile': 512, 'tiles': tiles},
                     'paint': {'grid': 2, 'source': 'generic', 'layers': [], 'strokes': []}},
         'water': [{'name': 'Sea', 'kind': 'ocean', 'level': sea_m, 'rect': [min(gx0, -2048) - pad, min(gzS, -2048) - pad, max(gx1, 2048) + pad, max(gzN, 2048) + pad]}],
         'remove': [], 'scenery': [], 'objects': objects,
         'notes': {'source': f"Minecraft world \"{meta.get('title', name)}\", blocks x {x0}..{x1}, z {z0}..{z1}; Minecraft ({cx}, {cz}) is the middle of the map; "
                             f"1 block = 1 m, Minecraft sea (y {sea}) = {sea_m:g} m", 'minecraft': {'world': name, 'rect': [x0, z0, x1, z1], 'center': [cx, cz], 'sea': sea},
                   'sites': sites[:200]}}
    title = (file or meta.get('title') or name).replace('.wfmap.json', '').strip()[:60] or name
    m['name'] = title                                  # the editor names the file after the map: keep the two the same
    file = (re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-') or 'map') + '.wfmap.json'
    os.makedirs(MAPS, exist_ok=True)
    json.dump(m, open(os.path.join(MAPS, file), 'w'), separators=(',', ':'))
    return {'file': file, 'tiles': len(tiles), 'trees': len(objects), 'sites': len(sites), 'kb': os.path.getsize(os.path.join(MAPS, file)) // 1024}

def worlds():
    out = []
    if os.path.isdir(MC_CACHE):
        for n in sorted(os.listdir(MC_CACHE)):
            f = os.path.join(MC_CACHE, n, 'info.json')
            if os.path.exists(f):
                try: d = json.load(open(f)); d.pop('sites', None); out.append(d)
                except Exception: pass
    return out

if __name__ == '__main__':
    a = sys.argv[1:]
    say = lambda msg, *r: print(msg, flush=True)
    if a[:1] == ['scan'] and len(a) >= 2: print(json.dumps({k: v for k, v in scan(a[1], a[2] if len(a) > 2 else None, say).items() if k != 'sites'}))
    elif a[:1] == ['build'] and len(a) >= 6: print(build(a[1], [float(v) for v in a[2:6]], a[6] if len(a) > 6 else None, progress=say))
    else: print(__doc__)
