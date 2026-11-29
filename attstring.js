// A Township Tale save-string encoder/decoder (spawn strings).
// Format as documented by the att-string-transcoder project (MIT, Marc Dingena): a bit stream of
//   prefab hash, position (3 floats), rotation (4 floats), scale (float),
//   components:  [hash, bit length, bits]...  0
//   entities:    [hash, bit length, (alive bit + components...)]...  0
//   children:    [1, parent entity hash, child prefab...]...  0-bit
// padded to 32 bits, written as "hash,bytes,uint,uint,...," plus "|count,componentHash,version,...," .

export const COMPONENT = {
  PhysicalMaterialPart: 272188517,
  NetworkRigidbody: 2290978823,
  DurabilityModule: 1871432223,
};

export const MATERIALS = {
  Aluminium: 20178, Ash: 19966, Birch: 37260, Brass: 11420, Canvas: 61790, CarsiAlloy: 24094, Copper: 20186,
  DaisLeather: 33384, DaisRedLeather: 37850, DarkSteelAlloy: 55232, EvinonSteelAlloy: 31502, Gold: 56394, Iron: 1,
  Mythril: 31174, Oak: 24722, OrchiAlloy: 16222, RedIronAlloy: 31468, Redwood: 10962, RedwoodGoteraCoreMaterial: 29972,
  Rope: 35204, Silver: 28618, Straw: 16882, Tin: 54964, TrainingMetalCold: 16064, TrainingMetalHot: 3288,
  UnknownLeather: 42316, Walnut: 15500, WhiteGoldAlloy: 24028, WyrmFaceLeather: 63538,
};

const f32 = new DataView(new ArrayBuffer(4));
const bin = (n, w) => (n >>> 0).toString(2).padStart(w, '0').slice(-w);

class Writer {
  constructor() { this.parts = []; this.len = 0; }
  bits(s) { this.parts.push(s); this.len += s.length; }
  bool(b) { this.bits(b ? '1' : '0'); }
  uint(n) { this.bits(bin(n, 32)); }
  float(x) { f32.setFloat32(0, x); this.bits(bin(f32.getUint32(0), 32)); }
  done() { return this.parts.join(''); }
}

class Reader {
  constructor(s) { this.s = s; this.i = 0; }
  bits(n) { if (this.i + n > this.s.length) throw new Error('String ends too early'); const r = this.s.substr(this.i, n); this.i += n; return r; }
  bool() { return this.bits(1) === '1'; }
  uint() { return parseInt(this.bits(32), 2) >>> 0; }
  float() { f32.setUint32(0, this.uint()); return f32.getFloat32(0); }
}

// ---- component payloads (version 1)
export function materialComponent(materialHash) {
  const w = new Writer(); w.uint(materialHash);
  return { hash: COMPONENT.PhysicalMaterialPart, version: 1, bits: w.done() };
}
export function rigidbodyComponent({ position = [0, 0, 0], rotation = [0, 0, 0, 1], kinematic = false, sleeping = false, velocity = [0, 0, 0], angular = [0, 0, 0] } = {}) {
  const w = new Writer();
  position.forEach(v => w.float(v)); rotation.forEach(v => w.float(v));
  w.bool(kinematic); w.bool(sleeping);
  velocity.forEach(v => w.float(v)); angular.forEach(v => w.float(v));
  return { hash: COMPONENT.NetworkRigidbody, version: 1, bits: w.done() };
}
export function durabilityComponent(integrity) {
  const w = new Writer(); w.float(integrity);
  return { hash: COMPONENT.DurabilityModule, version: 1, bits: w.done() };
}
export function readMaterial(c) { return new Reader(c.bits).uint(); }
export function readRigidbody(c) {
  const r = new Reader(c.bits);
  const v3 = () => [r.float(), r.float(), r.float()];
  return { position: v3(), rotation: [r.float(), r.float(), r.float(), r.float()], kinematic: r.bool(), sleeping: r.bool(), velocity: v3(), angular: v3() };
}
export function readDurability(c) { return new Reader(c.bits).float(); }

// ---- prefab:  { hash, position:[3], rotation:[4], scale, components:[{hash,version,bits}], entities:[{hash,alive,components}], children:[{parentHash,prefab}] }
function writeComponents(w, comps) {
  for (const c of comps) { w.uint(c.hash); w.uint(c.bits.length); w.bits(c.bits); }
  w.uint(0);
}
function prefabBits(p) {
  const w = new Writer();
  w.uint(p.hash);
  (p.position || [0, 0, 0]).forEach(v => w.float(v));
  (p.rotation || [0, 0, 0, 1]).forEach(v => w.float(v));
  w.float(p.scale ?? 1);
  writeComponents(w, p.components || []);
  for (const e of p.entities || []) {
    const ew = new Writer(); ew.bool(e.alive !== false); writeComponents(ew, e.components || []);
    const eb = ew.done();
    w.uint(e.hash); w.uint(eb.length); w.bits(eb);
  }
  w.uint(0);
  for (const ch of p.children || []) { w.bool(true); w.uint(ch.parentHash); w.bits(prefabBits(ch.prefab)); }
  w.bool(false);
  return w.done();
}

