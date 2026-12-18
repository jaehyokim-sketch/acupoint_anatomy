"""Fit the hand skin to the displayed skeleton and the latissimus flanks to the ribs."""

import argparse
from collections import defaultdict
import json
import re
import subprocess

import numpy as np
from scipy.ndimage import binary_closing, binary_fill_holes, binary_opening, distance_transform_edt, gaussian_filter, label
from scipy.spatial import cKDTree
from skimage.measure import euler_number, marching_cubes
import trimesh

from refine_atlas_anatomical_fit import geo, penetration, skinfit


REPORT = geo.REPO / 'data/fma_3d_custom/hand_latissimus_refinement_report.json'
BASELINE = '32d3ffe'
CUT_MM = 492.
PATCH_CUT_MM = CUT_MM + 1.73
GRID_MM = .8


def weld(mesh, digits=6):
    mesh.merge_vertices(digits_vertex=digits)
    mesh.update_faces(mesh.nondegenerate_faces(height=1e-12))
    mesh.remove_unreferenced_vertices()
    return mesh


def boundary_ring(mesh, x):
    directed = mesh.faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    counts = np.bincount(mesh.edges_unique_inverse)
    edges = directed[counts[mesh.edges_unique_inverse] == 1]
    edges = edges[np.all(np.isclose(mesh.vertices[edges, 0], x, rtol=0, atol=1e-5), axis=1)]
    links = dict(edges)
    if len(links) != len(edges) or not links or set(links) != set(links.values()):
        missing = sorted(set(links.values()) - set(links))
        absent = sorted(set(links) - set(links.values()))
        raise ValueError(f'Invalid hand seam at {x:g} mm: {mesh.vertices[missing[:5]]}; {mesh.vertices[absent[:5]]}')
    ring = [next(iter(links))]
    while len(ring) < len(links):
        ring.append(links[ring[-1]])
    if len(set(ring)) != len(links) or links[ring[-1]] != ring[0]:
        raise ValueError(f'Expected one hand seam at {x:g} mm')
    return np.array(ring)


def join_hand(body, patch, side):
    old = boundary_ring(body, side * CUT_MM)
    new = boundary_ring(patch, side * PATCH_CUT_MM)[::-1]
    a, b = body.vertices[old], patch.vertices[new]
    delta = a[:, None, 1:] - b[None, :, 1:]
    start_a, start_b = np.unravel_index(np.argmin(np.sum(delta ** 2, axis=2)), delta.shape[:2])
    old = np.roll(old, -start_a)
    new = np.roll(new, -start_b) + len(body.vertices)
    vertices = np.vstack((body.vertices, patch.vertices))

    def stations(ring):
        distances = np.linalg.norm(vertices[ring] - vertices[np.roll(ring, -1)], axis=1)
        return np.r_[0., np.cumsum(distances) / distances.sum()]

    a_station, b_station = stations(old), stations(new)
    seam = []
    i = j = 0
    while i < len(old) or j < len(new):
        u, v = old[i % len(old)], new[j % len(new)]
        if j == len(new) or (i < len(old) and a_station[i + 1] <= b_station[j + 1]):
            seam.append((old[(i + 1) % len(old)], u, v))
            i += 1
        else:
            seam.append((u, v, new[(j + 1) % len(new)]))
            j += 1
    faces = np.vstack((body.faces, patch.faces + len(body.vertices), seam))
    return trimesh.Trimesh(vertices, faces, process=False)


def surface_samples(vertices, faces):
    triangles = vertices[faces]
    return np.vstack((vertices[np.unique(faces)], triangles.mean(axis=1),
                      ((triangles + np.roll(triangles, 1, axis=1)) * .5).reshape(-1, 3)))


def mesh_edges(faces):
    pairs = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    return np.unique(np.sort(pairs, axis=1), axis=0)


