"""Register the torso skin envelope and refine all atlas muscle surfaces underneath it."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

import numpy as np
import open3d as o3d
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import gaussian_filter, gaussian_filter1d, maximum_filter
from scipy.sparse import csr_matrix
import trimesh

import refine_atlas_nerve_bone_clearance as geometry
from refine_atlas_head_skin import Skin


BASELINE = 'e88c168'
REPORT = geometry.REPO / 'data/fma_3d_custom/muscle_skin_refit_report.json'
GAP_MM = 0.42
TORSO_LAYERS = (
    'skeleton_axial', 'muscle_trunk', 'muscle_trunk_deep', 'muscle_shoulder_anterior',
    'muscle_shoulder_posterior', 'muscle_neck_anterior', 'muscle_neck_posterior',
)


def tensor(a):
    return o3d.core.Tensor(np.ascontiguousarray(a, dtype=np.float32))


def signed(scene, points):
    return scene.compute_signed_distance(tensor(points), nsamples=3).numpy()


def ray_scene(vertices, faces):
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(tensor(vertices), o3d.core.Tensor(np.ascontiguousarray(faces, dtype=np.uint32)))
    return scene


def hit(scene, starts, directions):
    answer = scene.cast_rays(tensor(np.column_stack((starts, directions))))
    return answer['t_hit'].numpy(), answer['primitive_ids'].numpy()


def smoothstep(value):
    t = np.clip(value, 0, 1)
    return t * t * (3 - 2 * t)


def torso_fit(wrap, vertices, layers):
    """Match the original skin sections to an envelope of the displayed axial anatomy."""
    scene = wrap.scene(vertices)
    heights = np.arange(50., 641., 5.)
    n_angles = 96
    theta = np.linspace(-np.pi, np.pi, n_angles, endpoint=False)
    directions = np.column_stack((np.cos(theta), np.zeros_like(theta), np.sin(theta)))
    front = np.column_stack((np.zeros_like(heights), heights, np.full_like(heights, 400)))
    back = front.copy()
    back[:, 2] = -400
    ray = np.broadcast_to([0, 0, 1.], front.shape)
    front_z = front[:, 2] - hit(scene, front, -ray)[0]
    back_z = back[:, 2] + hit(scene, back, ray)[0]
    if not np.isfinite(front_z + back_z).all():
        raise ValueError('A torso skin section has no outer ray exit')
    origin_z = gaussian_filter1d((front_z + back_z) / 2, 1.25)
    centers = np.column_stack((np.zeros_like(heights), heights, origin_z))
    source = hit(scene, np.repeat(centers, n_angles, axis=0), np.tile(directions, (len(centers), 1)))[0]
    source = source.reshape(len(centers), n_angles)
    if not np.isfinite(source).all():
        raise ValueError('The torso section centers did not stay inside the skin')
    # The natural lateral limit prevents an arm that crosses the slice from widening the torso.
    side_radius = np.minimum(source[:, 0], source[:, n_angles // 2])
    points = np.vstack([geometry.dec(layers[name])[0] for name in TORSO_LAYERS])
    axillary_cutoff = np.interp(points[:, 1], [50, 160, 280, 365, 470, 525, 620], [145, 155, 183, 224, 222, 184, 82])
    allowed = np.minimum(np.maximum(np.interp(points[:, 1], heights, side_radius) + 30, axillary_cutoff), 225)
    points = points[(np.abs(points[:, 0]) < allowed) & (points[:, 1] >= heights[0] - 10)
                    & (points[:, 1] <= heights[-1] + 10)]
    target_z = origin_z.copy()
    for i, y in enumerate(heights):
        band = points[(np.abs(points[:, 1] - y) <= 15) & (np.abs(points[:, 0]) <= 75), 2]
        if len(band):
            target_z[i] = np.mean(np.quantile(band, [0.02, 0.98]))
    target_z = gaussian_filter1d(target_z, 3.)
    bins_y = np.clip(np.rint((points[:, 1] - heights[0]) / 5).astype(int), 0, len(heights) - 1)
    dz = points[:, 2] - np.interp(points[:, 1], heights, target_z)
    bins_theta = np.rint((np.arctan2(dz, points[:, 0]) + np.pi) * n_angles / (2 * np.pi)).astype(int) % n_angles
    envelope = np.zeros_like(source)
    np.maximum.at(envelope, (bins_y, bins_theta), np.hypot(points[:, 0], dz))
    envelope = maximum_filter(envelope, size=(7, 7), mode=('nearest', 'wrap'))
    envelope = gaussian_filter(np.maximum(envelope + 6, source * 0.86), sigma=(2.4, 2.0), mode=('nearest', 'wrap'))

    x, y, z = vertices.T
    z_mid = np.interp(y, heights, origin_z)
    angle = np.arctan2(z - z_mid, x)
    query = np.column_stack((np.clip(y, heights[0], heights[-1]), angle))
    def sample(table):
        return RegularGridInterpolator((heights, np.r_[theta, np.pi]), np.column_stack((table, table[:, 0])))(query)
    source_r = sample(source)
    r = np.hypot(x, z - z_mid)
    radial_change = sample(envelope) - source_r
    # Leave the separate arms and the head face shell out of the torso correction.
    weight = smoothstep((y - 58) / 105) * smoothstep((620 - y) / 113)
    weight *= 1 - smoothstep((r / np.maximum(source_r, 1) - 1.10) / 0.25)
    result = vertices.copy()
    result[:, 0] += weight * radial_change * np.cos(angle)
    result[:, 2] += weight * (np.interp(y, heights, target_z) - z_mid + radial_change * np.sin(angle))
    return result


def adjacency(faces, n):
    edges = np.unique(np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0, return_counts=True)
    e, counts = edges
    rows, cols = np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]]
    degree = np.maximum(np.bincount(rows, minlength=n), 1)
    return csr_matrix((1 / degree[rows], (rows, cols)), shape=(n, n)), e, counts


def skin_intersections(vertices, faces):
    mesh = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(vertices), o3d.utility.Vector3iVector(faces))
    return set(map(tuple, np.sort(np.asarray(mesh.get_self_intersecting_triangles()).reshape(-1, 2), axis=1)))


def collision_free_skin(original, proposed, faces):
    initial = skin_intersections(original, faces)
    neighbors, _, _ = adjacency(faces, len(original))
    limit = np.ones(len(original))
    displacement = proposed - original
    fitted = proposed
    for _ in range(14):
        collisions = skin_intersections(fitted, faces)
        added = collisions - initial
        if not added:
            return fitted, len(initial), len(collisions)
        active = np.unique(faces[np.array(sorted(added)).ravel()])
        fade = np.zeros(len(original))
        fade[active] = 0.55
        fade = np.maximum(fade, 0.85 * (neighbors @ fade))
        fade = np.maximum(fade, 0.7 * (neighbors @ fade))
        limit *= 1 - fade
        fitted = (original + limit[:, None] * displacement).astype(np.float32).astype(float)
    # Fix any persistent region and its neighbours, keeping the rest of the registration.
    for _ in range(12):
        collisions = skin_intersections(fitted, faces)
        added = collisions - initial
        if not added:
            return fitted, len(initial), len(collisions)
        active = np.unique(faces[np.array(sorted(added)).ravel()])
        reset = np.zeros(len(original), dtype=bool)
        reset[active] = True
        reset |= neighbors @ reset.astype(float) > 0
        fitted[reset] = original[reset]
    raise ValueError('The new skin envelope has unresolved self-intersections')


def fair_surface(vertices, neighbors, edges, counts, abdomen):
    """Short, bounded Taubin smoothing, with reduced motion at open edges."""
    v = vertices.copy()
    weight = np.ones(len(v))
    weight[np.unique(edges[counts != 2])] = 0.27
    for _ in range(11 if abdomen else 5):
        v += 0.43 * weight[:, None] * ((neighbors @ v) - v)
        v -= 0.447 * weight[:, None] * ((neighbors @ v) - v)
    delta = v - vertices
    limit = 1.55 if abdomen else 0.75
    return vertices + delta * np.minimum(1, limit / np.maximum(np.linalg.norm(delta, axis=1), 1e-8))[:, None]


def fit_latissimus(scene, vertices, neighbors):
    """Compress the axillary margin along ribs, keeping nearby vertices on the same side of the axilla."""
    center = vertices.copy()
    center[:, 0] = 0
    front, back = center.copy(), center.copy()
    front[:, 2], back[:, 2] = 400, -400
    axis = np.broadcast_to([0., 0., 1.], front.shape)
    center[:, 2] = (hit(scene, back, axis)[0] - hit(scene, front, -axis)[0]) / 2
    outward = vertices - center
    radii = np.linalg.norm(outward, axis=1)
    direction = outward / np.maximum(radii, 1e-6)[:, None]
    skin_radius = hit(scene, center, direction)[0]
    # A smooth, monotone radial compression avoids folding onto either of two nearby skin walls.
    shift = 4. * np.logaddexp(0, (radii - skin_radius + 1.8) / 4.)
    for _ in range(5):
        shift = 0.6 * shift + 0.4 * (neighbors @ shift)
    return vertices - shift[:, None] * direction


def correction(scene, vertices, gap):
    distance = signed(scene, vertices)
    mask = distance > -gap
    d = np.zeros_like(vertices)
    if mask.any():
        answer = scene.compute_closest_points(tensor(vertices[mask]))
        closest = answer['points'].numpy()
        away = vertices[mask] - closest
        length = np.linalg.norm(away, axis=1)
        normal = answer['primitive_normals'].numpy().astype(float)
        regular = length > 1e-5
        normal[regular] = away[regular] * (np.where(distance[mask][regular] > 0, 1, -1) / length[regular])[:, None]
        d[mask] = closest - normal * (gap + 0.07) - vertices[mask]
    return d, mask


def constrain(scene, vertices, neighbors):
    delta, mask = correction(scene, vertices, GAP_MM)
    if not mask.any():
        return vertices
    propagated = delta.copy()
    # Diffuse the displacement through nearby interior faces, using the skin hits as constraints.
    for _ in range(14):
        propagated = 0.78 * (neighbors @ propagated)
        propagated[mask] = delta[mask]
    v = vertices + propagated
    for _ in range(7):
        delta, mask = correction(scene, v, GAP_MM)
        if not mask.any():
            break
        v += delta
    return v


def crossing_faces(scene, skin_vertices, skin_edges, v, f, edges):
    """Check finite edges in both directions to detect triangle intersections."""
    start = v[edges[:, 0]]
    end = v[edges[:, 1]]
    t, _ = hit(scene, start, end - start)
    bad = edges[t <= 1.000001]
    flagged = np.zeros(len(f), bool)
    # Retain only triangles that contain a crossing edge, not every triangle at its ends.
    if len(bad):
        linear_ids = bad[:, 0] * np.int64(len(v)) + bad[:, 1]
        pairs = np.sort(f[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        flagged = np.isin(pairs[:, 0] * np.int64(len(v)) + pairs[:, 1], linear_ids).reshape(-1, 3).any(1)
    skin_start = skin_vertices[skin_edges[:, 0]]
    skin_end = skin_vertices[skin_edges[:, 1]]
    muscle_scene = ray_scene(v, f)
    t, primitive = hit(muscle_scene, skin_start, skin_end - skin_start)
    flagged[primitive[t <= 1.000001]] = True
    return flagged


def repair_crossings(scene, skin_vertices, skin_edges, v, f, neighbors, edges):
    for _ in range(6):
        cross = crossing_faces(scene, skin_vertices, skin_edges, v, f, edges)
        if not cross.any():
            return v, cross
        active = np.unique(f[cross])
        impulse, _ = correction(scene, v[active], 2.4)
        shift = np.zeros_like(v)
        shift[active] = impulse
        triangles = f[cross]
        corners = v[triangles]
        samples = np.concatenate((corners.mean(1)[:, None, :], (corners + corners[:, [1, 2, 0]]) / 2), axis=1)
        sample_shift, _ = correction(scene, samples.reshape(-1, 3), 1.15)
        sample_shift = sample_shift.reshape(-1, 4, 3)
        largest = np.argmax(np.linalg.norm(sample_shift, axis=2), axis=1)
        face_shift = sample_shift[np.arange(len(triangles)), largest]
        weights = np.bincount(triangles.ravel(), minlength=len(v))
        guided = np.zeros_like(v)
        np.add.at(guided, triangles.ravel(), np.repeat(face_shift, 3, axis=0))
        guided[active] /= weights[active, None]
        choose = np.linalg.norm(guided[active], axis=1) > np.linalg.norm(impulse, axis=1)
        shift[active[choose]] = guided[active[choose]]
        v += shift + 0.3 * (neighbors @ shift)
        v = constrain(scene, v, neighbors)
    return v, crossing_faces(scene, skin_vertices, skin_edges, v, f, edges)


def subdivide_crossings(vertices, faces, owners, edges, crossing):
    """Split crossing faces and their neighbours without introducing hanging edges."""
    n = len(vertices)
    face_edges = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    face_keys = (face_edges[:, 0] * np.int64(n) + face_edges[:, 1]).reshape(-1, 3)
    edge_keys = edges[:, 0] * np.int64(n) + edges[:, 1]
    split_keys = np.unique(face_keys[crossing])
    split_edges = edges[np.searchsorted(edge_keys, split_keys)]
    midpoint_ids = np.full(len(edges), -1, dtype=np.int64)
    midpoint_ids[np.searchsorted(edge_keys, split_keys)] = np.arange(n, n + len(split_edges))
    mid = midpoint_ids[np.searchsorted(edge_keys, face_keys)]
    count = (mid >= 0).sum(1)
    triangles = [faces[count == 0]]
    origins = [owners[count == 0]]
    for k in range(3):
        j, z = (k + 1) % 3, (k + 2) % 3
        one = (count == 1) & (mid[:, k] >= 0)
        a, b, c = faces[one][:, [k, j, z]].T
        m = mid[one, k]
        triangles.extend((np.column_stack((a, m, c)), np.column_stack((m, b, c))))
        origins.extend((owners[one], owners[one]))
        two = (count == 2) & (mid[:, z] < 0)
        a, b, c = faces[two][:, [k, j, z]].T
        m, q = mid[two][:, [k, j]].T
        triangles.extend((np.column_stack((a, m, c)), np.column_stack((m, q, c)), np.column_stack((m, b, q))))
        origins.extend((owners[two], owners[two], owners[two]))
    three = count == 3
    a, b, c = faces[three].T
    m, q, r = mid[three].T
    triangles.extend((np.column_stack((a, m, r)), np.column_stack((m, b, q)),
                      np.column_stack((r, q, c)), np.column_stack((m, q, r))))
    origins.extend((owners[three],) * 4)
    parents = np.concatenate(origins)
    order = np.argsort(parents, kind='stable')
    return np.vstack((vertices, vertices[split_edges].mean(1))), np.vstack(triangles)[order], parents[order]


def reindex(layer, vertices, faces, owners, keep):
    packed, groups, positions = [], [], []
    for part in layer['parts']:
        a, b = np.searchsorted(owners, [part['f0'], part['f1']])
        remaining = faces[a:b][keep[a:b]]
        if not len(remaining):
            raise ValueError(f'Skin correction eliminated {layer["id"]}: {part.get("en")}')
        used, local = np.unique(remaining, return_inverse=True)
        v0 = groups[-1]['v1'] if groups else 0
        f0 = groups[-1]['f1'] if groups else 0
        packed.append(local.reshape(-1, 3) + v0)
        positions.append(vertices[used])
        groups.append({**part, 'f0': f0, 'f1': f0 + len(remaining), 'v0': v0, 'v1': v0 + len(used)})
    return {**layer, 'idx': geometry.b64(np.vstack(packed), '<u4'), 'pos': geometry.b64(np.vstack(positions), '<f4'),
            'parts': groups}


def face_bends(v, f):
    mesh = trimesh.Trimesh(v, f, process=False)
    return round(float(np.degrees(np.percentile(mesh.face_adjacency_angles, 90))), 2)


def refine_layer(layer, old_scene, scene, skin_vertices, skin_edges):
    v, f = geometry.dec(layer)
    orig_faces = f
    neighbors, edges, counts = adjacency(f, len(v))
    used = np.unique(f)
    before = signed(old_scene, v[used])
    after_skin = signed(scene, v[used])
    candidate = v.copy()
    details = []
    if not layer['id'].endswith('_linear'):
        candidate = fair_surface(v, neighbors, edges, counts, abdomen=False)
        for part in layer['parts']:
            if part.get('en') == 'rectus abdominis':
                fs = f[part['f0']:part['f1']]
                ix, local = np.unique(fs, return_inverse=True)
                local = local.reshape(-1, 3)
                op, e, c = adjacency(local, len(ix))
                candidate[ix] = fair_surface(v[ix], op, e, c, abdomen=True)
                details.append((part['side'], ix, local))
            elif part.get('en') == 'latissimus dorsi':
                ix, local = np.unique(f[part['f0']:part['f1']], return_inverse=True)
                op, e, c = adjacency(local.reshape(-1, 3), len(ix))
                compressed = fit_latissimus(scene, candidate[ix], op)
                candidate[ix] = fair_surface(compressed, op, e, c, abdomen=True)
    moved = constrain(scene, candidate, neighbors)
    moved, cross = repair_crossings(scene, skin_vertices, skin_edges, moved, f, neighbors, edges)
    owners = np.arange(len(f))
    for _ in range(2):
        if not cross.any():
            break
        moved, f, owners = subdivide_crossings(moved, f, owners, edges, cross)
        neighbors, edges, _ = adjacency(f, len(moved))
        moved = constrain(scene, moved, neighbors)
        moved, cross = repair_crossings(scene, skin_vertices, skin_edges, moved, f, neighbors, edges)
    moved = moved.astype(np.float32).astype(float)
    depth = signed(scene, moved)
    edges_a = moved[f[:, 1]] - moved[f[:, 0]]
    edges_b = moved[f[:, 2]] - moved[f[:, 0]]
    area2 = np.linalg.norm(np.cross(edges_a, edges_b), axis=1)
    flat = area2 < 1e-6
    outside_triangles = (depth[f] > -0.02).any(1)
    keep = ~(cross | outside_triangles | flat)
    # Removing the first intersected face may expose another hit along the same skin edge.
    for _ in range(14):
        active = np.flatnonzero(keep)
        _, final_edges, _ = adjacency(f[active], len(moved))
        clipped = crossing_faces(scene, skin_vertices, skin_edges, moved, f[active], final_edges)
        if not clipped.any():
            break
        keep[active[clipped]] = False
    result = reindex(layer, moved, f, owners, keep)
    final_v, final_f = geometry.dec(result)
    _, final_edges, _ = adjacency(final_f, len(final_v))
    final = signed(scene, final_v)
    if (final >= 0).any() or crossing_faces(scene, skin_vertices, skin_edges, final_v, final_f, final_edges).any():
        raise ValueError(f'Skin intersection remains in {layer["id"]}')
    shift = np.linalg.norm(moved[used] - v[used], axis=1)
    info = dict(layer=layer['id'], vertices_before=len(used), outside_before=int((before > 0).sum()),
                max_outside_mm=round(max(0., float(before.max())), 2), outside_after_torso_fit=int((after_skin > 0).sum()),
                outside_after=0, surface_crossings_after=0, vertices_after=len(final_v), faces_before=int(owners[-1] + 1),
                faces_added_by_subdivision=int(len(f) - owners[-1] - 1), faces_after=len(final_f),
                removed_faces=int((~keep).sum()), removed_area_pct=round(float(100 * area2[~keep].sum() / area2.sum()), 4),
                min_clearance_mm=round(float(-final.max()), 3),
                vertex_shift_p95_mm=round(float(np.percentile(shift, 95)), 2), vertex_shift_max_mm=round(float(shift.max()), 2))
    for part in layer['parts']:
        if part.get('en') != 'latissimus dorsi':
            continue
        ix = np.unique(orig_faces[part['f0']:part['f1']])
        before_part = signed(old_scene, v[ix])
        fitted_part = signed(scene, v[ix])
        info.setdefault('latissimus_dorsi', []).append(dict(side=part['side'], outside_before=int((before_part > 0).sum()),
            outside_after_torso_fit=int((fitted_part > 0).sum()), max_outside_after_torso_fit_mm=round(float(fitted_part.max()), 2),
            max_outside_mm=round(float(before_part.max()), 2), displacement_p95_mm=round(float(np.percentile(np.linalg.norm(moved[ix] - v[ix], axis=1), 95)), 2)))
    for side, ix, local in details:
        info.setdefault('rectus_abdominis', []).append(dict(side=side, bend_p90_deg_before=face_bends(v[ix], local),
            bend_p90_deg_after_fairing=face_bends(candidate[ix], local), bend_p90_deg_after=face_bends(moved[ix], local)))
    print(info, flush=True)
    return result, info


def save(path, value):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='', dir=path.parent, delete=False) as target:
        target.write(value)
        temporary = Path(target.name)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--baseline', default=BASELINE)
    args = parser.parse_args()
    html, match, current = geometry.load_html()
    filename = geometry.HTML.relative_to(geometry.REPO).as_posix()
    original = subprocess.check_output(['git', 'show', f'{args.baseline}:{filename}'], cwd=geometry.REPO).decode('utf-8')
    baseline = json.loads(re.search(r'<script id="atlas-data" type="application/json">(.*?)</script>', original, re.S)[1])
    layers = {layer['id']: layer for layer in baseline['layers']}
    skin = layers['skin_bmi20']
    v, f = geometry.dec(skin)
    wrap = Skin(v, f)
    initial_scene = wrap.scene(v)
    trial = torso_fit(wrap, v, layers).astype(np.float32).astype(float)
    fitted, old_collisions, new_collisions = collision_free_skin(v, trial, wrap.body_f)
    scene = wrap.scene(fitted)
    skin_vertices = np.vstack([fitted, fitted[wrap.loop].mean(0)])
    skin_edges = np.unique(np.sort(wrap.calc_f[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1), axis=0)
    report = {'baseline': args.baseline, 'skin_margin_mm': GAP_MM,
              'skin_self_intersection_pairs_before': old_collisions, 'skin_self_intersection_pairs_after': new_collisions,
              'torso_skin_changed_vertices': int((np.linalg.norm(fitted - v, axis=1) > 1e-5).sum()),
              'torso_skin_max_shift_mm': round(float(np.linalg.norm(fitted - v, axis=1).max()), 2), 'layers': []}
    print({k: val for k, val in report.items() if k != 'layers'}, flush=True)
    updates = {'skin_bmi20': {**skin, 'label': '체표 피부 (SMPL-X BMI 20 기반 · 머리·목·체간 정합)',
                             'pos': geometry.b64(fitted, '<f4')}}
    for layer in layers.values():
        if layer['group'] == 'muscle':
            updates[layer['id']], info = refine_layer(layer, initial_scene, scene, skin_vertices, skin_edges)
            report['layers'].append(info)
    report['totals'] = {key: sum(entry[key] for entry in report['layers'])
                        for key in ('vertices_before', 'vertices_after', 'outside_before', 'outside_after_torso_fit',
                                    'outside_after', 'surface_crossings_after', 'faces_before',
                                    'faces_added_by_subdivision', 'removed_faces')}
    print(report['totals'], flush=True)
    if args.write:
        current['layers'] = [updates.get(layer['id'], layer) for layer in current['layers']]
        payload = json.dumps(current, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        if match.group(2) != payload:
            save(geometry.HTML, html[:match.start(2)] + payload + html[match.end(2):])
        serialized = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        if not REPORT.exists() or REPORT.read_text(encoding='utf-8') != serialized:
            save(REPORT, serialized)


if __name__ == '__main__':
    main()