function collectVersions(p, map) {
  const add = c => {
    if (map.has(c.hash) && map.get(c.hash) !== c.version) throw new Error(`Component ${c.hash} appears with versions ${map.get(c.hash)} and ${c.version}`);
    map.set(c.hash, c.version);
  };
  (p.components || []).forEach(add);
  (p.entities || []).forEach(e => (e.components || []).forEach(add));
  (p.children || []).forEach(ch => collectVersions(ch.prefab, map));
  return map;
}

export function encode(p, { versions = true } = {}) {
  let bits = prefabBits(p);
  const bytes = Math.ceil(bits.length / 8);       // the game writes the exact byte count, then whole 32-bit numbers
  const pad = bits.length % 32 === 0 ? 0 : 32 - (bits.length % 32);
  bits += '0'.repeat(pad);
  const uints = [];
  for (let i = 0; i < bits.length; i += 32) uints.push(parseInt(bits.substr(i, 32), 2) >>> 0);
  const data = [p.hash, bytes, ...uints].join(',');
  const vmap = collectVersions(p, new Map());
  const parts = [data];
  if (versions && vmap.size > 0 && ![...vmap.values()].includes(0))
    parts.push(`${vmap.size},${[...vmap.entries()].map(([h, v]) => `${h},${v}`).join(',')}`);
  return parts.join(',|') + ',';
}

function readComponents(r) {
  const out = [];
  for (;;) {
    const hash = r.uint();
    if (hash === 0) return out;
    const len = r.uint();
    out.push({ hash, version: 0, bits: r.bits(len) });
  }
}
function readPrefab(r) {
  const p = { hash: r.uint() };
  p.position = [r.float(), r.float(), r.float()];
  p.rotation = [r.float(), r.float(), r.float(), r.float()];
  p.scale = r.float();
  p.components = readComponents(r);
  p.entities = [];
  for (;;) {
    const hash = r.uint();
    if (hash === 0) break;
    const len = r.uint();
    const er = new Reader(r.bits(len));
    p.entities.push({ hash, alive: er.bool(), components: readComponents(er) });
  }
  p.children = [];
  while (r.bool()) { const parentHash = r.uint(); p.children.push({ parentHash, prefab: readPrefab(r) }); }
  return p;
}
function applyVersions(p, vmap) {
  const set = c => { c.version = vmap.get(c.hash) ?? 0; };
  p.components.forEach(set);
  p.entities.forEach(e => e.components.forEach(set));
  p.children.forEach(ch => applyVersions(ch.prefab, vmap));
}

export function decode(str) {
  const s = String(str).trim().replace(/\s+/g, '');
  if (!/^[0-9,|]+$/.test(s)) throw new Error('A spawn string only has digits, commas and |');
  const [dataPart, verPart] = s.split('|');
  const nums = dataPart.split(',').filter(x => x !== '').map(Number);
  if (nums.length < 3) throw new Error('Too short to be a spawn string');
  const [, bytes, ...uints] = nums;
  const bits = uints.map(u => bin(u, 32)).join('');
  // The game writes its exact byte count (not always a multiple of 4); the numbers that follow are that rounded up to whole 32-bit words.
  if (Math.ceil(bytes / 4) !== uints.length)
    throw new Error(`The string says it holds ${bytes} bytes (${Math.ceil(bytes / 4)} numbers) but ${uints.length} numbers follow - part of it may be missing`);
  const p = readPrefab(new Reader(bits));
  const vmap = new Map();
  if (verPart) {
    const v = verPart.split(',').filter(x => x !== '').map(Number);
    for (let i = 1; i + 1 < v.length; i += 2) vmap.set(v[i], v[i + 1]);
  }
  applyVersions(p, vmap);
  return p;
}