def local_self_pairs(vertices, faces):
    triangles = vertices[faces]
    lower = np.floor(triangles.min(axis=1) / 12.).astype(int)
    upper = np.floor(triangles.max(axis=1) / 12.).astype(int)
    tiles = defaultdict(list)
    for face, ((x0, y0, z0), (x1, y1, z1)) in enumerate(zip(lower, upper)):
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                for z in range(z0, z1 + 1):
                    tiles[x, y, z].append(face)
    pairs = set()
    for ids in tiles.values():
        if len(ids) < 2:
            continue
        keep, indices = np.unique(faces[ids], return_inverse=True)
        for a, b in skinfit.skin_intersections(vertices[keep], indices.reshape(-1, 3)):
            pairs.add((ids[a], ids[b]))
    return pairs


def grid_inside(scene, axes, axis, side):
    """Count crossings toward the exterior at one end of the sampled axis."""
    normal = axes[axis]
    tangents = [index for index in range(3) if index != axis]
    u, v = (axes[index] for index in tangents)
    coords = np.stack(np.meshgrid(u, v, indexing='ij'), axis=-1).reshape(-1, 2)
    start = normal[0] - 1. if side > 0 else normal[-1] + 1.
    rays = np.zeros((len(coords), 6))
    rays[:, axis] = start
    rays[:, tangents] = coords + [1.7e-4, -2.3e-4]
    rays[:, 3 + axis] = side
    hits = scene.list_intersections(skinfit.tensor(rays))
    ids = hits['ray_ids'].numpy()
    distances = hits['t_hit'].numpy()
    surface_coord = start + distances * side
    crossings = np.zeros((len(normal) + 1, len(coords)), dtype=np.uint8)
    index = np.searchsorted(normal, surface_coord)
    np.add.at(crossings, (index, ids), 1)
    if side > 0:
        inside = np.cumsum(crossings[:0:-1], axis=0)[::-1] % 2
    else:
        inside = np.cumsum(crossings[:-1], axis=0) % 2
    return np.moveaxis(inside.reshape(len(normal), len(u), len(v)), 0, axis).astype(np.uint8)


def solid_hand(field):
    solid = field < 0.

    def connected(candidate):
        components, _ = label(candidate)
        sizes = np.bincount(components.ravel())
        main = components == (np.argmax(sizes[1:]) + 1)
        return binary_fill_holes(main)

    def rank(candidate):
        discrepancy = sum(abs(euler_number(candidate, connectivity=c) - 1) for c in (1, 3))
        return discrepancy, int(np.count_nonzero(candidate != solid))

    best = connected(solid)
    best_rank = rank(best)
    used = 0
    for width in (1, 2, 3, 4):
        if best_rank[0] == 0:
            break
        # Edge replication keeps the proximal plane open for the later seam.
        margin = 2 * width
        padded = np.pad(solid, margin, mode='edge')
        close = binary_closing(padded, iterations=width)
        for filtered in (close, binary_opening(close, iterations=width)):
            candidate = connected(filtered[margin:-margin, margin:-margin, margin:-margin])
            score = rank(candidate)
            if score < best_rank:
                best, best_rank, used = candidate, score, width
    return best, used


def contour_hand(field, low, side):
    field = gaussian_filter(field, .68)
    solid, cleanup = solid_hand(field)
    if cleanup:
        adjusted = (distance_transform_edt(~solid) - distance_transform_edt(solid)) * GRID_MM
        changed = ((field < 0) != solid)
        field[changed] = adjusted[changed]
        field = gaussian_filter(field, .55)
    field = np.where(solid, -np.abs(field), np.abs(field))
    vertices, faces, _, _ = marching_cubes(field, level=0., spacing=(GRID_MM,) * 3,
                                            gradient_direction='ascent', allow_degenerate=False)
    o3d = skinfit.o3d
    dense = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(vertices + low), o3d.utility.Vector3iVector(faces))
    reduced = dense.simplify_quadric_decimation(target_number_of_triangles=75_000, maximum_error=.018,
                                                boundary_weight=30.)
    patch = trimesh.Trimesh(np.asarray(reduced.vertices), np.asarray(reduced.triangles), process=False)
    if patch.volume < 0:
        patch.invert()
    patch = weld(patch.slice_plane([side * PATCH_CUT_MM, 0, 0], [side, 0, 0]), digits=5)
    return patch, cleanup


