"""Fit the trunk skin of the atlas to the skeleton and the tissue it covers.

The target is an offset envelope of the displayed anatomy: bone + 6 mm, muscle and organs + 7 mm
(anterior lower abdomen and buttocks + 12 mm), vessels and nerves + 2 mm (the schematic linear muscle
fibre layers are left out), closed with a 26 mm radius
(48 mm in the axillae) and smoothed. A tissue signed-distance field keeps every skin vertex and
triangle sample at least `--clearance` mm outside bone, muscle, organs, vessels and nerves.

Only the trunk moves. Arm skin (along the humerus axis, close to arm tissue), leg skin, the head and
the neck above C7 keep their position; between them the skin keeps a blended fraction of its old
offset from the envelope. Trunk faces are refined to short edges first so that the triangles can
follow the envelope, then the surface is relaxed tangentially and re-projected. New skin
self-intersections are removed by scaling the displacement back locally.

    python -X utf8 scripts/fma/refine_atlas_trunk_skin.py            # fit and report only
    python -X utf8 scripts/fma/refine_atlas_trunk_skin.py --write    # update the HTML and report
"""

import argparse
import json
import time

import numpy as np
import open3d as o3d
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import distance_transform_edt, gaussian_filter, label
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

import refine_atlas_muscle_skin as skinfit
import refine_atlas_nerve_bone_clearance as geo
from refine_atlas_anatomical_fit import StableSkinScene
from refine_atlas_head_skin import Skin

SKIN = 'skin_bmi20'
REPORT = geo.REPO / 'data/fma_3d_custom/trunk_skin_fit_report.json'
GRID_MM = 2.0
BOX = (np.array([-330., -90., -230.]), np.array([330., 640., 230.]))
OFFSET = dict(bone=6.0, soft=7.0, soft_extra=5.0, thin=2.0)
CLOSE_MM, AXILLA_CLOSE_MM, SMOOTH_VOX = 26.0, 48.0, 2.5
EDGE_MM, STRETCH_MM = 7.0, 10.0
BARY = np.array([[1 / 3, 1 / 3, 1 / 3], [.5, .5, 0], [0, .5, .5], [.5, 0, .5],
                 [2 / 3, 1 / 6, 1 / 6], [1 / 6, 2 / 3, 1 / 6], [1 / 6, 1 / 6, 2 / 3]])
BONES = ('skeleton_axial', 'cartilage', 'skeleton_upper', 'skeleton_lower', 'skeleton_hand')
ARM = ('skeleton_upper', 'skeleton_hand', 'muscle_upper', 'muscle_arm_heads')
TRUNK = ('skeleton_axial', 'muscle_trunk', 'muscle_trunk_deep', 'muscle_neck_posterior')
LEG = ('skeleton_lower', 'muscle_lower')


def log(*items):
    print(*items, flush=True)


