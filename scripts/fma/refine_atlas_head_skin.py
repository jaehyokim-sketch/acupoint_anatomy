#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fma-3d-acupoint-atlas-bmi25.html 체표 피부(skin_bmi20) 머리·목 재정합 — BP3D 머리뼈·근육·연골 덮개.

근거 문서: tools/fma-3d-acupoint-atlas-bmi25-작업지침서-및-보정내역.md (3.7절)

문제(2026-12-04 측정)
  - skin_bmi20(SMPL-X 남성 BMI 20)은 몸통·팔다리 관절 중심으로만 정합되어 머리 뒤쪽이 앞뒤로 짧고 목 뒤가 얇다.
    Z > 1380 정점 기준 skeleton_axial 15.0%, muscle_scalp 40.1%, muscle_neck_posterior 57.5%가 피부 밖.
  - 코끝 앞(Y≈−205)에서 코 연골이, X≈±75~85에서 귓바퀴 연골이 피부 밖.

방법(국소 비강체 변형, 정점 수·면·순서 불변 — SMPL-X 대응 유지)
  1. 덮개 구동점: 머리·목(Z ≥ 1365) 구조 정점과 최소 피부 두께 t
       머리뼈·목뼈·뇌 5 mm, 근육 2.5 mm, 코 연골 1.5 mm, 귓바퀴 연골 1.0 mm, 후두 연골 2.5 mm,
       두피 혈관·신경 1.5 mm(처음 피부 밖 30 mm 넘는 정점과 얼굴 앞면 구역의 신경·혈관은 제외 = 그 레이어 문제).
       얼굴 앞면 구역(SMPL-X 얼굴 기준점 51개에서 ≤ 10 mm, 25 mm까지 감쇠)의 뼈·근육·치아는
       t = clip(현재 피부 안 깊이, 하한, 명목값)이라 지금 덮여 있으면 움직이지 않는다.
  2. 반복: 피부(입 구멍을 계산용으로 막은 몸통 성분) 부호 거리 d(open3d), 부족량 v = d + t > 0 인 구동점의
     최근접 피부 삼각형 세 꼭짓점에 v를 씨앗으로 → 가우스 최대 확산(σ 12 mm, 얼굴 구역 5, 코·치아 4, 귀 3) →
     정점 법선 방향으로 최대 4 mm씩 밀기 → 움직인 영역만 Taubin 평활(얼굴 앞면 제외). 이어서 평활 없는 밀기로 마무리.
  3. 얼굴 보존: 받는 정점의 얼굴 가중치가 씨앗보다 크면 그 차이만큼 확산을 줄인다(얼굴 밖 씨앗이 얼굴로 번지지 않게).
     눈알 두 성분은 움직이지 않는다.
  4. 검증: Z > 1380 구조 정점의 피부 밖 비율(R.Solid 감김수 내부 판정 + 삼각형 거리) 전·후, 피부 변위(영역별),
     얼굴 기준점 51개 이동, 면 뒤집힘, 자기 교차, 표면적·부피, 피부–머리뼈 두께, 검증 그림 3장.

사용 (PowerShell, open3d 필요):
  python -X utf8 scripts/fma/refine_atlas_head_skin.py            # HTML 갱신 + 보고서·그림
  python -X utf8 scripts/fma/refine_atlas_head_skin.py --dry-run  # HTML 미변경
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import open3d as o3d
import trimesh
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import refine_atlas_nerve_bone_clearance as R  # noqa: E402  (load_html, dec, view2bp, bp2view, b64, Solid)

REPO = HERE.parents[1]
OUT_DIR = REPO / "data" / "fma_3d_custom"
REPORT = OUT_DIR / "head_skin_refit_report.json"
MUSCLE_REPORT = OUT_DIR / "head_neck_muscle_report.json"
SMPLX_NPZ = Path(os.path.expandvars(r"%LOCALAPPDATA%\acupoint_smplx\models\SMPLX_MALE.npz"))
# 작업 폴더: %LOCALAPPDATA%\acupoint_fma\work\skin (세션 임시 폴더에서 옮김, 2026-12-07)
SCRATCH = Path(os.environ.get("HEAD_SKIN_SCRATCH", str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "acupoint_fma" / "work" / "skin")))
BACKUP = SCRATCH / "atlas_backup_before_skin_refit.html"

Z_DRIVE = 1365.0      # 이 높이 위 구조 정점만 덮개 구동점(측정은 Z > 1380)
Z_MEASURE = 1380.0
Z_DRIVE_SPINE = 1345.0  # 목뼈(정중 ±25 mm, 뒤쪽) 구동점 하한
FADE = (1300.0, 1350.0)  # 피부 변위 아래쪽 감쇠(어깨·가슴은 그대로)
SIG = 8.0             # 기본 확산 σ (mm)
NV_FLOAT_MM = 8.0         # 신경·혈관 점이 뼈·근육·연골 정점에서 이 거리 넘게 떠 있으면 구동 제외
UNTRUST_DILATE_MM = 20.0  # 구조물 부족량 씨앗 피부 정점에서 이 거리 안 = 피부 불신뢰 구역(신경·혈관 구동 허용)
SIG_FACE, SIG_NOSE, SIG_TEETH, SIG_EAR = 5.0, 4.0, 4.0, 3.0
STEP_MAX = 4.0        # 반복당 최대 이동 (mm)
MOUTH_FREEZE_MM = 10.0  # 입 구멍 경계에서 이 거리 안 피부 정점은 고정
EYE_FREEZE_MM = 5.0     # 눈알 정점에서 이 거리 안 피부 정점은 고정
DISP_MAX_MM = 45.0      # 그 밖 누적 변위 상한(안전장치)
FACE_FREEZE_M = 0.85    # 얼굴 가중치가 이보다 큰 정점은 일반 밀기에서 고정
OUTLIER_MM = 30.0     # 처음 피부 밖 이 거리 넘는 신경·혈관 정점은 구동에서 제외
T_BONE, T_MUSCLE, T_NOSE, T_EAR, T_LARYNX, T_NV = 5.0, 2.5, 1.5, 1.0, 2.5, 1.5

MEASURE_LAYERS = ["skeleton_axial", "cartilage", "muscle_scalp", "muscle_face", "muscle_neck_posterior",
                  "muscle_neck_anterior", "occipital_artery", "occipital_vein", "superficial_temporal_artery",
                  "superficial_temporal_vein", "posterior_auricular_artery", "posterior_auricular_vein",
                  "nerve_head_neck", "teeth", "brain", "nerve", "artery", "vein"]
GOAL_LAYERS = ["skeleton_axial", "muscle_scalp", "muscle_neck_posterior", "muscle_face", "muscle_neck_anterior"]
SCALP_VESSELS = ["occipital_artery", "occipital_vein", "superficial_temporal_artery", "superficial_temporal_vein",
                 "posterior_auricular_artery", "posterior_auricular_vein"]
HEAD_MUSCLES = ["muscle_scalp", "muscle_face", "muscle_neck_anterior", "muscle_neck_posterior"]


