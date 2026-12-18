"""Trim unsupported finger skin and fit the posterior and lateral thoracic soft tissue."""

import argparse
import json
import re
import subprocess

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import gaussian_filter, maximum_filter
import trimesh

from build_full_body_muscles import existing_parts, pack
from refine_atlas_anatomical_fit import StableSkinScene, enforce_skin
from refine_atlas_hand_latissimus import (
    CUT_MM, GRID_MM, contour_hand, geo, grid_inside, join_hand, local_self_pairs,
    mesh_edges, penetration, relax_patch_contacts, skinfit, surface_samples, weld,
)


BASELINE = 'fe9a1a6'
REPORT = geo.REPO / 'data/fma_3d_custom/finger_skin_rib_wall_report.json'
SKIN = 'skin_bmi20'


def encode(layer, vertices, faces=None):
    result = {**layer, 'pos': geo.b64(vertices, '<f4')}
    if faces is not None:
        result['idx'] = geo.b64(faces, '<u4')
    return result


def wrapped_scene(vertices, faces):
    wrap = skinfit.Skin(vertices, faces)
    closed = np.vstack((vertices, vertices[wrap.loop].mean(0)))
    return StableSkinScene(wrap.scene(vertices), closed, wrap.calc_f)


def hand_part_scene(meshes):
    scene = skinfit.o3d.t.geometry.RaycastingScene()
    for vertices, faces in meshes:
        local = faces[np.any(np.abs(vertices[faces, 0]) >= CUT_MM - 3., axis=1)]
        if len(local):
            scene.add_triangles(skinfit.tensor(vertices), skinfit.o3d.core.Tensor(local.astype(np.uint32)))
    return scene


def finger_skin_patch(vertices, native_scene, bone_scene, tissue_scene, side):
    distal = vertices[vertices[:, 0] * side >= CUT_MM - 3.]
    low, high = distal.min(0) - 4., distal.max(0) + 4.
    if side > 0:
        low[0] = CUT_MM - 1.6
    else:
        high[0] = -CUT_MM + 1.6
    axes = [np.arange(a, b + GRID_MM, GRID_MM) for a, b in zip(low, high)]
    shape = tuple(map(len, axes))
    scene = native_scene.scene
    inside = ((grid_inside(scene, axes, 0, side) + grid_inside(scene, axes, 1, 1)
               + grid_inside(scene, axes, 2, 1)) >= 2).ravel()
    field = np.empty(np.prod(shape), dtype=np.float32)
    for start in range(0, len(field), 160_000):
        stop = min(start + 160_000, len(field))
        indices = np.unravel_index(np.arange(start, stop), shape)
        points = np.column_stack([a[i] for a, i in zip(axes, indices)])
        query = skinfit.tensor(points)
        native = scene.compute_distance(query).numpy()
        native[inside[start:stop]] *= -1.
        distal_skin = (points[:, 0] * side > 501.) & (native < 3.)
        field[start:stop] = native - .10
        if distal_skin.any():
            local = points[distal_skin]
            query = skinfit.tensor(local)
            bone_distance = bone_scene.compute_distance(query).numpy()
            tissue_distance = tissue_scene.compute_distance(query).numpy()
            finger_margin = 6.4 + 6.0 * skinfit.smoothstep((local[:, 1] - 29.) / 55.)
            wrist_fade = 42. * (1. - skinfit.smoothstep((local[:, 0] * side - 501.) / 33.))
            limit = np.minimum(bone_distance - finger_margin, tissue_distance - 2.8) - wrist_fade
            original = native[distal_skin] - .10
            blend = np.maximum(2.8 - np.abs(original - limit), 0.)
            field[start:stop][distal_skin] = np.maximum(original, limit) + blend ** 2 / 11.2
    patch, cleanup = contour_hand(field.reshape(shape), low, side)
    print(f'Finger patch {side:+}: {len(patch.faces):,} faces, voxel cleanup {cleanup}', flush=True)
    return patch


def skin_surface_excess(vertices, faces, bone):
    triangles = vertices[faces]
    centroids = triangles.mean(1)
    distal = (np.abs(centroids[:, 0]) > 533.) & (centroids[:, 1] < 82.)
    excess = bone.compute_distance(skinfit.tensor(centroids[distal])).numpy() > 14.
    area = trimesh.triangles.area(triangles[distal])
    return round(float(area[excess].sum()), 2)