// ---------------------------------------------------------------------------------------------------------------
// Settings ("components") the game saves in strings, described field by field so the editor can show and edit them.
// Field types: f32, u32, i32 (sign bit + 31 bits, negatives offset by 2^31), u64 (low word first), bool;
//   ['name', 'list', fields, nullable]  a u32 count, then each item (preceded by a null flag when nullable)
//   ['name', 'opt', fields]             a null flag, then the fields when present
//   ['name', 'u32list']                 a u32 count, then that many u32
// Layouts as documented by att-string-transcoder; versions are the ones these layouts describe.
const V3 = n => [[n + 'X', 'f32'], [n + 'Y', 'f32'], [n + 'Z', 'f32']];
const Q4 = n => [[n + 'X', 'f32'], [n + 'Y', 'f32'], [n + 'Z', 'f32'], [n + 'W', 'f32']];
const SENDER = [['updatedValue', 'u32'], ['changedExternally', 'u32'], ['identifier', 'u32']];
export const SCHEMAS = {
  PhysicalMaterialPart: { hash: 272188517, version: 1, fields: [['materialHash', 'u32']] },
  NetworkRigidbody: { hash: 2290978823, version: 1, fields: [...V3('position'), ...Q4('rotation'), ['isKinematic', 'bool'], ['isServerSleeping', 'bool'], ...V3('velocity'), ...V3('angularVelocity')] },
  DurabilityModule: { hash: 1871432223, version: 1, fields: [['integrity', 'f32']] },
  Fire: { hash: 3457519710, version: 2, min: 1, fields: [['fuelConsumptionProgress', 'f32']] },
  HeatSourceBase: { hash: 4109360768, version: 2, min: 1, fields: [['isLit', 'bool'], ['progress', 'f32'], ['time', 'u64']] },
  Fuse: { hash: 3665939353, version: 1, fields: [['isFinished', 'bool'], ['isLit', 'bool'], ['currentFuseAmount', 'f32']] },
  Door: { hash: 2624099526, version: 1, fields: [['isOpen', 'bool']] },
  SlidingDoor: { hash: 3583462804, version: 1, fields: [['isOpen', 'bool']] },
  BasicDecay: { hash: 3801256786, version: 3, min: 3, fields: [['isDisabled', 'bool'], ['timelineEntry', 'u64']] },
  WoodcutTree: { hash: 1098050191, version: 3, min: 3, fields: [['presetHash', 'u32'], ['speciesHash', 'u32']] },
  PickupDock: { hash: 2592242915, version: 2, min: 2, fields: [['dockedTypeHash', 'u32'], ['quantity', 'i32'], ['childIndex', 'i32']] },
  Pickup: { hash: 1454441398, version: 2, min: 2, fields: [['lastInteractorPlayerId', 'i32'],
    ['dockedMemory', 'list', [['grabPointIndex', 'i32'], ['lastLinearPosition', 'f32'], ...V3('lastPosition'), ...Q4('lastRotation')], true]] },
  LiquidContainer: { hash: 4179293747, version: 1, fields: [['canAddTo', 'bool'], ['canRemoveFrom', 'bool'], ['contentLevel', 'i32'],
    ['hasContent', 'bool'], ['isCustom', 'bool'], ['presetHash', 'u32'],
    ['customData', 'opt', [['colorR', 'f32'], ['colorG', 'f32'], ['colorB', 'f32'], ['colorA', 'f32'], ['isConsumableThroughSkin', 'bool'],
      ['visualDataHash', 'u32'], ['effects', 'list', [['hash', 'u32'], ['strengthMultiplier', 'f32']], true], ['foodChunks', 'u32list']]]] },
  StatManager: { hash: 2563567105, version: 2, min: 2, fields: [
    ['stats', 'list', [['hash', 'u32'], ['baseFlat', 'f32']], true],
    ['modifiers', 'list', [['hash', 'u32'], ['value', 'f32'], ['isMultiplier', 'bool'], ['time', 'u64']], true],
    ['indirectStatModifiers', 'list', [['hash', 'u32'], ['time', 'u64'],
      ['modifiers', 'list', [['valueOverDurationHash', 'u32'], ['baseValue', 'f32'], ['duration', 'u32'], ['tick', 'u32']], false]], true]] },
  SpawnArea: { hash: 2617495528, version: 1, fields: [['size', 'f32'], ['groundLayers', 'i32'], ['avoidLayers', 'i32'], ['isAligningNormal', 'bool'], ['maxAcceptableAngleDot', 'f32']] },
  PopulationSpawnArea: { hash: 3070493599, version: 2, min: 2, fields: [['definition', 'u32'], ['isPopulationStarted', 'bool'],
    ['children', 'list', [['index', 'i32'], ['pointIndex', 'i32']], true], ['maxPopulation', 'i32'], ['currentPopulation', 'i32'],
    ['checkPopulationTime', 'u64'], ['numberOfSpawnPoints', 'i32'], ['startingPopulation', 'i32'], ['isOneOff', 'bool']] },
  LogicBoolReceiver: { hash: 3751351177, version: 1, fields: [['sender', 'u32']] },
  LogicFloatReceiver: { hash: 3188272159, version: 1, fields: [['sender', 'u32']] },
  LogicIntReceiver: { hash: 1081247904, version: 1, fields: [['sender', 'u32']] },
  LogicVector3Receiver: { hash: 1228539097, version: 1, fields: [['sender', 'u32']] },
  LogicBoolSender: { hash: 1257282635, version: 2, min: 2, fields: [...SENDER, ['value', 'bool']] },
  LogicFloatSender: { hash: 2120963769, version: 1, fields: [...SENDER, ['value', 'f32']] },
  LogicIntSender: { hash: 2880587164, version: 1, fields: [...SENDER, ['value', 'i32']] },
  LogicVector3Sender: { hash: 2026743731, version: 1, fields: [...SENDER, ...V3('value')] },
  LogicGateReceiver: { hash: 1391720462, version: 2, min: 2, fields: [['senders', 'u32list'], ['operationType', 'i32'], ['isInversedOutputSaved', 'bool']] },
};
export const SCHEMA_BY_HASH = Object.fromEntries(Object.entries(SCHEMAS).map(([n, s]) => [s.hash, { name: n, ...s }]));