def _jdef(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def smoothstep(e0, e1, x):
    u = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return u * u * (3 - 2 * u)


def pct(a, q=(50, 90, 100)):
    return [round(float(x), 2) for x in np.percentile(a, q)] if len(a) else None


# ───────────────────────── 피부 ─────────────────────────
class Skin:
    def __init__(self, V, F):
        self.V0 = V.copy()
        self.F = F
        lab = trimesh.graph.connected_component_labels(trimesh.Trimesh(V, F, process=False).face_adjacency,
                                                       node_count=len(F))
        big = np.bincount(lab).argmax()
        self.body_fmask = lab == big
        self.body_f = F[self.body_fmask]
        self.body_v = np.unique(self.body_f)
        self.eye_v = np.setdiff1d(np.arange(len(V)), self.body_v)
        # 입 구멍 경계 루프(계산용으로 막음)
        e = np.sort(trimesh.Trimesh(V, self.body_f, process=False).edges, axis=1)
        u, c = np.unique(e, axis=0, return_counts=True)
        be = u[c == 1]
        nb = {}
        for a, b in be:
            nb.setdefault(a, []).append(b)
            nb.setdefault(b, []).append(a)
        assert all(len(x) == 2 for x in nb.values()), "입 경계가 단일 루프가 아님"
        start = int(be[0][0])
        loop, prev, cur = [start], None, start
        while True:
            a, b = nb[cur]
            nxt = a if a != prev else b
            if nxt == start:
                break
            loop.append(int(nxt))
            prev, cur = cur, nxt
        assert len(loop) == len(be), "입 경계 루프 순회 실패"
        self.loop = np.array(loop)
        ci = len(V)
        cap = np.array([[self.loop[i], self.loop[(i + 1) % len(self.loop)], ci] for i in range(len(self.loop))])
        Vc = np.vstack([V, V[self.loop].mean(0)])
        tmc = trimesh.Trimesh(Vc, np.vstack([self.body_f, cap]), process=False)
        if not tmc.is_winding_consistent:
            cap = cap[:, ::-1]
            tmc = trimesh.Trimesh(Vc, np.vstack([self.body_f, cap]), process=False)
        assert tmc.is_watertight and tmc.is_winding_consistent and tmc.volume > 0, "입 막은 몸통 피부가 닫히지 않음"
        self.cap = cap
        self.calc_f = np.vstack([self.body_f, cap])
        # 이웃(Taubin)
        E = trimesh.Trimesh(V, self.body_f, process=False).edges_unique
        n = len(V)
        rows = np.r_[E[:, 0], E[:, 1]]
        cols = np.r_[E[:, 1], E[:, 0]]
        from scipy.sparse import coo_matrix
        A = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n)).tocsr()
        deg = np.asarray(A.sum(1)).ravel()
        deg[deg == 0] = 1
        self.A, self.deg = A, deg
        el = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
        self.mel = np.zeros(n)
        np.add.at(self.mel, E[:, 0], el)
        np.add.at(self.mel, E[:, 1], el)
        self.mel /= deg  # 정점별 평균 모서리 길이
        self.ear_sides, self.ear_v = [], np.zeros(0, int)
        self.cp_f = self.calc_f

    def setup_ear(self, ear_cart):
        """SMPL-X 귓바퀴와 그 둘레 조밀 영역(귀구슬·외이도 입구) 찾기.

        이 영역은 씨앗을 받지 않고, 반복마다 경계(주변 두피) 변위의 조화 보간(균일 라플라시안 = 0, 디리클레 경계)으로
        움직인다 → 귀 모양을 유지한 채 두피를 따라가고 경계가 찢어지지 않는다.
        """
        from scipy.sparse.linalg import factorized
        V = self.V0
        ears = []
        for sx in (-1, 1):
            C = ear_cart[sx * ear_cart[:, 0] > 0]
            cc = C.mean(0)
            e = np.nonzero((sx * V[:, 0] > 45) & (np.linalg.norm(V - cc, axis=1) < 42) & (self.mel < 7))[0]
            e = np.intersect1d(e, self.body_v)
            ise = np.zeros(len(V), bool)
            ise[e] = True
            nbr = np.unique(self.A[e].indices)
            bnd = nbr[~ise[nbr]]
            Lfull = (self.A.multiply(-1)).tocsr()
            Lfull.setdiag(self.deg)
            L_EE = Lfull[e][:, e].tocsc()
            L_EB = Lfull[e][:, bnd].tocsr()
            core = e[sx * V[e, 0] > 58]  # 귓바퀴 본체: 아주 얇은 삼각형이 많아 평행이동만 허용
            dcore = cKDTree(V[core]).query(V[e])[0]
            wcore = 1.0 - smoothstep(0.0, 10.0, dcore)
            ears.append((e, bnd, factorized(L_EE), L_EB, core, wcore))
        self.ear_sides = ears
        self.ear_v = np.concatenate([x[0] for x in ears])
        isear = np.zeros(len(V) + 1, bool)
        isear[self.ear_v] = True
        self.cp_f = self.calc_f[isear[self.calc_f].sum(1) < 2]  # 최근접점 탐색에서 귀 영역 면 제외

    def ear_harmonic(self, dv):
        dv = dv.copy()
        for e, bnd, solve, L_EB, core, wcore in self.ear_sides:
            rhs = -(L_EB @ dv[bnd])
            h = np.column_stack([solve(rhs[:, k]) for k in range(3)])
            ise = np.zeros(len(dv), int)
            ise[e] = np.arange(len(e))
            tcore = h[ise[core]].mean(0)
            dv[e] = wcore[:, None] * tcore + (1.0 - wcore[:, None]) * h
        return dv

    def scene_cp(self, V):
        Vc, _ = self.calc_mesh(V)
        sc = o3d.t.geometry.RaycastingScene()
        sc.add_triangles(o3d.core.Tensor(Vc.astype(np.float32)), o3d.core.Tensor(self.cp_f.astype(np.uint32)))
        return sc

    def calc_mesh(self, V):
        return np.vstack([V, V[self.loop].mean(0)]), self.calc_f

    def scene(self, V):
        Vc, Fc = self.calc_mesh(V)
        sc = o3d.t.geometry.RaycastingScene()
        sc.add_triangles(o3d.core.Tensor(Vc.astype(np.float32)), o3d.core.Tensor(Fc.astype(np.uint32)))
        return sc

    def normals(self, V):
        tm = trimesh.Trimesh(V, self.body_f, process=False)
        return np.asarray(tm.vertex_normals)

    def laplace(self, V):
        return (self.A @ V) / self.deg[:, None] - V

    def smooth_normals(self, n_iter=40):
        """강하게 평활한(균일 라플라시안 40회) 표면의 정점 법선 — 콧구멍처럼 오목·고곡률인 곳의 고정 밀기 방향."""
        Vs = self.V0.copy()
        for _ in range(n_iter):
            Vs = Vs + 0.5 * self.laplace(Vs)
        return self.normals(Vs)


def signed_d(sc, P, nsamples=3):
    """open3d 부호 거리(밖 +). 부호는 광선 홀짝 판정이라 여러 방향 다수결(nsamples=3)로 안정화."""
    return sc.compute_signed_distance(o3d.core.Tensor(P.astype(np.float32)), nsamples=nsamples).numpy().astype(np.float64)