def trim_hands(skin, layers):
    vertices, faces = geo.dec(skin)
    bone_v, bone_f = geo.dec(layers['skeleton_hand'])
    before = wrapped_scene(vertices, faces)
    bone = skinfit.ray_scene(bone_v, bone_f)
    soft = hand_part_scene(geo.dec(layers[key]) for key in ('muscle_upper', 'nerve_upper', 'artery', 'vein'))
    body = trimesh.Trimesh(vertices, faces, process=False)
    for side in (-1, 1):
        patch = finger_skin_patch(vertices, before, bone, soft, side)
        body = weld(body.slice_plane([side * CUT_MM, 0, 0], [-side, 0, 0]))
        body = join_hand(body, patch, side)
    fitted = relax_patch_contacts(body.vertices.astype('float32').astype(float), body.faces)
    after = wrapped_scene(fitted, body.faces)
    b_edges = mesh_edges(bone_f)
    hand_faces = body.faces[np.any(np.abs(fitted[body.faces, 0]) >= CUT_MM, axis=1)]
    active_edges = mesh_edges(body.faces[np.any(np.abs(fitted[body.faces, 0]) > 464., axis=1)])
    crossed = skinfit.crossing_faces(after, fitted, active_edges, bone_v, bone_f, b_edges)
    stats = dict(skin_area_over_14mm_from_bone_mm2=[skin_surface_excess(vertices, faces, bone),
                                                  skin_surface_excess(fitted, body.faces, bone)],
                 bone_samples_after=penetration(after, surface_samples(bone_v, bone_f)),
                 bone_faces_crossing_after=int(crossed.sum()), self_pairs_after=len(local_self_pairs(fitted, hand_faces)),
                 skin_euler_before_after=[int(trimesh.Trimesh(vertices, faces, process=False).euler_number), int(body.euler_number)])
    if crossed.any() or stats['bone_samples_after']['outside'] or not body.is_winding_consistent:
        raise ValueError(f'Invalid hand correction: {stats}')
    print(stats, flush=True)
    return encode(skin, fitted, body.faces), stats


def polar(vertices):
    x, y, z = vertices.T
    return np.column_stack((y, np.degrees(np.arctan2(x, -z)))), np.hypot(x, z)


def radial_segments(coordinates, radius):
    y, angle = coordinates.T
    radians = np.radians(angle)
    return np.column_stack((radius * np.sin(radians), y, -radius * np.cos(radians)))