def smoothstep(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def laplacian(faces, n):
    edges = np.unique(np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0)
    rows, cols = np.r_[edges[:, 0], edges[:, 1]], np.r_[edges[:, 1], edges[:, 0]]
    degree = np.maximum(np.bincount(rows, minlength=n), 1)
    return csr_matrix((1 / degree[rows], (rows, cols)), shape=(n, n))


# ───────────────────────── fields ─────────────────────────
class Grid:
    def __init__(self):
        self.lo, hi = BOX
        self.shape = tuple(np.ceil((hi - self.lo) / GRID_MM).astype(int) + 1)
        self.axes = [self.lo[k] + GRID_MM * np.arange(self.shape[k]) for k in range(3)]

    def interp(self, values, fill):
        return RegularGridInterpolator(self.axes, values, bounds_error=False, fill_value=fill)

    def surface_distance(self, meshes):
        occupied = np.zeros(self.shape, bool)
        for vertices, faces in meshes:
            index = np.rint((surface_points(vertices, faces) - self.lo) / GRID_MM).astype(int)
            index = index[np.all((index >= 0) & (index < self.shape), axis=1)]
            occupied[tuple(index.T)] = True
        return (distance_transform_edt(~occupied) * GRID_MM).astype(np.float32)

    def outside(self, free):
        labels, _ = label(free)
        faces = [labels[0], labels[-1], labels[:, 0], labels[:, -1], labels[:, :, 0], labels[:, :, -1]]
        border = np.unique(np.concatenate([f.ravel() for f in faces]))
        return np.isin(labels, border[border > 0])

    def signed(self, outside):
        return (distance_transform_edt(outside) - distance_transform_edt(~outside)) * GRID_MM


def surface_points(vertices, faces, step=1.0):
    a, b, c = (vertices[faces[:, k]] for k in range(3))
    longest = np.max([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)], axis=0)
    splits = np.clip(np.ceil(longest / step).astype(int), 1, 40)
    points = [vertices]
    for count in np.unique(splits[splits > 1]):
        chosen = splits == count
        i, j = np.meshgrid(np.arange(count + 1), np.arange(count + 1))
        keep = i + j <= count
        u, v = (i[keep] / count)[None, :, None], (j[keep] / count)[None, :, None]
        points.append((a[chosen][:, None] * (1 - u - v) + b[chosen][:, None] * u + c[chosen][:, None] * v).reshape(-1, 3))
    return np.vstack(points)


def build_fields(meshes, groups):
    grid = Grid()
    distance = {name: grid.surface_distance([meshes[i] for i in ids]) for name, ids in groups.items()}
    x, y, z = np.meshgrid(*grid.axes, indexing='ij', sparse=True)
    extra = OFFSET['soft_extra'] * (smoothstep(z / 40) * smoothstep((250 - y) / 60) * smoothstep((y + 10) / 40)
                                    + smoothstep((-z - 20) / 40) * smoothstep((90 - y) / 50))
    offset = np.minimum(np.minimum(distance['bone'] - OFFSET['bone'], distance['soft'] - OFFSET['soft'] - extra),
                        distance['thin'] - OFFSET['thin'])

    def envelope(radius):
        out = grid.outside(offset > radius)
        return gaussian_filter((radius - grid.signed(~out)).astype(np.float32), SMOOTH_VOX)

    axilla = np.zeros(grid.shape, np.float32)
    for side in (1, -1):
        q = ((x - 185 * side) / 75) ** 2 + ((y - 440) / 95) ** 2 + ((z + 20) / 95) ** 2
        axilla = np.maximum(axilla, smoothstep((1 - np.sqrt(q)) / 0.5))
    phi = (1 - axilla) * envelope(CLOSE_MM) + axilla * envelope(AXILLA_CLOSE_MM)
    tissue = np.minimum(np.minimum(distance['bone'], distance['soft']), distance['thin'])
    sdf = grid.signed(grid.outside(tissue > 0.75 * GRID_MM)).astype(np.float32)
    return grid, phi, sdf


# ───────────────────────── mesh refinement ─────────────────────────
def refine(vertices, faces, marked, attributes):
    """Red-green refinement of the marked faces: 1→4 for red, 1→2 for a neighbour with one split edge."""
    marked = marked.copy()
    edge_of = lambda f: np.sort(np.stack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]], axis=1), axis=2)
    face_edges = edge_of(faces)
    keys = face_edges[..., 0].astype(np.int64) * len(vertices) + face_edges[..., 1]
    while True:
        split = np.isin(keys, np.unique(keys[marked]))
        promote = (~marked) & (split.sum(1) >= 2)
        if not promote.any():
            break
        marked |= promote
    unique, inverse = np.unique(keys[split], return_inverse=True)
    mid = np.full(keys.shape, -1)
    mid[split] = len(vertices) + inverse
    a, b = unique // len(vertices), unique % len(vertices)
    vertices = np.vstack([vertices, (vertices[a] + vertices[b]) / 2])
    attributes = [np.r_[attr, (attr[a] + attr[b]) / 2] for attr in attributes]
    new_faces = [faces[~split.any(1)]]
    red = faces[marked]
    m = mid[marked]
    new_faces += [np.column_stack(c) for c in ((red[:, 0], m[:, 0], m[:, 2]), (m[:, 0], red[:, 1], m[:, 1]),
                                                (m[:, 2], m[:, 1], red[:, 2]), (m[:, 0], m[:, 1], m[:, 2]))]
    green = (~marked) & split.any(1)
    for k in range(3):
        chosen = green & split[:, k]
        f, m = faces[chosen], mid[chosen, k]
        p, q, r = f[:, k], f[:, (k + 1) % 3], f[:, (k + 2) % 3]
        new_faces += [np.column_stack((p, m, r)), np.column_stack((m, q, r))]
    return vertices, np.vstack(new_faces).astype(np.int64), attributes