# ───────────────────────── 구동점 ─────────────────────────
def build_drivers(L, skin, face_m, lmk):
    """(P, t, sigma, cls, layer) 배열과 제외 목록."""
    sc0 = skin.scene(skin.V0)
    tree_s = cKDTree(skin.V0[skin.body_v])
    def face_of(P):
        _, i = tree_s.query(P)
        return face_m[skin.body_v[i]]
    P_all, t_all, s_all, c_all, l_all = [], [], [], [], []
    excluded, face_zone = {}, {}
    untrusted = None
    struct_tree = None
    def add(lid, P, t, sig, cls):
        P_all.append(P); t_all.append(t); s_all.append(sig); c_all.append(np.array([cls] * len(P), dtype=object))
        l_all.append(np.array([lid] * len(P), dtype=object))
    for lid in ["skeleton_axial", "brain", "nerve", "teeth", *HEAD_MUSCLES, "muscle_trunk", "muscle_upper", "cartilage",
                *SCALP_VESSELS, "nerve_head_neck"]:
        V = L[lid]["v"]
        if lid == "skeleton_axial":  # 목뼈 가시돌기(C7 ≈ Z 1352)까지 덮도록 정중 ±25 mm는 Z ≥ 1345부터
            P = V[(V[:, 2] >= Z_DRIVE) | ((V[:, 2] >= Z_DRIVE_SPINE) & (np.abs(V[:, 0]) < 25) & (V[:, 1] > -60))]
        else:
            P = V[V[:, 2] >= Z_DRIVE]
        if not len(P):
            continue
        d0 = signed_d(sc0, P)
        fm = face_of(P)
        inface = fm > 0.5
        sig = np.where(inface, SIG_FACE, SIG)
        if lid != "cartilage":
            # 얼굴 앞면 구역(눈·코·입·뺨 앞)은 기존 정합 유지: 코 연골 외 구동점은 쓰지 않고 수만 기록
            face_zone[lid] = {"n": int(inface.sum()), "outside_skin": int((inface & (d0 > 0)).sum()),
                              "outside_mm_max": round(float(d0[inface].max()), 2) if inface.any() else None}
            P, d0, fm, sig = P[~inface], d0[~inface], fm[~inface], sig[~inface]
            inface = np.zeros(len(P), bool)
        if lid in ("skeleton_axial", "brain", "nerve"):
            t = np.where(inface, np.clip(-d0, 1.0, T_BONE), T_BONE)
            add(lid, P, t, sig, "bone")
        elif lid == "teeth":
            add(lid, P, np.clip(-d0, 1.0, 2.0), np.full(len(P), SIG_TEETH), "teeth")
        elif lid == "muscle_face":
            # 얼굴 근육 대부분은 현재 피부 기준으로 절차 생성(피부 − 0.6 mm)되었으므로 현재 깊이를 상한으로(뺨을 부풀리지 않음)
            add(lid, P, np.clip(-d0, 0.5, T_MUSCLE), sig, "muscle")
        elif lid.startswith("muscle_"):
            t = np.where(inface, np.clip(-d0, 0.5, T_MUSCLE), T_MUSCLE)
            add(lid, P, t, sig, "muscle")
        elif lid == "cartilage":
            nose = (P[:, 1] < -150) & (P[:, 2] > 1440) & (np.abs(P[:, 0]) < 30)
            ear = (np.abs(P[:, 0]) > 55) & (P[:, 2] > 1440)
            lar = ~nose & ~ear
            add("cartilage_nose", P[nose], np.full(nose.sum(), T_NOSE), np.full(nose.sum(), SIG_NOSE), "nose")
            add("cartilage_ear", P[ear], np.full(ear.sum(), T_EAR), np.full(ear.sum(), SIG_EAR), "ear")
            add("cartilage_larynx", P[lar], np.full(lar.sum(), T_LARYNX), sig[lar], "larynx")
        else:  # 신경·혈관: 구조물(뼈·근육·후두 연골)이 피부를 밀어야 하는 '불신뢰 구역'에서만 구동
            if untrusted is None:
                Ps, Ts = np.vstack(P_all), np.concatenate(t_all)
                ls = np.concatenate(l_all)
                m_s = ~np.isin(ls, ("teeth", "cartilage_ear", "cartilage_nose"))
                need0 = signed_d(sc0, Ps[m_s]) + Ts[m_s]
                ans = sc0.compute_closest_points(o3d.core.Tensor(Ps[m_s][need0 > 0].astype(np.float32)))
                seedv = np.unique(skin.calc_f[ans["primitive_ids"].numpy().astype(np.int64)])
                seedv = seedv[seedv < len(skin.V0)]
                untrusted = np.zeros(len(skin.V0), bool)
                dd = cKDTree(skin.V0[seedv]).query(skin.V0)[0]
                untrusted[dd < UNTRUST_DILATE_MM] = True
                excluded["_untrusted_skin_vertices"] = int(untrusted[skin.body_v].sum())
            if struct_tree is None:
                st = np.vstack([L[k]["v"] for k in ("skeleton_axial", *HEAD_MUSCLES, "muscle_trunk", "muscle_upper", "cartilage")])
                struct_tree = cKDTree(st[st[:, 2] > 1300])
            _, inear = tree_s.query(P)
            unt = untrusted[skin.body_v[inear]]
            bad_out = d0 > OUTLIER_MM
            bad_face = inface & (d0 > 0)
            floating = struct_tree.query(P)[0] > NV_FLOAT_MM  # 뼈·근육·연골 어디에서도 8 mm 넘게 떠 있음 = 레이어 자체 위치 문제
            keep = ~bad_out & ~inface & unt & ~floating
            excluded[lid] = {"outlier_gt30mm": int(bad_out.sum()), "face_zone_outside_skin": int(bad_face.sum()),
                             "face_zone_total": int(inface.sum()),
                             "trusted_zone_outside_skin_not_driving": int((~unt & (d0 > 0) & ~bad_out).sum()),
                             "floating_gt8mm_from_structures": int(floating.sum()),
                             "floating_and_outside_skin": int((floating & (d0 > 0)).sum()),
                             "trusted_zone_outside_max_mm": round(float(d0[~unt & ~bad_out].max()), 1) if (~unt & ~bad_out).any() else None,
                             "outlier_max_mm": round(float(d0[bad_out].max()), 1) if bad_out.any() else None,
                             "outlier_bbox": [np.round(P[bad_out].min(0), 0).tolist(), np.round(P[bad_out].max(0), 0).tolist()]
                             if bad_out.any() else None}
            add(lid, P[keep], np.full(keep.sum(), T_NV), sig[keep], "nv")
    excluded["_face_zone_not_driving"] = face_zone
    return (np.vstack(P_all), np.concatenate(t_all), np.concatenate(s_all), np.concatenate(c_all),
            np.concatenate(l_all), excluded)


# ───────────────────────── 변형 ─────────────────────────
class Ctx:
    def __init__(self, skin, face_m, freeze_face=True):
        self.fade = smoothstep(FADE[0], FADE[1], skin.V0[:, 2])
        self.movable = np.zeros(len(skin.V0), bool)
        self.movable[skin.body_v] = True
        # 입술 안쪽(입 구멍 경계 10 mm 이내): 위·아래 입술 안쪽 면이 서로 마주 봐 법선 밀기가 엇갈리므로 고정
        self.mouth_v = np.nonzero(cKDTree(skin.V0[skin.loop]).query(skin.V0)[0] < MOUTH_FREEZE_MM)[0]
        self.movable[self.mouth_v] = False
        # 눈확 안쪽 면·눈꺼풀(눈알 정점 5 mm 이내): 같은 이유로 고정
        self.eye_ring_v = np.nonzero(cKDTree(skin.V0[skin.eye_v]).query(skin.V0)[0] < EYE_FREEZE_MM)[0]
        self.movable[self.eye_ring_v] = False
        if freeze_face:  # 얼굴 앞면 핵심(기준점 ~12 mm 안)은 일반 밀기에서 고정 — 코는 nose_wrap 단계에서만 움직임
            self.movable[face_m > FACE_FREEZE_M] = False
        self.head = np.nonzero((skin.V0[:, 2] > 1250))[0]
        self.head = np.intersect1d(self.head, skin.body_v)
        self.face_m = face_m
        self.ear_m = np.zeros(len(skin.V0))
        self.ear_m[skin.ear_v] = 1.0


def push_step(skin, V, drv, ctx, smooth, step_max, it=0):
    """부족량 씨앗 → 가우스 최대 확산 → 법선 방향 밀기 (→ 움직인 영역 Taubin)."""
    P, T, S = drv[0], drv[1], drv[2]
    face_m, fade, movable, head = ctx.face_m, ctx.fade, ctx.movable, ctx.head
    sc = skin.scene(V)
    v = signed_d(sc, P) + T
    bad = v > 0.02
    rec = {"it": it, "viol_n": int(bad.sum()), "viol_max": round(float(v.max()), 3)}
    if not bad.any():
        return V, rec, True
    ans = skin.scene_cp(V).compute_closest_points(o3d.core.Tensor(P[bad].astype(np.float32)))
    Fc = skin.cp_f[ans["primitive_ids"].numpy().astype(np.int64)]
    uv = ans["primitive_uvs"].numpy().astype(np.float64)
    bary = np.column_stack([1.0 - uv[:, 0] - uv[:, 1], uv[:, 0], uv[:, 1]])
    bw = np.clip(bary, 0, 1) / np.maximum(np.clip(bary, 0, 1).max(1, keepdims=True), 1e-9)  # 최근접점에 가까운 꼭짓점일수록 1
    # 최근접 삼각형 법선과 (구동점 − 최근접점) 방향이 부호 거리와 어긋나면(접힘·틈 너머) 이번 단계에서 버림
    dvec = P[bad] - ans["points"].numpy()
    pn = ans["primitive_normals"].numpy()
    sdb = (v - T)[bad]
    cons = np.einsum("ij,ij->i", pn, dvec) * np.sign(sdb)
    ok = (cons >= -0.25 * np.abs(sdb)) | (np.abs(sdb) < 0.5)
    rec["dropped_inconsistent"] = int((~ok).sum())
    Fc, dvec, pn, sdb, bw = Fc[ok], dvec[ok], pn[ok], sdb[ok], bw[ok]
    bad_idx = np.nonzero(bad)[0][ok]
    bad = np.zeros_like(bad)
    bad[bad_idx] = True
    # 미는 방향: 밖 구동점은 최근접점→구동점, 안 구동점(두께 부족)은 구동점→최근접점. 거의 표면이면 삼각형 법선.
    dl = np.linalg.norm(dvec, axis=1, keepdims=True)
    ddir = np.where(np.abs(sdb)[:, None] > 0.3, np.sign(sdb)[:, None] * dvec / np.maximum(dl, 1e-9), pn)
    n = len(V)
    seed = np.zeros(n + 1)
    sig = np.full(n + 1, SIG)
    dsum = np.zeros((n + 1, 3))
    vv, ss = v[bad], S[bad]
    order = np.argsort(vv)  # 오름차순 기록 → 중복 인덱스는 마지막(최대 부족량) 값이 남음
    for k in range(3):
        val = vv * bw[:, k]
        o2 = np.argsort(val)
        idx = Fc[o2, k]
        seed[idx] = np.maximum(seed[idx], val[o2])
        sig[idx] = ss[o2]
        np.add.at(dsum, Fc[:, k], ddir * val[:, None])
    seed, sig, dsum = seed[:n], sig[:n], dsum[:n]
    seed[~movable] = 0
    seed[skin.ear_v] = 0
    N = skin.normals(V)
    ks = np.nonzero(seed > 0)[0]
    dk = dsum[ks] / np.maximum(np.linalg.norm(dsum[ks], axis=1, keepdims=True), 1e-9)
    dk = np.where((np.einsum("ij,ij->i", dk, N[ks]) > 0.0)[:, None], dk, N[ks])  # 안쪽을 향하면 법선
    disp = np.zeros(n)
    U = np.zeros((n, 3))
    tree = cKDTree(V[head])
    for k, d_k in zip(ks, dk):
        sk = sig[k]
        nn = head[tree.query_ball_point(V[k], 3 * sk)]
        r2 = np.sum((V[nn] - V[k]) ** 2, 1)
        att = 1.0 - np.maximum(0.0, face_m[nn] - face_m[k])
        g = seed[k] * np.exp(-r2 / (2 * sk * sk)) * att
        disp[nn] = np.maximum(disp[nn], g)
        U[nn] += g[:, None] * d_k
    disp[ks] = np.maximum(disp[ks], seed[ks])
    disp *= np.maximum(fade, seed > 0)  # 아래쪽 감쇠(씨앗 정점 자체는 그대로)
    disp[~movable] = 0
    step = np.minimum(np.minimum(disp, step_max), np.maximum(0.4, 0.5 * skin.mel))  # 조밀한 곳은 작게(접힘 방지)
    un = np.linalg.norm(U, axis=1, keepdims=True)
    D = np.where(un > 1e-9, U / np.maximum(un, 1e-9), N)
    D = np.where((np.einsum("ij,ij->i", D, N) > 0.0)[:, None], D, N)
    dv = D * step[:, None]
    # 누적 변위 상한(안전장치)
    tot = np.linalg.norm(V + dv - skin.V0, axis=1)
    over = tot > DISP_MAX_MM
    if over.any():
        dv[over] *= 0.0
        rec["capped"] = int(over.sum())
    dv = skin.ear_harmonic(dv)  # 귀 영역: 주변 변위의 조화 보간
    V = V + dv
    rec.update(step_max=round(float(step.max()), 2), n_moved=int((step > 0.01).sum()))
    if smooth:
        V = taubin(skin, V, ctx, rounds=2, dilate=2)
    return V, rec, False


