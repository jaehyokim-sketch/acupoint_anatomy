"""Add missing posterior muscle surfaces to the volume atlas."""

import argparse
import json
from pathlib import Path

import numpy as np
import trimesh

import build_fma_3d_atlas as builder
import build_full_body_muscles as muscles
from refine_atlas_anatomical_fit import enforce_skin
from refine_atlas_finger_skin_rib_wall import RibWall, wrapped_scene
from refine_atlas_hand_latissimus import geo, mesh_edges, penetration, skinfit, weld


LAYER = 'muscle_posterior_supplement'
REPORT = geo.REPO / 'data/fma_3d_custom/posterior_muscle_supplement_report.json'
MUSCLES = (
    ('FJ1553', '목뒤가로사이근', 'posterior cervical intertransversarii', (71443, 71443), 'neck'),
    ('FJ1462', '짧은갈비올림근', 'levatores costarum breves', (74077, 74078), 'back'),
    ('FJ1463', '긴갈비올림근', 'levatores costarum longi', (74075, 74076), 'back'),
    ('FJ1550', '허리가시사이근', 'interspinales lumborum', (71307, 71307), 'back'),
    ('FJ1395', '넙다리두갈래근 긴갈래', 'long head of biceps femoris', (45888, 45889), 'thigh'),
    ('FJ1444', '넙다리두갈래근 짧은갈래', 'short head of biceps femoris', (45891, 45892), 'thigh'),
)


def added_surfaces(index, axial):
    pose = builder.get_right_leg_kinematics(muscles.smplx_skin.bp3d_joints())
    wall = RibWall(axial)
    parts = []
    for stem, korean, english, identifiers, region in MUSCLES:
        for side, suffix, fid in zip(('R', 'L'), ('', 'M'), identifiers):
            element = stem + suffix
            if element not in index[str(fid)]['isa']:
                raise ValueError(f'FMA:{fid} does not contain {element}')
            file = muscles.mesh3d.BP3D_DIR / 'isa_BP3D_4.0_obj_99' / f'{element}.obj'
            mesh = trimesh.load(file, force='mesh', process=False)
            mesh.remove_unreferenced_vertices()
            spacing = float(np.clip(np.linalg.norm(mesh.extents) / 135., .40, 1.8))
            vertices, faces = builder.decimate_trimesh(mesh, spacing)
            clean = weld(trimesh.Trimesh(vertices, faces, process=False))
            clean.update_faces(clean.unique_faces())
            clean.remove_unreferenced_vertices()
            vertices = np.asarray(clean.vertices)
            if region == 'thigh':
                vertices = builder.pose_right_leg_soft(vertices, pose)
            vertices = geo.bp2view(vertices)
            if region == 'back':
                vertices, _ = wall.transform(vertices)
            meta = dict(id=element, ko=korean, en=english, side=side, fma=f'FMA:{fid}',
                        src='BodyParts3D 4.0', elements=[element], region=region)
            parts.append((meta, [(vertices, clean.faces)]))
    return parts


def gluteus_medius_regions(layer):
    """Expose the anterior/posterior bundles without duplicating their outer surface."""
    parts = []
    for meta, pieces in muscles.existing_parts(layer, lambda p: True):
        if meta['en'] != 'gluteus medius':
            parts.append((meta, pieces))
            continue
        vertices, faces = pieces[0]
        source = trimesh.Trimesh(vertices, faces, process=False)
        y, z = vertices[:, 1:].T
        low, high = y.min(), y.max()
        tendon = y < low + .20 * (high - low)
        origin = y > low + .62 * (high - low)
        distal = np.array([0., np.median(y[tendon]), np.median(z[tendon])])
        slope = (np.quantile(z[origin], .42) - distal[2]) / (np.median(y[origin]) - distal[1])
        normal = np.array([0., -slope, 1.])
        total = 0.
        for side, ko, en in ((1., '앞', 'anterior'), (-1., '뒤', 'posterior')):
            portion = weld(source.slice_plane(distal, normal * side))
            total += portion.area
            detail = {**meta, 'ko': f'중간볼기근 {ko}섬유부', 'en': f'gluteus medius, {en} fiber region',
                      'src': meta['src'] + ' · 근섬유 영역 경계 근사', 'region': 'gluteal'}
            parts.append((detail, [(portion.vertices, portion.faces)]))
        if abs(total - source.area) > .01 * source.area:
            raise ValueError('The gluteus medius partition lost part of the skin-facing surface')
    return muscles.pack(layer, parts)


def build(data, index):
    layers = {layer['id']: layer for layer in data['layers']}
    parts = added_surfaces(index, layers['skeleton_axial'])
    supplement = muscles.extra_layer(LAYER, '후면 보강 근육 (목·등·넙다리)', '#a8514e', parts, .84)
    sv, sf = geo.dec(layers['skin_bmi20'])
    scene = wrapped_scene(sv, sf)
    edges = mesh_edges(scene.faces)
    supplement, repair = enforce_skin(supplement, scene, scene.vertices, edges)
    v, f = geo.dec(supplement)
    crossings = skinfit.crossing_faces(scene, scene.vertices, edges, v, f, mesh_edges(f))
    audit = penetration(scene, v[np.unique(f)])
    if crossings.any() or audit['outside']:
        raise ValueError(f'Posterior muscles intersect the skin: {audit}, {int(crossings.sum())} faces')
    if any(p['en'] == 'gluteus medius' for p in layers['muscle_lower']['parts']):
        layers['muscle_lower'] = gluteus_medius_regions(layers['muscle_lower'])
    layers[LAYER] = supplement
    data['layers'] = list(layers.values())
    gluteal = [p for p in layers['muscle_lower']['parts'] if p.get('region') == 'gluteal']
    return dict(added=[dict(name=p['en'], side=p['side'], fma=p['fma'], faces=p['f1']-p['f0']) for p in supplement['parts']],
                gluteal_sections=[dict(name=p['en'], side=p['side'], fma=p['fma'], faces=p['f1']-p['f0']) for p in gluteal],
                supplemental_vertices_inside_skin=audit, skin_crossing_faces=int(crossings.sum()), fitting=repair)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bp3d-index', type=Path, required=True)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    index = json.loads(args.bp3d_index.read_text(encoding='utf-8'))['concepts']
    muscles.mesh3d.SHARE_BP3D = args.bp3d_index.parent
    html, match, data = geo.load_html()
    report = build(data, index)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if args.write:
        body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        skinfit.save(geo.HTML, html[:match.start(2)] + body + html[match.end(2):])
        skinfit.save(REPORT, json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