def refine_long(vertices, faces, active, limit, attributes, levels=4):
    for _ in range(levels):
        a, b, c = (vertices[faces[:, k]] for k in range(3))
        longest = np.max([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)], axis=0)
        marked = (longest > limit) & (active[faces].any(1))
        if not marked.any():
            break
        vertices, faces, attributes = refine(vertices, faces, marked, [active.astype(float)] + attributes)
        active, attributes = attributes[0] > 0, attributes[1:]
    return vertices, faces, active, attributes


# ───────────────────────── weights ─────────────────────────
def trunk_weight(vertices, faces, meshes):
    x, y, z = vertices.T
    near = lambda ids: cKDTree(np.vstack([meshes[i][0] for i in ids])).query(vertices)[0]
    d_arm, d_trunk, d_leg = near(ARM), near(TRUNK), near(LEG)
    weight = smoothstep((y + 30) / 90) * smoothstep((640 - y) / 80)
    arm = np.zeros(len(vertices))
    for side in (1, -1):
        head, elbow = np.array([168. * side, 535., -25.]), np.array([336. * side, 320., -35.])
        axis = (elbow - head) / np.linalg.norm(elbow - head)
        arm = np.maximum(arm, smoothstep(((vertices - head) @ axis - 10) / 50) * (1 - smoothstep((d_arm - 22) / 25)) * (x * side > 0))
    # The axillary folds join arm and trunk; they are fitted fully so that the old folds can spread out.
    axilla = np.zeros(len(vertices))
    for side in (1, -1):
        q = ((x - 185 * side) / 90) ** 2 + ((y - 440) / 110) ** 2 + ((z + 20) / 110) ** 2
        axilla = np.maximum(axilla, smoothstep((1 - np.sqrt(q)) / 0.4))
    weight *= 1 - arm * (1 - axilla)
    weight *= np.where(y < 120, 0.5 * smoothstep((d_leg - d_trunk) / 50 + 0.5) + 0.5 * smoothstep((y - 20) / 60), 1.)
    lap = laplacian(faces, len(vertices))
    for _ in range(15):
        weight = 0.5 * weight + 0.5 * (lap @ weight)
    weight[weight < 0.02] = 0
    return weight