class RibWall:
    def __init__(self, axial):
        vertices, faces = geo.dec(axial)
        ribs = [p for p in axial['parts'] if re.fullmatch(r'(left|right) \w+ rib', p['en'])]
        backing = [p for p in axial['parts'] if re.search(r'scapula|thoracic vertebra|thoracic spinous', p['en'])]
        rib_faces = np.vstack([faces[p['f0']:p['f1']] for p in ribs])
        protected_faces = np.vstack([faces[p['f0']:p['f1']] for p in ribs + backing])
        self.rib_scene = skinfit.ray_scene(vertices, rib_faces)
        self.rib_vertices = vertices
        self.rib_edges = mesh_edges(rib_faces)
        self.protected_scene = skinfit.ray_scene(vertices, protected_faces)
        self.bones = (vertices, protected_faces)
        heights, angles = np.arange(212., 545., 2.), np.arange(-132., 132.1, 1.5)
        coords = np.stack(np.meshgrid(heights, angles, indexing='ij'), axis=-1).reshape(-1, 2)
        raw = self.radius(self.rib_scene, coords).reshape(len(heights), len(angles))
        guard = self.radius(self.protected_scene, coords).reshape(raw.shape)
        rib = np.zeros_like(raw)
        support = np.zeros_like(raw)
        for j, column in enumerate(raw.T):
            hits = np.isfinite(column)
            if hits.sum() < 2:
                continue
            y = heights[hits]
            rib[:, j] = np.interp(heights, y, column[hits])
            dist = np.min(np.abs(heights[:, None] - y), axis=1)
            support[:, j] = 1 - skinfit.smoothstep((dist - 14.) / 25.)
        filtered = gaussian_filter(rib * support, (3.5, 1.7)) / np.maximum(gaussian_filter(support, (3.5, 1.7)), 1e-8)
        # A conservative, continuous backing also shields the raised shoulder blades and spine.
        guard = np.nan_to_num(guard, nan=0.)
        guard = gaussian_filter(maximum_filter(guard, size=(5, 5)), (1.4, 1.2))
        floor = np.maximum(filtered, guard)
        self.floor = RegularGridInterpolator((heights, angles), floor, bounds_error=False, fill_value=0.)
        support = gaussian_filter(support, (2., 2.))
        self.support = RegularGridInterpolator((heights, angles), support, bounds_error=False, fill_value=0.)

    @staticmethod
    def radius(scene, coords):
        origin = radial_segments(coords, 223.)
        direction = radial_segments(coords, -1.)
        direction[:, 1] = 0.
        distance, _ = skinfit.hit(scene, origin, direction)
        return np.where(np.isfinite(distance) & (distance < 201.), 223. - distance, np.nan)

    def motion(self, vertices):
        points, r = polar(vertices)
        y, angle = points.T
        ramp = skinfit.smoothstep
        window = ramp((y - 235.) / 62.) * (1 - ramp((y - 458.) / 64.)) * (1 - ramp((np.abs(angle) - 99.) / 27.))
        window *= 1 - ramp((np.abs(vertices[:, 0]) - 156.) / 34.)
        active = window > 0.
        advance = np.zeros(len(vertices))
        coords = points[active]
        gap = r[active] - self.floor(coords) - 2.8
        # The radial map stays strictly increasing and preserves the order of nested surfaces.
        advance[active] = .72 * window[active] * self.support(coords) * np.maximum(gap, 0.)
        # With no local rib contribution or backing, leave the midline and end regions alone.
        advance[active] *= ramp((self.floor(coords) - 54.) / 18.)
        return advance

    def transform(self, vertices):
        coords, radius = polar(vertices)
        motion = self.motion(vertices)
        moved = motion > 0.
        final = vertices.copy()
        final[moved] = radial_segments(coords[moved], radius[moved] - motion[moved])
        return final.astype('float32').astype(float), motion

    def clearance(self, vertices, fitted):
        coords, radius = polar(vertices)
        direct = self.radius(self.rib_scene, coords)
        moved = np.linalg.norm(fitted - vertices, axis=1) > .1
        before = radius - direct
        take = moved & (before > 0.) & (np.abs(coords[:, 1]) <= 100.)
        if not take.any():
            return {'samples': 0}
        after = np.hypot(fitted[:, 0], fitted[:, 2]) - direct
        return dict(samples=int(take.sum()), p50_mm=np.round([np.median(before[take]), np.median(after[take])], 3).tolist(),
                    p95_mm=np.round([np.quantile(before[take], .95), np.quantile(after[take], .95)], 3).tolist())

    def rib_crossings(self, vertices, faces, edges):
        return skinfit.crossing_faces(self.rib_scene, self.rib_vertices, self.rib_edges, vertices, faces, edges)


def split_torso_skin(vertices, faces, wall):
    owners = np.arange(len(faces))
    for _ in range(3):
        motion = wall.motion(vertices)
        triangles = vertices[faces]
        length = np.linalg.norm(triangles - np.roll(triangles, 1, axis=1), axis=2).max(1)
        split = (length > 8.5) & (motion[faces].max(1) > .12)
        if not split.any():
            break
        vertices, faces, owners = skinfit.subdivide_crossings(vertices, faces, owners, mesh_edges(faces), split)
    return vertices, faces