def hand_patch(skin, scene, samples, side):
    hand = samples[samples[:, 0] * side > CUT_MM]
    distance = skinfit.signed(scene, hand)
    exposed = hand[distance > -.85]
    foot = scene.compute_closest_points(skinfit.tensor(exposed))
    nearest, normals = foot['points'].numpy(), foot['primitive_normals'].numpy()
    roots = nearest - 2. * normals
    chains = [np.linspace(root, tip, max(2, int(np.ceil(np.linalg.norm(root - tip) / .8)) + 1))
              for root, tip in zip(roots, exposed)]
    tree = cKDTree(np.vstack(chains))
    distal = skin[skin[:, 0] * side >= CUT_MM - 3.]
    low = np.minimum(distal.min(axis=0), exposed.min(axis=0)) - 4.
    high = np.maximum(distal.max(axis=0), exposed.max(axis=0)) + 4.
    if side > 0:
        low[0] = CUT_MM - 1.6
    else:
        high[0] = -CUT_MM + 1.6
    axes = [np.arange(a, b + GRID_MM, GRID_MM) for a, b in zip(low, high)]
    shape = tuple(map(len, axes))
    field = np.empty(np.prod(shape), dtype=np.float32)
    inside = ((grid_inside(scene, axes, 0, side) + grid_inside(scene, axes, 1, 1)
               + grid_inside(scene, axes, 2, 1)) >= 2).ravel()
    for start in range(0, len(field), 160_000):
        stop = min(start + 160_000, len(field))
        indices = np.unravel_index(np.arange(start, stop), shape)
        points = np.column_stack([axis[index] for axis, index in zip(axes, indices)])
        native = scene.compute_distance(skinfit.tensor(points)).numpy()
        native[inside[start:stop]] *= -1.
        envelope = tree.query(points, distance_upper_bound=5., workers=-1)[0] - 2.25
        # Preserve thin original tissue while blending local phalangeal clearance.
        close = np.maximum(1.4 - np.abs(native - envelope), 0.)
        field[start:stop] = np.minimum(native - .12, envelope) - close ** 2 / 5.6
    patch, cleanup = contour_hand(field.reshape(shape), low, side)
    if patch.euler_number != 1:
        raise ValueError(f'Hand {side:+} contour changed the topology of the original wrist patch')
    print(f'Hand {side:+}: {len(exposed):,} boundary samples, {len(patch.faces):,} patch faces, '
          f'{cleanup} voxel cleanup steps, Euler {patch.euler_number}', flush=True)
    return patch


def relax_patch_contacts(vertices, faces):
    """Gently relax isolated marching-cubes or decimation contacts in the hand only."""
    affected = faces[np.any(np.abs(vertices[faces, 0]) >= CUT_MM, axis=1)]
    pairs = local_self_pairs(vertices, affected)
    if not pairs:
        return vertices
    pair_faces = np.unique(np.asarray(sorted(pairs)))
    candidates = np.unique(affected[pair_faces])
    candidates = candidates[np.abs(vertices[candidates, 0]) > PATCH_CUT_MM + .1]
    neighbors, _, _ = skinfit.adjacency(affected, len(vertices))
    mean = (neighbors @ vertices)[candidates]
    for weight in (.12, .25, .45):
        trial = vertices.copy()
        trial[candidates] += weight * (mean - vertices[candidates])
        trial = trial.astype('float32').astype(float)
        if not local_self_pairs(trial, affected):
            return trial
    return vertices