# ───────────────────────── fitting ─────────────────────────
class Fitter:
    def __init__(self, grid, phi, sdf, clearance):
        self.phi = grid.interp(phi, 50.)
        self.sdf = grid.interp(sdf, 50.)
        self.clearance = clearance

    @staticmethod
    def gradient(field, points, step=1.0):
        g = np.column_stack([(field(points + d) - field(points - d)) / (2 * step) for d in np.eye(3) * step])
        return g / np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-6)

    def constrain(self, vertices, faces, weight, rounds=2):
        # Weak transition vertices get a weaker push, so that a pre-existing defect next to the fixed
        # skin cannot pull a single vertex into a spike.
        active, strength = weight > 0, np.clip(weight / 0.25, 0, 1)
        for _ in range(rounds):
            index = np.flatnonzero(active)
            gap = self.sdf(vertices[index])
            low = gap < self.clearance
            amount = np.minimum(self.clearance - gap[low], 3.0) * strength[index[low]]
            vertices[index[low]] += amount[:, None] * self.gradient(self.sdf, vertices[index[low]])
            chosen = faces[active[faces].any(1)]
            samples = np.einsum('sk,fkd->fsd', BARY, vertices[chosen]).reshape(-1, 3)
            gap = self.sdf(samples)
            low = np.flatnonzero(gap < self.clearance)
            if not len(low):
                break
            direction = self.gradient(self.sdf, samples[low])
            face, sample = low // len(BARY), low % len(BARY)
            push, count = np.zeros_like(vertices), np.zeros(len(vertices))
            for k in range(3):
                share = BARY[sample, k]
                np.add.at(push, chosen[face, k], (share * (self.clearance - gap[low]))[:, None] * direction * 2.0)
                np.add.at(count, chosen[face, k], share)
            moved = (count > 0) & active
            step = push[moved] / np.maximum(count[moved], 1)[:, None]
            size = np.linalg.norm(step, axis=1, keepdims=True)
            vertices[moved] += step * np.minimum(1, 3.0 / np.maximum(size, 1e-9)) * strength[moved, None]
        return vertices

    def run(self, vertices, faces, weight, level, steps, relax):
        active = weight > 0
        lap = laplacian(faces, len(vertices))
        for _ in range(steps):
            gap = self.phi(vertices) - level
            step = -np.clip(gap, -25, 25)[:, None] * self.gradient(self.phi, vertices)
            step[~active] = 0
            for _ in range(6):
                step = 0.5 * step + 0.5 * (lap @ step)
                step[~active] = 0
            vertices = self.constrain(vertices + step, faces, weight)
        for it in range(relax):
            normal = self.gradient(self.phi, vertices)
            smooth = (lap @ vertices) - vertices
            smooth -= (smooth * normal).sum(1, keepdims=True) * normal
            vertices = vertices + 0.5 * weight[:, None] * smooth
            gap = self.phi(vertices[active]) - level[active]
            vertices[active] -= np.clip(gap, -10, 10)[:, None] * self.gradient(self.phi, vertices[active])
            vertices = self.constrain(vertices, faces, weight)
            if it % 100 == 99:
                log(f'  relax {it + 1}: mean |phi - level| {np.average(np.abs(self.phi(vertices) - level), weights=weight + 1e-9):.4f}')
        return vertices


# ───────────────────────── checks ─────────────────────────
def self_pairs(vertices, faces, eps=1e-4):
    """Face pairs where a mesh edge crosses a triangle that does not share its end points."""
    vertices = np.ascontiguousarray(vertices, np.float32)
    edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    owner = np.repeat(np.arange(len(faces)), 3)
    edges, first = np.unique(edges, axis=0, return_index=True)
    owner = owner[first]
    a, b = vertices[edges[:, 0]], vertices[edges[:, 1]]
    length = np.linalg.norm(b - a, axis=1)
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.core.Tensor(vertices), o3d.core.Tensor(faces.astype(np.uint32)))
    direction = (b - a) / np.maximum(length, 1e-12)[:, None]
    hits = scene.list_intersections(o3d.core.Tensor(np.column_stack((a, direction)).astype(np.float32)))
    ray, t, primitive = hits['ray_ids'].numpy(), hits['t_hit'].numpy(), hits['primitive_ids'].numpy()
    p, q, r = (vertices[faces[primitive, k]] for k in range(3))
    normal = np.cross(q - p, r - p)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    # An edge lying in the plane of a split coplanar neighbour is a rounding artefact, not a crossing.
    crossing = np.abs((direction[ray] * normal).sum(1)) > 1e-3
    keep = (t > eps) & (t < length[ray] - eps) & crossing
    ray, primitive = ray[keep], primitive[keep]
    touching = (faces[primitive] == edges[ray, 0][:, None]).any(1) | (faces[primitive] == edges[ray, 1][:, None]).any(1)
    return set(map(tuple, np.sort(np.column_stack((owner[ray[~touching]], primitive[~touching])), axis=1)))


