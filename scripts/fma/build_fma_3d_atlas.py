#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_fma_3d_atlas.py — BMI 25 남성 SMPL-X 체형 피부 + BodyParts3D 4.0(FMA) 전신 해부 계층 +
acupoint-handbook.html 14경맥 361경혈 통합 3D 인터랙티브 아틀라스 HTML 생성기.

출력:
  C:\\workspace\\acupoint_anatomy\\tools\\fma-3d-acupoint-atlas-bmi25.html

특징:
  1. 체형 모델: SMPL-X 남성 BMI 24(23.91) · BMI 30(29.87) 정합 메쉬의 선형 보간(t=0.1829)으로
     정확한 BMI 25.00(신장 1.722m, 체중 ~74.1kg) 남성 피부 메쉬를 BodyParts3D 4.0 관절 좌표계에 정렬.
  2. 해부 계층: BodyParts3D 4.0(FMA) 골격·근육·동맥·정맥·신경·주요 내장(뇌·심장·폐·간·위·신장·비장·장·횡격막·기관)을
     Open3D 보셀 클러스터링으로 경량화하여 단일 HTML 내 base64 바이너리로 내장.
  3. 361경혈 3D 정위:
     - Tier A (33혈): acupoint_locate.py 골도분촌 뼈 기준점 정위 → BMI 25 피부 투영
     - Tier B (328혈): acupoint_fma_mapping.json FMA 해부구조 중심점 → 경맥 해부면 방향 기반 BMI 25 피부 투영 + 경맥 순차 보간
  4. 핸드북 연계: acupoint-handbook.html의 POINTS_DATA(취혈·해부·문헌별 자침깊이·황룡상 고증·KCD 적응증·이명경보) 완전 내장.
  5. 오프라인 독립 실행: 로컬 캐시된 Three.js r160 + OrbitControls를 data URI로 포함.