def taubin(skin, V, ctx, rounds=2, dilate=2):
    acc = np.linalg.norm(V - ctx.V_ref, axis=1)
    w = (acc > 0.3).astype(float)
    for _ in range(dilate):
        w = np.maximum(w, (skin.A @ w) / skin.deg)
    w *= (1.0 - ctx.face_m) * (ctx.face_m < 0.5) * (1.0 - ctx.ear_m) * ctx.fade
    w[~ctx.movable] = 0
    for _ in range(rounds):
        V = V + 0.5 * w[:, None] * skin.laplace(V)
        V = V - 0.53 * w[:, None] * skin.laplace(V)
    return V


def face_flip_count(F, V0, V):
    return face_flips(F, V0, V)


def nose_wrap(skin, C, fixed, sigmas=((3.0, 0.5), (3.0, 0.35), (3.5, 0.35), (2.5, 0.35)), t=T_NOSE, n_it=30):
    """코 연골 덮기: 부족한 연골 점 중심의 가우스 '공간 변위장'(방향 = 강평활 표면 법선)으로 코 피부를 민다.

    피부 정점마다 씨앗을 두는 일반 밀기는 콧구멍 벽이 서로 엇갈려 접히므로, 연골 점에서 공간으로 퍼지는
    매끄러운 변위장을 쓴다(콧구멍 양쪽 벽이 함께 움직임). 상태마다 (피부 밖 연골 점 수, 면 뒤집힘)을 기록하고
    뒤집힘 0 인 상태 중 피부 밖이 가장 적은(같으면 먼저 나온) 상태를 고른다. 눈확·입술 고정 정점은 움직이지 않는다.
    """
    V0 = skin.V0
    R = np.nonzero((cKDTree(C).query(V0)[0] < 16.0) & ~fixed)[0]
    R = np.intersect1d(R, skin.body_v)
    Ns = skin.smooth_normals(40)
    tried = []
    best = None
    for sig, relax in sigmas:
        V = V0.copy()
        for it in range(n_it + 1):
            d = signed_d(skin.scene(V), C)
            need = d + t
            fl = face_flips(skin.F, V0, V)
            st = {"sigma": sig, "relax": relax, "it": it, "outside": int((d > 0).sum()), "need_gt0.05": int((need > 0.05).sum()),
                  "out_max_mm": round(float(d.max()), 2), "flips": fl, "disp_max": round(float(np.linalg.norm(V - V0, axis=1).max()), 2)}
            if fl == 0 and (best is None or st["outside"] < best[0]["outside"]
                            or (st["outside"] == best[0]["outside"] and st["need_gt0.05"] < best[0]["need_gt0.05"])):
                best = (st, V.copy())
            if fl > 0 or (need > 0.05).sum() == 0 or it == n_it:
                tried.append(st)
                break
            b = need > 0.05
            Pb, nb = C[b], need[b]
            db = Ns[cKDTree(V).query(Pb)[1]]
            tr = cKDTree(Pb)
            mag = np.zeros(len(V))
            U = np.zeros((len(V), 3))
            for i, lst in zip(R, tr.query_ball_point(V[R], 3 * sig)):
                if lst:
                    g = nb[lst] * np.exp(-np.sum((Pb[lst] - V[i]) ** 2, 1) / (2 * sig * sig))
                    mag[i] = g.max()
                    U[i] = (g[:, None] * db[lst]).sum(0)
            U /= np.maximum(np.linalg.norm(U, axis=1, keepdims=True), 1e-9)
            V = V + (relax * mag)[:, None] * U
        log("  코 시도", tried[-1], "| 최선", best[0] if best else None)
        if best is not None and best[0]["outside"] == 0:
            break
    return best[1], {"chosen": best[0], "tried": tried}


def deform(skin, drv, face_m, V_init=None, n_smooth_it=24, n_push_it=10):
    ctx = Ctx(skin, face_m)
    V = skin.V0.copy() if V_init is None else V_init.copy()
    ctx.V_ref = V.copy()  # 평활 대상(움직인 영역) 판정 기준 = 일반 밀기 시작 상태(코 단계 결과)
    ctx.movable[np.linalg.norm(V - skin.V0, axis=1) > 0.01] = False  # 코 단계에서 옮긴 정점은 고정
    hist, it = [], 0
    for phase, n_it, smooth, smax in (("반복", n_smooth_it, True, STEP_MAX), ("밀기", n_push_it, False, 10.0)):
        for _ in range(n_it):
            V, rec, done = push_step(skin, V, drv, ctx, smooth, smax, it)
            rec["phase"] = phase
            hist.append(rec); log(" ", rec); it += 1
            if done:
                break
    V = taubin(skin, V, ctx, rounds=3, dilate=0)  # 마무리: 움직인 영역만 가벼운 Taubin
    for rnd in range(3):
        V, nfix = untangle(skin, V, ctx)
        hist.append({"phase": "뒤집힘 풀기", "round": rnd, "flips_fixed_iters": nfix,
                     "flips_left": face_flips(skin.F, skin.V0, V)})
        log(" ", hist[-1])
        for _ in range(n_push_it):
            V, rec, done = push_step(skin, V, drv, ctx, False, 10.0, it)
            rec["phase"] = "마무리"
            hist.append(rec); log(" ", rec); it += 1
            if done:
                break
        if face_flips(skin.F, skin.V0, V) == 0:
            break
    if face_flips(skin.F, skin.V0, V) > 0:  # 마지막: 남은 뒤집힘은 이웃 평균 + 국소 수축으로 반드시 푼다
        V, nfix = untangle(skin, V, ctx, max_it=300, shrink_after=60)
        hist.append({"phase": "뒤집힘 풀기(최종, 국소 수축 허용)", "flips_fixed_iters": nfix,
                     "flips_left": face_flips(skin.F, skin.V0, V)})
        log(" ", hist[-1])
    return V, hist