def remove_new_intersections(start, fitted, faces):
    initial = self_pairs(start, faces)
    lap = laplacian(faces, len(start))
    limit, displacement = np.ones(len(start)), fitted - start
    for round_ in range(40):
        added = self_pairs(fitted, faces) - initial
        if not added:
            return fitted, round_
        fade = np.zeros(len(start))
        fade[np.unique(faces[np.array(sorted(added)).ravel()])] = 0.55
        fade = np.maximum(fade, 0.85 * (lap @ fade))
        fade = np.maximum(fade, 0.7 * (lap @ fade))
        limit *= 1 - fade
        limit[limit < 1e-3] = 0  # exactly back at the start, so no rounding pairs remain
        fitted = start + limit[:, None] * displacement
    raise ValueError('new skin self-intersections remain')


def signed_distance(vertices, wrap, points):
    scene = StableSkinScene(wrap.scene(vertices), np.vstack((vertices, vertices[wrap.loop].mean(0))), wrap.calc_f)
    return scene.compute_signed_distance(skinfit.tensor(points)).numpy()


def containment(vertices, faces, layers, wrap):
    scene = StableSkinScene(wrap.scene(vertices), np.vstack((vertices, vertices[wrap.loop].mean(0))), wrap.calc_f)
    result = {}
    for name, (points, _) in layers.items():
        points = points[(points[:, 1] > -80) & (points[:, 1] < 640)]
        if len(points):
            signed = scene.compute_signed_distance(skinfit.tensor(points)).numpy()
            result[name] = dict(outside=int((signed > 0).sum()), within_1mm=int((signed > -1).sum()), max_mm=round(float(signed.max()), 3))
    return result


