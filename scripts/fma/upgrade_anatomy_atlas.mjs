// Run against the refined atlas. With no --write, only report the proposed changes.
import { readFileSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../', import.meta.url));
const atlas = join(root, 'tools', 'fma-3d-acupoint-atlas-bmi25.html');
const write = process.argv.includes('--write');
const objDir = process.argv.slice(2).find(arg => !arg.startsWith('--'));
const center = [1.5876, 780.0139, 103.0002];

// FMA identifiers are those of the individual heads, in right/left order.
const armHeads = [
  ['FJ1512', 37684, 37685, '위팔두갈래근 짧은갈래', 'short head of biceps brachii', true],
  ['FJ1478', 37686, 37687, '위팔두갈래근 긴갈래', 'long head of biceps brachii', true],
  ['FJ1480', 37695, 37696, '위팔세갈래근 안쪽갈래', 'medial head of triceps brachii'],
  ['FJ1477', 37697, 37698, '위팔세갈래근 가쪽갈래', 'lateral head of triceps brachii'],
  ['FJ1479', 37699, 37700, '위팔세갈래근 긴갈래', 'long head of triceps brachii', true],
  ['FJ1474', 38560, 38561, '원엎침근 위팔갈래', 'humeral head of pronator teres'],
  ['FJ1516', 38562, 38563, '원엎침근 자갈래', 'ulnar head of pronator teres'],
  ['FJ1473', 38617, 38618, '자쪽손목굽힘근 위팔갈래', 'humeral head of flexor carpi ulnaris'],
  ['FJ1518', 38619, 38620, '자쪽손목굽힘근 자갈래', 'ulnar head of flexor carpi ulnaris'],
];

function encode(values, Type) {
  return Buffer.from(Type.from(values).buffer).toString('base64');
}

function decode(base64, Type) {
  return new Type(Uint8Array.from(Buffer.from(base64, 'base64')).buffer);
}

function cleanLayer(layer) {
  const v = decode(layer.pos, Float32Array);
  const faces = decode(layer.idx, Uint32Array);
  const count = faces.length / 3;
  if (faces.length % 3 || v.length % 3 || !v.every(Number.isFinite)) {
    throw new Error(`Invalid geometry in ${layer.id}`);
  }
  const ranges = layer.parts ?? [{ f0: 0, f1: count }];
  const result = [];
  const parts = [];
  let previousEnd = 0;
  let degenerate = 0;
  let duplicates = 0;
  for (const part of ranges) {
    const { f0, f1 } = part;
    if (!Number.isInteger(f1) || f0 !== previousEnd || f1 <= f0 || f1 > count) {
      throw new Error(`Invalid face range in ${layer.id}`);
    }
    const seen = new Set();
    const start = result.length / 3;
    for (let i = f0 * 3; i < f1 * 3; i += 3) {
      const a = faces[i], b = faces[i + 1], c = faces[i + 2];
      if (Math.max(a, b, c) >= v.length / 3) throw new Error(`Invalid index in ${layer.id}`);
      const x = a * 3, y = b * 3, z = c * 3;
      const ux = v[y] - v[x], uy = v[y + 1] - v[x + 1], uz = v[y + 2] - v[x + 2];
      const vx = v[z] - v[x], vy = v[z + 1] - v[x + 1], vz = v[z + 2] - v[x + 2];
      if (uy * vz === uz * vy && uz * vx === ux * vz && ux * vy === uy * vx) {
        degenerate++;
        continue;
      }
      const low = Math.min(a, b, c), high = Math.max(a, b, c);
      const key = `${low},${a + b + c - low - high},${high}`;
      if (seen.has(key)) {
        duplicates++;
        continue;
      }
      seen.add(key);
      result.push(a, b, c);
    }
    if (start === result.length / 3) throw new Error(`Empty part in ${layer.id}`);
    parts.push({ ...part, f0: start, f1: result.length / 3 });
    previousEnd = f1;
  }
  if (previousEnd !== count) throw new Error(`Unassigned faces in ${layer.id}`);
  if (degenerate + duplicates > 0) {
    layer.idx = encode(result, Uint32Array);
    if (layer.parts) layer.parts = parts;
    console.log(`${layer.id}: ${count} → ${result.length / 3} faces; ${duplicates} duplicates, ${degenerate} degenerate`);
  }
}

function loadObj(path) {
  const vertices = [];
  const faces = [];
  for (const line of readFileSync(path, 'utf8').split(/\r?\n/)) {
    const [type, ...fields] = line.trim().split(/\s+/);
    if (type === 'v') vertices.push(fields.slice(0, 3).map(Number));
    if (type === 'f') {
      if (fields.length !== 3) throw new Error(`Non-triangular OBJ face in ${path}`);
      faces.push(...fields.map(field => Number(field.split('/')[0]) - 1));
    }
  }
  if (!vertices.length || !faces.length || !faces.every(i => Number.isInteger(i) && i >= 0 && i < vertices.length)) {
    throw new Error(`Invalid OBJ in ${path}`);
  }
  return { vertices, faces };
}

function addArmLayer(layers, dir) {
  const { pivot_verification: pivots } = JSON.parse(readFileSync(
    join(root, 'data', 'fma_3d_custom', 'shoulder_fma_muscle_report.json'), 'utf8'));
  const positions = [], indices = [], parts = [];
  for (const [obj, right, left, ko, en, fromScapula] of armHeads) {
    for (const [side, suffix, fma, sign] of [['R', '', right, 1], ['L', 'M', left, -1]]) {
      const { vertices, faces } = loadObj(join(dir, `${obj}${suffix}.obj`));
      const [px, , pz] = pivots[side].pivot_bp3d_mm;
      const originZ = Math.max(...vertices.map(v => v[2]));
      const offset = positions.length / 3;
      const f0 = indices.length / 3;
      for (const [x, y, z] of vertices) {
        // Preserve the scapular attachment. The rest of the arm follows the displayed skeleton.
        const t = fromScapula ? Math.min(1, Math.max(0, (originZ - z - 12) / 70)) : 1;
        const angle = sign * (28 * Math.PI / 180) * t * t * (3 - 2 * t);
        const c = Math.cos(angle), s = Math.sin(angle);
        positions.push(px + c * (x - px) + s * (z - pz) - center[0],
          pz - s * (x - px) + c * (z - pz) - center[1], -y - center[2]);
      }
      for (const index of faces) indices.push(index + offset);
      parts.push({
        ko, en, side, fma: `FMA:${fma}`, f0, f1: indices.length / 3,
        src: 'BodyParts3D 4.0 · 어깨벌림 자세 보정',
      });
    }
  }
  const layer = {
    id: 'muscle_arm_heads', group: 'muscle',
    label: '위팔·아래팔 근육 (두갈래근·세갈래근·원엎침근·자쪽손목굽힘근)',
    fma: parts.map(part => part.fma).join(', '), color: '#d26255', opacity: 0.62,
    visible: true, pos: encode(positions, Float32Array), idx: encode(indices, Uint32Array), parts,
  };
  const existing = layers.findIndex(item => item.id === layer.id);
  const upper = layers.findIndex(item => item.id === 'muscle_upper');
  if (upper < 0) throw new Error('Missing muscle_upper layer');
  layers.splice(existing < 0 ? upper + 1 : existing, existing < 0 ? 0 : 1, layer);
  console.log(`${layer.id}: ${parts.length} parts, ${positions.length / 3} vertices, ${indices.length / 3} faces`);
}

const html = readFileSync(atlas, 'utf8');
const payload = /<script id="atlas-data" type="application\/json">(.*?)<\/script>/s.exec(html);
if (!payload) throw new Error('Missing atlas data');
const data = JSON.parse(payload[1]);
if (!data.layers.some(layer => layer.id === 'muscle_shoulder_linear') ||
    !data.layers.some(layer => layer.id === 'muscle_shoulder_posterior') ||
    data.points || data.meridians) {
  throw new Error('Expected the refined anatomy-only atlas');
}
if (objDir) addArmLayer(data.layers, objDir);
for (const layer of data.layers) cleanLayer(layer);
const serialized = JSON.stringify(data).replaceAll('</', '<\\/');
if (write && serialized !== payload[1]) {
  const path = `${atlas}.${process.pid}.tmp`;
  const offset = payload.index + payload[0].indexOf('>') + 1;
  writeFileSync(path, html.slice(0, offset) + serialized + html.slice(offset + payload[1].length), { flag: 'wx' });
  renameSync(path, atlas);
}
