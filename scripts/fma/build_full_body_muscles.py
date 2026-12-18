"""Build independently selectable whole-body muscle surfaces for the existing atlas."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import tempfile

import numpy as np
from scipy.spatial import cKDTree
import trimesh

import build_fma_3d_atlas as atlas
import build_shoulder_fma_muscles as shoulder
import label_atlas_muscle_parts as labels
import mesh3d
import refine_atlas_nerve_bone_clearance as geo
import smplx_skin


DATA = geo.REPO / 'data/fma_3d_custom'
ECORCHE_HASH = '9744d3dffced835961104447d23a781ad469588289ce322d84d000e0d498326c'
ECORCHE_SOURCE = 'Z-Anatomy · Charleeh/ecorche · CC BY-SA 4.0'
EXTERNAL = {
    'latissimus dorsi': ('넓은등근', 13357),
    'rectus abdominis': ('배곧은근', 9628),
    'internal oblique': ('배속빗근', 13891),
    'transversus abdominis': ('배가로근', 15570),
    'quadratus lumborum': ('허리네모근', 15569),
    'multifidus cervicis': ('목뭇갈래근', None),
    'multifidus thoracis': ('등뭇갈래근', None),
    'multifidus lumborum': ('허리뭇갈래근', None),
}
ANCHORS = {
    'Right scapula': 13395, 'Left scapula': 13396,
    'Right hip bone': 16586, 'Left hip bone': 16587,
    'First lumbar vertebra': 13072, 'Left humerus': 23131,
}
NAMED = {
    21930: '바깥항문조임근', 45854: '두덩꼬리근', 45855: '두덩꼬리근',
    45856: '두덩곧창자근', 45857: '두덩곧창자근', 45858: '엉덩꼬리근', 45859: '엉덩꼬리근',
    46284: '긴목근 위빗부분', 46286: '긴목근 중간수직부분', 46288: '긴목근 아래빗부분',
    46604: '모뿔후두덮개근', 46605: '모뿔후두덮개근',
    46611: '반지방패근 곧은부분', 46612: '반지방패근 곧은부분',
    46613: '반지방패근 빗부분', 46614: '반지방패근 빗부분',
    38928: '넙다리곧은근', 38929: '넙다리곧은근', 38930: '가쪽넓은근', 38931: '가쪽넓은근',
    38932: '안쪽넓은근', 38933: '안쪽넓은근', 38934: '중간넓은근', 38935: '중간넓은근',
}
LONGUS_COLLI = {46284: 46280, 46286: 46282, 46288: 46281}


def read_specs(stem):
    return json.loads((DATA / f'{stem}.json').read_text(encoding='utf-8'))


def source_elements(specs):
    return {element for part in specs['parts']
            for elements in (part.get('elements') or {}).values() for element in elements}


def concept_elements(index, categories):
    return {element for fid in categories for element in index[str(fid)]['isa']}


def glb_mesh(scene, name):
    transform, mesh_key = scene.graph[name]
    mesh = scene.geometry[mesh_key].copy()
    mesh.apply_transform(transform)
    # Invert the glTF Y-up axes. Source coordinates are metres.
    mesh.vertices = np.asarray(mesh.vertices)[:, [0, 2, 1]] * [1000, -1000, 1000]
    return mesh


def external_sources(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != ECORCHE_HASH:
        raise ValueError('Use the pinned, uncompressed ecorche.glb listed in the atlas guide')
    scene = trimesh.load(path, force='scene', process=False)
    anchors = []
    for name, fid in ANCHORS.items():
        original, _ = mesh3d.load_mesh(fid)
        if original is None:
            raise ValueError(f'Missing BP3D registration anchor {fid}')
        external = glb_mesh(scene, name)
        anchors.append((external.vertices, original.vertices))
    offset = np.median([target.mean(axis=0) - source.mean(axis=0) for source, target in anchors], axis=0)
    pairs = [(source, cKDTree(target)) for source, target in anchors]
    for _ in range(12):
        offsets = []
        for source, tree in pairs:
            distance, nearest = tree.query(source + offset)
            close = distance <= np.quantile(distance, 0.65)
            offsets.append(tree.data[nearest[close]] - source[close])
        offset = np.median(np.vstack(offsets), axis=0)
    errors = [float(np.percentile(tree.query(source + offset)[0], 95)) for source, tree in pairs]
    print(f'Ecorche registration offset {offset.round(3).tolist()} mm, anchor p95 {np.round(errors, 3).tolist()} mm')
    if max(errors) > 2:
        raise ValueError('Ecorche bone registration exceeds 2 mm at an anchor')
    meshes = {}
    for name, (ko, fid) in EXTERNAL.items():
        for side in ('right', 'left'):
            mesh = glb_mesh(scene, f'{side.title()} {name}')
            mesh.apply_translation(offset)
            meshes[side, name] = (mesh, dict(ko=ko, en=name, side=side[0].upper(),
                                             fma=f'FMA:{fid}' if fid else '', src=ECORCHE_SOURCE))
    return meshes


def bp3d_parts(index, translations, elements, pose):
    candidate_lists = defaultdict(list)
    for fid, entry in index.items():
        for element in entry['isa']:
            if element in elements:
                candidate_lists[element].append((len(entry['isa']), int(fid), entry['name']))
    groups = {}
    for element in sorted(elements):
        candidates = candidate_lists[element]
        if element in index['21930']['isa']:
            _, fid, name = (4, 21930, index['21930']['name'])
        else:
            _, fid, name = min(candidates, key=lambda item: (item[0], not bool(re.search(r'\b(left|right)\b', item[2])), item[1]))
        path = mesh3d.BP3D_DIR / 'isa_BP3D_4.0_obj_99' / f'{element}.obj'
        mesh = trimesh.load(path, force='mesh', process=False)
        side_match = re.search(r'\b(left|right)\b', name)
        side = side_match[1][0].upper() if side_match else ''
        if not side and fid != 21930 and f'{element.removesuffix("M")}M' in elements:
            side = 'L' if element.endswith('M') else 'R'
        english = ' '.join(re.sub(r'\b(left|right)\b', '', name).split()).removesuffix(' muscle')
        ko = NAMED.get(fid) or translations.get(english.casefold(), '')
        part = dict(ko=ko, en=english, side=side, fma=f'FMA:{fid}', src='BodyParts3D 4.0', elements=[])
        meta, pieces = groups.setdefault((fid, side), (part, []))
        meta['elements'].append(element)
        pieces.append(compact(mesh, pose, simplify=True))
    return [(meta, pieces) for meta, pieces in groups.values()]


def compact(mesh, pose=None, simplify=False):
    if simplify:
        voxel_mm = float(np.clip(np.linalg.norm(mesh.extents) / 65, 0.8, 3.0))
        v, f = atlas.decimate_trimesh(mesh, voxel_mm)
    else:
        v, f = mesh.vertices, mesh.faces
    clean = trimesh.Trimesh(vertices=v, faces=f, process=False)
    clean.update_faces(clean.nondegenerate_faces() & clean.unique_faces())
    clean.remove_unreferenced_vertices()
    f = np.asarray(clean.faces)
    vertices = np.asarray(clean.vertices, dtype=float)
    if pose is not None:
        vertices = pose(vertices, f)
    return geo.bp2view(vertices), f


def existing_parts(layer, keep):
    vertices, faces = geo.dec(layer)
    result = []
    for part in layer['parts']:
        if keep(part):
            source_faces = faces[part['f0']:part['f1']]
            used, idx = np.unique(source_faces, return_inverse=True)
            result.append((part, [(vertices[used], idx.reshape(-1, 3))]))
    return result


def mirror_longus_colli(parts):
    reflected = []
    for part, pieces in parts:
        fid = int(part['fma'].split(':')[1])
        if fid not in LONGUS_COLLI:
            continue
        mirrored = []
        for vertices, faces in pieces:
            bp = geo.view2bp(vertices)
            bp[:, 0] *= -1
            mirrored.append((geo.bp2view(bp), faces[:, [0, 2, 1]]))
        reflected.append(({**part, 'side': 'R', 'fma': f'FMA:{LONGUS_COLLI[fid]}',
                           'src': '절차 생성 · BodyParts3D 왼쪽 긴목근을 정중면에서 반사', 'elements': []}, mirrored))
    return parts + reflected


def pack(layer, parts):
    vertices, faces, metadata = [], [], []
    vertex_offset = face_offset = 0
    for part, pieces in parts:
        start = face_offset
        vertex_start = vertex_offset
        for v, f in pieces:
            if not len(v) or not len(f) or not np.isfinite(v).all() or f.min() < 0 or f.max() >= len(v):
                raise ValueError(f'Invalid mesh for {part["en"]}')
            vertices.append(v)
            faces.append(f + vertex_offset)
            vertex_offset += len(v)
            face_offset += len(f)
        metadata.append({**part, 'f0': start, 'f1': face_offset, 'v0': vertex_start, 'v1': vertex_offset})
    print(f'{layer["id"]}: {len(metadata)} parts, {vertex_offset:,} vertices, {face_offset:,} faces')
    return {**layer, 'pos': geo.b64(np.vstack(vertices), '<f4'),
            'idx': geo.b64(np.vstack(faces), '<u4'), 'parts': metadata}


def extra_layer(layer_id, label, color, parts, opacity):
    return pack(dict(id=layer_id, group='muscle', label=label, fma='', color=color,
                     opacity=opacity, visible=True), parts)


def build(data, index, ecorche):
    head = read_specs('head_neck_muscle_specs')
    shoulders = read_specs('shoulder_fma_muscle_specs')
    translations = labels.korean_names()
    covered_head = source_elements(head)
    covered_shoulder = source_elements(shoulders)
    covered_arms = {f'FJ{number}{suffix}' for number in (1512, 1478, 1480, 1477, 1479, 1474, 1516, 1473, 1518)
                    for suffix in ('', 'M')}
    trunk = concept_elements(index, (9619, 9620, 19086, 22594)) - covered_head - covered_shoulder
    arms = concept_elements(index, (9621,)) - covered_head - covered_shoulder - covered_arms
    legs = concept_elements(index, (9622, 22429))
    pelvic = concept_elements(index, (21930, 19089))
    neck = concept_elements(index, (46279, 46601, 46608)) - covered_head
    represented = trunk | arms | legs | pelvic | neck | covered_head | covered_shoulder | covered_arms
    expected = concept_elements(index, (5022, 10474))
    if expected - represented:
        raise ValueError(f'Missing BP3D muscle elements: {sorted(expected - represented)}')
    print(f'BP3D muscle organ/zone coverage: {len(expected & represented)}/{len(expected)} source elements')

    models = external_sources(ecorche)
    context = shoulder.load_ctx()
    joints = smplx_skin.bp3d_joints()
    leg_kinematics = atlas.get_right_leg_kinematics(joints)
    bone_trees = atlas.build_bone_region_trees()
    def pose_arm(v, f):
        return atlas.abduct_arm_vertices(v, joints, smooth_trunk=True, bone_trees=bone_trees)
    def pose_leg(v, f):
        return atlas.pose_right_leg_soft(v, leg_kinematics)

    latissimus, superficial, deep = [], [], []
    for (side, name), (mesh, part) in models.items():
        if name == 'latissimus dorsi':
            v, f = compact(mesh)
            bp = geo.view2bp(v)
            side_code = side[0].upper()
            moved, info = shoulder.articulate(context, bp, f, side_code, 'fiber')
            attachment = (info['dB'] <= 3) & (info['w'] >= 0.98)
            if not attachment.any():
                raise ValueError(f'No posed humeral attachment samples for the {side} latissimus dorsi')
            bone = context.S_hum_disp[side_code]
            before = np.median(bone.dist(bp[attachment]))
            after = np.median(bone.dist(moved[attachment]))
            print(f'{side} latissimus dorsi: {len(v):,} vertices, humeral attachment p50 {before:.2f} → {after:.2f} mm')
            part['src'] += ' · 어깨벌림 28° 기시·정지 가중 회전'
            latissimus.append((part, [(geo.bp2view(moved), f)]))
        elif name == 'rectus abdominis':
            superficial.append((part, [compact(mesh)]))
        else:
            deep.append((part, [compact(mesh)]))

    base = {layer['id']: layer for layer in data['layers']}
    for layer_id, elements, pose in (('muscle_trunk', trunk, None), ('muscle_upper', arms, pose_arm),
                                     ('muscle_lower', legs, pose_leg)):
        parts = bp3d_parts(index, translations, elements, pose)
        if layer_id == 'muscle_trunk':
            parts += superficial
        base[layer_id] = pack(base[layer_id], parts)
    posterior = base['muscle_shoulder_posterior']
    base[posterior['id']] = pack(posterior, existing_parts(posterior, lambda part: part['fma'] != 'FMA:13357') + latissimus)
    base['muscle_trunk_deep'] = extra_layer('muscle_trunk_deep', '심부 몸통 근육', '#a44944', deep, 0.68)
    base['muscle_pelvic_floor'] = extra_layer('muscle_pelvic_floor', '골반바닥·샅 근육', '#b65555',
                                             bp3d_parts(index, translations, pelvic, None), 0.72)
    base['muscle_neck_deep'] = extra_layer('muscle_neck_deep', '긴목근·후두 심부 근육', '#a5534c',
                                          mirror_longus_colli(bp3d_parts(index, translations, neck, None)), 0.72)
    data['layers'] = list(base.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bp3d-index', required=True, type=Path)
    parser.add_argument('--ecorche', required=True, type=Path)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    if args.bp3d_index.name != 'bp3d_fma_index.json' or not args.bp3d_index.is_file():
        parser.error('--bp3d-index must point to the existing bp3d_fma_index.json')
    mesh3d.SHARE_BP3D = args.bp3d_index.parent
    html, match, data = geo.load_html()
    build(data, mesh3d._bp3d_index(), args.ecorche)
    payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    if args.write and payload != match.group(2):
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='', dir=geo.HTML.parent,
                                         delete=False) as file:
            file.write(html[:match.start(2)] + payload + html[match.end(2):])
        path = Path(file.name)
        try:
            path.replace(geo.HTML)
        finally:
            path.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