def thickness(vertices, weight, bone):
    """Nearest axial-bone distance of fully fitted trunk skin, by region."""
    chosen = weight > 0.9
    p = vertices[chosen]
    distance = cKDTree(bone).query(p)[0]
    regions = dict(
        chest_anterior=(p[:, 1] > 330) & (p[:, 1] < 500) & (p[:, 2] > 40) & (np.abs(p[:, 0]) < 90),
        chest_lateral=(p[:, 1] > 250) & (p[:, 1] < 450) & (np.abs(p[:, 0]) > 100),
        back_thoracic=(p[:, 1] > 250) & (p[:, 1] < 520) & (p[:, 2] < -60) & (np.abs(p[:, 0]) < 110),
        back_lumbar=(p[:, 1] > 120) & (p[:, 1] <= 250) & (p[:, 2] < -60),
        abdomen_anterior=(p[:, 1] > 80) & (p[:, 1] < 260) & (p[:, 2] > 40),
    )
    return {name: [round(float(v), 1) for v in np.percentile(distance[mask], [10, 50, 90])] for name, mask in regions.items() if mask.any()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--clearance', type=float, default=2.0, help='minimum skin distance from any tissue (mm)')
    parser.add_argument('--relax', type=int, default=300)
    parser.add_argument('--dump', help='save the state before the intersection repair (npz)')
    args = parser.parse_args()
    started = time.time()
    html, match, data = geo.load_html()
    layers = {layer['id']: layer for layer in data['layers']}
    meshes = {name: geo.dec(layer) for name, layer in layers.items()}
    inner = {name: mesh for name, mesh in meshes.items() if layers[name]['group'] != 'skin'}
    original, faces = meshes[SKIN]
    wrap_before = Skin(original, faces)
    # Vessel and nerve segments already lying outside the skin are left where they are and do not
    # shape the new surface; the rest must stay inside it.
    thin = []
    for name, layer in layers.items():
        if layer['group'] in ('vessel', 'nerve'):
            v, f = meshes[name]
            inside = signed_distance(original, wrap_before, v) < -0.5
            meshes[name + '#inside'] = (v, f[inside[f].all(1)])
            thin.append(name + '#inside')
    groups = dict(
        bone=[n for n in BONES if n in meshes],
        soft=[n for n, l in layers.items() if l['group'] in ('muscle', 'organ') and n != 'brain' and 'linear' not in n],
        thin=thin,
    )
    grid, phi, sdf = build_fields(meshes, groups)
    log(f'fields {time.time() - started:.0f}s')
    # The envelope keeps the clearance around thin structures that the smoothing would erase.
    phi = gaussian_filter(np.minimum(phi, sdf - (args.clearance + 0.6)), 0.8)
    fitter = Fitter(grid, phi, sdf, args.clearance)

    weight0 = trunk_weight(original, faces, meshes)
    region = weight0 > 0
    lap = laplacian(faces, len(original))
    for _ in range(2):
        region |= (lap @ region.astype(float)) > 0
    start, faces, _, _ = refine_long(original.copy(), faces, region, EDGE_MM, [])
    weight = trunk_weight(start, faces, meshes)
    log(f'refined skin {len(original)} → {len(start)} vertices, faces {len(meshes[SKIN][1])} → {len(faces)}')
    level = (1 - weight) * fitter.phi(start)
    lap = laplacian(faces, len(start))
    for _ in range(10):
        level = np.where(weight > 0, 0.5 * level + 0.5 * (lap @ level), level)
    fitted = fitter.run(start.copy(), faces, weight, level, steps=14, relax=args.relax)
    log(f'fit {time.time() - started:.0f}s')
    # Faces stretched by the fit are split again and relaxed for a short while.
    stacked = np.column_stack((start, weight, level))
    fitted, faces, _, (stacked,) = refine_long(fitted, faces, weight > 0, STRETCH_MM, [stacked])
    start, weight, level = stacked[:, :3], stacked[:, 3], stacked[:, 4]
    fitted = fitter.run(fitted, faces, weight, level, steps=0, relax=150)
    if args.dump:
        np.savez(args.dump, start=start, fitted=fitted, faces=faces, weight=weight, original=original, original_faces=meshes[SKIN][1])
    fitted, rounds = remove_new_intersections(start, fitted, faces)
    log(f'intersection rounds {rounds}, {time.time() - started:.0f}s')

    wrap_after = Skin(fitted, faces)
    before_contain = containment(original, meshes[SKIN][1], inner, wrap_before)
    after_contain = containment(fitted, faces, inner, wrap_after)
    before_self = skinfit.skin_intersections(original, meshes[SKIN][1])
    after_self = skinfit.skin_intersections(fitted, faces)
    moved = np.linalg.norm(fitted - start, axis=1)
    bone = meshes['skeleton_axial'][0]
    report = dict(
        date='2026-12-23',
        parameters=dict(grid_mm=GRID_MM, offset_mm=OFFSET, close_mm=CLOSE_MM, axilla_close_mm=AXILLA_CLOSE_MM,
                        smooth_vox=SMOOTH_VOX, clearance_mm=args.clearance, edge_mm=EDGE_MM, relax=args.relax),
        skin=dict(vertices=[len(original), len(fitted)], faces=[len(meshes[SKIN][1]), len(faces)],
                  moved_vertices=int((moved > 1).sum()), displacement_mm=[round(float(v), 1) for v in np.percentile(moved[moved > 1], [50, 90, 100])]),
        self_intersections=dict(before=len(before_self), after=len(after_self)),
        nearest_bone_mm_p10_p50_p90=dict(before=thickness(start, weight, bone), after=thickness(fitted, weight, bone)),
        containment=dict(before=before_contain, after=after_contain),
    )
    log(json.dumps(report, ensure_ascii=False, indent=1))
    if args.write:
        layers[SKIN] = {**layers[SKIN], 'pos': geo.b64(fitted, '<f4'), 'idx': geo.b64(faces, '<u4')}
        data['layers'] = list(layers.values())
        body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        skinfit.save(geo.HTML, html[:match.start(2)] + body + html[match.end(2):])
        skinfit.save(REPORT, json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        log('HTML and report written')


if __name__ == '__main__':
    main()