function readI32(r) { const pos = r.bool(); const v = parseInt(r.bits(31), 2); return pos ? v : v - 2147483648; }
function writeI32(w, n) { n = Math.trunc(n) || 0; const pos = n >= 0; w.bool(pos); w.bits(bin(pos ? n : n + 2147483648, 31)); }
function readU64(r) { const lo = r.uint(), hi = r.uint(); return hi * 4294967296 + lo; }
function writeU64(w, n) { n = Math.max(0, Math.floor(n) || 0); w.uint(n % 4294967296); w.uint(Math.floor(n / 4294967296)); }

function readFields(r, fields) {
  const o = {};
  for (const [name, type, sub, nullable] of fields) {
    if (type === 'f32') o[name] = r.float();
    else if (type === 'u32') o[name] = r.uint();
    else if (type === 'i32') o[name] = readI32(r);
    else if (type === 'u64') o[name] = readU64(r);
    else if (type === 'bool') o[name] = r.bool();
    else if (type === 'u32list') { const n = r.uint(); o[name] = Array.from({ length: n }, () => r.uint()); }
    else if (type === 'opt') o[name] = r.bool() ? null : readFields(r, sub);
    else if (type === 'list') {
      const n = r.uint(); o[name] = [];
      for (let i = 0; i < n; i++) o[name].push(nullable && r.bool() ? null : readFields(r, sub));
    }
  }
  return o;
}
function writeFields(w, fields, o) {
  for (const [name, type, sub, nullable] of fields) {
    const v = o[name];
    if (type === 'f32') w.float(Number(v) || 0);
    else if (type === 'u32') w.uint(Math.max(0, Math.floor(Number(v) || 0)) >>> 0);
    else if (type === 'i32') writeI32(w, Number(v));
    else if (type === 'u64') writeU64(w, Number(v));
    else if (type === 'bool') w.bool(!!v);
    else if (type === 'u32list') { const a = Array.isArray(v) ? v : []; w.uint(a.length); a.forEach(x => w.uint(Number(x) >>> 0)); }
    else if (type === 'opt') { w.bool(v == null); if (v != null) writeFields(w, sub, v); }
    else if (type === 'list') {
      const a = Array.isArray(v) ? v : []; w.uint(a.length);
      for (const it of a) { if (nullable) w.bool(it == null); if (it != null) writeFields(w, sub, it); }
    }
  }
}
export function defaultsFor(fields) {
  const o = {};
  for (const [name, type, sub] of fields)
    o[name] = type === 'bool' ? false : type === 'list' || type === 'u32list' ? [] : type === 'opt' ? null : name === 'integrity' || name === 'rotationW' ? 1 : 0;
  return o;
}
/** component -> {name, data} when the layout is known and the version matches, else null */
export function readComponent(c) {
  const s = SCHEMA_BY_HASH[c.hash];
  if (!s || (c.version && (c.version < (s.min ?? s.version) || c.version > s.version))) return null;
  try {
    const r = new Reader(c.bits);
    const data = readFields(r, s.fields);
    if (r.i !== c.bits.length) return null;   // layout didn't use exactly all the bits: don't trust it
    return { name: s.name, data };
  } catch { return null; }
}
export function writeComponent(name, data, version) {
  const s = SCHEMAS[name]; const w = new Writer(); writeFields(w, s.fields, data);
  return { hash: s.hash, version: version || s.version, bits: w.done() };
}