def untangle(skin, V, ctx, max_it=60, shrink_after=None):
    """뒤집힌 면(원래 법선과 내적 < 0)의 움직일 수 있는 꼭짓점 변위를 1고리 이웃 평균으로 바꾸기를 반복."""
    dv = V - skin.V0
    for k in range(max_it):
        Vc = skin.V0 + dv
        n0 = np.cross(skin.V0[skin.F[:, 1]] - skin.V0[skin.F[:, 0]], skin.V0[skin.F[:, 2]] - skin.V0[skin.F[:, 0]])
        n1 = np.cross(Vc[skin.F[:, 1]] - Vc[skin.F[:, 0]], Vc[skin.F[:, 2]] - Vc[skin.F[:, 0]])
        fl = np.einsum("ij,ij->i", n0, n1) < 0
        if not fl.any():
            return Vc, k
        vs = np.unique(skin.F[fl])
        # 뒤집힌 면 꼭짓점 + 1고리(얼굴 핵심·눈·입 고정은 그대로)
        ring = np.unique(np.r_[vs, skin.A[vs].indices])
        ring = ring[ctx.movable[ring] | np.isin(ring, skin.ear_v)]
        avg = (skin.A @ dv) / skin.deg[:, None]
        dv[ring] = 0.5 * dv[ring] + 0.5 * avg[ring]
        if shrink_after is not None and k >= shrink_after:
            # 뒤집힌 면의 세 꼭짓점을 같은 변위(면 평균, 고정 꼭짓점이 있으면 그 변위)로 → 원래 모양 그대로 평행이동
            for f in np.nonzero(fl)[0]:
                vv3 = skin.F[f]
                fixed3 = ~(ctx.movable[vv3] | np.isin(vv3, skin.ear_v))
                tgt = dv[vv3[fixed3]].mean(0) if fixed3.any() else dv[vv3].mean(0)
                dv[vv3[~fixed3]] = tgt
    return skin.V0 + dv, max_it


# ───────────────────────── 측정 ─────────────────────────
def measure_layers(L, V, F, label, cache=None):
    """Z > 1380 정점: R.Solid(피부 전체, 연결성분별 감김수) 내부 판정 + 삼각형 최근접 거리."""
    if cache and Path(cache).exists():
        log(f"측정 캐시 사용: {cache}")
        return json.loads(Path(cache).read_text(encoding="utf-8"))
    sol = R.Solid([trimesh.Trimesh(V, F, process=False)], cand_mm=1e9)
    sc = o3d.t.geometry.RaycastingScene()
    sc.add_triangles(o3d.core.Tensor(V.astype(np.float32)), o3d.core.Tensor(F.astype(np.uint32)))
    res = {}
    for lid in MEASURE_LAYERS:
        P = L[lid]["v"]
        P = P[P[:, 2] > Z_MEASURE]
        t0 = time.time()
        ins = sol.inside(P)
        dist = sc.compute_distance(o3d.core.Tensor(P.astype(np.float32))).numpy()
        out = ~ins
        r = {"n": int(len(P)), "outside": int(out.sum()), "outside_pct": round(100 * out.mean(), 3),
             "out_mm_p50_p90_max": pct(dist[out])}
        if lid == "cartilage":
            nose = (P[:, 1] < -150) & (P[:, 2] > 1440) & (np.abs(P[:, 0]) < 30)
            ear = (np.abs(P[:, 0]) > 55) & (P[:, 2] > 1440)
            for nm, m in (("nose", nose), ("ear", ear), ("larynx_other", ~nose & ~ear)):
                r[nm] = {"n": int(m.sum()), "outside": int((out & m).sum()),
                         "outside_pct": round(100 * (out & m).sum() / max(1, m.sum()), 3),
                         "out_mm_p50_p90_max": pct(dist[out & m])}
        res[lid] = r
        log(f"  [{label}] {lid:28s} n={len(P):6d} 밖 {r['outside_pct']:6.2f}%  {r['out_mm_p50_p90_max']}  ({time.time()-t0:.0f}s)")
    if cache:
        Path(cache).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def muscle_parts_outside(L, V, F):
    """새 근육 레이어 4종 전 정점: 출처(BP3D/절차 생성)별 피부 밖 비율."""
    sol = R.Solid([trimesh.Trimesh(V, F, process=False)], cand_mm=1e9)
    res = {}
    for lid in HEAD_MUSCLES:
        Vm, Fm, parts = L[lid]["v"], L[lid]["f"], L[lid]["parts"]
        out = ~sol.inside(Vm)
        src_v = np.full(len(Vm), "", dtype=object)
        for p in parts:
            src_v[np.unique(Fm[p["f0"]:p["f1"]])] = "procedural" if "절차" in str(p.get("src", "")) else "BP3D"
        r = {"n": int(len(Vm)), "outside_pct_all": round(100 * out.mean(), 3)}
        for s in ("BP3D", "procedural"):
            m = src_v == s
            if m.any():
                r[f"outside_pct_{s}"] = round(100 * (out & m).sum() / m.sum(), 3)
        z = Vm[:, 2] > Z_MEASURE
        r["outside_pct_z1380"] = round(100 * (out & z).sum() / max(1, z.sum()), 3)
        res[lid] = r
    return res


def face_flips(F, V0, V1):
    def fn(V):
        n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        return n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)
    return int((np.einsum("ij,ij->i", fn(V0), fn(V1)) < 0).sum())


def self_intersections(V, F, zmin=1250.0):
    keep = np.all(V[F][:, :, 2] > zmin, axis=1)
    m = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(V), o3d.utility.Vector3iVector(F[keep].astype(np.int32)))
    pairs = np.asarray(m.get_self_intersecting_triangles())
    return int(len(pairs))


def bone_landmarks(bone_v):
    """피부–머리뼈 두께 측정점과 바깥 방향."""
    B = bone_v
    mid = np.abs(B[:, 0]) < 4
    lm = {}
    m = mid & (np.abs(B[:, 2] - 1595) < 4)
    p = B[m][np.argmin(B[m][:, 1])]; lm["이마(정중, Z≈1595)"] = (p, np.array([0, -1.0, 0.25]))
    p = B[mid][np.argmax(B[mid][:, 2])]; lm["정수리(머리뼈 최고점)"] = (p, np.array([0, 0, 1.0]))
    m = mid & (B[:, 2] > 1480) & (B[:, 2] < 1560)
    p = B[m][np.argmax(B[m][:, 1])]; lm["바깥뒤통수융기(inion)"] = (p, np.array([0, 1.0, 0]))
    for side, sx in (("오른", -1), ("왼", 1)):
        m = (sx * B[:, 0] > 42) & (sx * B[:, 0] < 70) & (B[:, 1] > -85) & (B[:, 1] < -45) & (B[:, 2] > 1440) & (B[:, 2] < 1500)
        if m.any():
            c = B[m]
            p = c[np.argmin(c[:, 2])]  # 꼭지돌기 끝(귀 뒤 가장 낮은 머리뼈 점)
            lm[f"{side}쪽 꼭지돌기"] = (p, np.array([sx * 0.75, 0.35, -0.55]))
    # 목뼈 가시돌기: 정중 뒤쪽 끝 Y의 Z 분포에서
    m = mid & (B[:, 2] > 1340) & (B[:, 2] < 1475) & (B[:, 1] > -60)
    c = B[m]
    zb = np.arange(1340, 1476, 3)
    prof = []
    for z in zb:
        s = c[np.abs(c[:, 2] - z) < 1.5]
        prof.append(s[np.argmax(s[:, 1])] if len(s) else None)
    lm["_profile"] = [(float(z), None if q is None else q.round(1).tolist()) for z, q in zip(zb, prof)]
    return lm


def thickness(skin, V, lm):
    sc = skin.scene(V)
    out = {}
    for k, val in lm.items():
        if k.startswith("_"):
            continue
        p, d = val
        d = d / np.linalg.norm(d)
        ray = o3d.core.Tensor(np.r_[p, d][None].astype(np.float32))
        th = float(sc.cast_rays(ray)["t_hit"].numpy()[0])
        out[k] = {"bone_pt": np.round(p, 1).tolist(), "dir": np.round(d, 2).tolist(),
                  "skin_mm": round(th, 1) if np.isfinite(th) else None}
    return out


# ───────────────────────── 그림 ─────────────────────────
def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _section(V, F, origin, normal):
    tm = trimesh.Trimesh(V, F, process=False)
    segs = trimesh.intersections.mesh_plane(tm, normal, origin)
    return segs