def fit_hands(layer, bones):
    vertices, faces = geo.dec(layer)
    bone_v, bone_f = geo.dec(bones)
    original_wrap = skinfit.Skin(vertices, faces)
    original = original_wrap.scene(vertices)
    samples = surface_samples(bone_v, bone_f)
    body = trimesh.Trimesh(vertices, faces, process=False)
    for side in (-1, 1):
        patch = hand_patch(vertices, original, samples, side)
        body = weld(body.slice_plane([side * CUT_MM, 0, 0], [-side, 0, 0]))
        body = join_hand(body, patch, side)
    final_vertices = relax_patch_contacts(body.vertices.astype('float32').astype(float), body.faces)
    wrap = skinfit.Skin(final_vertices, body.faces)
    fitted = wrap.scene(final_vertices)
    hand_vertices = bone_v[np.unique(bone_f)]
    stats = dict(vertices_before=penetration(original, hand_vertices), vertices_after=penetration(fitted, hand_vertices),
                 samples_before=penetration(original, samples), samples_after=penetration(fitted, samples))
    edges = mesh_edges(bone_f)
    for name, candidate, skin_v, skin_f in [('before', original, vertices, faces),
                                            ('after', fitted, final_vertices, body.faces)]:
        skin_edges = mesh_edges(skin_f[np.any(np.abs(skin_v[skin_f, 0]) > 464., axis=1)])
        crossing = skinfit.crossing_faces(candidate, skin_v, skin_edges, bone_v, bone_f, edges)
        stats[f'bone_faces_crossing_skin_{name}'] = int(crossing.sum())
    stats['skin_component_euler'] = [int(trimesh.Trimesh(v, f, process=False).euler_number)
                                     for v, f in [(vertices, faces), (final_vertices, body.faces)]]
    stats['sides'] = []
    for side in (-1, 1):
        old_faces = faces[np.any(vertices[faces, 0] * side >= CUT_MM, axis=1)]
        new_faces = body.faces[np.any(final_vertices[body.faces, 0] * side >= CUT_MM, axis=1)]
        old_pairs = local_self_pairs(vertices, old_faces)
        new_pairs = local_self_pairs(final_vertices, new_faces)
        stats['sides'].append(dict(side='R' if side < 0 else 'L', self_pairs_before=len(old_pairs),
                                   self_pairs_after=len(new_pairs)))
    if not body.is_winding_consistent:
        raise ValueError('Hand seam winding is inconsistent')
    layer = {**layer, 'pos': geo.b64(final_vertices, '<f4'), 'idx': geo.b64(body.faces, '<u4')}
    return layer, fitted, stats


def gap_stats(before, after):
    return {name: [round(float(v), 3) for v in np.quantile(value, [.05, .5, .95])]
            for name, value in (('before_mm', before), ('after_mm', after))}


