"""Restore axial bone elements, refine latissimus and nerve routes, then fit the outer skin."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import subprocess

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree
import trimesh

import build_fma_3d_atlas as builder
import build_full_body_muscles as muscles
import mesh3d
import refine_atlas_muscle_skin as skinfit
import refine_atlas_nerve_bone_clearance as geo
import smplx_skin


BASELINE = '552c707'
REPORT = geo.REPO / 'data/fma_3d_custom/anatomical_fit_report.json'
AXIAL_IDS = ('23881', '46565', '13394', '13321', '72063', '72064', '72065', '7485', '16585', '16202')


class StableSkinScene:
    def __init__(self, scene, vertices, faces):
        self.scene = scene
        self.vertices = vertices
        self.faces = faces

    def compute_signed_distance(self, query, nsamples=3):
        result = self.scene.compute_signed_distance(query, nsamples=max(7, nsamples))
        distance = result.numpy()
        # The original skin has a few intersecting folds. Confirm isolated deep positives by oriented winding.
        suspects = np.flatnonzero(distance > 20.)
        if len(suspects):
            inside = geo.winding_number(query.numpy()[suspects], self.vertices, self.faces) > .5
            distance[suspects[inside]] *= -1
        return result

    def __getattr__(self, name):
        return getattr(self.scene, name)


def intervals(layers):
    return ((layer['id'], *geo.dec(layer)) for layer in layers)


def vertex_bank(layers):
    return np.vstack([v[np.unique(f)] for _, v, f in intervals(layers)])


def reduced_points(points, width):
    _, first = np.unique(np.floor(points / width).astype(np.int32), axis=0, return_index=True)
    return points[first]


def axial_geometry(layer, index):
    ribs = {fid for fid, e in index.items() if re.fullmatch(r'(right|left) (\w+) rib', e['name'])}
    routes = {}
    for fid in (*AXIAL_IDS, *sorted(ribs)):
        entry = index[fid]
        tree = 'partof' if entry['partof'] else 'isa'
        for element in entry[tree]:
            routes.setdefault(element, tree)
    labels = defaultdict(list)
    for fid, entry in index.items():
        for tree in ('isa', 'partof'):
            files = entry[tree]
            if len(files) == 1 and files[0] in routes:
                labels[files[0]].append((fid, entry['name']))

    old_v, _ = geo.dec(layer)
    old_tree = cKDTree(old_v)
    components, rib_vertices, audit = [], [], []
    for element, preferred_tree in sorted(routes.items()):
        paths = [mesh3d.BP3D_DIR / f'{tree}_BP3D_4.0_obj_99' / f'{element}.obj'
                 for tree in (preferred_tree, 'isa' if preferred_tree == 'partof' else 'partof')]
        path = next((path for path in paths if path.is_file()), None)
        if path is None:
            raise ValueError(f'Missing raw bone file {element}')
        raw = trimesh.load(path, force='mesh', process=False)
        raw.remove_unreferenced_vertices()
        candidates = labels[element]
        fid, name = min(candidates, key=lambda item: (item[0] not in ribs, len(item[1]), int(item[0]))) if candidates else ('23881', f'Bone element {element}')
        spacing = np.clip(np.linalg.norm(raw.extents) / 105, 0.48, 1.1)
        v, f = builder.decimate_trimesh(raw, float(spacing))
        bone = trimesh.Trimesh(v, f, process=False)
        bone.update_faces(bone.unique_faces() & bone.nondegenerate_faces())
        bone.remove_unreferenced_vertices()
        filled = len(bone.faces)
        # trimesh fills only single-triangle and quadrilateral boundary holes here.
        trimesh.repair.fill_holes(bone)
        view = geo.bp2view(bone.vertices)
        neighbors, edges, counts = skinfit.adjacency(bone.faces, len(view))
        relaxed = skinfit.fair_surface(view, neighbors, edges, counts, abdomen=False)
        shift = relaxed - view
        length = np.linalg.norm(shift, axis=1)
        relaxed = view + shift * np.minimum(1, 0.42 / np.maximum(length, 1e-8))[:, None]
        metadata = dict(ko='', en=name, side='', fma=f'FMA:{fid}', src='BodyParts3D 4.0 · 원본 뼈 요소별 복원', elements=[element])
        components.append((metadata, [(relaxed, bone.faces)]))
        if fid in ribs:
            rib_vertices.append(relaxed)
        baseline_distance = old_tree.query(geo.bp2view(raw.vertices))[0]
        new_distance = cKDTree(relaxed).query(geo.bp2view(raw.vertices))[0]
        audit.append(dict(element=element, name=name, raw_faces=len(raw.faces), faces=len(bone.faces),
                          filled_faces=len(bone.faces) - filled, old_p95_mm=round(float(np.quantile(baseline_distance, .95)), 3),
                          new_p95_mm=round(float(np.quantile(new_distance, .95)), 3)))
    return muscles.pack(layer, components), np.vstack(rib_vertices), audit


def slim_latissimus(layer, ribs):
    vertices, faces = geo.dec(layer)
    result = vertices.copy()
    stats = []
    for part in layer['parts']:
        if part.get('fma') != 'FMA:13357':
            continue
        fs = faces[part['f0']:part['f1']]
        ix, f = np.unique(fs, return_inverse=True)
        points = vertices[ix]
        side = -1. if part['side'] == 'R' else 1.
        rp = ribs[(ribs[:, 0] * side > -4) & (ribs[:, 2] < 35)]
        n, e, count = skinfit.adjacency(f.reshape(-1, 3), len(points))
        distance, closest = cKDTree(rp[:, :2]).query(points[:, :2], k=16)
        # The posterior-facing rib wall, not anterior rib segments at the same height.
        weights = np.exp(-np.square(distance / 11.))
        z_rib = np.sum(weights * rp[closest, 2], axis=1) / np.maximum(weights.sum(1), 1e-12)
        geometric_gap = z_rib - points[:, 2]
        anchor = 1 - skinfit.smoothstep((np.abs(points[:, 0]) - 131.) / 48.)
        support = (1 - skinfit.smoothstep((distance[:, 0] - 9.) / 18.)) * anchor
        # Monotone compression of the sheet normal keeps opposing surfaces in order.
        advance = support * np.minimum(12., np.maximum(geometric_gap - 8., 0.) * .32)
        for _ in range(7):
            advance = .68 * advance + .32 * (n @ advance)
        advance *= anchor
        result[ix, 2] += advance
        certain = support > .45
        stats.append(dict(side=part['side'], moved=int((advance > 0.05).sum()), max_mm=round(float(advance.max()), 3),
                          rib_gap_median_before_mm=round(float(np.median(geometric_gap[certain])), 3),
                          rib_gap_median_after_mm=round(float(np.median((geometric_gap - advance)[certain])), 3)))
    return {**layer, 'pos': geo.b64(result, '<f4')}, stats


def fit_outer_skin(vertices, wrap, anchors, steps, focused=False):
    """Advance the native outer surface toward uncovered tissue with a regularized displacement field."""
    n, _, _ = skinfit.adjacency(wrap.body_f, len(vertices))
    previous = vertices.copy()
    for step in range(steps):
        scene = wrap.scene(previous)
        if focused:
            d = scene.compute_signed_distance(skinfit.tensor(anchors), nsamples=7).numpy()
            outside = (d > 0.03) & (d < 32.)
        else:
            d = skinfit.signed(scene, anchors)
            outside = (d > -1.5) & (d < 78.)
        if step == 0:
            relevant = d > -18.
            anchors, d, outside = anchors[relevant], d[relevant], outside[relevant]
        if not outside.any():
            break
        target = anchors[outside]
        closest = scene.compute_closest_points(skinfit.tensor(target))
        surface = closest['points'].numpy()
        ids = closest['primitive_ids'].numpy().astype(int)
        usable = ids < len(wrap.body_f)
        faces = wrap.body_f[ids[usable]]
        shift = target[usable] - surface[usable]
        distance = d[outside][usable]
        normals = closest['primitive_normals'].numpy()[usable]
        # Follow the local outward normal. Tangential transport remains small near narrow joint folds.
        outward = normals if not focused else .55 * normals + .45 * shift / np.maximum(np.linalg.norm(shift, axis=1), 1e-8)[:, None]
        normal_move = np.clip(1.3 + distance, 0., 9.)[:, None] * outward
        tangent = shift - np.einsum('ij,ij->i', shift, normals)[:, None] * normals
        direction = normal_move + .2 * tangent
        strength = 1. + np.clip(distance, 0., 20.) ** 2
        totals = np.bincount(faces.ravel(), weights=np.repeat(strength, 3), minlength=len(vertices))
        field = np.zeros_like(vertices)
        np.add.at(field, faces.ravel(), np.repeat(direction * strength[:, None], 3, axis=0))
        field /= np.maximum(totals, 1.)[:, None]
        seed = field.copy()
        for _ in range(7):
            tightness = .65 if focused else .42
            field = tightness * seed + (1 - tightness) * (n @ field)
        field = .55 * field + .45 * (n @ field)
        field[wrap.eye_v] = 0
        field[wrap.loop] = 0
        tentative = previous + field
        previous, _, _ = skinfit.collision_free_skin(previous, tentative, wrap.body_f)
    previous, orig_pairs, final_pairs = skinfit.collision_free_skin(vertices, previous, wrap.body_f)
    return previous.astype(np.float32).astype(float), (orig_pairs, final_pairs)


def nerve_fit(layer, skin, bones, vessels, nearby_muscle):
    vertices, faces = geo.dec(layer)
    if layer['id'] == 'nerve':
        return {**layer}, dict(layer=layer['id'], tube_count=0, max_center_shift_mm=0.)
    tubes = geo.split_tubes(vertices, faces)
    fitted = vertices.copy()
    moves = []
    for tube in tubes:
        centers = tube['spine']
        radius = tube['rad']
        gap = float(np.max(radius) + .7)
        goal = centers.copy()
        vessel_original = vessels.query(centers)[0]
        muscle_original = nearby_muscle.query(centers)[0]
        bone_original = bones.compute_distance(skinfit.tensor(centers)).numpy()
        # Refine along the sampled path. Keep deep courses fixed and pull on transversely close landmarks.
        for _ in range(10):
            force, out = skinfit.correction(skin, goal, gap)
            if not out.any():
                break
            delta = gaussian_filter1d(force, 2.8, axis=0, mode='nearest')
            delta += .25 * force
            trial = goal + .78 * delta
            vessel_distance, vessel_ix = vessels.query(trial)
            muscle_distance, muscle_ix = nearby_muscle.query(trial)
            both = (vessel_original < 10) & (vessel_distance > vessel_original + 4)
            trial[both] += .12 * (vessels.data[vessel_ix[both]] - trial[both])
            both = (muscle_original < 6) & (muscle_distance > muscle_original + 4)
            trial[both] += .10 * (nearby_muscle.data[muscle_ix[both]] - trial[both])
            bone_distance = bones.compute_signed_distance(skinfit.tensor(trial), nsamples=3).numpy()
            contact = (bone_distance < np.minimum(radius + .45, bone_original - .2)) & (bone_original > radius)
            if contact.any():
                answer = bones.compute_closest_points(skinfit.tensor(trial[contact]))
                trial[contact] = answer['points'].numpy() + answer['primitive_normals'].numpy() * (radius[contact] + .55)[:, None]
            goal = trial
        s, nv = tube['v0'], tube['nv']
        movement = goal - centers
        fitted[s:s + nv - 2] += np.repeat(movement, geo.N_RAD, axis=0)
        fitted[s + nv - 2:s + nv] += movement[[0, -1]]
        moves.extend(np.linalg.norm(movement, axis=1))
    return {**layer, 'pos': geo.b64(fitted, '<f4')}, dict(layer=layer['id'], tube_count=len(tubes),
        max_center_shift_mm=round(float(np.max(moves)), 3), center_shift_p95_mm=round(float(np.quantile(moves, .95)), 3))


def penetration(scene, vertices):
    d = scene.compute_signed_distance(skinfit.tensor(vertices), nsamples=7).numpy()
    return dict(checked=len(vertices), outside=int((d > 0).sum()), max_mm=round(max(0., float(d.max())), 3))


def enforce_skin(layer, scene, skin_vertices, skin_edges):
    vertices, faces = geo.dec(layer)
    _, edges, _ = skinfit.adjacency(faces, len(vertices))
    outside = (skinfit.signed(scene, vertices[np.unique(faces)]) >= 0).any()
    if not outside and not skinfit.crossing_faces(scene, skin_vertices, skin_edges, vertices, faces, edges).any():
        return layer, None
    had_parts = bool(layer.get('parts'))
    work = layer if had_parts else {**layer, 'parts': [{'en': layer['label'], 'f0': 0, 'f1': len(faces)}]}
    fixed, audit = skinfit.refine_layer(work, scene, scene, skin_vertices, skin_edges)
    if not had_parts:
        fixed.pop('parts', None)
    return fixed, dict(layer=layer['id'], added=audit['faces_added_by_subdivision'], removed=audit['removed_faces'])


def region_audit(layers, before, after):
    joints = smplx_skin.bp3d_joints()
    kin = builder.get_right_leg_kinematics(joints)
    elbow, knee, heel = [], [], []
    calcaneus, _ = mesh3d.load_mesh(24496)
    for side in ('left', 'right'):
        joint = np.asarray(joints['elbow', side])[None, :]
        elbow.append(geo.bp2view(builder.abduct_arm_vertices(joint, joints, builder.ABDUCT_DEG))[0])
        joint = np.asarray(joints['knee', side])[None, :]
        knee.append(geo.bp2view(builder.pose_right_leg_soft(joint, kin))[0])
        if calcaneus is not None:
            v = calcaneus.vertices
            use = v[:, 0] < 0 if side == 'right' else v[:, 0] >= 0
            if use.any():
                heel.append(geo.bp2view(builder.pose_right_leg_soft(v[use].mean(0, keepdims=True), kin))[0])

    def near(layer_id, points, radius):
        vv, ff = geo.dec(layers[layer_id]); vv = vv[np.unique(ff)]
        return vv[cKDTree(points).query(vv)[0] < radius] if points else np.empty((0, 3))

    av, af = geo.dec(layers['skeleton_axial'])

    def axial(pattern):
        pieces = [av[np.unique(af[p['f0']:p['f1']])] for p in layers['skeleton_axial']['parts']
                  if re.search(pattern, p.get('en', ''))]
        return np.vstack(pieces) if pieces else np.empty((0, 3))

    regions = {
        'hand_and_fingers': vertex_bank([layers['skeleton_hand']]),
        'elbow': near('skeleton_upper', elbow, 43.),
        'knee': near('skeleton_lower', knee, 48.),
        'heel': near('skeleton_foot', heel, 40.),
        'pelvis': axial(r'hip bone|sacrum'),
        'ribs_chest': axial(r'\brib\b|sternum'),
        'clavicle': axial(r'clavicle'),
    }
    return {name: dict(before=penetration(before, points), after=penetration(after, points))
            for name, points in regions.items() if len(points)}


def hand_contours(vertices, wrap, anchors):
    """Fit the palm/finger transition locally without transporting the whole wrist."""
    initial = vertices.copy()
    result = vertices.copy()
    neighbors, _, _ = skinfit.adjacency(wrap.body_f, len(vertices))
    for side in (-1, 1):
        points = anchors[anchors[:, 0] * side > 0]
        for _ in range(2):
            scene = wrap.scene(result)
            distance = skinfit.signed(scene, points)
            use = distance > 2.5
            if not use.any():
                break
            source = points[use]
            closest = scene.compute_closest_points(skinfit.tensor(source))['points'].numpy()
            surface = trimesh.Trimesh(result, wrap.body_f, process=False)
            normals = np.asarray(surface.vertex_normals)
            best, best_score = result, float(np.maximum(distance, 0).sum())
            serious = distance[use] >= np.quantile(distance[use], .72)
            for chosen in (np.ones(len(source), bool), serious):
                center = np.median(closest[chosen], axis=0)
                outward = np.mean(source[chosen] - closest[chosen], axis=0)
                outward /= max(1e-8, np.linalg.norm(outward))
                weight = np.exp(-.5 * np.sum(((result - center) / [22., 18., 15.]) ** 2, axis=1))
                field = weight[:, None] * np.maximum(normals @ outward, 0.)[:, None] * normals
                field = .6 * field + .4 * (neighbors @ field)
                for scale in (7., 13., 19.):
                    trial = result + scale * field
                    shift = trial - initial
                    trial = initial + shift * np.minimum(1., 20. / np.maximum(np.linalg.norm(shift, axis=1), 1e-8))[:, None]
                    score = float(np.maximum(skinfit.signed(wrap.scene(trial), points), 0).sum())
                    if score < best_score:
                        best, best_score = trial, score
            if best is result:
                break
            fixed, _, _ = skinfit.collision_free_skin(result, best, wrap.body_f)
            if np.maximum(skinfit.signed(wrap.scene(fixed), points), 0).sum() >= np.maximum(distance, 0).sum():
                break
            result = fixed
    return result.astype(np.float32).astype(float)


def finish_hands(data, baseline, report):
    layers = {layer['id']: layer for layer in data['layers']}
    originals = {layer['id']: layer for layer in baseline['layers']}
    sv, sf = geo.dec(layers['skin_bmi20'])
    base_skin, _ = geo.dec(originals['skin_bmi20'])
    wrap = skinfit.Skin(sv, sf)
    hands = vertex_bank([layers['skeleton_hand']])
    proposal = hand_contours(sv, wrap, hands)
    fitted, before_pairs, after_pairs = skinfit.collision_free_skin(base_skin, proposal, wrap.body_f)
    outer = np.vstack((fitted, fitted[wrap.loop].mean(0)))
    old = StableSkinScene(wrap.scene(sv), np.vstack((sv, sv[wrap.loop].mean(0))), wrap.calc_f)
    final = StableSkinScene(wrap.scene(fitted), outer, wrap.calc_f)
    if penetration(final, hands)['outside'] >= penetration(old, hands)['outside']:
        raise ValueError('Hand contour pass did not improve the held-out bone vertices')
    edges = np.unique(np.sort(wrap.calc_f[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0)
    repairs = []
    for layer in list(layers.values()):
        if layer['group'] in ('muscle', 'nerve'):
            # The deformation is small and local. Audit the full surfaces, including the unaffected regions.
            layers[layer['id']], item = enforce_skin(layer, final, outer, edges)
            if item:
                repairs.append(item)
    layers['skin_bmi20'] = {**layers['skin_bmi20'], 'pos': geo.b64(fitted, '<f4')}
    data['layers'] = list(layers.values())
    report['hand_contour_pass'] = dict(before=penetration(old, hands), after=penetration(final, hands), repairs=repairs)
    baseline_outer = np.vstack((base_skin, base_skin[wrap.loop].mean(0)))
    baseline_skin = StableSkinScene(wrap.scene(base_skin), baseline_outer, wrap.calc_f)
    report['skin_regions'] = region_audit(layers, baseline_skin, final)
    motion = np.linalg.norm(fitted - base_skin, axis=1)
    report['skin'] = dict(moved=int((motion > .01).sum()), max_mm=round(float(motion.max()), 3),
                          self_pairs_before=before_pairs, self_pairs_after=after_pairs)
    for entry in report['clearance']:
        v, f = geo.dec(layers[entry['layer']])
        entry['after'] = penetration(final, v[np.unique(f)])
    print(report['hand_contour_pass'], flush=True)


def refine(data, index):
    layers = {layer['id']: layer for layer in data['layers']}
    original = dict(layers)
    sv, sf = geo.dec(layers['skin_bmi20'])
    wrap = skinfit.Skin(sv, sf)
    baseline_skin = wrap.scene(sv)
    layers['skeleton_axial'], ribs, bones_audit = axial_geometry(layers['skeleton_axial'], index)
    print(f'Axial bone elements: {len(bones_audit)}', flush=True)
    layers['muscle_shoulder_posterior'], lat_audit = slim_latissimus(layers['muscle_shoulder_posterior'], ribs)
    bone_layers = [l for l in layers.values() if l['group'] == 'skeleton' and l['id'] != 'teeth']
    muscle_layers = [l for l in layers.values() if l['group'] == 'muscle']
    vessel_layers = [l for l in layers.values() if l['group'] == 'vessel']
    bone_refs = vertex_bank(bone_layers)
    muscle_refs = vertex_bank(muscle_layers)
    vessel_refs = vertex_bank(vessel_layers)
    provisional_anchors = reduced_points(np.vstack((bone_refs, muscle_refs, vessel_refs)), 2.9)
    skin_estimate, _ = fit_outer_skin(sv, wrap, provisional_anchors, 8)
    routing_skin = wrap.scene(skin_estimate)
    print(f'Provisional skin anchors: {len(provisional_anchors):,}', flush=True)
    bone_scene = skinfit.o3d.t.geometry.RaycastingScene()
    for _, p, f in intervals(bone_layers):
        bone_scene.add_triangles(skinfit.tensor(p), skinfit.o3d.core.Tensor(np.ascontiguousarray(f, dtype=np.uint32)))
    vessel_tree = cKDTree(reduced_points(vessel_refs, 2.1))
    muscle_tree = cKDTree(reduced_points(muscle_refs, 2.1))
    nerve_audit = []
    for l in list(layers.values()):
        if l['group'] == 'nerve':
            layers[l['id']], row = nerve_fit(l, routing_skin, bone_scene, vessel_tree, muscle_tree)
            nerve_audit.append(row)
            print(row, flush=True)
    nerve_refs = vertex_bank([l for l in layers.values() if l['group'] == 'nerve'])
    final_anchors = reduced_points(np.vstack((provisional_anchors, nerve_refs)), 2.7)
    fitted, _ = fit_outer_skin(skin_estimate, wrap, final_anchors, 10)
    # Joint surfaces need a more local pass after the general envelope stops moving.
    joint_layers = [l for l in bone_layers if l['id'] in ('skeleton_upper', 'skeleton_hand', 'skeleton_lower', 'skeleton_foot')]
    joint_refs = reduced_points(vertex_bank(joint_layers), 1.6)
    fitted, _ = fit_outer_skin(fitted, wrap, joint_refs, 8, focused=True)
    fitted, previous_pairs, final_pairs = skinfit.collision_free_skin(sv, fitted, wrap.body_f)
    outer_vertices = np.vstack((fitted, fitted[wrap.loop].mean(0)))
    final_skin = StableSkinScene(wrap.scene(fitted), outer_vertices, wrap.calc_f)
    outer_edges = np.unique(np.sort(wrap.calc_f[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0)
    residual_repairs = []
    for layer in list(layers.values()):
        if layer['group'] in ('nerve', 'muscle'):
            layers[layer['id']], repair = enforce_skin(layer, final_skin, outer_vertices, outer_edges)
            if repair:
                residual_repairs.append(repair)
    # Commit the fitted envelope only after cross-checking its interaction with the finished routes.
    layers['skin_bmi20'] = {**layers['skin_bmi20'], 'label': '체표 피부 (SMPL-X BMI 20 기반 · 골격·연부조직 정합)',
                           'pos': geo.b64(fitted, '<f4')}

    # Recheck physical surfaces. Surgical-style clipping of bone/vessels is avoided; residuals are recorded.
    results = []
    for kind in ('skeleton', 'muscle', 'vessel', 'nerve'):
        for l in layers.values():
            if l['group'] != kind:
                continue
            base, base_f = geo.dec(original[l['id']]); current, current_f = geo.dec(l)
            row = dict(layer=l['id'], before=penetration(baseline_skin, base[np.unique(base_f)]),
                       after=penetration(final_skin, current[np.unique(current_f)]))
            results.append(row)
            if row['before']['outside'] or row['after']['outside']:
                print(row, flush=True)
    data['layers'] = list(layers.values())
    motion = np.linalg.norm(fitted - sv, axis=1)
    report = dict(baseline=BASELINE, axial_elements=bones_audit, latissimus=lat_audit, nerve_paths=nerve_audit,
                  skin=dict(moved=int((motion > 0.01).sum()), max_mm=round(float(motion.max()), 3),
                            self_pairs_before=previous_pairs, self_pairs_after=final_pairs),
                  skin_regions=region_audit(layers, baseline_skin, final_skin),
                  residual_surface_repairs=residual_repairs, clearance=results)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--bp3d-index', type=Path, required=True)
    ap.add_argument('--write', action='store_true')
    ap.add_argument('--finish-hands', action='store_true', help='Refit the focal hand contours of the completed first pass')
    args = ap.parse_args()
    if args.bp3d_index.name != 'bp3d_fma_index.json' or not args.bp3d_index.is_file():
        ap.error('--bp3d-index must point to bp3d_fma_index.json')
    mesh3d.SHARE_BP3D = args.bp3d_index.parent
    html, match, data = geo.load_html()
    name = geo.HTML.relative_to(geo.REPO).as_posix()
    original = subprocess.check_output(['git', 'show', f'{BASELINE}:{name}'], cwd=geo.REPO)
    baseline = json.loads(re.search(rb'<script id="atlas-data" type="application/json">(.*?)</script>', original, re.S)[1])
    if args.finish_hands:
        report = json.loads(REPORT.read_text(encoding='utf-8'))
        if report.get('hand_contour_pass'):
            print('Hand contour pass is already present in the delivered report.')
            return
        finish_hands(data, baseline, report)
    else:
        report = refine(baseline, mesh3d._bp3d_index())
        data['layers'] = baseline['layers']
    if args.write:
        body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        skinfit.save(geo.HTML, html[:match.start(2)] + body + html[match.end(2):])
        skinfit.save(REPORT, json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