def prevent_new_skin_contacts(original, fitted, faces):
    pairs = local_self_pairs(original, faces)
    neighbors, _, _ = skinfit.adjacency(faces, len(original))
    movement = fitted - original
    limit = np.ones(len(original))
    for step in range(16):
        added = local_self_pairs(fitted, faces) - pairs
        if not added:
            break
        touch = np.unique(faces[np.asarray(sorted(added)).ravel()])
        # Ease back the local displacement while retaining the surrounding fit.
        if step < 3:
            limit[touch] *= .4
        else:
            neighborhood = np.zeros(len(original))
            neighborhood[touch] = 1.
            for _ in range(2):
                neighborhood = np.maximum(neighborhood, neighbors @ neighborhood)
            limit[neighborhood > 0.] = 0.
        fade = limit.copy()
        for _ in range(4):
            fade = np.minimum(limit, .4 * fade + .6 * (neighbors @ fade))
        fitted = (original + movement * fade[:, None]).astype('float32').astype(float)
    additions = local_self_pairs(fitted, faces) - pairs
    return fitted, len(pairs), len(local_self_pairs(fitted, faces)), len(additions)


def protect_muscle_at_ribs(wall, original, proposed, faces, motion):
    selected = faces[np.any(motion[faces] > .001, axis=1)]
    indices, inverse = np.unique(selected, return_inverse=True)
    local = inverse.reshape(-1, 3)
    before, after = original[indices], proposed[indices]
    edges = mesh_edges(local)
    baseline = wall.rib_crossings(before, local, edges)
    colliding = wall.rib_crossings(after, local, edges) & ~baseline
    if not colliding.any():
        return proposed
    neighbors, _, _ = skinfit.adjacency(local, len(before))
    displacement = after - before
    limit = np.ones(len(before))
    for _ in range(7):
        limit[np.unique(local[colliding])] = 0.
        fade = limit.copy()
        for _ in range(3):
            fade = np.minimum(limit, .55 * fade + .45 * (neighbors @ fade))
        after = before + displacement * fade[:, None]
        colliding = wall.rib_crossings(after, local, edges) & ~baseline
        if not colliding.any():
            break
    result = proposed.copy()
    result[indices] = after
    return result


def finish_latissimus_rib_contacts(layer, wall, skin_scene):
    """Resolve residual rib contacts introduced during the final skin clearance repair."""
    vertices, faces = geo.dec(layer)
    report = []
    for part in layer['parts']:
        if part.get('fma') != 'FMA:13357':
            continue
        included, inverse = np.unique(faces[part['f0']:part['f1']], return_inverse=True)
        local = inverse.reshape(-1, 3)
        neighbors, edges, _ = skinfit.adjacency(local, len(included))
        points = vertices[included].copy()
        contacts = wall.rib_crossings(points, local, edges)
        before = int(contacts.sum())
        for _ in range(12):
            if not contacts.any():
                break
            weight = np.zeros(len(points))
            weight[np.unique(local[contacts])] = 1.
            weight = np.maximum(weight, .45 * (neighbors @ weight))
            moving = weight > 0.
            active = points[moving]
            coords, _ = polar(active)
            direction = radial_segments(coords, 1.)
            direction[:, 1] = 0.
            clearance = -skinfit.signed(skin_scene, active)
            distance = np.minimum(2.4 * weight[moving], np.maximum(clearance - .5, 0.))
            points[moving] += distance[:, None] * direction
            contacts = wall.rib_crossings(points, local, edges)
        if contacts.any():
            raise ValueError(f'Latissimus {part["side"]} still intersects {int(contacts.sum())} rib faces')
        vertices[included] = points
        report.append(dict(side=part['side'], faces_before_after=[before, int(contacts.sum())]))
    return encode(layer, vertices), report


def posterior_scene(verts, faces, xy):
    origin = np.column_stack((xy, np.full(len(xy), -230.)))
    direction = np.tile([0., 0., 1.], (len(xy), 1))
    distances, _ = skinfit.hit(skinfit.ray_scene(verts, faces), origin, direction)
    return np.where(distances < 160., distances - 230., np.nan)