def fit_latissimus(layer, axial):
    vertices, faces = geo.dec(layer)
    rib_v, rib_f = geo.dec(axial)
    result = vertices.copy()
    stats = []
    ramps = skinfit.smoothstep
    for part in layer['parts']:
        if part.get('fma') != 'FMA:13357':
            continue
        side = part['side']
        label = 'right' if side == 'R' else 'left'
        rib_faces = np.vstack([rib_f[p['f0']:p['f1']] for p in axial['parts']
                               if re.fullmatch(fr'{label} \w+ rib', p['en'])])
        rib_scene = skinfit.ray_scene(rib_v, rib_faces)
        selected, f = np.unique(faces[part['f0']:part['f1']], return_inverse=True)
        points = vertices[selected]
        x, y, z = points.T
        lateral = np.abs(x)
        direction = np.column_stack((-x, np.zeros(len(x)), -z))
        direction /= np.linalg.norm(direction, axis=1)[:, None]
        anchor = (ramps((lateral - 63.) / 26.) * (1 - ramps((lateral - 146.) / 33.))
                  * ramps((y - 230.) / 62.) * (1 - ramps((y - 416.) / 38.)))
        ids = np.flatnonzero(anchor > 0)
        direct, _ = skinfit.hit(rib_scene, points[ids], direction[ids])
        # Sample the rib wall above and below the local intercostal gap.
        offset = np.arange(-24., 25., 4.)
        rays = np.repeat(points[ids], len(offset), axis=0)
        rays[:, 1] += np.tile(offset, len(ids))
        hits, _ = skinfit.hit(rib_scene, rays, np.repeat(direction[ids], len(offset), axis=0))
        hits = hits.reshape(len(ids), -1)
        support = np.isfinite(hits) & (hits < 68.)
        weights = support * np.exp(-.5 * (offset / 13.) ** 2)
        wall = np.sum(np.where(support, hits, 0.) * weights, axis=1) / np.maximum(weights.sum(1), 1e-8)
        displacement = np.zeros(len(points))
        displacement[ids] = np.minimum(np.maximum(wall - 3., 0.) * .9, 48.) * np.minimum(weights.sum(1), 1.)
        local_faces = f.reshape(-1, 3)
        neighbors, edges, _ = skinfit.adjacency(local_faces, len(points))
        for _ in range(8):
            displacement = .66 * displacement + .34 * (neighbors @ displacement)
        displacement *= anchor
        displacement[ids] = np.minimum(displacement[ids], np.maximum(direct - 1.8, 0.))
        before_clearance = skinfit.signed(rib_scene, points)
        displacement[before_clearance < 1.8] = 0.
        proposed = points + displacement[:, None] * direction
        # Signed surface check also protects against nearby rib edges beside the ray.
        for _ in range(6):
            bad = (skinfit.signed(rib_scene, proposed) < 1.25) & (displacement > 0)
            if not bad.any():
                break
            displacement[bad] *= .5
            proposed = points + displacement[:, None] * direction
        remaining = (skinfit.signed(rib_scene, proposed) < 1.25) & (displacement > 0)
        displacement[remaining] = 0.
        proposed[remaining] = points[remaining]
        rib_edges = mesh_edges(rib_faces)
        original_crossing = skinfit.crossing_faces(rib_scene, rib_v, rib_edges, points, local_faces, edges)
        for _ in range(5):
            crossing = skinfit.crossing_faces(rib_scene, rib_v, rib_edges, proposed, local_faces, edges)
            added = crossing & ~original_crossing
            if not added.any():
                break
            limiting = np.unique(local_faces[added])
            displacement[limiting] *= .5
            proposed[limiting] = points[limiting] + displacement[limiting, None] * direction[limiting]
        crossing = skinfit.crossing_faces(rib_scene, rib_v, rib_edges, proposed, local_faces, edges)
        if (crossing & ~original_crossing).any():
            raise ValueError(f'{side} latissimus introduced a rib intersection')
        result[selected] = proposed
        central = (anchor[ids] > .8) & (direct > 1.8) & (direct < 68.)
        stats.append(dict(side=side, moved=int(np.count_nonzero(displacement > .05)),
                          max_mm=round(float(displacement.max()), 3),
                          measured_vertices=int(central.sum()),
                          direct_rib_gap_p05_p50_p95=gap_stats(direct[central], (direct - displacement[ids])[central]),
                          rib_vertices_inside_before=int((before_clearance < -.02).sum()),
                          rib_vertices_inside_after=int((skinfit.signed(rib_scene, proposed) < -.02).sum()),
                          rib_faces_crossing_before=int(original_crossing.sum()), rib_faces_crossing_after=int(crossing.sum()),
                          insertion_max_shift_mm=float(displacement[(lateral >= 179.) | (y >= 454.)].max())))
    return {**layer, 'pos': geo.b64(result, '<f4')}, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    html, match, data = geo.load_html()
    layers = {layer['id']: layer for layer in data['layers']}
    skin_id = 'skin_bmi20'
    lat_id = 'muscle_shoulder_posterior'
    path = geo.HTML.relative_to(geo.REPO).as_posix()
    source = subprocess.check_output(['git', 'show', f'{BASELINE}:{path}'], cwd=geo.REPO)
    payload = re.search(rb'<script id="atlas-data" type="application/json">(.*?)</script>', source, re.S)[1]
    source_layers = {layer['id']: layer for layer in json.loads(payload)['layers']}
    for layer_id in (skin_id, lat_id):
        layers[layer_id] = {**layers[layer_id], 'pos': source_layers[layer_id]['pos'], 'idx': source_layers[layer_id]['idx']}
    layers[skin_id], skin_scene, hand = fit_hands(layers[skin_id], layers['skeleton_hand'])
    print(hand, flush=True)
    layers[lat_id], latissimus = fit_latissimus(layers[lat_id], layers['skeleton_axial'])
    print(latissimus, flush=True)
    lat_v, lat_f = geo.dec(layers[lat_id])
    report = dict(baseline=BASELINE, hand_skin=hand, latissimus=latissimus,
                  shoulder_posterior_skin=penetration(skin_scene, lat_v[np.unique(lat_f)]))
    if args.write:
        data['layers'] = list(layers.values())
        body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        skinfit.save(geo.HTML, html[:match.start(2)] + body + html[match.end(2):])
        skinfit.save(REPORT, json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