def fig_sections(L, skin, V1, path):
    plt = _plt()
    from matplotlib.collections import LineCollection
    fig, axs = plt.subplots(1, 3, figsize=(21, 9))
    specs = [("정중 시상 단면 X = 0", [0, 0, 0], [1, 0, 0], (1, 2), "Y (+뒤) mm", "Z mm"),
             ("시상 단면 X = −40 (오른쪽)", [-40, 0, 0], [1, 0, 0], (1, 2), "Y (+뒤) mm", "Z mm"),
             ("가로 단면 Z = 1530", [0, 0, 1530], [0, 0, 1], (0, 1), "X (+왼쪽) mm", "Y (+뒤) mm")]
    layers = [("skeleton_axial", "#888888", 1.2, "머리뼈·목뼈"), ("muscle_scalp", "#d9822b", 1.0, "머리덮개 근육"),
              ("muscle_neck_posterior", "#c0392b", 1.0, "뒤목 근육"), ("muscle_neck_anterior", "#e67e22", 0.7, "앞목 근육"),
              ("muscle_face", "#b9770e", 0.7, "얼굴 근육"), ("cartilage", "#2e86c1", 1.0, "연골")]
    for ax, (ttl, o, n, (a, b), xl, yl) in zip(axs, specs):
        for lid, col, lw, nm in layers:
            Vm, Fm = L[lid]["v"], L[lid]["f"]
            keep = np.any(Vm[Fm][:, :, 2] > 1300, axis=1)
            s = _section(Vm, Fm[keep], o, n)
            if len(s):
                ax.add_collection(LineCollection(s[:, :, [a, b]], colors=col, linewidths=lw, label=nm))
        for VV, col, ls, nm in ((skin.V0, "#7f8c8d", "--", "피부 재정합 전"), (V1, "#27ae60", "-", "피부 재정합 후")):
            keep = np.all(VV[skin.body_f][:, :, 2] > 1280, axis=1)
            s = _section(VV, skin.body_f[keep], o, n)
            ax.add_collection(LineCollection(s[:, :, [a, b]], colors=col, linewidths=2.2, linestyles=ls, label=nm))
        ax.set_aspect("equal")
        if b == 2:
            ax.set_xlim(-230, 60); ax.set_ylim(1300, 1670)
        else:
            ax.set_xlim(-110, 110); ax.set_ylim(-220, 60)
        ax.set_title(ttl, fontsize=14); ax.set_xlabel(xl); ax.set_ylabel(yl); ax.grid(alpha=0.3)
    h, lb = axs[0].get_legend_handles_labels()
    fig.legend(h, lb, loc="lower center", ncol=8, fontsize=11)
    fig.suptitle("머리·목 피부 재정합 — 단면 비교 (회색 점선: 전, 초록 실선: 후)", fontsize=16)
    fig.subplots_adjust(left=0.04, right=0.99, top=0.92, bottom=0.12, wspace=0.18)
    fig.savefig(path, dpi=80)
    plt.close(fig)


def _render_ax(ax, P, colors, elev, azim, lim):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
    e, a = np.deg2rad(elev), np.deg2rad(azim)
    cam = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    sh = 0.45 + 0.55 * np.abs(nrm @ cam)
    fc = np.clip(colors[:, :3] * sh[:, None], 0, 1)
    ax.add_collection3d(Poly3DCollection(P, facecolors=fc, edgecolors="none", linewidths=0))
    (lo, hi) = lim
    mid, half = (lo + hi) / 2, (hi - lo).max() / 2
    for i, s in enumerate("xyz"):
        getattr(ax, f"set_{s}lim")(mid[i] - half, mid[i] + half)
    ax.set_box_aspect((1, 1, 1), zoom=1.3)
    ax.set_proj_type("ortho")
    ax.view_init(elev=elev, azim=azim)
    ax.set_axis_off()


def fig_displacement(skin, V1, path):
    plt = _plt()
    import matplotlib
    disp = np.linalg.norm(V1 - skin.V0, axis=1)
    F = skin.body_f
    keep = np.all(V1[F][:, :, 2] > 1300, axis=1)
    Fk = F[keep]
    P = V1[Fk]
    fd = disp[Fk].mean(1)
    vmax = max(1.0, float(np.percentile(disp[disp > 0.05], 99))) if (disp > 0.05).any() else 1.0
    cmap = plt.get_cmap("turbo")
    cols = cmap(np.clip(fd / vmax, 0, 1))
    lim = (P.reshape(-1, 3).min(0), P.reshape(-1, 3).max(0))
    fig = plt.figure(figsize=(18, 16))
    for k, (nm, el, az) in enumerate([("뒤", 5, 90), ("오른쪽 옆", 5, 180), ("위", 89, -90), ("왼쪽 뒤 비스듬히", 25, 45)]):
        ax = fig.add_subplot(2, 2, k + 1, projection="3d")
        _render_ax(ax, P, cols, el, az, lim)
        ax.set_title(nm, fontsize=15)
    sm = matplotlib.cm.ScalarMappable(cmap=cmap, norm=matplotlib.colors.Normalize(0, vmax))
    cb = fig.colorbar(sm, ax=fig.axes, orientation="horizontal", fraction=0.03, pad=0.02)
    cb.set_label("피부 변위 크기 (mm)", fontsize=13)
    fig.suptitle(f"머리·목 피부 재정합 변위 (최대 {disp.max():.1f} mm)", fontsize=17)
    fig.savefig(path, dpi=72)
    plt.close(fig)


def fig_nose_ear(L, skin, V1, path):
    plt = _plt()
    Vc, Fc = L["cartilage"]["v"], L["cartilage"]["f"]
    F = skin.body_f
    views = [("코 (오른쪽 앞 비스듬히)", 10, -125, np.array([-45, -235, 1440]), np.array([45, -150, 1530])),
             ("코 (옆)", 0, 180, np.array([-45, -235, 1440]), np.array([45, -150, 1530])),
             ("오른쪽 귓바퀴 (옆)", 0, 180, np.array([-110, -125, 1460]), np.array([-40, -30, 1565])),
             ("왼쪽 귓바퀴 (옆)", 0, 0, np.array([40, -125, 1460]), np.array([110, -30, 1565]))]
    fig = plt.figure(figsize=(22, 11.5))
    for row, (VV, tag) in enumerate(((skin.V0, "전"), (V1, "후"))):
        for col, (nm, el, az, lo, hi) in enumerate(views):
            ax = fig.add_subplot(2, 4, row * 4 + col + 1, projection="3d")
            ks = np.all((VV[F] >= lo) & (VV[F] <= hi), axis=(1, 2))
            kc = np.all((Vc[Fc] >= lo) & (Vc[Fc] <= hi), axis=(1, 2))
            P = np.vstack([VV[F[ks]], Vc[Fc[kc]]])
            C = np.vstack([np.tile([0.93, 0.78, 0.66, 1], (ks.sum(), 1)), np.tile([0.15, 0.45, 0.85, 1], (kc.sum(), 1))])
            _render_ax(ax, P, C, el, az, (lo, hi))
            ax.set_title(f"{nm} — 재정합 {tag}", fontsize=13)
    fig.suptitle("코·귓바퀴 연골(파랑)과 피부(살색) — 위: 재정합 전, 아래: 재정합 후 (파랑이 보이면 피부 밖)", fontsize=16)
    fig.subplots_adjust(left=0, right=1, top=0.93, bottom=0, wspace=0, hspace=0.05)
    fig.savefig(path, dpi=72)
    plt.close(fig)