def fit_latissimus_origin(layer, axial, skin):
    vertices, faces = geo.dec(layer)
    bone_v, bone_f = geo.dec(axial)
    skin_v, skin_f = geo.dec(skin)
    y_axis, x_axis = np.arange(49., 301., 2.), np.arange(-154., 155., 2.)
    grid_x, grid_y = np.meshgrid(x_axis, y_axis)
    xy = np.column_stack((grid_x.ravel(), grid_y.ravel()))
    dorsal = posterior_scene(skin_v, skin_f, xy).reshape(grid_x.shape)
    dorsal = gaussian_filter(np.nan_to_num(dorsal, nan=-92.), (2.5, 2.5))
    envelope = RegularGridInterpolator((y_axis, x_axis), dorsal, bounds_error=False, fill_value=-92.)
    lower_bones = np.vstack([bone_f[p['f0']:p['f1']] for p in axial['parts']
                            if re.search(r'lumb|sacrum|(?:left|right) hip', p['en'])])
    bone_scene = skinfit.ray_scene(bone_v, lower_bones)
    bone_edges = mesh_edges(lower_bones)
    result = vertices.copy()
    stats = []
    for part in layer['parts']:
        if part.get('fma') != 'FMA:13357':
            continue
        side = part['side']
        label = 'right' if side == 'R' else 'left'
        hip = next(p for p in axial['parts'] if p['en'] == f'{label} hip')
        hp = bone_v[np.unique(bone_f[hip['f0']:hip['f1']])]
        crest_x = np.arange(25., 132., 3.)
        posterior_hip = hp[(hp[:, 2] < -52.) & (hp[:, 1] > 105.)]
        crest_y = np.array([np.quantile(posterior_hip[np.argsort(np.abs(np.abs(posterior_hip[:, 0]) - x))[:38], 1], .90)
                            for x in crest_x])
        crest_y = gaussian_filter(crest_y, 1.4)
        ix, local = np.unique(faces[part['f0']:part['f1']], return_inverse=True)
        points = vertices[ix]
        x, y, z = points.T
        abs_x = np.abs(x)
        crest = np.interp(abs_x, crest_x, crest_y)
        # The broad lumbar origin tapers into a thin aponeurotic edge beside the spine.
        floor = crest + 7. + 34. * (1 - skinfit.smoothstep((abs_x - 28.) / 47.))
        delta = np.maximum(floor - y + 26., 0.)
        raise_by = .82 * delta ** 2 / (delta + 22.)
        raise_by *= (1 - skinfit.smoothstep((abs_x - 117.) / 31.)) * (1 - skinfit.smoothstep((y - 215.) / 55.))
        new_y = y + raise_by
        old_back = envelope(np.column_stack((y, x)))
        new_back = envelope(np.column_stack((new_y, x)))
        new_z = z + (new_back - old_back) * skinfit.smoothstep(raise_by / 7.)
        # Carry the thin origin along the dorsal contour as its lower edge is raised.
        proposal = np.column_stack((x, new_y, new_z))
        result[ix] = proposal
        below_crest = (abs_x < 111.) & (y < crest - 8.)
        local = local.reshape(-1, 3)
        lower_faces = local[np.any(y[local] < 260., axis=1)]
        lower_edges = mesh_edges(lower_faces)
        crossing = [int(skinfit.crossing_faces(bone_scene, bone_v, bone_edges, v, lower_faces, lower_edges).sum())
                    for v in (points, proposal)]
        stats.append(dict(side=side, inferior_y_mm=[round(float(y.min()), 3), round(float(new_y.min()), 3)],
                          points_below_posterior_crest_before_after=[int(below_crest.sum()), int(((abs_x < 111.) & (new_y < crest - 8.)).sum())],
                          lumbar_pelvic_faces_crossing_before_after=crossing,
                          moved=int((raise_by > .1).sum()), insertion_max_shift_mm=float(raise_by[y > 345.].max())))
    return encode(layer, result), stats


