"""Trace selectable muscle faces back to the original BP3D OBJ elements."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import tempfile

import numpy as np
from openpyxl import load_workbook
from scipy.spatial import cKDTree
import trimesh

import build_fma_3d_atlas as atlas
from build_head_neck_muscles import MOVED_22594, els_of
import mesh3d
import refine_atlas_nerve_bone_clearance as geometry
import smplx_skin


SOURCES = {
    'muscle_trunk': ((9619, 9620, 19086, 22594), 7.5),
    'muscle_upper': ((9621,), 6.5),
    'muscle_lower': ((9622,), 7.5),
}
MATCH_TOLERANCE_MM = 0.002


def source_meshes(index, groups):
    elements = {}
    shoulder = json.loads((geometry.REPO / 'data/fma_3d_custom/shoulder_fma_muscle_specs.json').read_text(encoding='utf-8'))
    excluded = set(MOVED_22594) | set(shoulder['moved_elements']['from_muscle_trunk_22594'])
    for fid in groups:
        folder, names = els_of(index, fid)
        for name in names:
            if fid != 22594 or name not in excluded:
                path = folder / f'{name}.obj'
                if path.is_file():
                    elements.setdefault(path, trimesh.load(path, force='mesh', process=False))
    return elements


def voxel_keys(vertices, origin, size):
    return np.floor((vertices - origin) / size).astype(np.int64)


def face_sources(meshes, voxel_size, layer_id, vertices, faces):
    merged = trimesh.util.concatenate(list(meshes.values()))
    reference, _ = atlas.decimate_trimesh(merged, voxel_size)
    origin = merged.vertices.min(axis=0) - voxel_size / 2
    voxels = voxel_keys(reference, origin, voxel_size)
    if layer_id == 'muscle_upper':
        reference = atlas.abduct_arm_vertices(
            reference.astype(np.float64), smplx_skin.bp3d_joints(), atlas.ABDUCT_DEG,
            smooth_trunk=True, bone_trees=atlas.build_bone_region_trees(),
        )
    elif layer_id == 'muscle_lower':
        reference = atlas.pose_right_leg_soft(
            reference, atlas.get_right_leg_kinematics(smplx_skin.bp3d_joints()),
        )
    reference_tree = cKDTree(geometry.bp2view(reference))
    distance, nearest = reference_tree.query(vertices)
    if layer_id == 'muscle_upper' and not (distance <= MATCH_TOLERANCE_MM).any():
        # The shoulder update once encoded the already converted upper-arm coordinates again.
        restored = geometry.view2bp(vertices)
        restored_distance, restored_nearest = reference_tree.query(restored)
        if (restored_distance <= MATCH_TOLERANCE_MM).all():
            print(f'{layer_id}: reversed the duplicated viewer transform')
            vertices, distance, nearest = restored, restored_distance, restored_nearest
    voxel_ids = {tuple(voxel): i for i, voxel in enumerate(voxels)}
    display_ids = np.array([voxel_ids[tuple(voxel)] for voxel in voxels[nearest]])
    owners = {}
    for number, mesh in enumerate(meshes.values()):
        ids = np.array([voxel_ids.get(tuple(key), -1) for key in voxel_keys(mesh.vertices, origin, voxel_size)])
        keys = np.sort(ids[mesh.faces], axis=1)
        valid = (keys[:, 0] >= 0) & (keys[:, 0] != keys[:, 1]) & (keys[:, 1] != keys[:, 2])
        for key in map(tuple, np.unique(keys[valid], axis=0)):
            previous = owners.setdefault(key, number)
            if previous != number:
                owners[key] = -1
    result = np.array([owners.get(tuple(key), -1) for key in np.sort(display_ids[faces], axis=1)])
    matched = distance <= MATCH_TOLERANCE_MM
    result[~matched[faces].all(axis=1)] = -1
    return vertices, result, int(matched.sum())


def korean_names():
    workbook = load_workbook(geometry.REPO / 'data/근육 명칭.xlsx', read_only=True)
    try:
        return {en.strip().casefold(): ko.strip() for _, ko, en in workbook.active.values
                if isinstance(ko, str) and isinstance(en, str)}
    finally:
        workbook.close()


def element_labels(index, translations):
    labels = defaultdict(list)
    for fid, entry in index.items():
        side, separator, base = entry['name'].partition(' ')
        side = {'right': 'R', 'left': 'L'}.get(side)
        base = base if side and separator else entry['name']
        english = base.removesuffix(' muscle')
        korean = translations.get(base.casefold(), translations.get(english.casefold(), ''))
        for tree in ('isa', 'partof'):
            for element in entry[tree]:
                labels[(tree, element)].append((len(entry[tree]), fid, dict(
                    ko=korean, en=english, side=side or '', fma=f'FMA:{fid}',
                    src='BodyParts3D 4.0 · 원본 OBJ 면 추적',
                )))
    return labels


def split_layer(layer, meshes, labels, voxel_size):
    vertices, faces = geometry.dec(layer)
    corrected, owners, matched = face_sources(meshes, voxel_size, layer['id'], vertices, faces)
    order, parts = [], []
    muscle_faces = {}
    for number, path in enumerate(meshes):
        selected = np.flatnonzero(owners == number)
        if not len(selected):
            continue
        tree = path.parent.name.split('_', 1)[0]
        candidates = sorted(labels[(tree, path.stem)], key=lambda item: item[0])
        # Individual or bilateral concepts identify a muscle. Broad aggregate concepts do not.
        if not candidates or candidates[0][0] > 2 or (
            len(candidates) > 1 and candidates[0][0] == candidates[1][0]
        ):
            owners[selected] = -1
            continue
        part = candidates[0][2]
        if not part['side'] and candidates[0][0] == 2:
            part = {**part, 'side': 'L' if path.stem.endswith('M') else 'R'}
        key = (part['fma'], part['side'])
        _, elements = muscle_faces.setdefault(key, (part, []))
        elements.append(selected)
    for part, elements in muscle_faces.values():
        append_part(parts, order, part, np.concatenate(elements))
    unmatched = np.flatnonzero(owners < 0)
    if not parts:
        raise ValueError(f'{layer["id"]}: no named source elements match the displayed faces')
    if len(unmatched):
        append_part(parts, order, dict(ko='개별 근육 미분류', en='Unclassified muscle faces', side='',
                                      fma='', src='BodyParts3D 4.0 · 통합 메쉬'), unmatched)
    indices = np.concatenate(order)
    if not np.array_equal(np.sort(indices), np.arange(len(faces))):
        raise ValueError(f'{layer["id"]}: parts do not partition the displayed faces')
    print(f'{layer["id"]}: {len(parts) - bool(len(unmatched))} named parts, '
          f'{len(unmatched):,}/{len(faces):,} unclassified faces, {matched:,}/{len(vertices):,} matched vertices')
    return {**layer, 'pos': geometry.b64(corrected, '<f4'),
            'idx': geometry.b64(faces[indices], '<u4'), 'parts': parts}


def append_part(parts, order, part, selected):
    start = parts[-1]['f1'] if parts else 0
    parts.append({**part, 'f0': start, 'f1': start + len(selected)})
    order.append(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bp3d-index', type=Path, help='Path to the existing bp3d_fma_index.json')
    parser.add_argument('--write', action='store_true', help='Write to the atlas after verification')
    args = parser.parse_args()
    if args.bp3d_index:
        if args.bp3d_index.name != 'bp3d_fma_index.json' or not args.bp3d_index.is_file():
            parser.error('--bp3d-index must name an existing bp3d_fma_index.json')
        mesh3d.SHARE_BP3D = args.bp3d_index.parent
    index = mesh3d._bp3d_index()
    labels = element_labels(index, korean_names())
    html, match, data = geometry.load_html()
    found = set()
    for i, layer in enumerate(data['layers']):
        layer_id = layer['id']
        if layer_id in SOURCES:
            groups, voxel = SOURCES[layer_id]
            data['layers'][i] = split_layer(layer, source_meshes(index, groups), labels, voxel)
            found.add(layer_id)
    if found != set(SOURCES):
        raise ValueError('Expected all three integrated muscle layers')
    if args.write:
        payload = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        if payload == match.group(2):
            return
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='', dir=geometry.HTML.parent,
                                         delete=False) as output:
            output.write(html[:match.start(2)] + payload + html[match.end(2):])
        pending = Path(output.name)
        try:
            pending.replace(geometry.HTML)
        finally:
            pending.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