# ───────────────────────── 메인 ─────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quick", action="store_true", help="변형·그림만(측정·HTML 생략, 매개변수 조정용)")
    args = ap.parse_args()
    if args.quick:
        args.dry_run = True
    SCRATCH.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    text, m, data = R.load_html()
    ids = [l["id"] for l in data["layers"]]
    Lraw = {l["id"]: l for l in data["layers"]}
    L = {}
    for lid in ids:
        v, f = R.dec(Lraw[lid])
        L[lid] = {"v": R.view2bp(v), "f": f, "parts": Lraw[lid].get("parts")}
    sv, sf = L["skin_bmi20"]["v"], L["skin_bmi20"]["f"]
    assert len(sv) == 10475 and len(sf) == 20908, "skin_bmi20 정점/면 수가 예상과 다름"
    marker = "머리·목 BP3D 재정합"
    if marker in Lraw["skin_bmi20"]["label"]:
        raise SystemExit("이미 재정합된 피부입니다. 백업 HTML에서 복원 후 실행하세요: " + str(BACKUP))
    skin = Skin(sv, sf)
    Lc0 = L["cartilage"]["v"]
    skin.setup_ear(Lc0[(np.abs(Lc0[:, 0]) > 55) & (Lc0[:, 2] > 1440)])
    log(f"귀 영역 정점 {[len(x[0]) for x in skin.ear_sides]}, 경계 {[len(x[1]) for x in skin.ear_sides]}")
    log(f"피부: 정점 {len(sv)}, 면 {len(sf)}, 몸통 면 {len(skin.body_f)}, 눈알 정점 {len(skin.eye_v)}, 입 경계 {len(skin.loop)}")

    # SMPL-X 얼굴 기준점 51개
    zf = np.load(SMPLX_NPZ, allow_pickle=True)
    assert np.array_equal(zf["f"], sf), "피부 면 순서가 SMPL-X와 다름"
    lfi, lbc = zf["lmk_faces_idx"], zf["lmk_bary_coords"]
    def lmk_of(V):
        return np.einsum("nk,nkd->nd", lbc, V[sf[lfi]])
    lmk0 = lmk_of(sv)
    d_lmk = cKDTree(lmk0).query(sv)[0]
    face_m = 1.0 - smoothstep(10.0, 25.0, d_lmk)
    face_m[skin.eye_v] = 1.0

    drv_all = build_drivers(L, skin, face_m, lmk0)
    # 구동 제외: 귓바퀴 연골(SMPL-X 귀 모양이 BP3D와 달라 강체 정렬로도 밖 비율이 늘어남 → 귓바퀴는 귀뿌리 따라 강체 이동),
    #            치아(입 구멍 경계가 입술 안쪽 Y≈−166까지 말려 들어가 앞니가 입술 틈에 걸침 → 입술을 밀면 접힘)
    #            코 연골은 별도 단계(nose_wrap, 공간 변위장)로 덮는다
    NO_DRIVE = ("cartilage_ear", "teeth", "cartilage_nose")
    dm = ~np.isin(drv_all[4], NO_DRIVE)
    drv = tuple(x[dm] if isinstance(x, np.ndarray) else x for x in drv_all)
    P, T, S, C, LID, excluded = drv_all
    sc0 = skin.scene(sv)
    v0 = signed_d(sc0, P) + T
    drv_stats = {}
    for lid in np.unique(LID):
        mm = LID == lid
        drv_stats[str(lid)] = {"n": int(mm.sum()), "t_mm": pct(T[mm], (0, 50, 100)),
                               "need_gt0": int((v0[mm] > 0).sum()), "need_p50_p90_max": pct(v0[mm][v0[mm] > 0])}
    log("구동점 부족량(초기):")
    for k, r in drv_stats.items():
        log(f"  {k:28s} {r}")
    log("신경·혈관 제외:", json.dumps(excluded, ensure_ascii=False))

    ctx0 = Ctx(skin, face_m, freeze_face=False)
    Cn = P[LID == "cartilage_nose"]
    V_nose, nose_info = nose_wrap(skin, Cn, ~ctx0.movable)
    log("코 단계:", nose_info["chosen"])
    V1, hist = deform(skin, drv, face_m, V_nose)
    np.save(SCRATCH / "skin_v_refit_last.npy", V1)
    for lid in NO_DRIVE:
        drv_stats[lid]["driving"] = False
    sc1 = skin.scene(V1)
    v1 = signed_d(sc1, P) + T
    for lid in np.unique(LID):
        mm = LID == lid
        drv_stats[str(lid)]["need_after_gt0.05"] = int((v1[mm] > 0.05).sum())
        drv_stats[str(lid)]["need_after_max"] = round(float(v1[mm].max()), 3)
    log("변형 끝", f"{time.time()-t0:.0f}s")

    # ── 품질
    disp = np.linalg.norm(V1 - sv, axis=1)
    flips = face_flips(sf, sv, V1)
    si0, si1 = (-1, -1) if args.quick else (self_intersections(sv, sf), self_intersections(V1, sf))
    tm0, tm1 = (trimesh.Trimesh(*skin.calc_mesh(V), process=False) for V in (sv, V1))
    area0, area1 = trimesh.Trimesh(sv, sf, process=False).area, trimesh.Trimesh(V1, sf, process=False).area
    lmk1 = lmk_of(V1)
    lmd = np.linalg.norm(lmk1 - lmk0, axis=1)
    nose_tip = [13]
    lm_names = (["눈썹"] * 10 + ["코"] * 9 + ["눈"] * 12 + ["입"] * 20)
    eye_c0 = np.array([sv[skin.eye_v[skin.eye_v < 9929]].mean(0), sv[skin.eye_v[skin.eye_v >= 9929]].mean(0)])
    eye_c1 = np.array([V1[skin.eye_v[skin.eye_v < 9929]].mean(0), V1[skin.eye_v[skin.eye_v >= 9929]].mean(0)])
    # 영역
    Lc = L["cartilage"]["v"]
    ear_c = Lc[(np.abs(Lc[:, 0]) > 55) & (Lc[:, 2] > 1440)]
    d_ear = cKDTree(ear_c).query(sv)[0]
    d_nose = cKDTree(lmk0[10:19]).query(sv)[0]
    X, Y, Z = sv.T
    reg = np.full(len(sv), "", dtype=object)
    body = np.zeros(len(sv), bool); body[skin.body_v] = True
    zz = body & (Z >= 1300)
    rules = [("코", d_nose < 12), ("얼굴 앞면", face_m > 0.5), ("귀", (d_ear < 8) & (np.abs(X) > 60)),
             ("정수리", Z > 1600), ("뒤통수", (Y > -60) & (Z >= 1460)), ("목 뒤", (Z < 1460) & (Y > -90)),
             ("목 앞", (Z < 1440) & (Y <= -90)), ("관자", np.abs(X) > 45), ("이마·기타", np.ones(len(sv), bool))]
    for nm, mm in rules:
        sel = zz & (reg == "") & mm
        reg[sel] = nm
    disp_by_region = {}
    for nm, _ in rules:
        mm = reg == nm
        disp_by_region[nm] = {"n": int(mm.sum()), "p50_p90_max_mm": pct(disp[mm]),
                              "moved_gt0.5mm": int((disp[mm] > 0.5).sum())}
    log("영역별 변위:", json.dumps(disp_by_region, ensure_ascii=False))
    log(f"면 뒤집힘 {flips}, 자기 교차(머리·목 Z>1250 쌍) 전 {si0} → 후 {si1}, 표면적 {area0:.0f} → {area1:.0f}, 부피 {tm0.volume:.0f} → {tm1.volume:.0f}")
    log("얼굴 기준점 이동 최대(코끝 제외)", lmd[[i for i in range(51) if i not in nose_tip]].max().round(3), "코끝", lmd[13].round(2))

    # ── 두께
    lm = bone_landmarks(L["skeleton_axial"]["v"])
    th0, th1 = thickness(skin, sv, lm), thickness(skin, V1, lm)
    thick = {k: {"bone_pt": th1[k]["bone_pt"], "dir": th1[k]["dir"], "before_mm": th0[k]["skin_mm"], "after_mm": th1[k]["skin_mm"]}
             for k in th1}
    # 목뼈 가시돌기 C2·C7: 정중 뒤쪽 끝 Y 윤곽에서
    prof = [(z, q) for z, q in lm["_profile"] if q is not None]
    log("정중 뒤쪽 뼈 윤곽:", prof)
    sp = spinous_points(prof)
    for k, p in sp.items():
        lm2 = {k: (np.array(p), np.array([0, 1.0, 0]))}
        a, b = thickness(skin, sv, lm2)[k], thickness(skin, V1, lm2)[k]
        thick[k] = {"bone_pt": a["bone_pt"], "dir": a["dir"], "before_mm": a["skin_mm"], "after_mm": b["skin_mm"]}
    log("피부–뼈 두께:", json.dumps(thick, ensure_ascii=False))

    # ── 그림
    fig_sections(L, skin, V1, OUT_DIR / "head_skin_refit_verify_1_sections.png")
    fig_displacement(skin, V1, OUT_DIR / "head_skin_refit_verify_2_displacement.png")
    fig_nose_ear(L, skin, V1, OUT_DIR / "head_skin_refit_verify_3_nose_ear.png")
    log("그림 저장")
    if args.quick:
        np.save(SCRATCH / "skin_v_refit_quick.npy", V1)
        return

    # ── 측정 전·후 (R.Solid)
    before = measure_layers(L, sv, sf, "전", cache=SCRATCH / "measure_before.json")
    import hashlib
    hv = hashlib.sha1(np.ascontiguousarray(V1.astype(np.float32)).tobytes()).hexdigest()[:12]
    after = measure_layers(L, V1, sf, "후", cache=SCRATCH / f"measure_after_{hv}.json")
    mac = SCRATCH / f"muscle_parts_after_{hv}.json"
    if mac.exists():
        musc_after = json.loads(mac.read_text(encoding="utf-8"))
    else:
        musc_after = muscle_parts_outside(L, V1, sf)
        mac.write_text(json.dumps(musc_after, ensure_ascii=False), encoding="utf-8")
    musc_before_cache = SCRATCH / "muscle_parts_before.json"
    if musc_before_cache.exists():
        musc_before = json.loads(musc_before_cache.read_text(encoding="utf-8"))
    else:
        musc_before = muscle_parts_outside(L, sv, sf)
        musc_before_cache.write_text(json.dumps(musc_before, ensure_ascii=False), encoding="utf-8")
    goals = {lid: {"after_pct": after[lid]["outside_pct"], "goal": "≤ 0.5%", "met": bool(after[lid]["outside_pct"] <= 0.5)}
             for lid in GOAL_LAYERS}
    goals["cartilage_nose"] = {"after_outside": after["cartilage"]["nose"]["outside"], "goal": "0",
                               "met": bool(after["cartilage"]["nose"]["outside"] == 0)}

    report = {
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "script": "scripts/fma/refine_atlas_head_skin.py",
        "dry_run": bool(args.dry_run),
        "method": {
            "summary": "기존 SMPL-X 피부의 국소 비강체 변형(정점 수·면·순서 불변). 머리·목 구조 정점(Z ≥ 1365)이 피부 안쪽 최소 두께 t를 갖도록 "
                       "부족량을 최근접 피부 삼각형 꼭짓점에 씨앗으로 놓고 가우스 최대 확산 → 정점 법선 방향 밀기(반복당 ≤ 4 mm) → 움직인 영역 Taubin 평활을 반복, 이어서 평활 없는 밀기·마무리 Taubin·재밀기.",
            "thickness_mm": {"머리뼈·목뼈·뇌(skeleton_axial·brain·nerve[CNS])": T_BONE, "근육(4종+체간·상지 Z≥1365)": T_MUSCLE,
                             "코 연골": T_NOSE, "귓바퀴 연골": T_EAR, "후두 연골": T_LARYNX, "두피 혈관·신경·동정맥계": T_NV,
                             "얼굴 앞면 구역 뼈": "clip(현재 깊이, 1.0, 5.0)", "얼굴 앞면 구역 근육": "clip(현재 깊이, 0.5, 2.5)",
                             "치아(입술)": "clip(현재 깊이, 1.0, 2.0)"},
            "sigma_mm": {"기본": SIG, "얼굴 앞면": SIG_FACE, "코": SIG_NOSE, "치아": SIG_TEETH, "귀": SIG_EAR},
            "face_mask": "SMPL-X 얼굴 기준점 51개(lmk_faces_idx·lmk_bary_coords)에서 거리 ≤ 10 mm 가중치 1, 25 mm에서 0. 받는 정점 가중치가 씨앗보다 크면 차이만큼 확산 감쇠, 얼굴 앞면은 평활 제외",
            "fade_z_mm": list(FADE), "z_drive_mm": Z_DRIVE, "z_measure_mm": Z_MEASURE, "outlier_mm": OUTLIER_MM,
            "measure": "Z > 1380 구조 정점, 피부(skin_bmi20 전체 = 몸통 + 눈알 두 성분)를 R.Solid로 묶어 연결성분별 감김수 > 0.5 이면 안, "
                       "밖 거리 = 피부 삼각형 최근접 거리(open3d). 감독자 진단(probe.py)과 같은 판정.",
            "why_not_shape_refit": "SMPL-X 형상 계수 재적합은 몸 전체를 바꾸므로 쓰지 않음(지시서 4절).",
        },
        "drivers": drv_stats,
        "drivers_excluded_nerve_vessel": excluded,
        "nose_wrap": nose_info,
        "iterations": hist,
        "outside_skin_z1380": {"before": before, "after": after},
        "goals": goals,
        "muscle_layers_all_vertices": {"before": musc_before, "after": musc_after},
        "skin_displacement": {"all_p50_p90_max_mm": pct(disp[disp > 0.01]), "n_moved_gt0.1mm": int((disp > 0.1).sum()),
                              "by_region": disp_by_region},
        "face_preservation": {
            "landmarks_51_max_mm_excl_nose_tip": round(float(np.delete(lmd, nose_tip).max()), 3),
            "landmarks_51_p50_mm": round(float(np.median(lmd)), 3),
            "nose_tip_lmk13_mm": round(float(lmd[13]), 3),
            "by_group_max_mm": {g: round(float(lmd[[i for i, n in enumerate(lm_names) if n == g]].max()), 3)
                                for g in ("눈썹", "코", "눈", "입")},
            "landmarks_mm": [round(float(x), 3) for x in lmd],
            "eye_center_shift_mm": [round(float(x), 3) for x in np.linalg.norm(eye_c1 - eye_c0, axis=1)],
            "mouth_corner_shift_mm": [round(float(lmd[31]), 3), round(float(lmd[37]), 3)],
        },
        "mesh_quality": {"face_flips": flips, "self_intersect_pairs_head_before": si0, "self_intersect_pairs_head_after": si1,
                         "area_mm2": [round(area0, 0), round(area1, 0)],
                         "volume_mm3_mouth_capped": [round(float(tm0.volume), 0), round(float(tm1.volume), 0)],
                         "volume_change_pct": round(100 * (tm1.volume / tm0.volume - 1), 3),
                         "vertices": len(V1), "faces": len(sf)},
        "skin_bone_thickness": thick,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=_jdef), encoding="utf-8")
    log("보고서:", REPORT)
    np.save(SCRATCH / "skin_v_refit.npy", V1)

    if args.dry_run:
        log("dry-run: HTML 미변경")
        return
    # ── HTML 쓰기
    if not BACKUP.exists():
        shutil.copy2(R.HTML, BACKUP)
        log("백업:", BACKUP)
    Ls = Lraw["skin_bmi20"]
    Ls["pos"] = R.b64(R.bp2view(V1), "<f4")
    Ls["label"] = "체표 피부 (SMPL-X BMI 20 · 어깨벌림 28° · 우측 하지 20° · 머리·목 BP3D 재정합)"
    data["meta"]["basis"] = (data["meta"]["basis"].split(" · 머리·목")[0]
                             + " · 머리·목 피부 BP3D 머리뼈·근육·연골 덮개 재정합(2026-12-04, refine_atlas_head_skin.py)")
    new = text[:m.start(2)] + json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + text[m.end(2):]
    R.HTML.write_text(new, encoding="utf-8")
    log("HTML 저장", f"{len(new)/1e6:.2f} MB")
    # 다시 읽어 확인
    t2, m2, d2 = R.load_html()
    L2 = {l["id"]: l for l in d2["layers"]}
    v2, f2 = R.dec(L2["skin_bmi20"])
    chk = {"layers": len(d2["layers"]), "skin_v": len(v2), "skin_f": len(f2),
           "pos_b64_len": len(L2["skin_bmi20"]["pos"]), "max_abs_diff_mm": float(np.abs(R.view2bp(v2) - V1).max()),
           "other_layers_unchanged": all(L2[k]["pos"] == Lraw[k]["pos"] and L2[k]["idx"] == Lraw[k]["idx"] for k in ids if k != "skin_bmi20"),
           "idx_unchanged": L2["skin_bmi20"]["idx"] == Lraw["skin_bmi20"]["idx"], "html_mb": round(len(t2.encode('utf-8')) / 1e6, 2)}
    log("HTML 재확인:", chk)
    report["html_check"] = chk
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=_jdef), encoding="utf-8")
    # 근육 보고서에 새 키 추가
    mr = json.loads(MUSCLE_REPORT.read_text(encoding="utf-8"))
    mr["after_skin_refit"] = {
        "date": "2026-12-04", "script": "scripts/fma/refine_atlas_head_skin.py",
        "note": "skin_bmi20 머리·목 재정합 후 재측정(피부 = 표시 skin_bmi20 감김수). 기존 키의 신뢰/불신뢰 구역 구분은 재정합 전 피부 기준.",
        "outside_skin_z1380": {lid: after[lid] for lid in HEAD_MUSCLES},
        "outside_skin_z1380_before": {lid: before[lid] for lid in HEAD_MUSCLES},
        "outside_skin_all_vertices_by_src": musc_after,
        "outside_skin_all_vertices_by_src_before": musc_before,
    }
    MUSCLE_REPORT.write_text(json.dumps(mr, ensure_ascii=False, indent=1, default=_jdef), encoding="utf-8")
    log("근육 보고서 after_skin_refit 추가")
    log(f"끝 {time.time()-t0:.0f}s")


def spinous_points(prof):
    """정중 뒤쪽 끝 Y 윤곽(Z 오름차순)에서 C7(가장 아래 국소 최대)과 C2(뒤통수뼈 아래 첫 큰 돌출) 추정."""
    z = np.array([p[0] for p in prof])
    y = np.array([p[1][1] for p in prof])
    pts = np.array([p[1] for p in prof])
    loc = [i for i in range(1, len(y) - 1) if y[i] >= y[i - 1] and y[i] >= y[i + 1]]
    out = {}
    if not loc:
        return out
    c7 = [i for i in loc if z[i] < 1395]
    if c7:
        i = max(c7, key=lambda i: y[i]); out["C7 가시돌기"] = pts[i].tolist()
    c2 = [i for i in loc if 1420 <= z[i] <= 1465]
    if c2:
        i = max(c2, key=lambda i: y[i]); out["C2 가시돌기"] = pts[i].tolist()
    return out


if __name__ == "__main__":
    main()