def torso_fit(layers):
    wall = RibWall(layers['skeleton_axial'])
    skin_v, skin_f = geo.dec(layers[SKIN])
    skin_v, skin_f = split_torso_skin(skin_v, skin_f, wall)
    skin_v = skin_v.astype('float32').astype(float)
    fitted_skin, skin_motion = wall.transform(skin_v)
    affected = skin_f[np.any(skin_motion[skin_f] > .001, axis=1)]
    fitted_skin, prior_pairs, final_pairs, additional = prevent_new_skin_contacts(skin_v, fitted_skin, affected)
    old = wrapped_scene(skin_v, skin_f)
    new = wrapped_scene(fitted_skin, skin_f)
    old_edges = mesh_edges(affected)
    stats = dict(skin=wall.clearance(skin_v, fitted_skin), surfaces=[], protected_bone_crossings={},
                 skin_self_pairs_before_after=[prior_pairs, final_pairs], added_skin_self_pairs=additional, skin_repairs=[])
    # Apply the same map to soft structures in the swept wall to preserve their nesting.
    for key, layer in list(layers.items()):
        if layer['group'] not in ('muscle', 'nerve', 'vessel'):
            continue
        vertices, faces = geo.dec(layer)
        fitted, motion = wall.transform(vertices)
        if motion.max() < .01:
            continue
        if layer['group'] == 'muscle':
            fitted = protect_muscle_at_ribs(wall, vertices, fitted, faces, motion)
        active_face_ids = np.flatnonzero(np.any(motion[faces] > .001, axis=1))
        selected = faces[active_face_ids]
        active, remap = np.unique(selected, return_inverse=True)
        mesh = remap.reshape(-1, 3)
        edges = mesh_edges(mesh)
        before = skinfit.crossing_faces(old, skin_v, old_edges, vertices[active], mesh, edges)
        after = skinfit.crossing_faces(new, fitted_skin, old_edges, fitted[active], mesh, edges)
        layers[key] = encode(layer, fitted)
        if (after & ~before).any() and layer['group'] in ('muscle', 'nerve'):
            warped = layers[key]
            repaired, repair = enforce_skin(warped, new, new.vertices, old_edges)
            if repair and layer.get('parts'):
                repair_faces = active_face_ids[after & ~before]
                part_ends = [p['f1'] for p in warped['parts']]
                repair_indices = set(np.searchsorted(part_ends, repair_faces, side='right'))
                warped_parts = existing_parts(warped, lambda p: True)
                repaired_parts = existing_parts(repaired, lambda p: True)
                repaired = pack(warped, [repaired_parts[i] if i in repair_indices else p for i, p in enumerate(warped_parts)])
            layers[key] = repaired
            if repair:
                stats['skin_repairs'].append(repair)
            v_final, f_final = geo.dec(layers[key])
            active_faces = f_final[np.any(wall.motion(v_final)[f_final] > .001, axis=1)]
            after = skinfit.crossing_faces(new, fitted_skin, old_edges, v_final, active_faces, mesh_edges(active_faces))
        stats['surfaces'].append(dict(layer=key, moved=int((motion > .01).sum()), max_move_mm=round(float(motion.max()), 3),
                                      **wall.clearance(vertices, fitted), skin_crossings_before_after=[int(before.sum()), int(after.sum())]))
    bone_v, bone_f = wall.bones
    bone_edges = mesh_edges(bone_f)
    for tag, scene, surface in [('before', old, skin_v), ('after', new, fitted_skin)]:
        crossings = skinfit.crossing_faces(scene, surface, old_edges, bone_v, bone_f, bone_edges)
        stats['protected_bone_crossings'][tag] = int(crossings.sum())
    layers[SKIN] = encode(layers[SKIN], fitted_skin, skin_f)
    key = 'muscle_shoulder_posterior'
    layers[key], stats['latissimus_final_rib_clearance'] = finish_latissimus_rib_contacts(layers[key], wall, new)
    print(stats, flush=True)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    html, match, data = geo.load_html()
    path = geo.HTML.relative_to(geo.REPO).as_posix()
    source = subprocess.check_output(['git', 'show', f'{BASELINE}:{path}'], cwd=geo.REPO)
    baseline = json.loads(re.search(rb'<script id="atlas-data" type="application/json">(.*?)</script>', source, re.S)[1])
    layers = {layer['id']: layer for layer in baseline['layers']}
    layers[SKIN], hand_report = trim_hands(layers[SKIN], layers)
    target = 'muscle_shoulder_posterior'
    layers[target], origin_report = fit_latissimus_origin(layers[target], layers['skeleton_axial'], layers[SKIN])
    print(origin_report, flush=True)
    torso_report = torso_fit(layers)
    report = dict(baseline=BASELINE, finger_skin=hand_report, thoracic_wall=torso_report, latissimus_origin=origin_report)
    if args.write:
        data['layers'] = list(layers.values())
        body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        skinfit.save(geo.HTML, html[:match.start(2)] + body + html[match.end(2):])
        skinfit.save(REPORT, json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