"""
from __future__ import annotations

import base64
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import open3d as o3d
import trimesh
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import acupoint_locate as AL  # noqa: E402
import fma_common  # noqa: E402
import mesh3d as M  # noqa: E402
from mesh3d_viewer import _lib, to_view  # noqa: E402

REPO_ROOT = Path(r"C:\workspace\acupoint_anatomy")
HANDBOOK_HTML = REPO_ROOT / "tools" / "acupoint-handbook.html"
FMA_MAP_JSON = REPO_ROOT / "data" / "acupoint_fma_mapping.json"
DEPTH_JSON = REPO_ROOT / "data" / "자입깊이_문헌평균_추정.json"
OUT_HTML = REPO_ROOT / "tools" / "fma-3d-acupoint-atlas-bmi25.html"

SMPLX_DIR = fma_common.data_dir() / "smplx_bodies"
ABDUCT_DEG = 28.0       # 어깨벌림 각도 (도)
R_HIP_FLEX_DEG = 20.0   # 우측 고관절 굴곡 (° · 전방 -Y)
R_HIP_ABD_DEG = 20.0    # 우측 고관절 외전 (° · 가쪽 -X)
R_KNEE_FLEX_DEG = 20.0  # 우측 슬관절 굴곡 (° · 대퇴 기준 후방 +Y)


def get_right_leg_kinematics(bpj: dict) -> dict:
    """우측 고관절 굴곡 20° + 가쪽 외전 20°, 우측 슬관절 굴곡 20° 강체 운동학 행렬 및 관절 중심 산출."""
    from scipy.spatial.transform import Rotation as SciRot
    def _rx(d):
        r = np.radians(d); c, s = np.cos(r), np.sin(r)
        return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=np.float64)
    def _ry(d):
        r = np.radians(d); c, s = np.cos(r), np.sin(r)
        return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float64)
    hip_r = np.asarray(bpj[("hip", "right")], dtype=np.float64)
    knee_r = np.asarray(bpj[("knee", "right")], dtype=np.float64)
    ankle_r = np.asarray(bpj[("ankle", "right")], dtype=np.float64)
    R_hip = _ry(+R_HIP_ABD_DEG) @ _rx(-R_HIP_FLEX_DEG)
    R_shank = R_hip @ _rx(+R_KNEE_FLEX_DEG)
    knee_r_posed = hip_r + R_hip @ (knee_r - hip_r)
    ankle_r_posed = knee_r_posed + R_shank @ (ankle_r - knee_r)
    return {
        "hip_r": hip_r, "knee_r": knee_r, "ankle_r": ankle_r,
        "R_hip": R_hip, "R_shank": R_shank,
        "knee_r_posed": knee_r_posed, "ankle_r_posed": ankle_r_posed,
        "rotvec_hip": SciRot.from_matrix(R_hip).as_rotvec(),
        "rotvec_knee_world": (R_hip @ np.array([1.0, 0.0, 0.0])) * np.radians(+R_KNEE_FLEX_DEG),
    }


def _rot_rodrigues_weighted(pts: np.ndarray, pivot: np.ndarray, rotvec: np.ndarray, w: np.ndarray) -> np.ndarray:
    """직교 Rodrigues 회전(부피 보존)을 정점별 가중치 w로 적용."""
    th = float(np.linalg.norm(rotvec))
    if th < 1e-8 or len(pts) == 0:
        return pts.copy()
    k = rotvec / th
    ang = (w * th)[:, None]
    p = pts - pivot
    c, s = np.cos(ang), np.sin(ang)
    return pivot + p * c + np.cross(k, p) * s + k[None, :] * ((p @ k)[:, None]) * (1.0 - c)


def pose_right_leg_soft(verts: np.ndarray, kin: dict) -> np.ndarray:
    """우측 하지 근육·동맥·정맥·신경용 이중 구간(고관절+슬관절) 직교 C¹ 연속 변형 (상지 손가락 제외 & 순수 Z-램프)."""
    v = np.asarray(verts, dtype=np.float64).copy()
    cand = (v[:, 0] < -12.0) & (v[:, 0] > -260.0) & (v[:, 2] < 850.0)
    if not np.any(cand):
        return v
    vc = v[cand]
    u_hip = np.clip((840.0 - vc[:, 2]) / (840.0 - 760.0), 0.0, 1.0)
    w_hip = u_hip * u_hip * (3.0 - 2.0 * u_hip)
    u_kn = np.clip((420.0 - vc[:, 2]) / (420.0 - 320.0), 0.0, 1.0)
    w_knee = u_kn * u_kn * (3.0 - 2.0 * u_kn) * w_hip
    vc_hip = _rot_rodrigues_weighted(vc, kin["hip_r"], kin["rotvec_hip"], w_hip)
    v[cand] = _rot_rodrigues_weighted(vc_hip, kin["knee_r_posed"], kin["rotvec_knee_world"], w_knee)
    return v


_EYEBALL_SPHERES = None


def clear_eyeball_overlap(v_bp: np.ndarray, margin_mm: float = 1.6) -> np.ndarray:
    """안와 내 안구(FMA:12514/12515) 표면을 침투하는 눈동맥·안와주위 혈관 정점을 안구 밖(상내측 여유)으로 부드럽게 이격."""
    global _EYEBALL_SPHERES
    if _EYEBALL_SPHERES is None:
        import mesh3d as _M
        spheres = []
        for fid, side_fn in ((12514, lambda x: x < 0.0), (12515, lambda x: x > 0.0)):
            tm, _ = _M.load_mesh(fid)
            if tm is not None:
                ev = np.asarray(tm.vertices, dtype=np.float64)
                ev = ev[side_fn(ev[:, 0])]
                if len(ev):
                    c = ev.mean(axis=0)
                    r = float(np.linalg.norm(ev - c, axis=1).max())
                    spheres.append((c, r))
        _EYEBALL_SPHERES = spheres
    v = np.asarray(v_bp, dtype=np.float64).copy()
    roi = (v[:, 1] < -115.0) & (v[:, 2] > 1490.0) & (v[:, 2] < 1560.0)
    if not np.any(roi):
        return v
    idx_roi = np.where(roi)[0]
    pts = v[idx_roi]
    for c, rad in _EYEBALL_SPHERES:
        diff = pts - c
        dist = np.linalg.norm(diff, axis=1)
        tgt = rad + margin_mm
        hit = dist < tgt
        if np.any(hit):
            u = diff[hit] / (dist[hit, None] + 1e-9)
            u[:, 2] += 0.35
            u /= np.linalg.norm(u, axis=1, keepdims=True) + 1e-9
            pts[hit] = c + u * tgt
    v[idx_roi] = pts
    return v


def expose_ankle_anterior_tibial(verts_bp3d: np.ndarray, tibia_tm: trimesh.Trimesh, target_clearance: float = 2.5) -> np.ndarray:
    """발목·원위 경골(Z=-18..135mm)에서 전경골 동·정맥 단면 형태를 그대로 보존한 채 Z-슬라이스 강체 전방(-Y) 이동으로 표면 노출."""
    v = np.asarray(verts_bp3d, dtype=np.float64).copy()
    tv = np.asarray(tibia_tm.vertices, dtype=np.float64)
    tn = np.asarray(tibia_tm.vertex_normals, dtype=np.float64)
    m_t = (tv[:, 2] > -15.0) & (tv[:, 2] < 140.0)
    t_ank, t_ank_n = tv[m_t], tn[m_t]
    edges = np.arange(-20.0, 140.0, 5.0)
    z_centers = 0.5 * (edges[:-1] + edges[1:])

    for side_mask_fn in (lambda pts: pts[:, 0] < 0.0, lambda pts: pts[:, 0] > 0.0):
        tm_side = side_mask_fn(t_ank)
        if not np.any(tm_side):
            continue
        ttree = cKDTree(t_ank[tm_side])
        t_n_side = t_ank_n[tm_side]
        t_v_side = t_ank[tm_side]

        cand = (v[:, 2] > -18.0) & (v[:, 2] < 135.0) & (v[:, 1] < -65.0) & side_mask_fn(v)
        if not np.any(cand):
            continue
        va = v[cand]
        dy_bins = np.zeros(len(z_centers), dtype=np.float64)
        for bi, (z0, z1) in enumerate(zip(edges[:-1], edges[1:])):
            ms = (va[:, 2] >= z0) & (va[:, 2] < z1)
            if np.sum(ms) < 3:
                continue
            v_sl = va[ms]
            _, idx = ttree.query(v_sl)
            s = np.sum((v_sl - t_v_side[idx]) * t_n_side[idx], axis=1)
            s10 = float(np.percentile(s, 10))
            dy_bins[bi] = np.clip(target_clearance - s10, 0.0, 14.0)

        # Smooth dy across Z slices (5-tap kernel) & apply C1 Z-fade
        kern = np.array([0.1, 0.2, 0.4, 0.2, 0.1], dtype=np.float64)
        dy_smooth = np.convolve(np.pad(dy_bins, 2, mode="edge"), kern, mode="valid")
        dy_v = np.interp(va[:, 2], z_centers, dy_smooth)
        u_top = np.clip((135.0 - va[:, 2]) / (135.0 - 95.0), 0.0, 1.0)
        u_bot = np.clip((va[:, 2] - (-18.0)) / ((-2.0) - (-18.0)), 0.0, 1.0)
        w_fade = (u_top * u_top * (3.0 - 2.0 * u_top)) * (u_bot * u_bot * (3.0 - 2.0 * u_bot))
        va[:, 1] -= dy_v * w_fade
        v[cand] = va
    return v


def _catmull_rom_centripetal(ctrl: np.ndarray, ds: float = 2.5, alpha: float = 0.5) -> np.ndarray:
    """Centripetal Catmull-Rom spline sampled at ~ds mm spacing."""
    pts = np.asarray(ctrl, dtype=np.float64)
    if len(pts) < 2:
        return pts
    if len(pts) == 2:
        L = float(np.linalg.norm(pts[1] - pts[0]))
        n = max(4, int(np.ceil(L / ds)) + 1)
        u = np.linspace(0.0, 1.0, n)[:, None]
        return pts[0] * (1.0 - u) + pts[1] * u
    ext = np.vstack([2.0 * pts[0] - pts[1], pts, 2.0 * pts[-1] - pts[-2]])
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        d01 = max(1e-4, float(np.linalg.norm(p1 - p0)) ** alpha)
        d12 = max(1e-4, float(np.linalg.norm(p2 - p1)) ** alpha)
        d23 = max(1e-4, float(np.linalg.norm(p3 - p2)) ** alpha)
        t0, t1, t2, t3 = 0.0, d01, d01 + d12, d01 + d12 + d23
        n_sub = max(4, int(np.ceil(float(np.linalg.norm(p2 - p1)) / ds)))
        for t in np.linspace(t1, t2, n_sub, endpoint=(i == len(ext) - 3)):
            A1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
            A2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
            A3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
            B1 = (t2 - t) / (t2 - t0) * A1 + (t - t0) / (t2 - t0) * A2
            B2 = (t3 - t) / (t3 - t1) * A2 + (t - t1) / (t3 - t1) * A3
            out.append((t2 - t) / (t2 - t1) * B1 + (t - t1) / (t2 - t1) * B2)
    return np.asarray(out, dtype=np.float64)


_SKULL_RAY_INTERSECTOR = None


def _get_skull_ray_intersector():
    global _SKULL_RAY_INTERSECTOR
    if _SKULL_RAY_INTERSECTOR is None:
        import mesh3d as _M
        _sk_tm, _ = _M.load_mesh(46565)
        _SKULL_RAY_INTERSECTOR = trimesh.ray.ray_triangle.RayMeshIntersector(_sk_tm)
    return _SKULL_RAY_INTERSECTOR


def _radial_outer_r(pts: np.ndarray, cranial_c: np.ndarray) -> np.ndarray:
    dirs = pts - cranial_c
    rr = np.linalg.norm(dirs, axis=1)
    u = dirs / (rr[:, None] + 1e-9)
    ray_inter = _get_skull_ray_intersector()
    locs, idx_ray, _ = ray_inter.intersects_location(
        np.repeat(cranial_c[None], len(pts), axis=0), u, multiple_hits=True
    )
    r_out = np.full(len(pts), np.nan, dtype=np.float64)
    if len(idx_ray):
        dh = np.linalg.norm(locs - cranial_c, axis=1)
        np.fmax.at(r_out, idx_ray, dh)
    return r_out


def project_spine_to_skull(
    spine: np.ndarray,
    skull_tree: cKDTree, skull_v: np.ndarray, skull_n: np.ndarray,
    clearance_mm: float,
    skin_tree: cKDTree | None = None, skin_v: np.ndarray | None = None, skin_n: np.ndarray | None = None,
    snap_outer: bool = False,
    r_start: float = 0.8,
    r_end: float = 0.5,
) -> np.ndarray:
    """두피·안면 혈관 중심선을 두개골 외측 표면에 밀착(snap_outer=True) 또는 최소 이격(snap_outer=False)시키고 피부 내부로 제한."""
    sp = spine.copy()
    cranial_c = np.array([0.0, -80.0, 1535.0], dtype=np.float64)
    rad_sk = skull_v - cranial_c
    rad_sk /= np.linalg.norm(rad_sk, axis=1, keepdims=True) + 1e-9
    outer_mask = np.sum(skull_n * rad_sk, axis=1) > 0.35
    if np.sum(outer_mask) > 500:
        ov, on = skull_v[outer_mask], skull_n[outer_mask]
        otree = cKDTree(ov)
    else:
        ov, on, otree = skull_v, skull_n, skull_tree

    arc = np.zeros(len(sp), dtype=np.float64)
    if len(sp) > 1:
        arc[1:] = np.cumsum(np.linalg.norm(np.diff(sp, axis=0), axis=1))
    t_arc = arc / max(arc[-1], 1e-6)
    rt = r_start * (1.0 - t_arc) + r_end * t_arc
    clr_arr = np.maximum(clearance_mm, rt + 1.0)

    on_skull = (sp[:, 2] >= 1510.0) | ((sp[:, 2] >= 1492.0) & (sp[:, 1] > -62.0))

    if snap_outer:
        for it in range(4):
            if it > 0 and len(sp) >= 3:
                for lam in (0.45, -0.48):
                    lap = np.zeros_like(sp)
                    lap[1:-1] = 0.5 * (sp[:-2] + sp[2:]) - sp[1:-1]
                    sp[1:-1] += lam * lap[1:-1]
                on_skull = (sp[:, 2] >= 1510.0) | ((sp[:, 2] >= 1492.0) & (sp[:, 1] > -62.0))
            if np.any(on_skull):
                idx_s = np.where(on_skull)[0]
                pts_s = sp[idx_s]
                dirs = pts_s - cranial_c
                rr = np.linalg.norm(dirs, axis=1)
                u = dirs / (rr[:, None] + 1e-9)
                r_out = _radial_outer_r(pts_s, cranial_c)
                valid = ~np.isnan(r_out)
                if np.any(valid):
                    tgt = r_out[valid] + clr_arr[idx_s[valid]]
                    if it == 0:
                        w_s = np.ones(np.sum(valid), dtype=np.float64)
                        if not on_skull[0]:
                            # Softly ramp first 2 on_skull points only if already outside r_out + rt + 0.4
                            for k_ramp, w_val in ((0, 0.55), (1, 0.85)):
                                if k_ramp < len(w_s):
                                    rk = rr[valid][k_ramp]
                                    min_safe = r_out[valid][k_ramp] + rt[idx_s[valid]][k_ramp] + 0.4
                                    if rk >= min_safe:
                                        w_s[k_ramp] = w_val
                        new_pts = cranial_c + u[valid] * tgt[:, None]
                        sp[idx_s[valid]] = sp[idx_s[valid]] * (1.0 - w_s[:, None]) + new_pts * w_s[:, None]
                    else:
                        need = rr[valid] < tgt
                        if np.any(need):
                            idx_fix = idx_s[valid][need]
                            sp[idx_fix] = cranial_c + u[valid][need] * tgt[need, None]
    elif clearance_mm > 0.0:
        _, idxs = otree.query(sp)
        sv, sn = ov[idxs], on[idxs]
        signed = np.sum((sp - sv) * sn, axis=1)
        need = signed < clearance_mm
        if np.any(need):
            w = np.ones(len(sp), dtype=np.float64)
            w[0], w[-1] = 0.20, 0.45
            sp[need] = sp[need] + ((clearance_mm - signed[need] + 0.4)[:, None] * sn[need]) * w[need, None]

    if skin_tree is not None and skin_v is not None and skin_n is not None:
        _, s_idx = skin_tree.query(sp)
        skv, skn = skin_v[s_idx], skin_n[s_idx]
        s_signed = np.sum((sp - skv) * skn, axis=1)
        over = s_signed > -(rt + 0.4)
        if np.any(over):
            push = s_signed + (rt + 0.4)
            if snap_outer and np.any(on_skull):
                idx_s = np.where(on_skull)[0]
                dirs = sp[idx_s] - cranial_c
                rr = np.linalg.norm(dirs, axis=1)
                r_out = _radial_outer_r(sp[idx_s], cranial_c)
                max_in = np.full(len(sp), 1e6, dtype=np.float64)
                valid = ~np.isnan(r_out)
                min_bone_r = r_out[valid] + rt[idx_s[valid]] + 0.85
                max_in[idx_s[valid]] = np.maximum(0.0, rr[valid] - min_bone_r)
                push = np.clip(push, 0.0, max_in)
            else:
                push = np.maximum(0.0, push)
            too_out = push > 0.0
            if np.any(too_out):
                sp[too_out] = sp[too_out] - push[too_out, None] * skn[too_out]

    # Final hard radial floor (no smoothing after this!)
    if snap_outer:
        on_skull = (sp[:, 2] >= 1510.0) | ((sp[:, 2] >= 1492.0) & (sp[:, 1] > -62.0))
        if np.any(on_skull):
            idx_s = np.where(on_skull)[0]
            dirs = sp[idx_s] - cranial_c
            rr = np.linalg.norm(dirs, axis=1)
            u = dirs / (rr[:, None] + 1e-9)
            r_out = _radial_outer_r(sp[idx_s], cranial_c)
            valid = ~np.isnan(r_out)
            if np.any(valid):
                floor_r = r_out[valid] + rt[idx_s[valid]] + 0.85
                below = rr[valid] < floor_r
                if np.any(below):
                    idx_fix = idx_s[valid][below]
                    sp[idx_fix] = cranial_c + u[valid][below] * floor_r[below, None]
    return sp


def make_catmull_rom_tube(
    ctrl_pts: list[list[float]], r_start: float, r_end: float,
    ds: float = 2.5, n_rad: int = 12, ratio_ap: float = 1.0,
    skull_tree: cKDTree | None = None, skull_v: np.ndarray | None = None,
    skull_n: np.ndarray | None = None, min_clearance: float = 0.0,
    skin_tree: cKDTree | None = None, skin_v: np.ndarray | None = None,
    skin_n: np.ndarray | None = None, snap_outer: bool = False,
) -> trimesh.Trimesh:
    """두경부·안면 3D 혈관용 C¹ Catmull-Rom 관형 메쉬 생성 (평행이동 프레임 + 두개골 표면 밀착/이격)."""
    spine = _catmull_rom_centripetal(np.asarray(ctrl_pts, dtype=np.float64), ds=ds)
    if skull_tree is not None and (snap_outer or min_clearance > 0.0) and skull_v is not None and skull_n is not None:
        spine = project_spine_to_skull(
            spine, skull_tree, skull_v, skull_n, min_clearance,
            skin_tree=skin_tree, skin_v=skin_v, skin_n=skin_n, snap_outer=snap_outer,
            r_start=r_start, r_end=r_end,
        )
    n_seg = len(spine)
    diffs = np.zeros_like(spine)
    diffs[1:-1], diffs[0], diffs[-1] = spine[2:] - spine[:-2], spine[1] - spine[0], spine[-1] - spine[-2]
    tangents = diffs / (np.linalg.norm(diffs, axis=1, keepdims=True) + 1e-9)
    arc = np.zeros(n_seg, dtype=np.float64)
    arc[1:] = np.cumsum(np.linalg.norm(np.diff(spine, axis=0), axis=1))
    radii = r_start * (1.0 - arc / max(arc[-1], 1e-6)) + r_end * (arc / max(arc[-1], 1e-6))
    ref = np.array([1.0, 0.0, 0.0]) if abs(tangents[0][0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    nrm = np.cross(tangents[0], ref)
    nrm /= np.linalg.norm(nrm) + 1e-9
    angles = np.linspace(0.0, 2.0 * np.pi, n_rad, endpoint=False)
    verts, faces = [], []
    for i in range(n_seg):
        if i > 0:
            nrm = nrm - np.dot(nrm, tangents[i]) * tangents[i]
            nrm /= np.linalg.norm(nrm) + 1e-9
        bnrm = np.cross(tangents[i], nrm)
        for a in angles:
            verts.append(spine[i] + radii[i] * np.cos(a) * nrm + (radii[i] * ratio_ap) * np.sin(a) * bnrm)
    ic0, ic1 = len(verts), len(verts) + 1
    verts.extend([spine[0], spine[-1]])
    for i in range(n_seg - 1):
        r0i, r1i = i * n_rad, (i + 1) * n_rad
        for j in range(n_rad):
            jn = (j + 1) % n_rad
            faces.extend([[r0i + j, r0i + jn, r1i + jn], [r0i + j, r1i + jn, r1i + j]])
    for j in range(n_rad):
        jn = (j + 1) % n_rad
        last = (n_seg - 1) * n_rad
        faces.extend([[ic0, jn, j], [ic1, last + j, last + jn]])
    return trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int32), process=False)


def build_head_neck_face_vessels(skull_tm: trimesh.Trimesh, skin_tm: trimesh.Trimesh | None = None) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """5방향 해부 레퍼런스 및 그레이아나토미 근거 목·머리·얼굴 3D 동·정맥 및 경막정맥동 생성 (두개골 표면 밀착)."""
    sv = np.asarray(skull_tm.vertices, dtype=np.float64)
    sn = np.asarray(skull_tm.vertex_normals, dtype=np.float64)
    stree = cKDTree(sv)
    if skin_tm is not None:
        skv = np.asarray(skin_tm.vertices, dtype=np.float64)
        skn = np.asarray(skin_tm.vertex_normals, dtype=np.float64)
        sktree = cKDTree(skv)
    else:
        skv = skn = sktree = None
    _mx = lambda pts: [[-p[0], p[1], p[2]] for p in pts]

    # (pts, r0, r1, n_rad, clearance_mm, snap_outer)
    art_specs = [
        # 1. External Carotid Artery (ECA, posterior & medial to mandibular ramus/neck) -> STA [-56, -96, 1516]
        ([[-34.5, -106.5, 1436.0], [-33.5, -103.0, 1448.0], [-34.0, -98.0, 1460.0], [-35.5, -94.0, 1476.0], [-36.5, -90.0, 1492.0], [-38.0, -91.0, 1504.0], [-56.0, -95.0, 1508.0], [-67.5, -96.0, 1516.0]], 1.9, 1.35, 14, 0.0, False),
        # 2. Superior Thyroid Artery
        ([[-33.5, -103.0, 1448.0], [-26.0, -122.0, 1436.0], [-20.0, -132.0, 1418.0], [-16.0, -136.0, 1398.0]], 1.0, 0.70, 10, 0.0, False),
        # 3. Lingual Artery
        ([[-34.0, -98.0, 1460.0], [-27.0, -127.0, 1458.0], [-19.0, -142.0, 1455.0], [-10.0, -158.0, 1453.0], [-4.0, -166.0, 1451.0]], 1.1, 0.70, 10, 0.0, False),
        # 4. Facial -> Angular Artery (hooks under mandible lower border Z=1431 @ Y=-133, anastomoses with Dorsal Nasal a. at frontonasal junction)
        ([[-34.0, -98.0, 1460.0], [-33.0, -104.0, 1446.0], [-31.5, -118.0, 1436.0], [-32.5, -130.0, 1430.5], [-39.5, -138.0, 1425.5], [-43.5, -144.0, 1438.0], [-42.0, -158.0, 1458.0], [-35.0, -170.0, 1472.0], [-25.0, -179.0, 1492.0], [-16.0, -184.0, 1516.0], [-14.0, -178.0, 1530.0]], 1.35, 0.50, 12, 0.0, False),
        # 5. Inferior Labial, Superior Labial, Submental/Mental, Lateral Nasal Arteries
        ([[-42.0, -158.0, 1458.0], [-28.0, -174.0, 1450.0], [-14.0, -180.0, 1448.0], [-4.0, -181.0, 1448.0]], 0.65, 0.40, 10, 1.4, False),
        ([[-35.0, -170.0, 1472.0], [-20.0, -183.0, 1471.0], [-5.0, -185.5, 1471.5]], 0.65, 0.40, 10, 1.4, False),
        ([[-39.5, -138.0, 1425.5], [-30.0, -150.0, 1423.5], [-16.0, -160.0, 1428.0], [-8.0, -166.0, 1440.0]], 0.55, 0.35, 10, 0.0, False),
        ([[-25.0, -179.0, 1492.0], [-15.0, -190.0, 1492.0], [-7.0, -196.0, 1493.0]], 0.50, 0.35, 10, 1.4, False),
        # 6. Superficial Temporal Artery (STA) Trunk (anterior toward TMJ) -> Frontal & Parietal + Coronal Twigs + Posterior Anastomotic
        ([[-67.5, -96.0, 1516.0], [-70.5, -96.0, 1532.0], [-73.5, -95.0, 1550.0], [-74.5, -93.0, 1572.0]], 1.35, 0.90, 14, 2.0, False),
        ([[-74.5, -93.0, 1572.0], [-67.0, -112.0, 1592.0], [-50.0, -134.0, 1612.0], [-26.0, -150.0, 1624.0]], 0.90, 0.42, 12, 2.0, True),
        ([[-67.0, -112.0, 1592.0], [-58.0, -100.0, 1612.0], [-42.0, -92.0, 1628.0]], 0.45, 0.28, 10, 2.0, True),
        ([[-74.5, -93.0, 1572.0], [-71.0, -68.0, 1600.0], [-52.0, -46.0, 1624.0], [-24.0, -38.0, 1634.0]], 0.90, 0.42, 12, 2.0, True),
        ([[-71.0, -68.0, 1600.0], [-58.0, -28.0, 1578.0], [-36.0, 12.0, 1564.0]], 0.45, 0.30, 10, 2.0, True),
        ([[-71.0, -95.5, 1536.0], [-66.5, -108.0, 1536.0], [-62.0, -120.0, 1535.5], [-58.5, -134.0, 1535.0], [-57.5, -145.0, 1535.0], [-56.5, -153.0, 1534.5], [-53.0, -158.0, 1535.0]], 0.50, 0.30, 10, 0.0, False),
        # 7. Transverse Facial Artery (behind/deep to zygomatic arch -> sub-zygomatic -> zygomaticomaxillary -> inferior palpebral), Maxillary Artery & Deep Temporal Arteries (Ant/Post)
        ([[-67.5, -96.0, 1516.0], [-59.5, -106.0, 1506.0], [-58.5, -120.0, 1497.0], [-56.5, -134.0, 1488.0], [-51.0, -148.0, 1483.0]], 0.65, 0.42, 10, 0.0, False),
        ([[-51.0, -148.0, 1483.0], [-45.0, -159.0, 1488.0], [-39.0, -165.5, 1496.0], [-34.0, -169.5, 1503.5]], 0.42, 0.34, 8, 0.0, False),
        ([[-38.0, -91.0, 1506.0], [-35.5, -104.0, 1500.0], [-41.0, -120.0, 1502.0], [-35.0, -138.0, 1500.0]], 1.3, 0.80, 12, 0.0, False),
        ([[-41.0, -120.0, 1502.0], [-53.5, -120.0, 1516.0], [-57.0, -120.0, 1525.0], [-59.5, -120.0, 1534.0], [-63.5, -120.0, 1544.0], [-66.5, -119.0, 1556.0], [-68.5, -118.0, 1568.0], [-65.0, -115.0, 1584.0], [-57.5, -111.0, 1600.0]], 0.58, 0.26, 10, 0.0, False),
        ([[-68.5, -118.0, 1568.0], [-62.5, -132.0, 1582.0], [-49.5, -144.0, 1592.0]], 0.35, 0.22, 8, 1.8, True),
        ([[-35.5, -104.0, 1500.0], [-56.0, -104.0, 1514.0], [-64.0, -103.0, 1524.0], [-69.5, -102.0, 1534.0], [-72.5, -101.0, 1544.0], [-75.5, -100.0, 1556.0], [-75.5, -98.0, 1568.0], [-72.5, -95.0, 1584.0], [-62.0, -91.0, 1600.0]], 0.56, 0.25, 10, 0.0, False),
        # 8. Posterior Auricular Artery
        ([[-37.0, -90.5, 1498.0], [-69.0, -66.0, 1516.0], [-75.5, -50.0, 1540.0], [-70.0, -33.0, 1572.0]], 0.80, 0.45, 10, 2.0, True),
        # 9. Occipital Artery (Main Vertex Arch + Vertex-STA Connecting Arch + Lateral Lambdoid + Medial Occipital Twig)
        ([[-35.5, -94.0, 1476.0], [-48.0, -76.0, 1490.0], [-58.0, -34.0, 1508.0], [-50.0, -16.0, 1520.0], [-44.0, -4.0, 1530.0], [-32.0, 15.0, 1556.0], [-26.0, 10.0, 1586.0], [-32.0, -10.0, 1612.0], [-26.0, -36.0, 1631.0], [-18.0, -56.0, 1636.0], [-6.0, -70.0, 1637.0]], 1.15, 0.35, 12, 2.0, True),
        ([[-26.0, -36.0, 1631.0], [-38.0, -44.0, 1628.0], [-52.0, -42.0, 1624.0]], 0.45, 0.32, 8, 2.0, True),
        ([[-32.0, 15.0, 1556.0], [-48.0, 4.0, 1558.0], [-64.0, -24.0, 1562.0]], 0.65, 0.38, 8, 2.0, True),
        ([[-32.0, 15.0, 1556.0], [-16.0, 16.0, 1572.0]], 0.55, 0.32, 8, 2.0, True),
        # 10. Intraorbital Ophthalmic, Supraorbital, Supratrochlear, Dorsal Nasal & Periorbital Palpebral Arcades
        ([[-11.7, -130.9, 1535.9], [-18.5, -138.0, 1535.5], [-21.0, -148.0, 1537.0], [-17.5, -158.0, 1537.0], [-15.0, -166.0, 1536.0]], 0.72, 0.52, 10, 0.0, False),
        ([[-21.0, -148.0, 1537.0], [-24.5, -160.0, 1538.5], [-26.0, -171.0, 1544.0], [-26.5, -179.5, 1553.0], [-27.0, -177.5, 1563.0], [-27.0, -179.5, 1573.0], [-26.0, -175.5, 1584.0], [-24.0, -165.0, 1596.0], [-19.5, -151.0, 1610.0]], 0.52, 0.30, 10, 0.0, False),
        ([[-15.0, -166.0, 1536.0], [-14.0, -176.5, 1537.5], [-13.5, -181.5, 1543.0], [-13.0, -182.5, 1553.0], [-13.0, -179.5, 1566.0], [-13.0, -178.8, 1574.0], [-12.5, -172.8, 1585.0], [-11.5, -167.8, 1596.0], [-10.0, -159.8, 1610.0]], 0.52, 0.30, 10, 0.0, False),
        ([[-15.0, -166.0, 1536.0], [-14.5, -169.0, 1534.0], [-14.0, -174.0, 1532.0], [-14.0, -178.0, 1530.0], [-8.5, -181.0, 1526.0]], 0.48, 0.32, 10, 0.0, False),
        ([[-15.0, -166.0, 1536.0], [-18.5, -172.0, 1531.0], [-25.0, -173.5, 1535.5], [-33.5, -172.0, 1536.5], [-42.0, -168.0, 1534.0], [-48.0, -163.0, 1528.0], [-49.0, -161.5, 1521.0]], 0.42, 0.30, 8, 0.0, False),
        ([[-15.0, -166.0, 1536.0], [-17.0, -172.0, 1529.0], [-18.0, -173.0, 1520.0], [-20.5, -173.0, 1510.5], [-26.5, -171.5, 1505.0], [-34.0, -169.5, 1503.5], [-42.0, -166.5, 1505.5], [-47.5, -163.0, 1511.5], [-49.0, -161.5, 1521.0], [-50.5, -160.0, 1529.0], [-53.0, -158.0, 1535.0]], 0.42, 0.30, 8, 0.0, False),
    ]
    art_m = []
    for pts, r0, r1, n_rad, clr, snap in art_specs:
        art_m.append(make_catmull_rom_tube(pts, r0, r1, 2.5, n_rad, 1.0, stree, sv, sn, clr, sktree, skv, skn, snap))
        art_m.append(make_catmull_rom_tube(_mx(pts), r0, r1, 2.5, n_rad, 1.0, stree, sv, sn, clr, sktree, skv, skn, snap))

    # (pts, r0, r1, n_rad, ratio_ap, clearance_mm, snap_outer)
    vein_specs = [
        # 1. External Jugular Vein (EJV, linear from Retromandibular [-52, -100, 1474]) & AJV -> Subclavian vein
        ([[-52.0, -100.0, 1474.0], [-51.5, -100.5, 1468.0], [-50.5, -102.5, 1434.0], [-49.0, -107.0, 1394.0], [-45.5, -113.5, 1347.0]], 1.8, 2.2, 14, 1.0, 0.0, False),
        ([[-10.0, -148.0, 1440.0], [-12.0, -144.0, 1420.0], [-14.0, -138.0, 1396.0], [-17.0, -131.0, 1372.0], [-28.0, -122.0, 1354.0], [-45.0, -113.5, 1347.0]], 1.0, 1.3, 12, 1.0, 0.0, False),
        # 2. Facial -> Angular -> Common Facial Vein -> refined IJV ([-33.5, -109.5, 1436]) + Labial & Mental
        ([[-17.5, -182.0, 1538.0], [-18.0, -182.0, 1516.0], [-27.0, -176.0, 1492.0], [-37.0, -166.0, 1472.0], [-44.0, -153.0, 1456.0], [-45.0, -135.0, 1444.0], [-40.0, -123.0, 1446.0], [-36.0, -114.0, 1444.0], [-33.5, -109.5, 1436.0]], 0.75, 1.45, 12, 1.0, 1.6, False),
        ([[-44.0, -153.0, 1456.0], [-29.0, -172.0, 1449.0], [-14.0, -179.0, 1447.0], [-5.0, -180.5, 1447.0]], 0.65, 0.42, 8, 1.0, 1.5, False),
        ([[-37.0, -166.0, 1472.0], [-21.0, -181.5, 1470.0], [-6.0, -184.5, 1470.5]], 0.65, 0.42, 8, 1.0, 1.5, False),
        ([[-44.0, -138.0, 1452.0], [-30.0, -154.0, 1440.0], [-12.0, -164.0, 1448.0]], 0.60, 0.38, 8, 1.0, 1.5, False),
        # 3. Superficial Temporal -> Retromandibular Vein (linear to EJV) + Frontal/Parietal/Posterior/Zygomatico-orbital tributaries
        ([[-74.5, -95.5, 1574.0], [-73.5, -97.0, 1552.0], [-70.5, -98.0, 1532.0], [-67.5, -98.5, 1514.0], [-60.5, -99.5, 1494.0], [-52.0, -100.0, 1474.0]], 1.0, 1.80, 12, 1.0, 0.0, False),
        ([[-74.5, -95.5, 1574.0], [-65.5, -114.0, 1594.0], [-48.0, -136.0, 1614.0], [-24.0, -152.0, 1624.0]], 0.85, 0.42, 10, 1.0, 2.5, True),
        ([[-74.5, -95.5, 1574.0], [-70.0, -70.0, 1602.0], [-50.0, -48.0, 1626.0], [-22.0, -40.0, 1634.0]], 0.85, 0.42, 10, 1.0, 2.5, True),
        ([[-70.0, -70.0, 1602.0], [-56.0, -30.0, 1580.0], [-35.0, 13.0, 1564.0]], 0.50, 0.34, 8, 1.0, 2.5, True),
        ([[-71.0, -97.5, 1534.0], [-66.5, -109.0, 1534.0], [-62.0, -121.0, 1533.5], [-58.5, -135.5, 1533.0], [-57.5, -146.0, 1533.0], [-56.5, -153.5, 1532.5], [-53.0, -158.0, 1533.0]], 0.50, 0.30, 8, 1.0, 0.0, False),
        # Retromandibular Anterior division -> Common Facial Vein -> IJV, Transverse Facial & Maxillary Veins
        ([[-52.0, -100.0, 1474.0], [-49.5, -96.5, 1458.0], [-45.5, -98.5, 1444.0], [-39.5, -104.5, 1437.5], [-33.5, -109.5, 1436.0]], 1.35, 1.45, 10, 1.0, 0.0, False),
        ([[-67.5, -98.5, 1514.0], [-59.5, -108.0, 1504.0], [-58.5, -122.0, 1495.0], [-56.5, -136.0, 1486.0], [-50.5, -149.0, 1481.0]], 0.65, 0.42, 8, 1.0, 0.0, False),
        ([[-50.5, -149.0, 1481.0], [-44.5, -158.5, 1487.5], [-39.5, -165.5, 1495.0], [-35.0, -170.5, 1502.5]], 0.42, 0.34, 8, 1.0, 0.0, False),
        ([[-61.0, -99.5, 1496.0], [-44.0, -89.0, 1496.0], [-35.0, -94.0, 1496.0], [-35.0, -106.0, 1496.0], [-40.0, -122.0, 1498.0], [-35.0, -136.0, 1497.0]], 1.25, 0.80, 10, 1.0, 0.0, False),
        # 4. Posterior Auricular Vein -> EJV
        ([[-72.0, -35.5, 1570.0], [-75.5, -51.0, 1538.0], [-66.5, -75.0, 1514.0], [-59.0, -99.5, 1490.0]], 0.45, 0.90, 10, 1.0, 2.5, True),
        # 5. Occipital Vein -> EJV
        ([[-24.0, -42.0, 1632.0], [-26.0, -14.0, 1614.0], [-24.0, 12.0, 1586.0], [-34.0, 15.0, 1556.0], [-48.0, -4.0, 1528.0], [-57.0, -38.0, 1504.0], [-51.5, -100.5, 1468.0]], 0.45, 1.15, 10, 1.0, 2.5, True),
        ([[-34.0, 15.0, 1556.0], [-50.0, 4.0, 1558.0], [-64.0, -24.0, 1562.0]], 0.60, 0.38, 8, 1.0, 2.5, True),
        # 6. Supraorbital & Supratrochlear Veins -> Angular Vein & Supraorbital Venous Bridge
        ([[-26.0, -174.5, 1537.5], [-26.5, -180.5, 1552.0], [-28.0, -179.0, 1572.0], [-24.0, -168.0, 1594.0], [-18.0, -152.0, 1610.0]], 0.65, 0.35, 8, 1.0, 0.0, False),
        ([[-17.5, -182.0, 1538.0], [-15.5, -182.0, 1544.0], [-14.5, -182.5, 1554.0], [-14.5, -179.5, 1566.0], [-14.5, -179.0, 1574.0], [-14.0, -173.0, 1585.0], [-13.0, -168.0, 1596.0], [-11.5, -160.0, 1610.0]], 0.65, 0.35, 8, 1.0, 0.0, False),
        ([[-17.5, -182.0, 1538.0], [-19.0, -174.5, 1532.0], [-26.0, -174.5, 1537.5], [-34.0, -173.0, 1538.0], [-43.0, -169.0, 1535.5], [-49.0, -164.0, 1529.0], [-50.0, -162.5, 1521.5]], 0.45, 0.32, 8, 1.0, 0.0, False),
        ([[-17.5, -182.0, 1538.0], [-18.5, -175.0, 1529.0], [-19.0, -174.5, 1520.0], [-21.5, -174.0, 1510.0], [-27.5, -172.5, 1504.0], [-35.0, -170.5, 1502.5], [-43.0, -167.5, 1504.5], [-48.5, -164.0, 1511.0], [-50.0, -162.5, 1521.5], [-51.5, -160.5, 1528.5], [-53.0, -158.0, 1533.0]], 0.45, 0.32, 8, 1.0, 0.0, False),
        # 7. Superior & Middle Thyroid Veins -> refined IJV
        ([[-16.0, -136.0, 1404.0], [-23.0, -125.0, 1418.0], [-31.0, -112.0, 1424.0]], 0.80, 1.10, 10, 1.0, 0.0, False),
        ([[-18.0, -132.0, 1388.0], [-27.5, -115.5, 1390.0]], 0.80, 1.05, 10, 1.0, 0.0, False),
        # 8. Intracranial Dural Sinuses -> refined IJV origin [-38, -98, 1484]
        ([[-42.0, -27.0, 1511.0], [-42.0, -38.0, 1502.0], [-39.0, -54.0, 1494.0], [-36.0, -74.0, 1487.0], [-38.0, -98.0, 1484.0]], 2.2, 2.0, 14, 0.85, 0.0, False),
        ([[-12.0, -128.0, 1514.0], [-13.0, -116.0, 1512.0], [-14.0, -104.0, 1510.0]], 1.6, 1.8, 12, 0.9, 0.0, False),
        ([[-14.0, -104.0, 1510.0], [-30.0, -68.0, 1506.0], [-42.0, -38.0, 1502.0]], 0.9, 1.0, 10, 0.9, 0.0, False),
        ([[-14.0, -104.0, 1510.0], [-26.0, -101.0, 1496.0], [-38.0, -98.0, 1484.0]], 1.0, 1.1, 10, 0.9, 0.0, False),
        ([[-17.5, -182.0, 1538.0], [-18.0, -156.0, 1535.5], [-15.0, -136.0, 1524.0], [-12.0, -128.0, 1514.0]], 0.75, 0.95, 10, 1.0, 0.0, False),
    ]
    vein_m = []
    for pts, r0, r1, n_rad, ratio, clr, snap in vein_specs:
        vein_m.append(make_catmull_rom_tube(pts, r0, r1, 2.5, n_rad, ratio, stree, sv, sn, clr, sktree, skv, skn, snap))
        vein_m.append(make_catmull_rom_tube(_mx(pts), r0, r1, 2.5, n_rad, ratio, stree, sv, sn, clr, sktree, skv, skn, snap))

    ts_pts = [[0.0, -2.0, 1526.0], [-18.0, -3.0, 1524.0], [-33.0, -14.0, 1518.0], [-42.0, -27.0, 1511.0]]
    vein_m.append(make_catmull_rom_tube(ts_pts, 2.2, 2.2, 2.5, 14, 0.8))
    vein_m.append(make_catmull_rom_tube(_mx(ts_pts), 1.9, 1.9, 2.5, 14, 0.8))
    sss_pts = [[0.0, -156.0, 1544.0], [0.0, -152.0, 1568.0], [0.0, -136.0, 1592.0], [0.0, -112.0, 1612.0], [0.0, -78.0, 1618.0], [0.0, -48.0, 1612.0], [0.0, -22.0, 1590.0], [0.0, -6.0, 1558.0], [0.0, -2.0, 1526.0]]
    vein_m.append(make_catmull_rom_tube(sss_pts, 1.0, 2.6, 3.0, 12, 0.75))
    iss_pts = [[0.0, -132.0, 1568.0], [0.0, -90.0, 1582.0], [0.0, -56.0, 1566.0], [0.0, -44.0, 1548.0]]
    vein_m.append(make_catmull_rom_tube(iss_pts, 0.70, 1.20, 3.0, 10, 0.85))
    str_pts = [[0.0, -44.0, 1548.0], [0.0, -22.0, 1536.0], [0.0, -2.0, 1526.0]]
    vein_m.append(make_catmull_rom_tube(str_pts, 1.4, 1.9, 3.0, 12, 0.85))
    return trimesh.util.concatenate(art_m), trimesh.util.concatenate(vein_m)


def build_thoracodorsal_vessels(art_ref_v: np.ndarray | None = None, vein_ref_v: np.ndarray | None = None) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """양측 흉배동·정맥(Thoracodorsal A/V) 생성: 견갑하/액와 동·정맥 기시 → 견갑골 외측연 하행 → 견갑하각(inferior angle) 도달 + 광배근 근육분지."""
    _mx = lambda pts: [[-p[0], p[1], p[2]] for p in pts]
    art_tree = cKDTree(art_ref_v) if art_ref_v is not None else None
    vein_tree = cKDTree(vein_ref_v) if vein_ref_v is not None else None

    tda_main = [[-131.0, -87.9, 1280.0], [-141.0, -68.0, 1266.0], [-137.5, -46.0, 1248.0], [-129.0, -30.0, 1228.0], [-121.0, -21.0, 1210.0], [-111.5, -14.0, 1193.0], [-95.5, -4.5, 1182.5]]
    tda_musc = [[-137.5, -46.0, 1248.0], [-143.0, -48.0, 1222.0], [-139.0, -38.0, 1196.0]]
    tdv_main = [[-136.4, -103.4, 1291.6], [-142.5, -76.0, 1272.0], [-140.0, -50.0, 1250.0], [-131.5, -33.0, 1230.0], [-123.5, -23.5, 1211.0], [-113.5, -16.0, 1194.0], [-97.0, -5.5, 1181.5]]
    tdv_musc = [[-140.0, -50.0, 1250.0], [-145.5, -51.5, 1223.0], [-141.5, -41.0, 1197.0]]

    tda_meshes, tdv_meshes = [], []
    for pts in (tda_main, _mx(tda_main)):
        p = [list(x) for x in pts]
        if art_tree is not None:
            p[0] = art_ref_v[int(art_tree.query(p[0])[1])].tolist()
        tda_meshes.append(make_catmull_rom_tube(p, 1.35, 0.55, 2.5, 12, 1.0))
    for pts in (tda_musc, _mx(tda_musc)):
        tda_meshes.append(make_catmull_rom_tube(pts, 0.80, 0.40, 2.5, 10, 1.0))

    for pts in (tdv_main, _mx(tdv_main)):
        p = [list(x) for x in pts]
        if vein_tree is not None:
            p[0] = vein_ref_v[int(vein_tree.query(p[0])[1])].tolist()
        tdv_meshes.append(make_catmull_rom_tube(p, 1.50, 0.65, 2.5, 12, 1.0))
    for pts in (tdv_musc, _mx(tdv_musc)):
        tdv_meshes.append(make_catmull_rom_tube(pts, 0.85, 0.45, 2.5, 10, 1.0))

    return trimesh.util.concatenate(tda_meshes), trimesh.util.concatenate(tdv_meshes)


def build_posterior_circumflex_humeral_vein(vein_ref_v: np.ndarray | None = None) -> trimesh.Trimesh:
    """양측 후상완회선정맥(Posterior circumflex humeral vein, FMA:71216) 생성: 액와정맥 합류 + 외전 상완골 외과경 후·외측 우회 + 삼각근 상행지."""
    _mx = lambda pts: [[-p[0], p[1], p[2]] for p in pts]
    vtree = cKDTree(vein_ref_v) if vein_ref_v is not None else None
    pchv_main = [[-162.0, -94.0, 1282.0], [-166.0, -76.0, 1280.0], [-178.0, -61.0, 1282.0], [-196.0, -58.5, 1285.0], [-214.0, -64.5, 1286.0], [-221.5, -76.5, 1286.5], [-217.5, -89.5, 1287.0], [-206.0, -95.5, 1288.0]]
    pchv_delt = [[-214.0, -64.5, 1286.0], [-212.0, -63.0, 1304.0]]

    parts = []
    for pts in (pchv_main, _mx(pchv_main)):
        p = [list(x) for x in pts]
        if vtree is not None:
            p[0] = vein_ref_v[int(vtree.query(p[0])[1])].tolist()
        parts.append(make_catmull_rom_tube(p, 1.35, 0.70, 2.5, 12, 1.0))
    for pts in (pchv_delt, _mx(pchv_delt)):
        parts.append(make_catmull_rom_tube(pts, 0.75, 0.45, 2.5, 10, 1.0))
    return trimesh.util.concatenate(parts)


def build_superior_gluteal_vessels(art_ref_v: np.ndarray | None = None, vein_ref_v: np.ndarray | None = None) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """양측 상둔동·정맥(Superior gluteal A/V, FMA:18868/18908) 생성: 내장골동·정맥 기시 → 대좌골공 통과 → 천지·심상/하분지."""
    _mx = lambda pts: [[-p[0], p[1], p[2]] for p in pts]
    atree = cKDTree(art_ref_v) if art_ref_v is not None else None
    vtree = cKDTree(vein_ref_v) if vein_ref_v is not None else None

    sga_main = [[-33.0, -76.0, 868.0], [-44.0, -68.0, 856.0], [-52.0, -56.0, 848.0], [-64.0, -34.0, 845.0], [-82.0, -45.0, 865.0], [-106.0, -64.0, 886.0], [-128.0, -86.0, 902.0], [-143.0, -110.0, 906.0]]
    sga_inf = [[-82.0, -45.0, 865.0], [-102.0, -60.0, 860.0], [-120.0, -82.0, 858.0], [-130.0, -106.0, 856.0]]
    sga_sup = [[-64.0, -34.0, 845.0], [-72.0, -24.0, 872.0], [-78.0, -20.0, 898.0]]

    sgv_main = [[-31.0, -72.0, 870.0], [-43.0, -64.0, 855.0], [-53.5, -52.0, 846.5], [-66.0, -32.0, 843.0], [-84.5, -43.5, 863.0], [-108.5, -62.5, 884.0], [-130.5, -84.5, 900.0], [-145.5, -108.5, 904.0]]
    sgv_inf = [[-84.5, -43.5, 863.0], [-104.5, -58.5, 858.0], [-122.5, -80.5, 856.0], [-132.5, -104.5, 854.0]]
    sgv_sup = [[-66.0, -32.0, 843.0], [-74.5, -22.5, 870.0], [-80.5, -18.5, 896.0]]

    a_parts, v_parts = [], []
    for pts in (sga_main, _mx(sga_main)):
        p = [list(x) for x in pts]
        if atree is not None:
            p[0] = art_ref_v[int(atree.query(p[0])[1])].tolist()
        a_parts.append(make_catmull_rom_tube(p, 1.80, 0.65, 3.0, 12, 1.0))
    for pts, r0, r1 in ((sga_inf, 1.05, 0.55), (sga_sup, 1.00, 0.50)):
        a_parts.append(make_catmull_rom_tube(pts, r0, r1, 3.0, 10, 1.0))
        a_parts.append(make_catmull_rom_tube(_mx(pts), r0, r1, 3.0, 10, 1.0))

    for pts in (sgv_main, _mx(sgv_main)):
        p = [list(x) for x in pts]
        if vtree is not None:
            p[0] = vein_ref_v[int(vtree.query(p[0])[1])].tolist()
        v_parts.append(make_catmull_rom_tube(p, 2.00, 0.75, 3.0, 12, 1.0))
    for pts, r0, r1 in ((sgv_inf, 1.15, 0.60), (sgv_sup, 1.10, 0.55)):
        v_parts.append(make_catmull_rom_tube(pts, r0, r1, 3.0, 10, 1.0))
        v_parts.append(make_catmull_rom_tube(_mx(pts), r0, r1, 3.0, 10, 1.0))

    return trimesh.util.concatenate(a_parts), trimesh.util.concatenate(v_parts)


def build_descending_genicular_vein(kin: dict, vein_ref_v: np.ndarray | None = None) -> trimesh.Trimesh:
    """양측 하행슬정맥(Descending genicular vein, FMA:84256) 생성: FMA:22506(동맥) 평행 동행 정맥 + 대퇴정맥/슬와정맥 접합."""
    dga_tm, _ = M.load_mesh(22506)
    assert dga_tm is not None, "Failed loading FMA:22506 (descending genicular artery)"
    o3m = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(np.asarray(dga_tm.vertices, dtype=np.float64)),
        o3d.utility.Vector3iVector(np.asarray(dga_tm.faces, dtype=np.int32)),
    )
    o3m.remove_duplicated_vertices()
    o3m.remove_degenerate_triangles()
    o3m = o3m.simplify_quadric_decimation(5000)
    dv = pose_right_leg_soft(np.asarray(o3m.vertices, dtype=np.float64), kin)
    dv[dv[:, 0] < 0, 0] += 2.2
    dv[dv[:, 0] > 0, 0] -= 2.2
    dv[:, 1] += 2.0
    dgv_body = trimesh.Trimesh(vertices=dv, faces=np.asarray(o3m.triangles, dtype=np.int32), process=False)

    parts = [dgv_body]
    if vein_ref_v is not None:
        vtree = cKDTree(vein_ref_v)
        for sgn in (-1.0, 1.0):
            ds = dv[dv[:, 0] * sgn > 0]
            if len(ds) == 0:
                continue
            p_top = ds[int(np.argmax(ds[:, 2]))]
            p_fem = vein_ref_v[int(vtree.query(p_top)[1])]
            p_mid_fem = 0.5 * (p_top + p_fem)
            parts.append(make_catmull_rom_tube([p_top.tolist(), p_mid_fem.tolist(), p_fem.tolist()], 1.10, 1.35, 2.0, 10, 1.0))

            z_mid = float(ds[:, 2].max()) - 40.0
            sub = ds[np.abs(ds[:, 2] - z_mid) <= 8.0]
            p_mid = sub[int(np.argmax(sub[:, 1]))] if len(sub) else ds[int(np.argmax(ds[:, 1]))]
            v_pop_cand = vein_ref_v[
                (vein_ref_v[:, 0] * sgn > 0)
                & (np.abs(vein_ref_v[:, 2] - p_mid[2]) <= 15.0)
                & (vein_ref_v[:, 1] > p_mid[1] + 5.0)
            ]
            if len(v_pop_cand):
                p_pop = v_pop_cand[int(cKDTree(v_pop_cand).query(p_mid)[1])]
            else:
                p_pop = vein_ref_v[int(vtree.query(p_mid)[1])]
            p_mid_pop = 0.5 * (p_mid + p_pop)
            parts.append(make_catmull_rom_tube([p_mid.tolist(), p_mid_pop.tolist(), p_pop.tolist()], 0.90, 1.15, 2.0, 10, 1.0))

    return trimesh.util.concatenate(parts)


def build_suprascapular_vessels(art_ref_v: np.ndarray | None = None, vein_ref_v: np.ndarray | None = None) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """견갑상동·정맥(Suprascapular A/V): supraspinous fossa 상방 → spinoglenoid notch 통과.
    동맥은 극하와 분포 + circumflex scapular A 문합, 정맥은 극하와 분포 없이 circumflex scapular V으로 연결."""
    _mx = lambda pts: [[-p[0], p[1], p[2]] for p in pts]
    art_tree = cKDTree(art_ref_v) if art_ref_v is not None else None
    vein_tree = cKDTree(vein_ref_v) if vein_ref_v is not None else None

    ssa_main = [[-41.0, -99.1, 1354.1], [-65.0, -98.0, 1348.0], [-86.0, -82.0, 1346.5], [-104.0, -56.0, 1338.5], [-116.0, -45.0, 1340.5], [-127.0, -41.5, 1338.0], [-135.5, -40.5, 1318.0], [-136.5, -39.5, 1300.0], [-133.5, -39.5, 1289.0], [-126.0, -35.5, 1283.0], [-114.0, -26.5, 1274.0], [-102.0, -12.5, 1264.0], [-88.0, -3.5, 1254.0]]
    ssa_inf = [[-126.0, -35.5, 1283.0], [-118.0, -25.0, 1265.0], [-108.0, -14.5, 1246.0], [-98.0, -6.5, 1228.0]]
    ssa_circ_anast = [[-133.5, -39.5, 1289.0], [-143.0, -45.5, 1280.0], [-146.5, -56.5, 1281.0], [-144.2, -68.3, 1284.9]]

    a_parts = []
    for pts in (ssa_main, _mx(ssa_main)):
        p = [list(x) for x in pts]
        if art_tree is not None:
            p[0] = art_ref_v[int(art_tree.query(p[0])[1])].tolist()
        a_parts.append(make_catmull_rom_tube(p, 1.25, 0.45, 2.5, 10, 1.0))
    for pts in (ssa_inf, _mx(ssa_inf)):
        a_parts.append(make_catmull_rom_tube(pts, 0.70, 0.38, 2.5, 10, 1.0))
    for pts in (ssa_circ_anast, _mx(ssa_circ_anast)):
        p = [list(x) for x in pts]
        if art_tree is not None:
            p[-1] = art_ref_v[int(art_tree.query(p[-1])[1])].tolist()
        a_parts.append(make_catmull_rom_tube(p, 0.75, 0.70, 2.0, 10, 1.0))

    ssv_main = [[-63.5, -113.2, 1341.5], [-85.0, -96.0, 1342.5], [-105.0, -60.0, 1336.5], [-117.5, -47.5, 1338.5], [-128.5, -43.5, 1336.0], [-137.5, -42.5, 1316.0], [-138.5, -41.5, 1298.0], [-137.0, -41.5, 1286.0], [-145.5, -48.5, 1278.0], [-149.5, -62.0, 1281.5], [-146.5, -80.0, 1288.0], [-135.8, -103.8, 1293.0]]

    v_parts = []
    for pts in (ssv_main, _mx(ssv_main)):
        p = [list(x) for x in pts]
        if vein_tree is not None:
            p[0] = vein_ref_v[int(vein_tree.query(p[0])[1])].tolist()
            p[-1] = vein_ref_v[int(vein_tree.query(p[-1])[1])].tolist()
        v_parts.append(make_catmull_rom_tube(p, 1.35, 1.10, 2.5, 10, 1.0))

    return trimesh.util.concatenate(a_parts), trimesh.util.concatenate(v_parts)


def clamp_right_hepatic_behind_rib12(art_v: np.ndarray) -> tuple[np.ndarray, int]:
    """우측 제12늑골(FMA:8515) 뒤쪽으로 돌출된 고유간동맥 우지(FMA:70439) 정점을 간 내부 전방으로 보정."""
    rha_tm, _ = M.load_mesh(70439)
    if rha_tm is None:
        return art_v, 0
    out = np.array(art_v, dtype=np.float64, copy=True)
    d = cKDTree(np.asarray(rha_tm.vertices, dtype=np.float64)).query(out)[0]
    mask = (d < 3.0) & (out[:, 0] < -40.0) & (out[:, 1] > -80.0) & (out[:, 2] >= 1050.0) & (out[:, 2] <= 1150.0)
    if mask.any():
        out[mask, 1] = -80.0 - 0.15 * (out[mask, 1] - (-80.0))
    return out, int(mask.sum())


def trim_protruding_renal_artery_faces(art_v: np.ndarray, art_f: np.ndarray) -> tuple[np.ndarray, int]:
    """신장(FMA:7204/7205) 및 제12늑골 바깥쪽으로 돌출된 신동맥(FMA:70484) 말단 삼각형을 정점 변형 없이 제거."""
    ren_tm, _ = M.load_mesh(70484)
    rk_tm, _ = M.load_mesh(7204)
    lk_tm, _ = M.load_mesh(7205)
    if ren_tm is None or rk_tm is None or lk_tm is None:
        return art_f, 0
    d_v = cKDTree(np.asarray(ren_tm.vertices, dtype=np.float64)).query(art_v)[0]
    face_is_renal = (d_v[art_f] < 1.8).all(axis=1)
    fc = art_v[art_f].mean(axis=1)
    drop = np.zeros(len(art_f), dtype=bool)
    for k_tm, sgn, x_lim, y_lim in ((rk_tm, -1.0, -84.0, -66.0), (lk_tm, 1.0, 85.0, -61.0)):
        cand = np.where(face_is_renal & (fc[:, 0] * sgn > 45.0) & (fc[:, 2] >= 960.0) & (fc[:, 2] <= 1095.0))[0]
        if len(cand) == 0:
            continue
        c_pts = fc[cand]
        bad = (~k_tm.contains(c_pts)) | (c_pts[:, 0] * sgn > abs(x_lim)) | (c_pts[:, 1] > y_lim)
        drop[cand[bad]] = True
    return art_f[~drop], int(drop.sum())


def build_false_costal_cartilages() -> trimesh.Trimesh:
    """제8~10늑연골(false costal cartilages) 및 제7늑연골 하연과 연결되는 늑골궁(costal margin) 양측 생성."""
    _mx = lambda pts: [[-p[0], p[1], p[2]] for p in pts]
    c8 = [[-116.5, -161.0, 1089.0], [-106.0, -175.0, 1089.5], [-90.0, -187.5, 1094.0], [-72.0, -197.5, 1102.0], [-52.0, -205.0, 1114.5], [-35.0, -208.0, 1134.0]]
    c9 = [[-121.0, -134.5, 1061.5], [-114.0, -152.0, 1064.5], [-101.0, -169.5, 1072.0], [-86.0, -184.0, 1083.5], [-72.0, -197.0, 1099.5]]
    c10 = [[-120.5, -116.5, 1035.5], [-116.5, -133.0, 1039.5], [-108.5, -150.5, 1049.5], [-99.0, -166.5, 1063.5], [-92.0, -177.5, 1076.5]]
    margin = [[-38.0, -207.5, 1129.0], [-56.0, -203.5, 1109.5], [-76.0, -193.5, 1093.5], [-94.0, -176.5, 1074.5], [-107.0, -154.0, 1051.5], [-116.5, -133.0, 1039.5]]

    parts = []
    for pts, r0, r1 in ((c8, 6.2, 5.0), (c9, 5.6, 4.5), (c10, 5.0, 3.8), (margin, 4.6, 3.8)):
        parts.append(make_catmull_rom_tube(pts, r0, r1, 3.0, 14, 0.65))
        parts.append(make_catmull_rom_tube(_mx(pts), r0, r1, 3.0, 14, 0.65))
    return trimesh.util.concatenate(parts)


def refine_nerve_spine(
    pts: np.ndarray | list[list[float]],
    r_max: float,
    bone_bundle: tuple[np.ndarray, np.ndarray, np.ndarray, cKDTree],
    skin_bundle: tuple[np.ndarray, np.ndarray, cKDTree],
    is_head_neck: bool = False,
) -> list[list[float]]:
    """신경 중심선(spine)을 골격 이격·안구 회피·피부 내측 클램핑·스플라인 스무딩으로 보정."""
    p = np.asarray(pts, dtype=np.float64).copy()
    if len(p) < 2:
        return p.tolist()
    bv, bn, b_dmax, btree = bone_bundle
    skv, skn, sktree = skin_bundle
    distal = (np.abs(p[:, 0]) > 480.0) | (p[:, 2] < 75.0)
    bone_clr = np.where(distal, r_max + 1.3, r_max + 1.9)
    skin_margin = np.where(distal, r_max + 1.2, r_max + 1.9)

    for pass_idx in range(4):
        # 1. 골격 이격 (체간/두개 12mm, 사지골 28mm 가드)
        d, idx = btree.query(p, k=1)
        sd = np.sum((p - bv[idx]) * bn[idx], axis=1)
        bad_bone = (sd < bone_clr) & (d < b_dmax[idx])
        if np.any(bad_bone):
            p[bad_bone] = bv[idx[bad_bone]] + bn[idx[bad_bone]] * bone_clr[bad_bone, None]

        # 2. 안구 회피 (두경부 신경)
        if is_head_neck:
            p = clear_eyeball_overlap(p, margin_mm=2.0)

        # 3. 피부 내측 클램핑
        _, idxs = sktree.query(p, k=1)
        sd_s = np.sum((p - skv[idxs]) * skn[idxs], axis=1)
        bad_skin = sd_s > -skin_margin
        if np.any(bad_skin):
            p[bad_skin] = skv[idxs[bad_skin]] - skn[idxs[bad_skin]] * skin_margin[bad_skin, None]

        # 4. 얇은 간극(두피·정강이·수지·족지): 피부 외측 방지 후 최종 골격 이격 보정(뼈 관통 최우선 방지)
        _, idxs2 = sktree.query(p, k=1)
        sd_s2 = np.sum((p - skv[idxs2]) * skn[idxs2], axis=1)
        re_skin = sd_s2 > -(r_max + 0.5)
        if np.any(re_skin):
            p[re_skin] = skv[idxs2[re_skin]] - skn[idxs2[re_skin]] * (r_max + 0.6)
        d2, idx2 = btree.query(p, k=1)
        sd2 = np.sum((p - bv[idx2]) * bn[idx2], axis=1)
        re_bad = (sd2 < (r_max + 1.1)) & (d2 < np.minimum(b_dmax[idx2], 18.0))
        if np.any(re_bad):
            p[re_bad] = bv[idx2[re_bad]] + bn[idx2[re_bad]] * (r_max + 1.3)

        # 5. 스플라인 스무딩 (최종 패스에서는 뼈 재침범 방지를 위해 생략)
        if pass_idx < 3 and len(p) >= 3:
            for _ in range(2):
                p[1:-1] = 0.25 * p[:-2] + 0.50 * p[1:-1] + 0.25 * p[2:]
    return p.tolist()


def build_excel_nerve_layers(
    kin: dict,
    specs_path: str | Path,
    skel_meshes: dict[str, trimesh.Trimesh] | None = None,
    skin_tm: trimesh.Trimesh | None = None,
) -> dict[str, trimesh.Trimesh]:
    """Claude API로 정규화된 신경 명칭.xlsx 4개 영역(head_neck/trunk/upper/lower) 양측 3D 신경 메쉬 생성."""
    with open(specs_path, "r", encoding="utf-8") as fh:
        specs = json.load(fh)
    _mx = lambda pts: [[-float(p[0]), float(p[1]), float(p[2])] for p in pts]

    do_refine = skel_meshes is not None and skin_tm is not None
    skin_bundle = None
    reg_bundles: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, cKDTree]] = {}
    if do_refine:
        skv = np.asarray(skin_tm.vertices, dtype=np.float64)
        skn = np.asarray(skin_tm.vertex_normals, dtype=np.float64)
        skn = skn / np.maximum(np.linalg.norm(skn, axis=1, keepdims=True), 1e-9)
        skin_bundle = (skv, skn, cKDTree(skv))
        reg_cfg = {
            "head_neck": ["skeleton_axial"],
            "trunk": ["skeleton_axial"],
            "upper": ["skeleton_upper", "skeleton_hand", "skeleton_axial"],
            "lower": ["skeleton_lower", "skeleton_foot", "skeleton_axial"],
        }
        for reg, all_keys in reg_cfg.items():
            bv_parts, bn_parts, bd_parts = [], [], []
            for k in all_keys:
                if k in skel_meshes:
                    t = skel_meshes[k]
                    tv = np.asarray(t.vertices, dtype=np.float64)
                    tn = np.asarray(t.vertex_normals, dtype=np.float64)
                    bv_parts.append(tv)
                    bn_parts.append(tn)
                    d_lim = 12.0 if k == "skeleton_axial" else 28.0
                    bd_parts.append(np.full(len(tv), d_lim, dtype=np.float64))
            bv = np.vstack(bv_parts)
            bn = np.vstack(bn_parts)
            bn = bn / np.maximum(np.linalg.norm(bn, axis=1, keepdims=True), 1e-9)
            b_dmax = np.concatenate(bd_parts)
            reg_bundles[reg] = (bv, bn, b_dmax, cKDTree(bv))

    out: dict[str, trimesh.Trimesh] = {}
    for reg in ("head_neck", "trunk", "upper", "lower"):
        items = specs.get(reg, [])
        meshes = []
        for obj in items:
            pts = [[float(c) for c in p] for p in obj["pts"]]
            r0 = float(obj.get("r0", 0.8))
            r1 = float(obj.get("r1", 0.45))
            r_max = max(r0, r1)
            pts_a = _catmull_rom_centripetal(np.asarray(pts, dtype=np.float64), ds=4.0)
            pts_b = _catmull_rom_centripetal(np.asarray(_mx(pts), dtype=np.float64), ds=4.0)
            if reg == "lower":
                pts_b = pose_right_leg_soft(pts_b, kin)
            if do_refine and reg in reg_bundles and skin_bundle is not None:
                is_hn = (reg == "head_neck")
                pts_a_ref = refine_nerve_spine(pts_a, r_max, reg_bundles[reg], skin_bundle, is_head_neck=is_hn)
                pts_b_ref = refine_nerve_spine(pts_b, r_max, reg_bundles[reg], skin_bundle, is_head_neck=is_hn)
            else:
                pts_a_ref, pts_b_ref = pts_a.tolist(), pts_b.tolist()
            tm_a = make_catmull_rom_tube(pts_a_ref, r0, r1, 5.0, 8, 1.0)
            tm_b = make_catmull_rom_tube(pts_b_ref, r0, r1, 5.0, 8, 1.0)
            meshes.extend([tm_a, tm_b])
        if meshes:
            out[f"nerve_{reg}"] = trimesh.util.concatenate(meshes)
    return out


def rot_about_y(pts: np.ndarray, origin: np.ndarray, deg: float) -> np.ndarray:
    """BodyParts3D 좌표계에서 Y축(전후축) 기준 회전. 오른팔 외전=+deg(-X), 왼팔 외전=-deg(+X)."""
    th = np.radians(deg)
    c, s = np.cos(th), np.sin(th)
    p = np.asarray(pts, dtype=np.float64) - origin
    x_new = c * p[..., 0] + s * p[..., 2]
    z_new = -s * p[..., 0] + c * p[..., 2]
    out = np.stack([x_new, p[..., 1], z_new], axis=-1) + origin
    return out


def _seg_dist(v: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    denom = float(ab @ ab) + 1e-9
    t = np.clip((v - a) @ ab / denom, 0.0, 1.0)
    return np.linalg.norm(v - (a + t[:, None] * ab), axis=1)


def arm_weight(v: np.ndarray, bpj: dict, side: str) -> np.ndarray:
    """골격 캡슐 거리(어깨→팔꿈치→손목→손끝 vs 엉덩→무릎)로 상지 소속 가중치 [0,1] 산출."""
    v = np.asarray(v, dtype=np.float64)
    g = lambda k: np.asarray(bpj[(k, side)], dtype=np.float64)
    sh, el, wr, hip, kn = g("shoulder"), g("elbow"), g("wrist"), g("hip"), g("knee")
    tip = wr + (wr - el) * 0.78  # 손끝 근사 (중지 끝)
    d_arm = np.minimum.reduce([_seg_dist(v, sh, el), _seg_dist(v, el, wr), _seg_dist(v, wr, tip)])
    d_leg = _seg_dist(v, hip, kn)
    sx = -v[:, 0] if side == "right" else v[:, 0]
    w_lat = np.clip((sx - (abs(sh[0]) - 55.0)) / 35.0, 0.0, 1.0)  # 겨드랑이 매끄러운 램프
    w_rad = np.clip((90.0 - d_arm) / 25.0, 0.0, 1.0)
    return w_lat * w_rad * (d_arm < d_leg)


def _rot_y_weighted(v: np.ndarray, origin: np.ndarray, deg_arr: np.ndarray) -> np.ndarray:
    th = np.radians(deg_arr)
    c, s = np.cos(th), np.sin(th)
    p = v - origin
    return np.column_stack([c * p[:, 0] + s * p[:, 2], p[:, 1], -s * p[:, 0] + c * p[:, 2]]) + origin


def build_bone_region_trees() -> dict:
    """상지 뼈(좌/우), 체간·하지 뼈, 액와·위팔동맥(FMA:22654/22689) cKDTree 구축."""
    upper_fids = [13303, 23463, 23466, 23889, 9612, 23914]
    trunk_leg_fids = [23881, 13394, 13321, 9611, 24476, 24479, 24485, 24491, 24492, 24493]
    u_pts = np.vstack([np.asarray(M.load_mesh(f)[0].vertices, dtype=np.float64) for f in upper_fids if M.load_mesh(f)[0] is not None])
    t_pts = np.vstack([np.asarray(M.load_mesh(f)[0].vertices, dtype=np.float64) for f in trunk_leg_fids if M.load_mesh(f)[0] is not None])
    ax_br_parts = [np.asarray(M.load_mesh(f)[0].vertices, dtype=np.float64) for f in (22654, 22689) if M.load_mesh(f)[0] is not None]
    ax_br_pts = np.vstack(ax_br_parts) if ax_br_parts else np.zeros((1, 3))
    return {
        "right": cKDTree(u_pts[u_pts[:, 0] < 0][::2]),
        "left": cKDTree(u_pts[u_pts[:, 0] >= 0][::2]),
        "trunk": cKDTree(t_pts[::4]),
        "ax_br_right": cKDTree(ax_br_pts[ax_br_pts[:, 0] < 0]) if np.any(ax_br_pts[:, 0] < 0) else None,
        "ax_br_left": cKDTree(ax_br_pts[ax_br_pts[:, 0] >= 0]) if np.any(ax_br_pts[:, 0] >= 0) else None,
    }


def abduct_arm_vertices(
    verts: np.ndarray,
    bpj: dict,
    deg: float = ABDUCT_DEG,
    smooth_trunk: bool = False,
    bone_trees: dict | None = None,
    is_artery: bool = False,
) -> np.ndarray:
    """상지 메쉬(또는 전신 혈관·신경의 상지 부위)에 양측 어깨벌림 회전을 적용."""
    v = np.asarray(verts, dtype=np.float64).copy()
    sh_r = np.asarray(bpj[("shoulder", "right")], dtype=np.float64)
    sh_l = np.asarray(bpj[("shoulder", "left")], dtype=np.float64)
    if not smooth_trunk:
        rmask = v[:, 0] < 0
        lmask = ~rmask
        if np.any(rmask):
            v[rmask] = rot_about_y(v[rmask], sh_r, +deg)
        if np.any(lmask):
            v[lmask] = rot_about_y(v[lmask], sh_l, -deg)
        return v
    # 전신 혈관·신경용: 실제 상지 뼈 vs 체간·하지 뼈 최근접 거리 기반 정확한 상지 분리
    if bone_trees is not None:
        d_trunk, _ = bone_trees["trunk"].query(v)
        for side, sh, sgn in (("right", sh_r, +1.0), ("left", sh_l, -1.0)):
            d_arm, _ = bone_trees[side].query(v)
            w_vs_trunk = np.clip((d_trunk - d_arm + 6.0) / 18.0, 0.0, 1.0)
            w_near_arm = np.clip((58.0 - d_arm) / 18.0, 0.0, 1.0)
            sx = -v[:, 0] if side == "right" else v[:, 0]
            w_ax = np.clip((sx - (abs(sh[0]) - 35.0)) / 55.0, 0.0, 1.0)
            w = w_vs_trunk * w_near_arm * w_ax

            # 동맥 전용: 쇄골하(|X|=82) → 액와동맥(|X|=82..152) → 위팔동맥(|X|>=152) C¹ smoothstep 연속 연결
            ax_tree = bone_trees.get(f"ax_br_{side}")
            if is_artery and ax_tree is not None:
                d_ab, _ = ax_tree.query(v)
                on_corridor = np.clip((10.0 - d_ab) / 4.0, 0.0, 1.0)
                if np.any(on_corridor > 1e-3):
                    u_ab = np.clip((sx - 82.0) / (152.0 - 82.0), 0.0, 1.0)
                    w_ab = u_ab * u_ab * (3.0 - 2.0 * u_ab)  # C1 smoothstep: 0 at subclavian, 1 at brachial
                    w = (1.0 - on_corridor) * w + on_corridor * w_ab

            m = w > 1e-4
            if np.any(m):
                v[m] = _rot_y_weighted(v[m], sh, sgn * deg * w[m])
        return v
    W = {s: arm_weight(v, bpj, s) for s in ("right", "left")}
    for side, sh, sgn in (("right", sh_r, +1.0), ("left", sh_l, -1.0)):
        m = W[side] > 1e-4
        if np.any(m):
            v[m] = _rot_y_weighted(v[m], sh, sgn * deg * W[side][m])
    return v

# 경맥별 주요 체표 방향 힌트 (BodyParts3D: +X=왼쪽, -X=오른쪽, -Y=앞, +Y=뒤, +Z=위)
MERIDIAN_SURFACE_DIR = {
    "CV": np.array([0.0, -1.0, 0.0]),
    "GV": np.array([0.0, 1.0, 0.0]),
    "LU": np.array([-0.5, -0.86, 0.0]),
    "LI": np.array([-0.9, -0.2, 0.0]),
    "ST": np.array([-0.3, -0.95, 0.0]),
    "SP": np.array([0.35, -0.85, 0.0]),
    "HT": np.array([0.4, -0.85, 0.0]),
    "SI": np.array([-0.6, 0.8, 0.0]),
    "BL": np.array([-0.25, 0.96, 0.0]),
    "KI": np.array([0.25, -0.92, 0.0]),
    "PC": np.array([0.0, -1.0, 0.0]),
    "TE": np.array([-0.85, 0.5, 0.0]),
    "GB": np.array([-0.96, -0.15, 0.0]),
    "LR": np.array([0.35, -0.9, 0.0]),
}


def b64_arr(arr: np.ndarray, dtype) -> str:
    return base64.b64encode(np.ascontiguousarray(arr, dtype=dtype).tobytes()).decode("ascii")


BONE_TARGET_FACES = {
    "skeleton_axial": 90_000,
    "teeth": 40_000,
    "cartilage": 44_000,
    "skeleton_upper": 8_000,
    "skeleton_hand": 16_000,
    "skeleton_lower": 10_000,
    "skeleton_foot": 20_000,
}

VESSEL_QEM_TARGETS = {
    "artery": (120_000, 3),  # (target_faces, taubin_iter) — 전신 체순환 동맥계 세밀 분지·연결 보존용 QEM 경량화
    "vein": (120_000, 3),    # (target_faces, taubin_iter) — 전신 체순환 정맥계 세밀 분지·연결 보존용 QEM 경량화
}


def _clean_o3d(m: o3d.geometry.TriangleMesh) -> o3d.geometry.TriangleMesh:
    m.remove_duplicated_vertices()
    m.remove_degenerate_triangles()
    m.remove_duplicated_triangles()
    m.remove_unreferenced_vertices()
    m.remove_non_manifold_edges()
    return m


def smooth_decimate_bone(tm: trimesh.Trimesh, target_faces: int, taubin_iter: int = 10) -> tuple[np.ndarray, np.ndarray]:
    """Claude Opus 5.5 권장 골격 스무딩 파이프라인: 정점 병합 → QEM 곡률 경량화 → Taubin 부피보존 스무딩."""
    om = o3d.geometry.TriangleMesh()
    om.vertices = o3d.utility.Vector3dVector(np.asarray(tm.vertices, dtype=np.float64))
    om.triangles = o3d.utility.Vector3iVector(np.asarray(tm.faces, dtype=np.int32))
    om = _clean_o3d(om)
    if len(om.triangles) > 300_000:
        diag = float(np.linalg.norm(om.get_max_bound() - om.get_min_bound()))
        om = _clean_o3d(om.simplify_vertex_clustering(
            voxel_size=diag / 3000.0,
            contraction=o3d.geometry.SimplificationContraction.Average,
        ))
    if len(om.triangles) > target_faces:
        om = _clean_o3d(om.simplify_quadric_decimation(target_number_of_triangles=int(target_faces)))
    om = om.filter_smooth_taubin(number_of_iterations=taubin_iter, lambda_filter=0.5, mu=-0.53)
    om = _clean_o3d(om)
    v = np.asarray(om.vertices, dtype=np.float32)
    f = np.asarray(om.triangles, dtype=np.uint32)
    return v, f


def decimate_trimesh(tm: trimesh.Trimesh, voxel_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """Open3D voxel clustering으로 빠르고 안정적인 해부 메쉬 경량화."""
    om = o3d.geometry.TriangleMesh()
    om.vertices = o3d.utility.Vector3dVector(np.asarray(tm.vertices, dtype=np.float64))
    om.triangles = o3d.utility.Vector3iVector(np.asarray(tm.faces, dtype=np.int32))
    if voxel_mm > 0:
        om = om.simplify_vertex_clustering(
            voxel_size=float(voxel_mm),
            contraction=o3d.geometry.SimplificationContraction.Average,
        )
    om.remove_degenerate_triangles()
    om.remove_unreferenced_vertices()
    v = np.asarray(om.vertices, dtype=np.float32)
    f = np.asarray(om.triangles, dtype=np.uint32)
    return v, f


def _compose_rodrigues(r_base: np.ndarray, r_extra: np.ndarray, smplx_mod) -> np.ndarray:
    R = smplx_mod.rodrigues(r_base) @ smplx_mod.rodrigues(r_extra)
    cos_t = np.clip((np.trace(R) - 1.0) / 2.0, -1.0, 1.0)
    th = float(np.arccos(cos_t))
    if th < 1e-6:
        return np.zeros(3)
    axis = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / (2.0 * np.sin(th))
    return axis * th


def build_bmi20_male_skin() -> tuple[trimesh.Trimesh, dict]:
    """
    SMPL-X 남성 BMI 20.0(`male_bmi20.json`) 체형 피부를 3D 골격·근육 매칭 후 적용:
    쇄골·어깨·팔꿈치·손목 8개 관절을 외전(28°)된 BodyParts3D 4.0 골격 관절 중심에 정밀 정합하면서
    아래팔·손바닥 해부학적 회외(손바닥 전면 -Y, 엄지 가쪽) + 평탄 손가락 자세를 동시 최적화한다.
    """
    from scipy.optimize import least_squares
    import smplx_skin

    j20 = json.loads((SMPLX_DIR / "male_bmi20.json").read_text(encoding="utf-8"))
    stature_m = round(float(j20["stature_m"]), 4)
    mass_kg = round(float(j20["mass_kg"]), 2)
    bmi_val = round(float(j20["bmi"]), 2)

    has_npz = smplx_skin.MODEL_DIR.exists() and bool(list(smplx_skin.MODEL_DIR.rglob("SMPLX_MALE.npz")))
    if has_npz:
        m = smplx_skin.load_model("male")
        betas = np.asarray(j20["betas"], float)
        base_pose = np.asarray(j20["pose"], float).copy()
        base_pose[25:55] = 0.0  # 곧게 편 해부학적 손가락 자세 (BP3D 손가락뼈와 일치)
        rg = np.asarray(j20["global_rot"], float)
        tr = np.asarray(j20["translation_mm"], float)
        sc = float(j20["scale"])
        v0, J0 = smplx_skin.shaped(m, betas)
        bpj = smplx_skin.bp3d_joints()

        arm_joints = [13, 14, 16, 17, 18, 19, 20, 21]  # 쇄골(13,14) + 어깨(16,17) + 팔꿈치(18,19) + 손목(20,21)
        sh_l = np.asarray(bpj[("shoulder", "left")], float)
        sh_r = np.asarray(bpj[("shoulder", "right")], float)
        tgt_el_l = rot_about_y(bpj[("elbow", "left")], sh_l, -ABDUCT_DEG)
        tgt_el_r = rot_about_y(bpj[("elbow", "right")], sh_r, +ABDUCT_DEG)
        tgt_wr_l = rot_about_y(bpj[("wrist", "left")], sh_l, -ABDUCT_DEG)
        tgt_wr_r = rot_about_y(bpj[("wrist", "right")], sh_r, +ABDUCT_DEG)
        tgt_lat_r = rot_about_y(np.array([-1.0, 0.0, 0.0]), np.zeros(3), +ABDUCT_DEG)
        tgt_lat_l = rot_about_y(np.array([1.0, 0.0, 0.0]), np.zeros(3), -ABDUCT_DEG)
        u_vec = lambda a: a / (np.linalg.norm(a) + 1e-9)
        tgt_arm_dir_r = u_vec(tgt_wr_r - tgt_el_r)
        tgt_arm_dir_l = u_vec(tgt_wr_l - tgt_el_l)

        # 초기값: 회전 합성(_compose_rodrigues)으로 외전·회외 기준 포즈 구성
        x0 = base_pose[arm_joints].copy()
        x0[2] = _compose_rodrigues(np.array([0.0, 0.0, np.radians(+ABDUCT_DEG)]), base_pose[16], smplx_skin)
        x0[3] = _compose_rodrigues(np.array([0.0, 0.0, np.radians(-ABDUCT_DEG)]), base_pose[17], smplx_skin)
        x0[4] = _compose_rodrigues(base_pose[18], np.array([np.radians(-85.0), 0.0, 0.0]), smplx_skin)
        x0[5] = _compose_rodrigues(base_pose[19], np.array([np.radians(-90.0), 0.0, 0.0]), smplx_skin)
        x0[6] = _compose_rodrigues(base_pose[20], np.array([np.radians(-85.0), 0.0, 0.0]), smplx_skin)
        x0[7] = _compose_rodrigues(base_pose[21], np.array([np.radians(-90.0), 0.0, 0.0]), smplx_skin)
        x_ref = x0.ravel().copy()

        def resid(x):
            p = base_pose.copy()
            p[arm_joints] = x.reshape(-1, 3)
            _, Jp = smplx_skin.pose_lbs(m, v0, J0, p, False)
            Jb = smplx_skin.to_bp3d(Jp, rg, tr, sc)
            e_sh_l = (Jb[16] - sh_l) * 2.5
            e_sh_r = (Jb[17] - sh_r) * 2.5
            e_el_l = (Jb[18] - tgt_el_l) * 3.0
            e_el_r = (Jb[19] - tgt_el_r) * 3.0
            e_wr_l = (Jb[20] - tgt_wr_l) * 4.0
            e_wr_r = (Jb[21] - tgt_wr_r) * 4.0
            rn = u_vec(np.cross(Jb[40] - Jb[21], Jb[46] - Jb[21]))
            ln = u_vec(np.cross(Jb[31] - Jb[20], Jb[25] - Jb[20]))
            r_lat = u_vec(Jb[54] - Jb[46])
            l_lat = u_vec(Jb[39] - Jb[31])
            e_ori = np.r_[
                (rn - np.array([0.0, -1.0, 0.0])) * 70.0,
                (ln - np.array([0.0, -1.0, 0.0])) * 70.0,
                (r_lat - tgt_lat_r) * 70.0,
                (l_lat - tgt_lat_l) * 70.0,
                (u_vec(Jb[43] - Jb[21]) - tgt_arm_dir_r) * 45.0,
                (u_vec(Jb[28] - Jb[20]) - tgt_arm_dir_l) * 45.0,
            ]
            w_reg = np.full_like(x, 1.0)
            w_reg[:6] = 6.0
            e_reg = (x - x_ref) * w_reg
            return np.r_[e_sh_l, e_sh_r, e_el_l, e_el_r, e_wr_l, e_wr_r, e_ori, e_reg]

        res = least_squares(resid, x_ref, max_nfev=500)
        pose = base_pose.copy()
        pose[arm_joints] = res.x.reshape(-1, 3)

        vp, Jp = smplx_skin.pose_lbs(m, v0, J0, pose, True)
        v20 = smplx_skin.to_bp3d(vp, rg, tr, sc)
        Jb = smplx_skin.to_bp3d(Jp, rg, tr, sc)
        sh_err = max(float(np.linalg.norm(Jb[16] - sh_l)), float(np.linalg.norm(Jb[17] - sh_r)))
        el_err = max(float(np.linalg.norm(Jb[18] - tgt_el_l)), float(np.linalg.norm(Jb[19] - tgt_el_r)))
        wr_err = max(float(np.linalg.norm(Jb[20] - tgt_wr_l)), float(np.linalg.norm(Jb[21] - tgt_wr_r)))
        print(f"   [BMI 20.0 | abduct {ABDUCT_DEG:.0f}° + supination + flat-hand] max sh={sh_err:.1f}mm, el={el_err:.1f}mm, wr={wr_err:.1f}mm")
        tm20 = trimesh.Trimesh(vertices=v20, faces=m["f"].astype(np.int32), process=False)
        basis_txt = f"SMPL-X 남성 전신 BMI 20.0 · 어깨벌림({ABDUCT_DEG:.0f}°)·회외·평탄손 골격 정합 (어깨 {sh_err:.1f}/팔꿈치 {el_err:.1f}/손목 {wr_err:.1f}mm)"
    else:
        tm20 = trimesh.load(str(SMPLX_DIR / "male_bmi20.obj"), process=False)
        basis_txt = f"SMPL-X 남성 전신 BMI {bmi_val} 정합 피부"

    meta = {
        "gender": "male",
        "bmi": 20.0,
        "stature_m": stature_m,
        "mass_kg": mass_kg,
        "basis": basis_txt,
    }
    return tm20, meta


def load_fma_excluding_eyeballs(fid: int) -> trimesh.Trimesh | None:
    """FMA:23881(skeletal system)의 partof 트리에 혼입된 양측 안구(12514/12515)·눈물샘(59101/59102) 메쉬를 제외하고 로드."""
    _, info = M.load_mesh(fid)
    if not isinstance(info, dict) or not info.get("partof"):
        m, _ = M.load_mesh(fid)
        return m
    eye_elems: set[str] = set()
    for efid in (12514, 12515, 58082, 58099, 58100, 58239, 58240, 58242, 58243, 58271, 58272, 58828, 58829, 59101, 59102):
        _, einfo = M.load_mesh(efid)
        if isinstance(einfo, dict):
            eye_elems |= set(einfo.get("partof", [])) | set(einfo.get("isa", []))
    obj_dir = fma_common.data_dir() / "bodyparts3d" / "partof_BP3D_4.0_obj_99"
    kept = [e for e in info["partof"] if e not in eye_elems]
    removed = len(info["partof"]) - len(kept)
    print(f"  [filter] FMA:{fid} 안구·눈물샘 요소 {removed}개 제외 (잔여 골격 요소 {len(kept)}개)")
    meshes = []
    for e in kept:
        p = obj_dir / f"{e}.obj"
        if p.exists():
            tm = trimesh.load(str(p), process=False)
            if isinstance(tm, trimesh.Trimesh) and len(tm.vertices) > 0:
                meshes.append(tm)
    return trimesh.util.concatenate(meshes) if meshes else None


def _make_hermite_tube(p0, t0, r0, p1, t1, r1, n_seg: int = 24, n_rad: int = 14) -> trimesh.Trimesh:
    """두 동맥 단면(p0/t0/r0 → p1/t1/r1)을 C¹ 3차 에르미트 관형 메쉬로 연속 연결."""
    p0, t0, p1, t1 = [np.asarray(x, dtype=np.float64) for x in (p0, t0, p1, t1)]
    dist = float(np.linalg.norm(p1 - p0))
    t0 = t0 / (np.linalg.norm(t0) + 1e-9) * (dist * 0.45)
    t1 = t1 / (np.linalg.norm(t1) + 1e-9) * (dist * 0.45)
    u_vals = np.linspace(-0.04, 1.04, n_seg)
    pts, tangents, radii = [], [], []
    for u in u_vals:
        u2, u3 = u * u, u * u * u
        pts.append((2*u3 - 3*u2 + 1)*p0 + (u3 - 2*u2 + u)*t0 + (-2*u3 + 3*u2)*p1 + (u3 - u2)*t1)
        tan = (6*u2 - 6*u)*p0 + (3*u2 - 4*u + 1)*t0 + (-6*u2 + 6*u)*p1 + (3*u2 - 2*u)*t1
        tangents.append(tan / (np.linalg.norm(tan) + 1e-9))
        uc = float(np.clip(u, 0.0, 1.0))
        radii.append(r0 * (1.0 - uc) + r1 * uc)
    ref = np.array([1.0, 0.0, 0.0]) if abs(tangents[0][0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    nrm = np.cross(tangents[0], ref)
    nrm /= np.linalg.norm(nrm) + 1e-9
    angles = np.linspace(0.0, 2.0 * np.pi, n_rad, endpoint=False)
    verts, faces = [], []
    for i in range(n_seg):
        if i > 0:
            nrm = nrm - np.dot(nrm, tangents[i]) * tangents[i]
            nrm /= np.linalg.norm(nrm) + 1e-9
        bnrm = np.cross(tangents[i], nrm)
        for a in angles:
            verts.append(pts[i] + radii[i] * (np.cos(a) * nrm + np.sin(a) * bnrm))
    for i in range(n_seg - 1):
        r0i, r1i = i * n_rad, (i + 1) * n_rad
        for j in range(n_rad):
            jn = (j + 1) % n_rad
            faces.append([r0i + j, r0i + jn, r1i + jn])
            faces.append([r0i + j, r1i + jn, r1i + j])
    return trimesh.Trimesh(vertices=np.asarray(verts, dtype=np.float64), faces=np.asarray(faces, dtype=np.int32), process=False)


def load_complete_systemic_artery() -> trimesh.Trimesh | None:
    """
    BodyParts3D 4.0 전신 체순환 동맥계 통합 로드:
    - isa + partof 전수 대조로 FMA:50720에 누락된 대동맥(상행·대동맥궁·하행흉부·복부), 액와·위팔동맥,
      손바닥동맥활·손가락/발가락동맥·늑간동맥 등 87개 FJ 요소 복원 (총 539개 고유 체순환 동맥 FJ)
    - 폐동맥(99개 FJ) 및 심장 방실·관상정맥동(29개 FJ) 제외
    - BodyParts3D 경부 단절부(좌·우 총경동맥 및 추골동맥) C¹ 에르미트 관형 브리지 보강
    """
    bp_dir = M.BP3D_DIR
    obj_dirs = [bp_dir / "isa_BP3D_4.0_obj_99", bp_dir / "partof_BP3D_4.0_obj_99"]

    def _read_tbl(fn: str):
        fma_fjs, fj_fmas, fma_nm = defaultdict(set), defaultdict(set), {}
        with open(bp_dir / fn, "r", encoding="utf-8", errors="ignore") as f:
            next(f)
            for ln in f:
                p = ln.rstrip("\n").split("\t")
                if len(p) >= 3:
                    fma_nm[p[0]] = p[1]
                    fma_fjs[p[0]].add(p[2])
                    fj_fmas[p[2]].add((p[0], p[1]))
        return fma_fjs, fj_fmas, fma_nm

    def _load_fj(fj: str):
        for d in obj_dirs:
            p = d / f"{fj}.obj"
            if p.exists():
                tm = trimesh.load(str(p), force="mesh", process=False)
                if isinstance(tm, trimesh.Trimesh) and len(tm.faces) > 0:
                    return tm
        return None

    def _stump(m: trimesh.Trimesh, end: str = "top", band_mm: float = 6.0):
        v = np.asarray(m.vertices, dtype=np.float64)
        if end == "top":
            z_ext = v[:, 2].max()
            sel = v[v[:, 2] >= z_ext - band_mm]
            sel_in = v[(v[:, 2] >= z_ext - 2.5 * band_mm) & (v[:, 2] <= z_ext - band_mm)]
            c = sel.mean(0)
            c_in = sel_in.mean(0) if len(sel_in) >= 3 else c - np.array([0.0, 0.0, 5.0])
            t = c - c_in
        else:
            z_ext = v[:, 2].min()
            sel = v[v[:, 2] <= z_ext + band_mm]
            sel_in = v[(v[:, 2] <= z_ext + 2.5 * band_mm) & (v[:, 2] >= z_ext + band_mm)]
            c = sel.mean(0)
            c_in = sel_in.mean(0) if len(sel_in) >= 3 else c + np.array([0.0, 0.0, 5.0])
            t = c_in - c
        r = float(np.median(np.linalg.norm(sel[:, :2] - c[:2], axis=1)))
        return c, t / (np.linalg.norm(t) + 1e-9), r

    isa_fjs, isa_fj_fmas, isa_nm = _read_tbl("isa_element_parts.txt")
    pof_fjs, pof_fj_fmas, pof_nm = _read_tbl("partof_element_parts.txt")

    pulm_fjs, art_all = set(), set()
    for fma_fjs, fma_nm in ((isa_fjs, isa_nm), (pof_fjs, pof_nm)):
        for fid, fjs in fma_fjs.items():
            low = fma_nm[fid].lower()
            if "pulmonary" in low and ("arter" in low or "trunk" in low):
                pulm_fjs |= fjs
            elif any(k in low for k in ("artery", "arteries", "aorta", "arterial", "celiac trunk")):
                if not any(b in low for b in ("vein", "venous", "nerve", "plexus", "lymph", "muscle", "ligament", "sheath", "groove", "sulcus", "canal", "foramen", "fossa", "sinus", "valve")):
                    art_all |= fjs

    heart_fjs = set(pof_fjs.get("FMA7088", set())) | set(isa_fjs.get("FMA7088", set()))
    heart_non_art = {
        fj for fj in heart_fjs
        if not any("coronary artery" in nm.lower() or nm.lower() == "artery" for _, nm in (isa_fj_fmas[fj] | pof_fj_fmas[fj]))
    }
    sys_fjs = sorted((art_all | set(pof_fjs.get("FMA45623", set()))) - pulm_fjs - heart_non_art)
    meshes = [m for fj in sys_fjs if (m := _load_fj(fj)) is not None]

    # 경부 총경동맥 & 추골동맥 연속 연결 브리지
    for low_fj, hi_fj in (("FJ3564", "FJ1682"), ("FJ3483", "FJ1682M")):
        ml, mh = _load_fj(low_fj), _load_fj(hi_fj)
        if ml is not None and mh is not None:
            c0, t0, r0 = _stump(ml, "top")
            c1, t1, r1 = _stump(mh, "bottom")
            meshes.append(_make_hermite_tube(c0, t0, max(2.8, min(4.2, r0)), c1, t1, max(2.4, min(3.8, r1)), 24, 14))
    sub_m, _ = M.load_mesh(3951)
    if sub_m is not None:
        sub_v = np.asarray(sub_m.vertices, dtype=np.float64)
        for side_sgn, hi_fj in ((-1.0, "FJ1725"), (+1.0, "FJ1725M")):
            mh = _load_fj(hi_fj)
            if mh is not None:
                c1, t1, r1 = _stump(mh, "bottom")
                sv = sub_v[(sub_v[:, 0] * side_sgn > 20.0) & (sub_v[:, 0] * side_sgn < 42.0)]
                if len(sv) > 5:
                    c0 = sv[np.argsort(sv[:, 2])[-12:]].mean(0)
                    r_v = max(1.6, min(2.3, r1))
                    meshes.append(_make_hermite_tube(c0, np.array([0.0, 0.15, 1.0]), r_v, c1, t1, r_v, 20, 12))
    return trimesh.util.concatenate(meshes) if meshes else None


def load_complete_systemic_vein() -> tuple[trimesh.Trimesh | None, dict]:
    """
    BodyParts3D 4.0 전신 체순환 정맥계 통합 로드:
    - isa + partof 전수 대조로 FMA:50723/45626/4720/10951 전신 체순환 정맥(320개 고유 FJ) 복원
    - 폐정맥(92개 FJ), 심장 방실(76개 FJ), 간 실질(hepatovenous segment 8개 FJ), 동맥 중복 제외
    - 양측 내경정맥(FJ3585/FJ3485)을 경동맥초 후외측 주행을 따라 두개저 경정맥공(Z=1482mm)까지 C¹ 에르미트 연장
    - 28° 어깨벌림용 정맥 액와·위팔·요측/척측피정맥 회랑 cKDTree 함께 반환
    """
    bp_dir = M.BP3D_DIR
    obj_dirs = [bp_dir / "isa_BP3D_4.0_obj_99", bp_dir / "partof_BP3D_4.0_obj_99"]

    def _read_tbl(fn: str):
        fma_fjs, fj_fmas, fma_nm = defaultdict(set), defaultdict(set), {}
        with open(bp_dir / fn, "r", encoding="utf-8", errors="ignore") as f:
            next(f)
            for ln in f:
                p = ln.rstrip("\n").split("\t")
                if len(p) >= 3:
                    fma_nm[p[0]] = p[1]
                    fma_fjs[p[0]].add(p[2])
                    fj_fmas[p[2]].add((p[0], p[1]))
        return fma_fjs, fj_fmas, fma_nm

    def _load_fj(fj: str):
        for d in obj_dirs:
            p = d / f"{fj}.obj"
            if p.exists():
                tm = trimesh.load(str(p), force="mesh", process=False)
                if isinstance(tm, trimesh.Trimesh) and len(tm.faces) > 0:
                    return tm
        return None

    isa_fjs, isa_fj_fmas, isa_nm = _read_tbl("isa_element_parts.txt")
    pof_fjs, pof_fj_fmas, pof_nm = _read_tbl("partof_element_parts.txt")

    pulm_v_fjs, vein_all = set(), set()
    for fma_fjs, fma_nm in ((isa_fjs, isa_nm), (pof_fjs, pof_nm)):
        for fid, fjs in fma_fjs.items():
            low = fma_nm[fid].lower()
            if "pulmonary" in low and ("vein" in low or "venous" in low):
                pulm_v_fjs |= fjs
            elif any(k in low for k in ("vein", "venous", "vena cava", "venae cavae", "azygos", "hemiazygos", "saphenous", "portal vein")):
                if not any(b in low for b in ("artery", "arteries", "arterial", "nerve", "plexus", "lymph", "muscle", "ligament", "sheath", "groove", "sulcus", "canal", "foramen", "fossa", "valve", "wall of", "lumen of", "endothelium", "hepatovenous")):
                    vein_all |= fjs

    heart_fjs = set(pof_fjs.get("FMA7088", set())) | set(isa_fjs.get("FMA7088", set()))
    heart_non_vein = {
        fj for fj in heart_fjs
        if not any("vein" in nm.lower() or "coronary sinus" in nm.lower() for _, nm in (isa_fj_fmas[fj] | pof_fj_fmas[fj]))
    }
    liver_parenchyma = {
        fj for fj in vein_all
        if any("hepatovenous" in nm.lower() for _, nm in (isa_fj_fmas[fj] | pof_fj_fmas[fj]))
        and not any("hepatic vein" in nm.lower() or "portal vein" in nm.lower() or nm.lower() == "vein" for _, nm in (isa_fj_fmas[fj] | pof_fj_fmas[fj]))
    }
    art_fjs = set(isa_fjs.get("FMA50720", set()))
    sys_vein_fjs = sorted(vein_all - pulm_v_fjs - heart_non_vein - liver_parenchyma - art_fjs)
    meshes = [m for fj in sys_vein_fjs if (m := _load_fj(fj)) is not None]

    for fj, sgn in (("FJ3585", -1.0), ("FJ3485", +1.0)):
        mj = _load_fj(fj)
        if mj is not None:
            v = np.asarray(mj.vertices, dtype=np.float64)
            z_max = v[:, 2].max()
            sel = v[v[:, 2] >= z_max - 6.0]
            sel_in = v[(v[:, 2] >= z_max - 15.0) & (v[:, 2] <= z_max - 6.0)]
            c0 = sel.mean(0)
            c_in = sel_in.mean(0) if len(sel_in) >= 3 else c0 - np.array([0.0, 0.0, 5.0])
            t0 = (c0 - c_in) / (np.linalg.norm(c0 - c_in) + 1e-9)
            r0 = max(3.8, min(4.5, float(np.median(np.linalg.norm(sel[:, :2] - c0[:2], axis=1)))))
            # Run IJV posterolateral to CCA/ICA and anterior to cervical transverse processes up to jugular foramen
            c1 = np.array([sgn * 38.0, -98.0, 1484.0])
            t1 = np.array([sgn * 0.08, 0.16, 0.98])
            meshes.append(_make_hermite_tube(c0, t0, r0, c1, t1, 3.6, 24, 14))

    if not meshes:
        return None, {}
    merged = trimesh.util.concatenate(meshes)
    # 상지 정맥 회랑(액와·위팔·전완·손 전체)만 분리해 표재정맥(basilic/cephalic/median cubital)까지 전 구간 강체 외전(w=1.0) 보장
    lat_td_fjs = {"FJ2233", "FJ2285", "FJ2254", "FJ2306"}  # lateral thoracic + thoracodorsal veins
    ul_vein_fjs, thoracic_vein_fjs = set(), set()
    for fma_fjs, fma_nm in ((isa_fjs, isa_nm), (pof_fjs, pof_nm)):
        for fid, fjs in fma_fjs.items():
            low = fma_nm[fid].lower()
            if any(k in low for k in ("axillary vein", "brachial vein", "cephalic vein", "basilic vein", "median cubital", "median antebrachial", "radial vein", "ulnar vein", "palmar", "dorsal venous network of hand", "digital vein")):
                if "plantar" not in low and "foot" not in low and "toe" not in low:
                    ul_vein_fjs |= fjs
            if any(k in low for k in ("intercostal vein", "azygos vein", "hemiazygos vein", "internal thoracic vein", "subcostal vein")):
                thoracic_vein_fjs |= fjs
    ul_vein_fjs -= (thoracic_vein_fjs | lat_td_fjs)
    ul_pts = np.vstack([np.asarray(m.vertices, dtype=np.float64) for fj in sorted(ul_vein_fjs) if (m := _load_fj(fj)) is not None])
    th_pts = np.vstack([np.asarray(m.vertices, dtype=np.float64) for fj in sorted(thoracic_vein_fjs) if (m := _load_fj(fj)) is not None])
    lt_pts = np.vstack([np.asarray(m.vertices, dtype=np.float64) for fj in sorted(lat_td_fjs) if (m := _load_fj(fj)) is not None])
    rib_m, _ = M.load_mesh(7480)
    rib_v = np.asarray(rib_m.vertices, dtype=np.float64) if rib_m is not None else np.zeros((1, 3))
    ax_r = ul_pts[(ul_pts[:, 0] < -72) & (ul_pts[:, 2] > 650) & (ul_pts[:, 2] < 1375)]
    ax_l = ul_pts[(ul_pts[:, 0] >  72) & (ul_pts[:, 2] > 650) & (ul_pts[:, 2] < 1375)]
    corridor = {
        "ax_br_right": cKDTree(ax_r[::2]) if len(ax_r) > 0 else None,
        "ax_br_left": cKDTree(ax_l[::2]) if len(ax_l) > 0 else None,
        "thoracic_lock": cKDTree(th_pts[::2]) if len(th_pts) > 0 else None,
        "lat_td_tree": cKDTree(lt_pts) if len(lt_pts) > 0 else None,
        "rib_v": rib_v,
        "rib_tree": cKDTree(rib_v) if len(rib_v) > 1 else None,
    }
    return merged, corridor


def load_anatomy_layers(skin_tm: trimesh.Trimesh, bpj: dict) -> tuple[list[dict], np.ndarray, float]:
    """전신 해부 계층(피부·축성/사지/손/발 골격·혈관·신경·장기) 로드, 어깨벌림 동기화 및 경량화."""
    bone_trees = build_bone_region_trees()
    layer_specs = [
        # (id, group, label, fma_ids, color, opacity, voxel_mm, default_vis, abduct_mode)
        ("skeleton_axial", "skeleton", "축성 골격 (두개·척주·흉곽·골반·견갑·쇄골)", [23881, 13394, 13321], "#ede3c8", 0.96, 6.0, True, "none"),
        ("teeth", "skeleton", "치아 (상악·하악 영구치 28치, Teeth)", [12516], "#f7f5ed", 0.98, 1.5, True, "none"),
        ("cartilage", "skeleton", "연골계 (비·이개·후두·늑연골·추간판, Cartilage)", [59502, 52781, 55108, 55130, 7591, 67396], "#93c5fd", 0.85, 2.0, True, "none"),
        ("skeleton_upper", "skeleton", "상지 긴뼈 (위팔뼈·노뼈·자뼈)", [13303, 23463, 23466], "#ebe0c4", 0.96, 3.5, True, "arm"),
        ("skeleton_hand", "skeleton", "손 골격 (손바닥/손목뼈·손허리뼈·손가락뼈)", [23889, 9612, 23914], "#f2e8cf", 0.98, 1.8, True, "arm"),
        ("skeleton_lower", "skeleton", "하지 긴뼈 (넙다리·정강·종아리·무릎뼈)", [9611, 24476, 24479, 24485], "#ebe0c4", 0.96, 4.0, True, "none"),
        ("skeleton_foot", "skeleton", "발 골격 (발바닥/발목뼈·발허리뼈·발가락뼈)", [24491, 24492, 24493], "#f2e8cf", 0.98, 2.0, True, "none"),
        ("muscle_trunk", "muscle", "두경부·체간 근육 (두부·경부·흉부·복부·척주·골반)", [9616, 9617, 9619, 9620, 22594, 19086], "#b84a48", 0.42, 7.5, True, "none"),
        ("muscle_upper", "muscle", "상지 근육 (어깨·위팔·아래팔·손)", [9621], "#c25450", 0.42, 6.5, True, "smooth"),
        ("muscle_lower", "muscle", "하지 근육 (볼기·허벅지·종아리·발)", [9622], "#b84a48", 0.42, 7.5, True, "none"),
        ("artery", "vessel", "동맥계 (Arterial system)", [50720, 45623, 3734], "#dc2626", 0.94, 5.5, True, "smooth"),
        ("vein", "vessel", "정맥계 (Venous system)", [50723, 45626, 4720, 10951], "#1d4ed8", 0.90, 6.5, True, "smooth"),
        ("suprascapular_artery", "vessel", "견갑상동맥 (Suprascapular artery)", [10663], "#ef4444", 0.96, 1.5, True, "none"),
        ("suprascapular_vein", "vessel", "견갑상정맥 (Suprascapular vein)", [14319], "#2563eb", 0.94, 1.5, True, "none"),
        ("nerve", "nerve", "신경계 (Nervous system)", [7157], "#facc15", 0.92, 5.5, True, "smooth"),
        ("brain", "organ", "뇌 (Brain)", [50801], "#f5c2b8", 0.90, 5.5, True, "none"),
        ("heart", "organ", "심장 (Heart)", [7088], "#be123c", 0.95, 4.5, True, "none"),
        ("lungs", "organ", "폐 (Lungs)", [7309, 7310], "#f472b6", 0.65, 6.0, True, "none"),
        ("liver", "organ", "간 (Liver)", [7197], "#92400e", 0.88, 5.5, True, "none"),
        ("stomach", "organ", "위 (Stomach)", [7148], "#d97706", 0.88, 5.0, True, "none"),
        ("spleen", "organ", "비장 (Spleen)", [7196], "#7c3aed", 0.92, 4.0, True, "none"),
        ("kidneys", "organ", "신장 (좌·우 신장, Kidneys)", [7203], "#9f4a3f", 0.90, 3.0, True, "none"),
        ("intestines", "organ", "소장·대장 (Intestines)", [7200, 7201], "#ca8a04", 0.78, 7.0, True, "none"),
        ("diaphragm", "organ", "횡격막 (Diaphragm)", [13295], "#fb7185", 0.65, 5.5, False, "none"),
        ("trachea", "organ", "기관 (Trachea)", [7394], "#38bdf8", 0.90, 4.0, True, "none"),
    ]

    raw_layers = []
    # Skin first (no decimation: 10,475 verts is already super light & smooth)
    skin_v = to_view(skin_tm.vertices)
    skin_f = np.asarray(skin_tm.faces, dtype=np.uint32)
    center = (skin_v.min(0) + skin_v.max(0)) / 2.0
    size = float((skin_v.max(0) - skin_v.min(0)).max())

    raw_layers.append({
        "id": "skin_bmi20",
        "group": "skin",
        "label": f"체표 피부 (SMPL-X BMI 20 남성 · 어깨벌림 {ABDUCT_DEG:.0f}°)",
        "fma": "SMPL-X / FMA:7163",
        "color": "#e5b899",
        "opacity": 0.34,
        "visible": True,
        "v": (skin_v - center).astype(np.float32),
        "f": skin_f,
    })

    for lid, grp, label, fids, color, opacity, voxel_mm, vis, abd_mode in layer_specs:
        parts = []
        vein_corridor = None
        if lid == "artery":
            m_art = load_complete_systemic_artery()
            if m_art is not None and len(m_art.vertices) > 0:
                parts.append(m_art)
        elif lid == "vein":
            m_vein, vein_corridor = load_complete_systemic_vein()
            if m_vein is not None and len(m_vein.vertices) > 0:
                parts.append(m_vein)
        else:
            for fid in fids:
                m = load_fma_excluding_eyeballs(fid) if fid == 23881 else M.load_mesh(fid)[0]
                if m is not None and len(m.vertices) > 0:
                    parts.append(m)
        if not parts:
            print(f"[warn] layer {lid} skipped (no mesh)")
            continue
        merged = parts[0] if len(parts) == 1 else trimesh.util.concatenate(parts)
        if lid in BONE_TARGET_FACES:
            v_dec, f_dec = smooth_decimate_bone(merged, BONE_TARGET_FACES[lid], taubin_iter=10)
        elif lid in VESSEL_QEM_TARGETS:
            t_faces, t_iter = VESSEL_QEM_TARGETS[lid]
            v_dec, f_dec = smooth_decimate_bone(merged, t_faces, taubin_iter=t_iter)
        else:
            v_dec, f_dec = decimate_trimesh(merged, voxel_mm)
        if abd_mode == "arm":
            v_dec = abduct_arm_vertices(v_dec, bpj, ABDUCT_DEG, smooth_trunk=False)
        elif abd_mode == "smooth":
            bt = {**bone_trees, **vein_corridor} if (lid == "vein" and vein_corridor) else bone_trees
            v_orig_tmp = np.asarray(v_dec, dtype=np.float64)
            v_dec = abduct_arm_vertices(v_orig_tmp, bpj, ABDUCT_DEG, smooth_trunk=True, bone_trees=bt, is_artery=(lid in ("artery", "vein")))
            if lid == "vein" and vein_corridor and vein_corridor.get("thoracic_lock") is not None:
                d_th, _ = vein_corridor["thoracic_lock"].query(v_orig_tmp)
                lock_w = np.clip((7.0 - d_th) / 3.0, 0.0, 1.0) * (np.abs(v_orig_tmp[:, 0]) < 142.0).astype(np.float64)
                v_dec = v_dec * (1.0 - lock_w[:, None]) + v_orig_tmp * lock_w[:, None]
            if lid == "vein" and vein_corridor and vein_corridor.get("lat_td_tree") is not None and vein_corridor.get("rib_tree") is not None:
                d_lt, _ = vein_corridor["lat_td_tree"].query(v_orig_tmp)
                on_lt = np.clip((6.0 - d_lt) / 2.5, 0.0, 1.0)
                if np.any(on_lt > 1e-3):
                    d_r, idx_r = vein_corridor["rib_tree"].query(v_orig_tmp)
                    near_r = vein_corridor["rib_v"][idx_r]
                    vec_r = v_orig_tmp - near_r
                    v_hug = near_r + (vec_r / (np.linalg.norm(vec_r, axis=1, keepdims=True) + 1e-9)) * np.minimum(d_r, 6.5)[:, None]
                    u_z = np.clip((v_orig_tmp[:, 2] - 1245.0) / (1305.0 - 1245.0), 0.0, 1.0)
                    a_top = u_z * u_z * (3.0 - 2.0 * u_z)
                    v_lt_tgt = v_dec * a_top[:, None] + v_hug * (1.0 - a_top[:, None])
                    v_dec = v_dec * (1.0 - on_lt[:, None]) + v_lt_tgt * on_lt[:, None]
        v_view = (to_view(v_dec) - center).astype(np.float32)
        print(f"  [layer] {lid:16s} | raw={len(merged.faces):7d} -> dec={len(f_dec):6d} faces ({len(v_dec):6d} verts)")
        raw_layers.append({
            "id": lid,
            "group": grp,
            "label": label,
            "fma": ", ".join(f"FMA:{x}" for x in fids),
            "color": color,
            "opacity": opacity,
            "visible": vis,
            "v": v_view,
            "f": f_dec,
        })

    encoded_layers = []
    for L in raw_layers:
        encoded_layers.append({
            "id": L["id"],
            "group": L["group"],
            "label": L["label"],
            "fma": L["fma"],
            "color": L["color"],
            "opacity": L["opacity"],
            "visible": L["visible"],
            "pos": b64_arr(L["v"], "<f4"),
            "idx": b64_arr(L["f"], "<u4"),
        })
    return encoded_layers, center, size


def build_fast_fma_centroids(fma_ids: set[int]) -> dict[int, np.ndarray]:
    """FMA ID별 BodyParts3D 오른쪽(또는 정중) 대표 중심점 계산 (빠른 캐시)."""
    centroids: dict[int, np.ndarray] = {}
    for fid in sorted(fma_ids):
        try:
            m, _ = M.load_mesh(fid, "right")
            if m is None or len(m.vertices) == 0:
                m, _ = M.load_mesh(fid)
            if m is None or len(m.vertices) == 0:
                continue
            v = np.asarray(m.vertices, dtype=np.float64)
            # 큰 전신 계통 메쉬(예: 100k+ 정점)는 제외
            if (v.max(0) - v.min(0)).max() > 750.0:
                continue
            # 오른쪽 정점 우선
            vr = v[v[:, 0] <= 15.0]
            if len(vr) >= 10:
                centroids[fid] = vr.mean(0)
            else:
                centroids[fid] = v.mean(0)
        except Exception:
            continue
    return centroids


def locate_all_361_points(
    points_data: list[dict],
    fma_rows: list[dict],
    skin_tm: trimesh.Trimesh,
    center: np.ndarray,
    bpj: dict,
) -> tuple[dict[str, dict], dict[str, list[dict]]]:
    """
    361개 경혈 전체의 BMI 25 남성 피부 3D 좌표 + 내향 자침 법선 벡터 계산.
    - Tier A: acupoint_locate.py 정위 (33혈)
    - Tier B: acupoint_fma_mapping.json FMA 구조 중심점 → BMI 25 피부 투영 + 경맥 순차 보정 (328혈)
    """
    skin_v = np.asarray(skin_tm.vertices, dtype=np.float64)
    skin_n = np.asarray(skin_tm.vertex_normals, dtype=np.float64)
    skin_tree = cKDTree(skin_v)

    # FMA 매핑을 경혈 코드별로 정리
    by_code_fma: dict[str, list[dict]] = defaultdict(list)
    unique_fmas: set[int] = set()
    for row in fma_rows:
        code = str(row.get("code") or "").strip().upper()
        fid = row.get("fma_id")
        if code and fid:
            by_code_fma[code].append({
                "cat": row.get("category") or "",
                "kr": row.get("term_kr") or "",
                "en": row.get("term_en") or "",
                "fma_id": int(fid),
                "fma_label": row.get("fma_label") or "",
            })
            unique_fmas.add(int(fid))

    # Tier A: acupoint_locate.py
    tier_a_pts: dict[str, tuple[np.ndarray, str]] = {}
    for attr in dir(AL):
        if attr.startswith("loc_"):
            code = attr[4:].upper()
            try:
                p_bp3d, _, basis = getattr(AL, attr)()
                tier_a_pts[code] = (np.asarray(p_bp3d, dtype=np.float64), str(basis))
            except Exception as exc:
                print(f"  [warn] Tier A {code} failed: {exc}")
    print(f"  [locate] Tier A osteometric points: {len(tier_a_pts)}")

    # Tier B: FMA mesh centroids
    print(f"  [locate] computing centroids for {len(unique_fmas)} unique FMA structures...")
    fma_cent = build_fast_fma_centroids(unique_fmas)
    print(f"  [locate] resolved {len(fma_cent)} FMA mesh centroids")

    sh_map = {
        "right": np.asarray(bpj[("shoulder", "right")], dtype=np.float64),
        "left": np.asarray(bpj[("shoulder", "left")], dtype=np.float64),
    }

    def snap_to_bmi25_skin(pt_rest: np.ndarray, mer: str, push_dir: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """회전 전(rest) BP3D 좌표를 받아 상지 캡슐 가중치로 1회만 외전·방향 회전 후 BMI 25 피부에 투영."""
        p = np.asarray(pt_rest, dtype=np.float64).copy()
        d = MERIDIAN_SURFACE_DIR.get(mer, np.array([-0.5, -0.8, 0.0])).copy()
        side, sgn = ("right", 1.0) if p[0] <= 0.0 else ("left", -1.0)
        if side == "left":
            d[0] = -d[0]
        w = float(arm_weight(p[None], bpj, side)[0])
        if w > 1e-4:
            p = rot_about_y(p, sh_map[side], sgn * ABDUCT_DEG * w)
            d = rot_about_y(d, np.zeros(3), sgn * ABDUCT_DEG * w)
        if mer in ("CV", "GV"):
            p[0] = 0.0
        q = p + d * 28.0 if push_dir else p
        if mer in ("CV", "GV"):
            q[0] = 0.0
        _, idx = skin_tree.query(q)
        sv = skin_v[idx]
        sn = skin_n[idx]
        inward = -sn / (np.linalg.norm(sn) + 1e-9)
        return sv, inward

    # 3D 골격 축성 정중선 기준점 산출 (CV 24혈 · GV 28혈 직접 3D 골격 정위용)
    def build_midline_skeletal_points() -> dict[str, tuple[np.ndarray, str]]:
        out: dict[str, tuple[np.ndarray, str]] = {}
        try:
            pel = np.asarray(M.load_mesh(9578)[0].vertices, dtype=np.float64)
            rib = np.asarray(M.load_mesh(7480)[0].vertices, dtype=np.float64)
            sku = np.asarray(M.load_mesh(46565)[0].vertices, dtype=np.float64)
            ver = np.asarray(M.load_mesh(13478)[0].vertices, dtype=np.float64)

            # 앞정중선(CV): 치골결합 상연(CV02) ~ 배꼽(CV08) ~ 검상돌기(CV15) ~ 목패임(CV22) ~ 턱끝(CV24)
            pel_ant = pel[(np.abs(pel[:, 0]) < 20) & (pel[:, 1] < np.percentile(pel[:, 1], 20))]
            z_pubis = float(pel_ant[:, 2].min()) + 20.0
            y_pubis = float(pel_ant[:, 1].min())
            rib_ant = rib[(np.abs(rib[:, 0]) < 20) & (rib[:, 1] < np.percentile(rib[:, 1], 25))]
            z_xiphoid = float(rib_ant[:, 2].min()) + 45.0
            z_jugular = float(rib_ant[:, 2].max()) - 12.0
            y_sternum = float(rib_ant[:, 1].min())
            z_umbil = z_pubis + (z_xiphoid - z_pubis) * (5.0 / 13.0)
            z_chin = float(sku[:, 2].min()) + 18.0
            y_chin = float(sku[sku[:, 2] < z_chin + 25][:, 1].min())

            # CV02..CV08 (5촌), CV08..CV15 (7촌), CV15..CV22 (9촌), CV22..CV24
            cv_z = {
                1: z_pubis - 45.0,
                2: z_pubis,
                3: z_pubis + (z_umbil - z_pubis) * 0.20,
                4: z_pubis + (z_umbil - z_pubis) * 0.40,
                5: z_pubis + (z_umbil - z_pubis) * 0.60,
                6: z_pubis + (z_umbil - z_pubis) * 0.70,
                7: z_pubis + (z_umbil - z_pubis) * 0.80,
                8: z_umbil,
                9: z_umbil + (z_xiphoid - z_umbil) * (1.0 / 7.0),
                10: z_umbil + (z_xiphoid - z_umbil) * (2.0 / 7.0),
                11: z_umbil + (z_xiphoid - z_umbil) * (3.0 / 7.0),
                12: z_umbil + (z_xiphoid - z_umbil) * (4.0 / 7.0),
                13: z_umbil + (z_xiphoid - z_umbil) * (5.0 / 7.0),
                14: z_umbil + (z_xiphoid - z_umbil) * (6.0 / 7.0),
                15: z_xiphoid,
                16: z_xiphoid + (z_jugular - z_xiphoid) * 0.08,
                17: z_xiphoid + (z_jugular - z_xiphoid) * 0.25,
                18: z_xiphoid + (z_jugular - z_xiphoid) * 0.42,
                19: z_xiphoid + (z_jugular - z_xiphoid) * 0.58,
                20: z_xiphoid + (z_jugular - z_xiphoid) * 0.75,
                21: z_xiphoid + (z_jugular - z_xiphoid) * 0.88,
                22: z_jugular,
                23: z_jugular + (z_chin - z_jugular) * 0.65,
                24: z_chin,
            }
            for num, z in cv_z.items():
                code = f"CV{num:02d}"
                y_est = y_chin if num >= 23 else (y_sternum if num >= 15 else y_pubis)
                out[code] = (np.array([0.0, y_est - 25.0, z]), f"3D 골격 앞정중선 기준점(치골·검상돌기·목패임·하악) 정위(B1)")

            # 뒤정중선(GV): 꼬리뼈(GV01) ~ 척주(GV02~GV14) ~ 뒤통수융기(GV17) ~ 정수리(GV20) ~ 인중(GV26)
            z_ver_min, z_ver_max = float(ver[:, 2].min()), float(ver[:, 2].max())
            y_ver_post = float(ver[:, 1].max())
            z_sku_top = float(sku[:, 2].max())
            y_sku_post = float(sku[:, 1].max())
            y_sku_ant = float(sku[:, 1].min())
            for num in range(1, 15):
                frac = (num - 1) / 13.0
                z = z_ver_min + frac * (z_ver_max - z_ver_min - 40.0)
                out[f"GV{num:02d}"] = (np.array([0.0, y_ver_post + 25.0, z]), "3D 척주 가시돌기 뒤정중선 기준점 정위(B1)")
            # 두부 정중선 아치 (GV15~GV28)
            sku_c = np.array([0.0, 0.5 * (y_sku_ant + y_sku_post), z_ver_max + 25.0])
            r_y = 0.5 * (y_sku_post - y_sku_ant) + 25.0
            r_z = (z_sku_top - sku_c[2]) + 25.0
            # 각도: GV15(뒤목 15°) → GV20(정수리 90°) → GV24(앞이마 145°) → GV26(인중 185°) → GV28(200°)
            gv_angles = {15: 8, 16: 22, 17: 38, 18: 55, 19: 72, 20: 90, 21: 108, 22: 124, 23: 138, 24: 150, 25: 175, 26: 185, 27: 192, 28: 198}
            for num, deg in gv_angles.items():
                th = np.radians(deg)
                pt = np.array([0.0, sku_c[1] + r_y * np.cos(th), sku_c[2] + r_z * np.sin(th)])
                out[f"GV{num:02d}"] = (pt, "3D 두개골 정중선 아치 기준점 정위(B1)")
        except Exception as exc:
            print(f"  [warn] midline skeletal build skipped: {exc}")
        return out

    midline_skeletal = build_midline_skeletal_points()
    print(f"  [locate] 3D skeletal midline points (CV/GV): {len(midline_skeletal)}")

    # 1차 좌표 계산 (회전 전 rest 좌표를 반드시 함께 저장해 2차 보간 시 이중 회전 방지)
    raw_coords: dict[str, dict] = {}
    for pt in points_data:
        code = pt["code"].upper()
        mer = pt["meridian_ab"].upper()
        if code in tier_a_pts:
            p0, basis = tier_a_pts[code]
            sv, inward = snap_to_bmi25_skin(p0, mer, push_dir=False)
            raw_coords[code] = {"bp3d": sv, "rest": p0, "inward": inward, "tier": "A", "basis": basis}
            continue
        if code in midline_skeletal:
            p0, basis = midline_skeletal[code]
            sv, inward = snap_to_bmi25_skin(p0, mer, push_dir=False)
            raw_coords[code] = {"bp3d": sv, "rest": p0, "inward": inward, "tier": "A", "basis": basis}
            continue

        # Tier B: 3D 골격(뼈 가중치 3.0) > 근육(1.8) > 신경·혈관(1.0) FMA 구조 중심점 가중평균
        structs = by_code_fma.get(code, [])
        pts_list, w_list = [], []
        for s in structs:
            c = fma_cent.get(s["fma_id"])
            if c is None:
                continue
            w = 3.0 if s["cat"] == "뼈" else (1.8 if s["cat"] == "근육" else 1.0)
            pts_list.append(c)
            w_list.append(w)
        if pts_list:
            arr = np.asarray(pts_list, dtype=np.float64)
            w_arr = np.asarray(w_list, dtype=np.float64)
            # 중앙값 기준 이상치 제거
            med = np.median(arr, axis=0)
            dists = np.linalg.norm(arr - med, axis=1)
            keep = dists <= max(160.0, np.percentile(dists, 75) + 40.0)
            anchor = np.average(arr[keep], axis=0, weights=w_arr[keep])
            sv, inward = snap_to_bmi25_skin(anchor, mer, push_dir=True)
            raw_coords[code] = {
                "bp3d": sv,
                "rest": anchor,
                "inward": inward,
                "tier": "B",
                "basis": f"FMA 매핑 구조({int(keep.sum())}개) 중심점 → BMI 25 남성 피부 투영(B1)",
            }

    # 2차: 누락 혈위는 rest 공간에서만 인접 경혈 보간·외삽 후 1회만 외전 및 BMI 25 피부 투영
    by_mer: dict[str, list[dict]] = defaultdict(list)
    for pt in points_data:
        by_mer[pt["meridian_ab"].upper()].append(pt)
    for mer, plist in by_mer.items():
        plist.sort(key=lambda x: int(re.sub(r"[^0-9]", "", x["code"]) or 0))
        known_idxs = [i for i, p in enumerate(plist) if p["code"].upper() in raw_coords]
        for i, p in enumerate(plist):
            code = p["code"].upper()
            if code in raw_coords:
                continue
            if not known_idxs:
                p_interp = np.array([-50.0, -80.0, 1000.0])
            else:
                prevs = [k for k in known_idxs if k < i]
                nexts = [k for k in known_idxs if k > i]
                if prevs and nexts:
                    k0, k1 = prevs[-1], nexts[0]
                    alpha = (i - k0) / (k1 - k0)
                    r0 = raw_coords[plist[k0]["code"].upper()]["rest"]
                    r1 = raw_coords[plist[k1]["code"].upper()]["rest"]
                    p_interp = (1.0 - alpha) * r0 + alpha * r1
                elif prevs:
                    r_last = raw_coords[plist[prevs[-1]]["code"].upper()]["rest"]
                    if len(prevs) >= 2:
                        r_prev = raw_coords[plist[prevs[-2]]["code"].upper()]["rest"]
                        step_dir = r_last - r_prev
                        step_dir = step_dir / (np.linalg.norm(step_dir) + 1e-9) * 18.0
                    else:
                        step_dir = np.array([0.0, 0.0, -18.0])
                    p_interp = r_last + step_dir * (i - prevs[-1])
                else:
                    r_first = raw_coords[plist[nexts[0]]["code"].upper()]["rest"]
                    if len(nexts) >= 2:
                        r_next = raw_coords[plist[nexts[1]]["code"].upper()]["rest"]
                        step_dir = r_first - r_next
                        step_dir = step_dir / (np.linalg.norm(step_dir) + 1e-9) * 18.0
                    else:
                        step_dir = np.array([0.0, 0.0, 18.0])
                    p_interp = r_first + step_dir * (nexts[0] - i)
            sv, inward = snap_to_bmi25_skin(p_interp, mer, push_dir=True)
            raw_coords[code] = {
                "bp3d": sv,
                "rest": p_interp,
                "inward": inward,
                "tier": "B",
                "basis": "동일 경맥 인접 FMA 정위 경혈(rest 공간) 보간 → BMI 25 남성 피부 투영(B1)",
            }

    # 화면 좌표 변환
    out_coords: dict[str, dict] = {}
    for code, rec in raw_coords.items():
        v_pos = (to_view(rec["bp3d"]) - center).round(2).tolist()
        v_in = to_view(rec["inward"])
        v_in = (v_in / (np.linalg.norm(v_in) + 1e-9)).round(4).tolist()
        out_coords[code] = {
            "pos": v_pos,
            "inward": v_in,
            "bp3d": rec["bp3d"].round(1).tolist(),
            "tier": rec["tier"],
            "basis": rec["basis"],
        }

    # 경혈별 FMA 목록 중복 제거
    dedup_fma: dict[str, list[dict]] = {}
    for code, lst in by_code_fma.items():
        seen = set()
        clean = []
        for item in lst:
            k = (item["fma_id"], item["cat"])
            if k not in seen:
                seen.add(k)
                clean.append(item)
        dedup_fma[code] = clean

    return out_coords, dedup_fma


def load_depth_means() -> dict[str, float]:
    """자입깊이_문헌평균_추정.json에서 경혈별 문헌 평균 자입깊이(mm) 추출."""
    if not DEPTH_JSON.exists():
        return {}
    try:
        d = json.loads(DEPTH_JSON.read_text(encoding="utf-8"))
        out = {}
        rows = d if isinstance(d, list) else d.get("rows") or d.get("points") or list(d.values())
        if isinstance(rows, dict):
            for k, v in rows.items():
                if isinstance(v, dict):
                    val = v.get("mean_mm") or v.get("avg_mm") or v.get("depth_mm")
                    if val:
                        out[k.upper()] = float(val)
        elif isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict):
                    code = str(r.get("code") or "").upper()
                    val = r.get("mean_mm") or r.get("avg_mm") or r.get("depth_mm")
                    if code and val:
                        out[code] = float(val)
        return out
    except Exception:
        return {}


def main():
    print("1. acupoint-handbook.html 361경혈 데이터 파싱...")
    hb_txt = HANDBOOK_HTML.read_text(encoding="utf-8")
    points_data = json.loads(re.search(r"const POINTS_DATA = (\[.*?\]);", hb_txt, re.S).group(1))
    meridians = json.loads(re.search(r"const MERIDIANS = (\[.*?\]);", hb_txt, re.S).group(1))
    fma_rows = json.loads(FMA_MAP_JSON.read_text(encoding="utf-8")).get("rows", [])
    depth_means = load_depth_means()
    print(f"   POINTS_DATA={len(points_data)}, MERIDIANS={len(meridians)}, FMA_ROWS={len(fma_rows)}")

    import smplx_skin
    bpj = smplx_skin.bp3d_joints()

    print("2. BodyParts3D 4.0 3D 골격 기준 혈관·신경·근육 매칭 및 SMPL-X BMI 20 남성 피부 생성...")
    skin_tm, bmi20_meta = build_bmi20_male_skin()
    print(f"   {bmi20_meta}")

    print("3. BodyParts3D 4.0 전신 해부 계층(골격·근육·혈관·신경·장기) 로드 및 경량화...")
    layers, center, size = load_anatomy_layers(skin_tm, bpj)

    print("4. 3D 골격 좌표 근거 361경혈 정밀 정위 → BMI 20 피부 투영...")
    coords, fma_by_code = locate_all_361_points(points_data, fma_rows, skin_tm, center, bpj)

    # 경혈 데이터 + 3D 좌표 + FMA + 문헌평균 깊이 결합
    mer_color = {m["code"]: m["color"] for m in meridians}
    atlas_points = []
    for pt in points_data:
        code = pt["code"].upper()
        cinfo = coords[code]
        hb = pt.get("handbook") or {}
        anat = pt.get("anatomy") or {}
        kjh = anat.get("kjh") or {}
        com = anat.get("common") or {}
        ind = pt.get("indications") or {}
        dl = pt.get("depth_literature") or {}
        atlas_points.append({
            "code": code,
            "name": pt.get("name", ""),
            "hanja": pt.get("hanja", ""),
            "aliases": pt.get("aliases", ""),
            "mer": pt.get("meridian_ab", ""),
            "mer_ko": pt.get("meridian_ko", ""),
            "color": mer_color.get(pt.get("meridian_ab", ""), "#38bdf8"),
            "pos": cinfo["pos"],
            "inward": cinfo["inward"],
            "bp3d": cinfo["bp3d"],
            "tier": cinfo["tier"],
            "basis": cinfo["basis"],
            "depth_mm": round(depth_means.get(code, 15.0), 1),
            "loc": hb.get("location", ""),
            "find": hb.get("find_method", ""),
            "caution": hb.get("caution", ""),
            "muscle": kjh.get("muscle_bilingual") or ", ".join(com.get("muscle_ko") or []),
            "nerve": kjh.get("nerve_bilingual") or ", ".join(com.get("nerve_ko") or []),
            "vessel": kjh.get("vessel_bilingual") or ", ".join(com.get("vessel_ko") or []),
            "fma": fma_by_code.get(code, [])[:12],
            "depth_hlx": ind.get("depth_huanglongxiang", ""),
            "moxa_hlx": ind.get("moxa_huanglongxiang", ""),
            "depth_lit": dl,
            "cats": ind.get("categories", [])[:8],
            "homonym": pt.get("homonym_matches", []),
        })

    payload = {
        "meta": bmi20_meta,
        "size": round(size, 1),
        "meridians": meridians,
        "layers": layers,
        "points": atlas_points,
    }
    payload_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    print("5. 단일 오프라인 HTML 조립 중...")
    html_out = (
        ATLAS_TEMPLATE
        .replace("__THREE__", _lib("three"))
        .replace("__ORBIT__", _lib("orbit"))
        .replace("__DATA__", payload_str)
    )
    OUT_HTML.write_text(html_out, encoding="utf-8")
    mb = OUT_HTML.stat().st_size / (1024 * 1024)
    print(f"완료: {OUT_HTML} ({mb:.2f} MB)")


ATLAS_TEMPLATE = r'''<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FMA 3D 경혈·해부 통합 아틀라스 — BMI 20 남성 표준 모델 (14경맥 361경혈)</title>
<style>
:root{
  --bg:#08121d; --panel:#0f1f30; --panel2:#13273d; --line:#213a52;
  --text:#eaf2f8; --muted:#94aec4; --accent:#38bdf8; --gold:#fbbf24; --danger:#f87171;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font:13.5px/1.5 "Pretendard","Malgun Gothic",system-ui,sans-serif;overflow:hidden;height:100vh;display:flex;flex-direction:column}
header{
  background:linear-gradient(120deg,#091524 0%,#142c4c 60%,#0c3d54 100%);
  border-bottom:1px solid var(--line);padding:10px 16px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;z-index:20
}
header h1{font-size:16.5px;font-weight:800;letter-spacing:-0.01em}
header .sub{font-size:11.5px;color:#a5c7e0;margin-top:2px}
.badges{display:flex;gap:6px;flex-wrap:wrap}
.badge{font-size:11px;padding:3px 9px;border-radius:999px;background:rgba(56,189,248,.16);border:1px solid rgba(56,189,248,.4);color:#bae6fd;font-weight:600}
.badge.gold{background:rgba(251,191,36,.16);border-color:rgba(251,191,36,.45);color:#fde68a}

.workspace{flex:1;display:grid;grid-template-columns:285px minmax(0,1fr) 365px;min-height:0}
aside{background:var(--panel);overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:10px}
aside.left{border-right:1px solid var(--line)}
aside.right{border-left:1px solid var(--line)}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:#7dd3fc;margin-bottom:6px}

.search-box{width:100%;padding:8px 10px;border-radius:8px;border:1px solid var(--line);background:#091524;color:var(--text);font-size:13px;outline:none}
.search-box:focus{border-color:var(--accent)}
.mer-pills{display:flex;flex-wrap:wrap;gap:4px}
.mer-pill{
  font-size:11px;padding:3px 7px;border-radius:6px;border:1px solid var(--line);background:#0c1a2a;color:var(--text);cursor:pointer;display:flex;align-items:center;gap:4px
}
.mer-pill.active{border-color:var(--accent);background:#163452;font-weight:700}
.dot{width:8px;height:8px;border-radius:50%;display:inline-block}

.pt-list{flex:1;min-height:200px;overflow-y:auto;border:1px solid var(--line);border-radius:8px;background:#0a1624}
.pt-row{padding:7px 9px;border-bottom:1px solid #16293d;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:6px}
.pt-row:hover{background:#122840}
.pt-row.sel{background:#183b5c;border-left:3px solid var(--accent)}
.pt-code{font-family:monospace;font-weight:700;font-size:12px;color:#7dd3fc}
.pt-name{font-weight:600;font-size:12.5px}
.pt-tier{font-size:10px;padding:1px 5px;border-radius:4px;background:#1e3a5f;color:#93c5fd}
.pt-tier.A{background:#065f46;color:#a7f3d0}

#stage{position:relative;overflow:hidden;background:radial-gradient(circle at 50% 40%,#13273d 0%,#07101a 75%)}
#stage canvas{display:block;width:100%;height:100%;touch-action:none}
.hud-top{position:absolute;top:10px;left:10px;right:10px;display:flex;justify-content:space-between;pointer-events:none;gap:8px;flex-wrap:wrap}
.hud-group{display:flex;gap:5px;flex-wrap:wrap;pointer-events:auto;background:rgba(9,21,36,.82);backdrop-filter:blur(6px);padding:6px 8px;border-radius:9px;border:1px solid var(--line)}
.btn{background:#152c44;color:var(--text);border:1px solid #2b4a69;border-radius:6px;padding:4px 8px;font-size:11.5px;cursor:pointer}
.btn:hover{background:#1e3e5f}
.btn.on{background:var(--accent);color:#06121e;border-color:var(--accent);font-weight:700}

.hud-bottom{position:absolute;bottom:10px;left:10px;background:rgba(9,21,36,.82);padding:6px 10px;border-radius:8px;border:1px solid var(--line);font-size:11px;color:var(--muted)}
.lbl3d{position:absolute;transform:translate(-50%,-130%);padding:2px 7px;border-radius:5px;background:rgba(8,18,29,.9);border:1px solid var(--accent);color:#fff;font-size:11.5px;font-weight:700;pointer-events:none;white-space:nowrap;z-index:5}

.layer-card{background:var(--panel2);border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.layer-row{display:grid;grid-template-columns:auto 12px 1fr 68px;align-items:center;gap:6px;padding:4px 0;font-size:12px;border-top:1px solid #1d354d}
.layer-row:first-child{border-top:0}
.sw{width:12px;height:12px;border-radius:3px}
input[type=range]{width:100%;accent-color:var(--accent)}

.detail-empty{color:var(--muted);font-size:12.5px;padding:18px 8px;text-align:center;border:1px dashed var(--line);border-radius:8px}
.d-head{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:12px}
.d-title{font-size:17px;font-weight:800;display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.d-meta{font-size:11.5px;color:var(--muted);margin-top:4px}
.d-sec{background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:10px 12px;font-size:12.3px}
.d-sec h3{font-size:12px;color:#7dd3fc;margin-bottom:6px;border-bottom:1px solid #1d354d;padding-bottom:4px}
.d-sec p{white-space:pre-line;color:#dbe7f3;margin-bottom:5px}
.fma-tag{display:inline-block;font-size:11px;padding:2px 6px;margin:2px 3px 2px 0;border-radius:5px;background:#0a1a2b;border:1px solid #2b4a69;color:#bae6fd}
.kcd-tag{display:inline-block;font-size:10.5px;padding:1px 5px;border-radius:4px;background:#064e3b;color:#a7f3d0;margin-right:4px;font-family:monospace}
.warn-box{background:rgba(248,113,113,.12);border:1px solid rgba(248,113,113,.45);color:#fecaca;border-radius:8px;padding:8px 10px;font-size:12px}
.coord-box{font-family:monospace;font-size:11px;color:#93c5fd;background:#091524;padding:6px 8px;border-radius:6px;margin-top:6px}
footer{padding:5px 16px;background:#07101a;border-top:1px solid var(--line);font-size:10.5px;color:var(--muted);display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px}

@media (max-width:1080px){
  body{overflow:auto;height:auto}
  .workspace{grid-template-columns:1fr;height:auto}
  #stage{height:65vh;min-height:420px}
  aside.left,aside.right{border:0;border-top:1px solid var(--line);max-height:none}
}
</style>
<script type="importmap">{"imports":{"three":"__THREE__","three/addons/controls/OrbitControls.js":"__ORBIT__"}}</script>
</head>
<body>
<header>
  <div>
    <h1>FMA 3D 경혈·해부 통합 아틀라스 — BMI 20 남성 표준 모델</h1>
    <div class="sub">원광대학교 한의과대학 경혈학 핸드북(14경맥 361경혈) × BodyParts3D 4.0(골격·근육·혈관·신경·장기) × SMPL-X BMI 20.0 남성</div>
  </div>
  <div class="badges" id="hdr-badges"></div>
</header>

<div class="workspace">
  <!-- LEFT: 검색 · 14경맥 필터 · 361경혈 목록 -->
  <aside class="left">
    <div>
      <h2>경혈 검색 (361혈)</h2>
      <input id="search" class="search-box" type="search" placeholder="코드(ST36)·한글(족삼리)·한자·적응증...">
    </div>
    <div>
      <h2>14경맥 필터</h2>
      <div id="mer-pills" class="mer-pills"></div>
    </div>
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h2 style="margin:0">경혈 목록</h2>
      <span id="pt-count" style="font-size:11px;color:var(--muted)">361혈</span>
    </div>
    <div id="pt-list" class="pt-list"></div>
  </aside>

  <!-- CENTER: 3D WebGL Stage -->
  <div id="stage">
    <div class="hud-top">
      <div class="hud-group" id="cam-btns"></div>
      <div class="hud-group">
        <button class="btn on" id="btn-pts">경혈점 ON</button>
        <button class="btn on" id="btn-needle">자침깊이 벡터</button>
      </div>
    </div>
    <div id="sel-lbl" class="lbl3d" style="display:none"></div>
    <div class="hud-bottom">드래그: 회전 · 휠: 확대/축소 · 우클릭 드래그: 이동 · 경혈 구 클릭: 상세 핸드북 &amp; 3D 자침깊이 보기</div>
  </div>

  <!-- RIGHT: 해부 계층 제어 + 선택 경혈 핸드북/FMA 상세 -->
  <aside class="right">
    <div>
      <h2>FMA 3D 해부 계층 (표시 · 투명도)</h2>
      <div id="layer-box" class="layer-card"></div>
    </div>
    <div id="detail-wrap">
      <div class="detail-empty">
        3D 인체 위의 <b>경혈 구</b>를 클릭하거나 좌측 목록에서 경혈을 선택하면<br>
        <b>취혈 위치 · FMA 해부구조 · 문헌별 자침깊이 · KCD 적응증</b>과<br>
        <b>BMI 25 남성 피부 기준 3D 자침 경로</b>가 표시됩니다.
      </div>
    </div>
  </aside>
</div>

<footer>
  <span>체표: SMPL-X (CC BY 4.0, BMI 20.0 남성 · BodyParts3D 관절 정합) | 해부: BodyParts3D 4.0 (CC BY-SA 2.1 JP) · FMA</span>
  <span>경혈 정위: B1 규범 해부 참고(실측 B2 아님) · 원광대학교 한의과대학 경혈학 핸드북 정본</span>
</footer>

<script id="atlas-data" type="application/json">__DATA__</script>
<script type="module">
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';

const D = JSON.parse(document.getElementById('atlas-data').textContent);
const stage = document.getElementById('stage');

// Header badges
const tierACnt = D.points.filter(p => p.tier === 'A').length;
document.getElementById('hdr-badges').innerHTML =
  `<span class="badge gold">남성 BMI ${D.meta.bmi.toFixed(1)} · ${D.meta.stature_m}m · ${D.meta.mass_kg}kg</span>` +
  `<span class="badge">14경맥 ${D.points.length}경혈</span>` +
  `<span class="badge">골도분촌 정위 ${tierACnt}혈 + FMA 투영 ${D.points.length - tierACnt}혈</span>`;

// Three.js scene
const renderer = new THREE.WebGLRenderer({antialias:true, preserveDrawingBuffer:true});
renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1));
renderer.setClearColor(0x08121d, 0);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
stage.appendChild(renderer.domElement);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(34, 1, 1, D.size * 15);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;

scene.add(new THREE.HemisphereLight(0xf0f7ff, 0x2a3644, 1.5));
for (const [pos, intensity] of [[[1, 1.2, 1.8], 1.3], [[-1.4, 0.5, -1.2], 0.9], [[0, -1, 0.8], 0.5]]) {
  const l = new THREE.DirectionalLight(0xffffff, intensity);
  l.position.set(...pos);
  scene.add(l);
}

const dec = (b64, Typed) => {
  const bin = atob(b64), u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return new Typed(u.buffer);
};

// Build anatomy layer meshes
const layerMeshes = [];
const layerBox = document.getElementById('layer-box');
for (const L of D.layers) {
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(dec(L.pos, Float32Array), 3));
  geo.setIndex(new THREE.BufferAttribute(dec(L.idx, Uint32Array), 1));
  geo.computeVertexNormals();
  const mat = new THREE.MeshStandardMaterial({
    color: L.color, roughness: L.group === 'skeleton' ? 0.56 : (L.group === 'skin' ? 0.58 : 0.62),
    metalness: 0.0, flatShading: false,
    transparent: L.opacity < 1, opacity: L.opacity, depthWrite: L.opacity >= 0.95, side: THREE.DoubleSide
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.visible = L.visible;
  mesh.renderOrder = L.group === 'skin' ? 4 : (L.opacity < 1 ? 3 : 1);
  scene.add(mesh);
  layerMeshes.push({...L, mesh, mat});

  const row = document.createElement('div');
  row.className = 'layer-row';
  const cb = document.createElement('input');
  cb.type = 'checkbox'; cb.checked = L.visible;
  cb.onchange = () => { mesh.visible = cb.checked; };
  const sw = document.createElement('span');
  sw.className = 'sw'; sw.style.background = L.color;
  const lbl = document.createElement('span');
  lbl.textContent = L.label; lbl.title = L.fma;
  const rng = document.createElement('input');
  rng.type = 'range'; rng.min = 5; rng.max = 100; rng.value = Math.round(L.opacity * 100);
  rng.oninput = () => {
    const v = rng.value / 100;
    mat.opacity = v; mat.transparent = v < 0.99; mat.depthWrite = v >= 0.95; mat.needsUpdate = true;
  };
  row.append(cb, sw, lbl, rng);
  layerBox.appendChild(row);
}

// Build 361 acupoint spheres (meridian lines removed per user request)
const ptsGroup = new THREE.Group();
scene.add(ptsGroup);

const sphereGeo = new THREE.SphereGeometry(5.2, 14, 10);
const ptMeshes = [];
D.points.forEach((p, idx) => {
  const mat = new THREE.MeshStandardMaterial({
    color: p.color, emissive: p.color, emissiveIntensity: 0.25, roughness: 0.35
  });
  const m = new THREE.Mesh(sphereGeo, mat);
  m.position.set(...p.pos);
  m.userData = { idx };
  m.renderOrder = 6;
  ptsGroup.add(m);
  ptMeshes.push(m);
});

// Selection halo + 3D needling depth vector
const halo = new THREE.Mesh(
  new THREE.SphereGeometry(10.5, 20, 14),
  new THREE.MeshBasicMaterial({color: 0xffffff, wireframe: true, transparent: true, opacity: 0.85, depthTest: false})
);
halo.visible = false; halo.renderOrder = 8;
scene.add(halo);

const needleGroup = new THREE.Group();
scene.add(needleGroup);
let showNeedle = true;

function updateNeedle(pt) {
  needleGroup.clear();
  if (!pt || !showNeedle) return;
  const start = new THREE.Vector3(...pt.pos);
  const dir = new THREE.Vector3(...pt.inward).normalize();
  const len = Math.max(8, Math.min(80, pt.depth_mm || 15));
  const end = start.clone().addScaledVector(dir, len);
  const cyl = new THREE.Mesh(
    new THREE.CylinderGeometry(1.1, 0.5, len, 10),
    new THREE.MeshBasicMaterial({color: 0xfef08a, depthTest: false})
  );
  cyl.position.copy(start.clone().add(end).multiplyScalar(0.5));
  cyl.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);
  cyl.renderOrder = 9;
  const tip = new THREE.Mesh(new THREE.SphereGeometry(2.2, 12, 10), new THREE.MeshBasicMaterial({color: 0xf87171, depthTest: false}));
  tip.position.copy(end); tip.renderOrder = 9;
  needleGroup.add(cyl, tip);
}

// Camera presets
const R = D.size * 1.45;
const CAM_VIEWS = {
  '정면':  {p:[0, 0, R], t:[0, 0, 0]},
  '후면':  {p:[0, 0, -R], t:[0, 0, 0]},
  '우측면':{p:[-R, 0, 0], t:[0, 0, 0]},
  '좌측면':{p:[R, 0, 0], t:[0, 0, 0]},
  '두경부':{p:[0, D.size*0.36, D.size*0.42], t:[0, D.size*0.36, 0]},
  '체간':  {p:[0, D.size*0.12, D.size*0.58], t:[0, D.size*0.12, 0]},
  '상지':  {p:[-D.size*0.42, D.size*0.08, D.size*0.48], t:[-D.size*0.18, D.size*0.05, 0]},
  '하지':  {p:[-D.size*0.12, -D.size*0.26, D.size*0.62], t:[-D.size*0.06, -D.size*0.26, 0]}
};
const camBtns = document.getElementById('cam-btns');
function setView(name) {
  const v = CAM_VIEWS[name];
  camera.position.set(...v.p);
  controls.target.set(...v.t);
  controls.update();
}
for (const k of Object.keys(CAM_VIEWS)) {
  const b = document.createElement('button'); b.className = 'btn'; b.textContent = k;
  b.onclick = () => setView(k);
  camBtns.appendChild(b);
}
setView('정면');

// Toggle buttons
const btnPts = document.getElementById('btn-pts');
btnPts.onclick = () => { ptsGroup.visible = !ptsGroup.visible; btnPts.classList.toggle('on', ptsGroup.visible); btnPts.textContent = ptsGroup.visible ? '경혈점 ON' : '경혈점 OFF'; };
const btnNeedle = document.getElementById('btn-needle');
btnNeedle.onclick = () => { showNeedle = !showNeedle; btnNeedle.classList.toggle('on', showNeedle); updateNeedle(selectedIdx >= 0 ? D.points[selectedIdx] : null); };

// Meridian filter + Search + List
let activeMer = 'ALL';
let selectedIdx = -1;
const merPills = document.getElementById('mer-pills');
const allPill = document.createElement('button');
allPill.className = 'mer-pill active'; allPill.textContent = '전체 (361)';
allPill.onclick = () => { activeMer = 'ALL'; renderFilter(); };
merPills.appendChild(allPill);

for (const m of D.meridians) {
  const b = document.createElement('button');
  b.className = 'mer-pill'; b.dataset.mer = m.code;
  b.innerHTML = `<span class="dot" style="background:${m.color}"></span>${m.code}`;
  b.title = `${m.name} (${m.count}혈)`;
  b.onclick = () => { activeMer = (activeMer === m.code ? 'ALL' : m.code); renderFilter(); };
  merPills.appendChild(b);
}

const searchEl = document.getElementById('search');
const listEl = document.getElementById('pt-list');
const countEl = document.getElementById('pt-count');

function renderFilter() {
  const q = searchEl.value.trim().toLowerCase();
  merPills.querySelectorAll('.mer-pill').forEach(b => {
    b.classList.toggle('active', (activeMer === 'ALL' && !b.dataset.mer) || b.dataset.mer === activeMer);
  });
  const matched = [];
  D.points.forEach((p, idx) => {
    const merOk = activeMer === 'ALL' || p.mer === activeMer;
    const qOk = !q || p.code.toLowerCase().includes(q) || p.name.includes(q) || p.hanja.includes(q) ||
                p.aliases.includes(q) || p.mer_ko.includes(q) || p.loc.includes(q) ||
                p.cats.some(c => c.items.some(it => it.ind.includes(q) || (it.kcd || '').toLowerCase().includes(q)));
    const vis = merOk && qOk;
    ptMeshes[idx].visible = vis;
    if (vis) matched.push({p, idx});
  });
  countEl.textContent = `${matched.length}혈`;
  listEl.innerHTML = '';
  for (const {p, idx} of matched) {
    const row = document.createElement('div');
    row.className = 'pt-row' + (idx === selectedIdx ? ' sel' : '');
    row.innerHTML = `<div><span class="pt-code">${p.code}</span> <span class="pt-name">${p.name}</span> <span style="color:var(--muted);font-size:11.5px">${p.hanja}</span></div>` +
                    `<span class="pt-tier ${p.tier}">${p.tier === 'A' ? '골도정위' : 'FMA투영'}</span>`;
    row.onclick = () => selectPoint(idx, true);
    listEl.appendChild(row);
  }
}
searchEl.oninput = renderFilter;

const esc = s => String(s || '').replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));

function selectPoint(idx, fly = false) {
  selectedIdx = idx;
  const p = D.points[idx];
  halo.position.set(...p.pos);
  halo.visible = true;
  updateNeedle(p);

  if (fly) {
    const target = new THREE.Vector3(...p.pos);
    const outDir = new THREE.Vector3(...p.inward).multiplyScalar(-1).normalize();
    controls.target.copy(target);
    camera.position.copy(target.clone().addScaledVector(outDir, 360).add(new THREE.Vector3(0, 45, 0)));
    controls.update();
  }

  // Highlight in list
  renderFilter();

  // Render detail card
  const fmaHtml = p.fma.length
    ? p.fma.map(f => `<span class="fma-tag"><b>${esc(f.cat)}</b> ${esc(f.kr)} <small>FMA:${f.fma_id}</small></span>`).join('')
    : '<span style="color:var(--muted)">직접 FMA 매핑 없음</span>';
  const kcdHtml = p.cats.length
    ? p.cats.map(c => `<div style="margin-bottom:4px"><b>${esc(c.category)}:</b> ` +
        c.items.slice(0, 4).map(it => `<span class="kcd-tag">${esc(it.kcd || '-')}</span>${esc(it.ind)}`).join(' · ') + '</div>').join('')
    : '<span style="color:var(--muted)">적응증 정보 없음</span>';
  const dlEntries = Object.entries(p.depth_lit || {}).filter(([, v]) => v && typeof v === 'string');
  const dlHtml = dlEntries.length
    ? dlEntries.map(([k, v]) => `<div><b>${esc(k)}:</b> ${esc(v)}</div>`).join('')
    : '';
  const warnHtml = p.caution ? `<div class="warn-box"><b>⚠ 자침 주의사항:</b> ${esc(p.caution)}</div>` : '';
  const homHtml = (p.homonym && p.homonym.length)
    ? `<div class="warn-box"><b>⚠ 본명·이명 혼동주의:</b> ${esc(JSON.stringify(p.homonym).slice(0, 220))}</div>` : '';

  document.getElementById('detail-wrap').innerHTML = `
    <div style="display:flex;flex-direction:column;gap:9px">
      <div class="d-head">
        <div class="d-title">
          <span class="dot" style="width:11px;height:11px;background:${p.color}"></span>
          <span>${esc(p.code)} ${esc(p.name)} (${esc(p.hanja)})</span>
          <span class="pt-tier ${p.tier}">${p.tier === 'A' ? '골도분촌 정위(B1)' : 'FMA 구조 투영(B1)'}</span>
        </div>
        <div class="d-meta">${esc(p.mer_ko)} (${esc(p.mer)})${p.aliases ? ' · 이명: ' + esc(p.aliases) : ''}</div>
        <div class="coord-box">BMI 20 피부 좌표(mm): [${p.bp3d.join(', ')}] · 문헌평균 깊이: ${p.depth_mm} mm<br>${esc(p.basis)}</div>
      </div>
      ${warnHtml}${homHtml}
      <div class="d-sec"><h3>취혈 위치 및 방법</h3><p>${esc(p.loc || '-')}</p>${p.find ? `<p style="color:#a5c7e0">${esc(p.find)}</p>` : ''}</div>
      <div class="d-sec"><h3>FMA 매핑 해부구조</h3><div>${fmaHtml}</div></div>
      <div class="d-sec"><h3>교재 해부학 정리 (근육 · 신경 · 혈관)</h3>
        ${p.muscle ? `<p><b>근육:</b> ${esc(p.muscle)}</p>` : ''}
        ${p.nerve ? `<p><b>신경:</b> ${esc(p.nerve)}</p>` : ''}
        ${p.vessel ? `<p><b>혈관:</b> ${esc(p.vessel)}</p>` : ''}
      </div>
      <div class="d-sec"><h3>자침 깊이 · 황룡상 고증</h3>
        <p><b>3D 표시 깊이(문헌평균):</b> ${p.depth_mm} mm${p.depth_hlx ? ` · <b>황룡상 침심:</b> ${esc(p.depth_hlx)}` : ''}${p.moxa_hlx ? ` · <b>구장:</b> ${esc(p.moxa_hlx)}` : ''}</p>
        ${dlHtml}
      </div>
      <div class="d-sec"><h3>임상 적응증 · KCD 코드</h3>${kcdHtml}</div>
    </div>`;
}

// Raycast click on 3D acupoint spheres
const ray = new THREE.Raycaster(), ptr = new THREE.Vector2();
let down = null;
renderer.domElement.addEventListener('pointerdown', e => { down = [e.clientX, e.clientY]; });
renderer.domElement.addEventListener('pointerup', e => {
  if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;
  const r = renderer.domElement.getBoundingClientRect();
  ptr.set((e.clientX - r.left) / r.width * 2 - 1, -(e.clientY - r.top) / r.height * 2 + 1);
  ray.setFromCamera(ptr, camera);
  const hits = ray.intersectObjects(ptMeshes.filter(m => m.visible));
  if (hits.length) selectPoint(hits[0].object.userData.idx, false);
});

renderFilter();

// Resize & Render Loop
function resize() {
  const w = stage.clientWidth, h = stage.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(stage);
resize();

const selLbl = document.getElementById('sel-lbl');
(function animate() {
  requestAnimationFrame(animate);
  controls.update();
  if (selectedIdx >= 0) {
    const p = D.points[selectedIdx];
    const v = new THREE.Vector3(...p.pos).project(camera);
    const ok = v.z < 1 && Math.abs(v.x) < 1 && Math.abs(v.y) < 1;
    selLbl.style.display = ok ? 'block' : 'none';
    if (ok) {
      selLbl.textContent = `${p.code} ${p.name} (${p.depth_mm}mm)`;
      selLbl.style.left = (v.x * 0.5 + 0.5) * stage.clientWidth + 'px';
      selLbl.style.top = (-v.y * 0.5 + 0.5) * stage.clientHeight + 'px';
    }
  }
  renderer.render(scene, camera);
})();
</script>
</body>
</html>
'''

if __name__ == "__main__":
    main()
