#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fma-3d-acupoint-atlas-bmi25.html 목·어깨 근육 선형 근섬유(기시→정지) 레이어 2종 생성.

근거: data/근육 명칭.xlsx, tools/fma-3d-acupoint-atlas-bmi25-작업지침서-및-보정내역.md (1.1·1.2·3.6~3.9절)

새 레이어 (group "muscle", muscle_neck_posterior 바로 뒤, 기존 46개 레이어는 바이트 단위로 그대로)
  muscle_neck_linear       목 근육 선형 근섬유 (기시→정지)    #e05a47  0.9
  muscle_shoulder_linear   어깨 근육 선형 근섬유 (기시→정지)  #d97706  0.9
각 근육(갈래·부분)·좌우마다 3~7개의 관형 근섬유 가닥(8각 단면, 13점 = 12구간, 반지름 1.0~1.8 mm,
기시·정지 끝은 힘줄처럼 가늘게)을 만들고 parts {ko,en,fma,src,excel,side,f0,f1}(+id·head·origin·insertion·strands)를 단다.
src = "선형 근섬유 (기시→정지): <기시> → <정지>" 이므로 3D 클릭 시 근육 이름·FMA·좌우·기시→정지가 바로 보인다.

방법
  1. HTML에 실제 표시되는 골격(skeleton_axial, 어깨벌림 28° skeleton_upper, cartilage)을 BP3D 좌표로 복원하고
     BP3D 원본 뼈 요소(위팔뼈는 abduct_arm_vertices와 같은 강체 회전)를 최근접 라벨로 붙인다.
  2. 표시 뼈에서 기준점을 잰다: 뒤통수뼈(바깥뒤통수융기·위/아래목덜미선)·꼭지돌기·아래턱·목뿔뼈·방패연골,
     목뼈 C1~C7(가시돌기·가로돌기 앞/뒤결절·관절기둥)·등뼈 T1~T10, 갈비뼈 1~9(몸통 축 각도 φ로 위치 지정)·늑연골,
     복장뼈자루·몸통, 빗장뼈(축 비율 f별 위/앞/뒤/아래면), 어깨뼈(평면 좌표: 위/아래각·안쪽/가쪽모서리·가시·봉우리·
     부리돌기·관절오목·가시위/아래오목·어깨밑오목), 위팔뼈(축 좌표 t·단면 방향 φ: 큰/작은결절 면·결절사이고랑 입술/바닥·
     세모근거친면·안쪽 몸통 중간).
  3. 근육마다 기시선·정지선(뼈 표면 기준점 폴리라인 또는 표시 근육 메쉬–뼈 접촉 띠)을 같은 방향으로 정렬해 k개로 나누고
     (부채꼴/평행 다발, 비틀림 근육은 역순), 경유점과 함께 구심 Catmull-Rom 중심선을 만든다.
  4. 안내 메쉬(표시 muscle_neck_* parts, 어깨 근육은 BP3D 요소 obj에 기시→정지 비율만큼 어깨벌림을 섞은 자세)로
     근복 구간만 끌어당겨 실제 근육 부피를 따르게 하고, 흉곽 근육은 갈비뼈 바깥 포락면 밖으로 낸다.
  5. 골 이격: 내부 경유점만 감김수 판정(R.Solid) 부호 거리 < 반지름 + 0.8 mm 이면 골 밖으로(R.push_out), 국소 스무딩,
     호길이 재표본화(13점) 후 마지막 골 이격. 기시·정지 끝점은 뼈 표면(최근접 삼각형) + 법선 0.4 mm에 고정.
  6. QA: NaN, 면 인덱스, parts f0..f1 연속성, 중심선·정점 골 내부율(끝 링 제외/포함), 구간 골 관통, 흉곽 내부,
     끝점–뼈 간격, 좌우 대칭(거울상 거리), 안내 메쉬 일치율, 엑셀 대응, node --check.

사용 (PowerShell, open3d 필요; pandas 대신 openpyxl):
  python -X utf8 -W ignore scripts/fma/build_neck_shoulder_linear_muscles.py            # HTML·명세·보고서·그림 갱신
  python -X utf8 -W ignore scripts/fma/build_neck_shoulder_linear_muscles.py --dry-run  # HTML 미변경(명세·보고서·그림만)
  ... --only scm,deltoid --no-figs                                                       # 일부 근육만 (dry-run 디버그)
다시 실행하면 두 레이어를 같은 자리에서 교체한다(멱등). 기존 46개 레이어 문자열은 바이트 비교로 확인한다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import open3d as o3d
import trimesh
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import refine_atlas_nerve_bone_clearance as R  # noqa: E402  (load_html, dec, b64, view2bp, bp2view, Solid, push_out)
import build_fma_3d_atlas as B  # noqa: E402  (abduct_arm_vertices, rot_about_y, _rot_y_weighted, _catmull_rom_centripetal)
import mesh3d as M  # noqa: E402  (BP3D 색인·요소 obj)

REPO = HERE.parents[1]
HTML = R.HTML
XLSX = REPO / "data" / "근육 명칭.xlsx"
OUT_DIR = REPO / "data" / "fma_3d_custom"
SPECS = OUT_DIR / "neck_shoulder_linear_muscle_specs.json"
REPORT = OUT_DIR / "neck_shoulder_linear_muscle_report.json"
FIG_AP = OUT_DIR / "neck_shoulder_linear_verify_anterior_posterior.png"
FIG_LAT = OUT_DIR / "neck_shoulder_linear_verify_lateral.png"
CACHE = Path(os.environ.get("NSL_CACHE", str(Path(tempfile.gettempdir()) / "acupoint_nsl_cache")))
TODAY = "2026-12-04"

ANCHOR = "muscle_neck_posterior"
NEW_LAYERS = [
    # id, label, color, opacity, 근육 그룹
    ("muscle_neck_linear", "목 근육 선형 근섬유 (기시→정지)", "#e05a47", 0.9, "neck"),
    ("muscle_shoulder_linear", "어깨 근육 선형 근섬유 (기시→정지)", "#d97706", 0.9, "shoulder"),
]
NEW_IDS = [x[0] for x in NEW_LAYERS]
N_RAD = 8            # 관 단면 정점 수
N_PTS = 13           # 가닥 중심선 점 수 (12구간)
MARGIN = 0.8         # 내부 경유점 골 이격 여유 (반지름 위, mm)
END_OFF = 0.4        # 기시·정지 끝점: 뼈 표면 + 법선 방향 (mm)
SIDES = ("R", "L")
SX = {"R": -1.0, "L": 1.0}
SIDE_NAME = {"R": "right", "L": "left"}
SRC_PREFIX = "선형 근섬유 (기시→정지)"
SRC_BASIS = "절차 생성(표시 골격 기준점·표시/BP3D 근육 안내)"


def log(s, t0=[time.time()]):  # noqa: B006
    print(f"{s}  [{time.time() - t0[0]:.0f}s]", flush=True)


def unit(v):
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-12)


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def crop(V, F, zlo, zhi):
    k = np.all((V[F][:, :, 2] > zlo) & (V[F][:, :, 2] < zhi), axis=1)
    F2 = F[k]
    u, inv = np.unique(F2.ravel(), return_inverse=True)
    return V[u], inv.reshape(-1, 3), u


def resample(p, n):
    p = np.asarray(p, float)
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    arc = np.r_[0.0, np.cumsum(seg)]
    if arc[-1] < 1e-9:
        return np.repeat(p[:1], n, axis=0)
    t = np.linspace(0.0, arc[-1], n)
    return np.column_stack([np.interp(t, arc, p[:, k]) for k in range(3)])


def polyline_at(P, u):
    """폴리라인 P(n,3)의 호길이 비 u ∈ [0,1] 지점."""
    P = np.atleast_2d(np.asarray(P, float))
    if len(P) == 1:
        return P[0].copy()
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    arc = np.r_[0.0, np.cumsum(seg)]
    t = float(np.clip(u, 0.0, 1.0)) * arc[-1]
    return np.array([np.interp(t, arc, P[:, k]) for k in range(3)])


# ───────────────────────── 1. 표시 골격 로드·라벨 ─────────────────────────
ORD = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth"]
AXIAL_ELEMENTS = (
    [("occ", "occipital bone"), ("mand", "mandible"), ("hyoid", "hyoid bone"),
     ("temp_R", "right temporal bone"), ("temp_L", "left temporal bone"), ("C1", "atlas"), ("C2", "axis")]
    + [(f"C{k}", f"{ORD[k - 1]} cervical vertebra") for k in range(3, 8)]
    + [(f"T{k}", f"{ORD[k - 1]} thoracic vertebra") for k in range(1, 11)]
    + [(f"rib{k}_{s}", f"{SIDE_NAME[s]} {ORD[k - 1]} rib") for s in SIDES for k in range(1, 13)]
    + [(f"clav_{s}", f"{SIDE_NAME[s]} clavicle") for s in SIDES]
    + [(f"scap_{s}", f"{SIDE_NAME[s]} scapula") for s in SIDES]
    + [("manub", "manubrium"), ("sternum", "body of sternum")]
)
CART_ELEMENTS = ([("thyroid", "thyroid cartilage"), ("cricoid", "cricoid cartilage")]
                 + [(f"cc{k}", f"{ORD[k - 1]} costal cartilage") for k in range(1, 8)])


class Bone:
    """표시 뼈 한 개(정점 집합 + 바깥 법선)."""

    def __init__(self, key, P, N):
        self.key, self.P, self.N = key, np.asarray(P, float), np.asarray(N, float)
        self.tree = cKDTree(self.P) if len(self.P) else None

    def ext(self, d, mask=None):
        P = self.P if mask is None else self.P[mask]
        return P[np.argmax(P @ np.asarray(d, float))]

    def near(self, p, r):
        return self.P[np.linalg.norm(self.P - p, axis=1) < r]

    def ext_near(self, p, r, d):
        """p에서 r 안 정점 중 방향 d로 가장 바깥 (없으면 r을 늘림)."""
        p = np.asarray(p, float)
        for rr in (r, 1.5 * r, 2.5 * r, 4 * r):
            S = self.near(p, rr)
            if len(S):
                return S[np.argmax(S @ np.asarray(d, float))]
        return self.P[np.argmin(np.linalg.norm(self.P - p, axis=1))]

    def snap(self, p):
        return self.P[self.tree.query(p)[1]]


def _label(V, els, tol, pose=None):
    """표시 정점 V에 요소 라벨(최근접 BP3D 요소 정점, tol mm 이내). els: [(key, 이름)] → (lab, keys)."""
    idx = M._bp3d_index()
    names = {e["name"]: k for k, e in idx.items()}
    pts, lab, keys = [], [], []
    for key, nm in els:
        fid = names.get(nm)
        if fid is None:
            continue
        mm, _ = M.load_mesh(int(fid))
        if mm is None:
            continue
        P = np.asarray(mm.vertices, float)
        if pose is not None:
            P = pose(P)
        if key.startswith("cc"):            # 늑연골: 좌우 요소를 X 부호로 나눔
            for s in SIDES:
                m = (P[:, 0] < 0) == (s == "R")
                pts.append(P[m])
                lab.append(np.full(m.sum(), len(keys)))
                keys.append(f"{key}_{s}")
            continue
        pts.append(P)
        lab.append(np.full(len(P), len(keys)))
        keys.append(key)
    P, Lb = np.vstack(pts), np.concatenate(lab)
    d, i = cKDTree(P).query(V)
    return np.where(d < tol, Lb[i], -1), keys, d


def _outward_normals(V, F, solid_inside):
    vn = np.asarray(trimesh.Trimesh(V, F, process=False).vertex_normals, float)
    probe = np.arange(0, len(V), max(1, len(V) // 1500))
    ins = solid_inside(V[probe] + 1.0 * vn[probe])
    if ins.mean() > 0.5:
        vn = -vn
    return vn


class Scene:
    pass


def load_scene():
    """HTML 표시 골격(BP3D mm) + 뼈 라벨·법선·골 판정 Solid·open3d 최근접 장면."""
    sc = Scene()
    sc.text, sc.m, sc.data = R.load_html()
    sc.L = {x["id"]: x for x in sc.data["layers"]}
    import smplx_skin
    sc.bpj = {k: np.asarray(v, float) for k, v in smplx_skin.bp3d_joints().items()}

    def bp(lid):
        v, f = R.dec(sc.L[lid])
        return R.view2bp(v), f

    ax_v, ax_f, _ = crop(*bp("skeleton_axial"), 990.0, 1700.0)
    up_v, up_f, _ = crop(*bp("skeleton_upper"), 990.0, 1700.0)
    ca_v, ca_f, _ = crop(*bp("cartilage"), 1100.0, 1452.0)
    sc.ax, sc.up, sc.ca = (ax_v, ax_f), (up_v, up_f), (ca_v, ca_f)
    h = hashlib.sha1()
    for lid in ("skeleton_axial", "skeleton_upper", "cartilage"):
        h.update(sc.L[lid]["pos"][:4096].encode() + str(len(sc.L[lid]["pos"])).encode())
    CACHE.mkdir(parents=True, exist_ok=True)
    cpath = CACHE / f"labels_{h.hexdigest()[:12]}.pkl"
    if cpath.exists():
        lab = pickle.loads(cpath.read_bytes())
    else:
        pose = lambda P: B.abduct_arm_vertices(P, sc.bpj, B.ABDUCT_DEG, smooth_trunk=False)  # noqa: E731
        la, ka, da = _label(ax_v, AXIAL_ELEMENTS, 4.0)
        lu, ku, du = _label(up_v, [("hum_R", "right humerus"), ("hum_L", "left humerus")], 4.0, pose)
        lc, kc, dc = _label(ca_v, CART_ELEMENTS, 4.0)
        lab = dict(ax=(la, ka), up=(lu, ku), ca=(lc, kc),
                   dist=dict(axial_p50=float(np.median(da)), upper_p50=float(np.median(du[lu >= 0])),
                             cart_p50=float(np.median(dc[lc >= 0]))))
        cpath.write_bytes(pickle.dumps(lab))
    sc.label_stats = lab["dist"]
    sc.solid = R.Solid([trimesh.Trimesh(ax_v, ax_f, process=False), trimesh.Trimesh(up_v, up_f, process=False),
                        trimesh.Trimesh(ca_v, ca_f, process=False)])
    V_all = np.vstack([ax_v, up_v, ca_v])
    F_all = np.vstack([ax_f, up_f + len(ax_v), ca_f + len(ax_v) + len(up_v)])
    sc.bone_V, sc.bone_F = V_all, F_all
    sc.o3d = o3d.t.geometry.RaycastingScene()
    sc.o3d.add_triangles(o3d.core.Tensor(V_all.astype(np.float32)), o3d.core.Tensor(F_all.astype(np.uint32)))
    fn = np.cross(V_all[F_all[:, 1]] - V_all[F_all[:, 0]], V_all[F_all[:, 2]] - V_all[F_all[:, 0]])
    sc.face_n = unit(fn)
    sc.bones = {}
    for (V, F, (lb, keys)) in ((ax_v, ax_f, lab["ax"]), (up_v, up_f, lab["up"]), (ca_v, ca_f, lab["ca"])):
        vn = _outward_normals(V, F, sc.solid.inside)
        for k, key in enumerate(keys):
            m = lb == k
            if m.sum() >= 8:
                sc.bones[key] = Bone(key, V[m], vn[m])
    # 면 법선 바깥 방향 확인(최근접 스냅용)
    probe = np.arange(0, len(F_all), max(1, len(F_all) // 3000))
    cen = V_all[F_all[probe]].mean(1)
    if sc.solid.inside(cen + 0.8 * sc.face_n[probe]).mean() > 0.5:
        sc.face_n = -sc.face_n
    return sc


def closest_bone(sc, P):
    """뼈 표면 최근접점·삼각형 바깥 법선·거리."""
    P = np.atleast_2d(np.asarray(P, float))
    r = sc.o3d.compute_closest_points(o3d.core.Tensor(P.astype(np.float32)))
    cp = r["points"].numpy().astype(float)
    pid = r["primitive_ids"].numpy().astype(np.int64)
    return cp, sc.face_n[pid], np.linalg.norm(P - cp, axis=1)


def seg_crossings(sc, A, Bp):
    """선분 A→B가 뼈 표면과 만나는 횟수."""
    D = Bp - A
    L = np.linalg.norm(D, axis=1)
    rays = np.hstack([A, D / np.maximum(L, 1e-9)[:, None]]).astype(np.float32)
    r = sc.o3d.list_intersections(o3d.core.Tensor(rays))
    sp = r["ray_splits"].numpy()
    t = r["t_hit"].numpy()
    return np.array([int(np.sum((t[sp[i]:sp[i + 1]] > 1e-3) & (t[sp[i]:sp[i + 1]] < L[i] - 1e-3))) for i in range(len(A))])


# ───────────────────────── 2. 기준점 측정 ─────────────────────────
YC = -100.0   # 흉곽 각도 φ 기준축 Y (BP3D mm): φ = 0 뒤 정중 → 90 가쪽 → 180 앞


def phi_of(P, s):
    P = np.atleast_2d(P)
    return np.degrees(np.arctan2(SX[s] * P[:, 0], P[:, 1] - YC))


class LongFrame:
    """긴뼈 축 좌표(위팔뼈·빗장뼈): t = 몸쪽(안쪽) 끝에서 거리, 단면 방향 φ (0 뒤·90 가쪽·180 앞·−90 안쪽)."""

    def __init__(self, P, u, s, lat_ref=None):
        self.P, self.s = P, s
        self.u = unit(u)
        ant = np.array([0.0, -1.0, 0.0])
        self.ant = unit(ant - ant @ self.u * self.u)
        lat = np.array([SX[s], 0.0, 0.0]) if lat_ref is None else np.asarray(lat_ref, float)
        lat = lat - lat @ self.u * self.u - lat @ self.ant * self.ant
        self.lat = unit(lat)
        self.post, self.med = -self.ant, -self.lat
        tt = P @ self.u
        self.t0 = tt.min()
        self.t = tt - self.t0
        self.L = float(self.t.max())

    def sl(self, t, w=2.5):
        m = np.abs(self.t - t) < w
        while m.sum() < 10 and w < 15:
            w *= 1.5
            m = np.abs(self.t - t) < w
        return self.P[m]

    def dirp(self, phi):
        a = np.radians(phi)
        return unit(np.cos(a) * self.post + np.sin(a) * self.lat)

    def surf(self, t, phi, w=2.5):
        S = self.sl(t, w)
        return S[np.argmax((S - S.mean(0)) @ self.dirp(phi))]

    def surf_d(self, t, d, w=3.0):
        S = self.sl(t, w)
        d = unit(np.asarray(d, float) - np.asarray(d, float) @ self.u * self.u)
        return S[np.argmax((S - S.mean(0)) @ d)]

    def tof(self, p):
        return float(np.asarray(p) @ self.u - self.t0)


def _sphere_fit(P):
    A = np.column_stack([2 * P, np.ones(len(P))])
    x = np.linalg.lstsq(A, (P ** 2).sum(1), rcond=None)[0]
    return x[:3], float(np.sqrt(x[3] + x[:3] @ x[:3]))


class ScapFrame:
    """어깨뼈 평면 좌표: 원점 = 위각, a = 가쪽, b = 아래, w = 뒤(등쪽)."""

    def __init__(self, P, s, head_c, head_r):
        self.P, self.s = P, s
        sx = SX[s]
        z = P[:, 2]
        self.IA = P[np.argmin(z)]
        top = P[z > self.IA[2] + 0.80 * (z.max() - self.IA[2])]
        self.SA = top[np.argmin(sx * top[:, 0])]
        c = P.mean(0)
        n = np.linalg.svd(P - c, full_matrices=False)[2][2]
        self.n = n if n[1] > 0 else -n
        d = self.IA - self.SA
        self.e_down = unit(d - d @ self.n * self.n)
        el = np.cross(self.n, self.e_down)
        self.e_lat = el if sx * el[0] > 0 else -el
        Q = P - self.SA
        self.a, self.b, self.w = Q @ self.e_lat, Q @ self.e_down, Q @ self.n
        self.b_IA = float((self.IA - self.SA) @ self.e_down)
        self.coracoid = P[np.argmin(P[:, 1])]
        # 관절오목: 위팔뼈머리 중심에 가장 가까운 정점들
        dh = np.linalg.norm(P - head_c, axis=1)
        g = P[dh < dh.min() + 3.0]
        self.glenoid = g.mean(0)
        # 봉우리: 위팔뼈머리 위·가쪽
        acr = P[(P[:, 2] > head_c[2] + 0.55 * head_r) & (sx * P[:, 0] > sx * head_c[0] - 28.0)]
        self.acr = acr
        self.acr_lat = acr[np.argmax(sx * acr[:, 0])]
        self.acr_ant = acr[np.argmin(acr[:, 1])]
        self.acr_post = acr[np.argmax(acr[:, 1] + 0.3 * sx * acr[:, 0])]
        # 어깨뼈가시 능선: a 구간별 가장 뒤쪽(w 최대) 정점 (위 55%)
        upper = self.b < 0.55 * self.b_IA
        ridge = []
        a_end = float((self.acr_post - self.SA) @ self.e_lat)
        for a0 in np.arange(8.0, a_end, 4.0):            # 안쪽모서리 근처(a < 8)는 모서리 잡음이라 제외
            m = upper & (np.abs(self.a - a0) < 3.0)
            if m.sum() >= 3:
                ridge.append(P[m][np.argmax(self.w[m])])
        ridge = np.asarray(ridge)
        ra, rb = (ridge - self.SA) @ self.e_lat, (ridge - self.SA) @ self.e_down
        k = ra < 50.0 if (ra < 50.0).sum() >= 4 else np.arange(len(ra)) < 6
        cb = np.polyfit(ra[k], rb[k], 1)
        # 가시 뿌리(안쪽 끝): 능선 직선을 안쪽모서리까지 연장한 높이의 안쪽모서리 정점
        mb = np.abs(self.b - np.polyval(cb, -10.0)) < 4.0
        cand = P[mb][np.argsort(self.a[mb])[:4]]
        root = cand[np.argmax(cand @ self.n)]
        self.spine = np.vstack([root, ridge])
        self.spine_root = root
        # 안쪽·가쪽 모서리
        med, lat = [], []
        b_gl = float((self.glenoid - self.SA) @ self.e_down)
        for b0 in np.arange(2.0, self.b_IA - 1.0, 5.0):
            m = np.abs(self.b - b0) < 3.0
            if m.sum() >= 2:
                med.append(P[m][np.argmin(self.a[m])])
                if b0 > b_gl + 8.0:
                    lat.append(P[m][np.argmax(self.a[m])])
        self.medial_border = np.asarray(med)
        self.lateral_border = np.asarray(lat)
        self.b_gl = b_gl

    def ab(self, p):
        q = np.asarray(p) - self.SA
        return np.array([q @ self.e_lat, q @ self.e_down, q @ self.n])

    def surf(self, a, b, side="post", r=7.0):
        """평면 좌표 (a, b) 근처의 등쪽(post)/갈비쪽(ant) 표면 정점."""
        for rr in (r, 1.6 * r, 2.5 * r):
            m = (self.a - a) ** 2 + (self.b - b) ** 2 < rr * rr
            if m.sum() >= 2:
                k = np.argmax(self.w[m]) if side == "post" else np.argmin(self.w[m])
                return self.P[m][k]
        return self.P[np.argmin((self.a - a) ** 2 + (self.b - b) ** 2)]

    def edge(self, a, which="top", r=4.0):
        m = np.abs(self.a - a) < r
        if not m.any():
            m = np.abs(self.a - a) < 3 * r
        return self.P[m][np.argmin(self.b[m]) if which == "top" else np.argmax(self.b[m])]

    def spine_b(self, a):
        sa = (self.spine - self.SA) @ self.e_lat
        sb = (self.spine - self.SA) @ self.e_down
        return float(np.interp(a, sa, sb))


def measure_landmarks(sc):
    """양측·정중 기준점. LM[s][name] = (3,) 또는 (n,3). 모든 점은 표시 뼈 정점(또는 그 평균)."""
    Bn = sc.bones
    LM = {"M": {}, "R": {}, "L": {}}
    up, ant, post = np.array([0, 0, 1.0]), np.array([0, -1.0, 0]), np.array([0, 1.0, 0])
    down = -up
    # 뒤통수뼈: 정중 윤곽
    occ = Bn["occ"]
    mid = occ.P[np.abs(occ.P[:, 0]) < 5.0]
    top_post = mid[np.argmax(mid[:, 1])]                     # 뒤통수 비늘 가장 뒤 (opisthocranion 쪽)
    fm = mid[(mid[:, 2] < top_post[2] - 12.0)]
    opis = fm[np.argmin(fm[:, 2])]
    LM["M"]["opisthion"] = opis
    # 정중 뒤 윤곽(z 1 mm 구간별 가장 뒤 점)을 큰구멍뒤점부터 따라 올라가며 호길이 46 mm = 바깥뒤통수융기
    # (성인 남성 opisthion–inion 약 45 mm; 표시 BP3D 머리반가시근·뒤통수밑근 정지 상단 z ≈ 1495와 맞음)
    prof = []
    for z0 in np.arange(opis[2], top_post[2] + 0.5, 1.5):
        c = mid[np.abs(mid[:, 2] - z0) < 1.5]
        c = c[c[:, 1] >= opis[1] - 3.0]
        if len(c):
            prof.append(c[np.argmax(c[:, 1])])
    prof = np.asarray(prof)
    arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(prof, axis=0), axis=1))]
    eop = prof[np.argmin(np.abs(arc - 46.0))]
    LM["M"]["EOP"] = eop
    LM["M"]["occ_profile"] = prof[arc <= 50.0]
    LM["M"]["inl_mid"] = prof[np.argmin(np.abs(arc - 22.0))]
    for k in range(1, 8):
        v = Bn[f"C{k}"].P
        vm = v[np.abs(v[:, 0]) < 6.0]
        LM["M"][f"spin_C{k}"] = vm[np.argmax(vm[:, 1])]
    for k in range(1, 11):
        v = Bn[f"T{k}"].P
        vm = v[np.abs(v[:, 0]) < 6.0]
        LM["M"][f"spin_T{k}"] = vm[np.argmax(vm[:, 1])]
    man = Bn["manub"]
    top = man.P[man.P[:, 2] > man.P[:, 2].max() - 6.0]
    LM["M"]["jugular_notch"] = top[np.argmin(np.abs(top[:, 0]))]
    hy = Bn["hyoid"]
    hm = hy.P[np.abs(hy.P[:, 0]) < 6.0]
    LM["M"]["hyoid_ant"] = hm[np.argmin(hm[:, 1])]
    LM["M"]["hyoid_low"] = hm[np.argmin(hm[:, 2] + 0.3 * hm[:, 1])]
    LM["M"]["hyoid_post"] = hm[np.argmax(hm[:, 1])]
    md = Bn["mand"]
    mm = md.P[np.abs(md.P[:, 0]) < 4.0]
    LM["M"]["menton"] = mm[np.argmin(mm[:, 2])]
    LM["M"]["genial"] = md.ext_near(LM["M"]["menton"] + np.array([0, 8.0, 7.0]), 6.0, post)

    for s in SIDES:
        sx = SX[s]
        lat = np.array([sx, 0, 0.0])
        P = LM[s]
        # 머리뼈: 위·아래목덜미선, 꼭지돌기
        snl = []
        for f in np.linspace(0.0, 1.0, 7):
            x0 = sx * (3.0 + 52.0 * f)
            z0 = eop[2] - 1.0 - 13.0 * f ** 1.3
            c = occ.P[(np.abs(occ.P[:, 0] - x0) < 4.0) & (np.abs(occ.P[:, 2] - z0) < 6.0)]
            if len(c):
                snl.append(c[np.argmax(c[:, 1] + 0.35 * sx * c[:, 0])])
        P["SNL"] = np.asarray(snl)
        inl_mid = LM["M"]["inl_mid"]
        inl = []
        for f in np.linspace(0.0, 1.0, 6):
            x0 = sx * (4.0 + 40.0 * f)
            z0 = inl_mid[2] - 6.0 * f
            c = occ.P[(np.abs(occ.P[:, 0] - x0) < 4.0) & (np.abs(occ.P[:, 2] - z0) < 5.0)]
            if len(c):
                inl.append(c[np.argmax(c[:, 1] - 0.15 * c[:, 2])])
        P["INL"] = np.asarray(inl)
        tb = Bn[f"temp_{s}"]
        tp = tb.P[(sx * tb.P[:, 0] > 30.0) & (tb.P[:, 1] > -85.0)]
        P["mastoid_tip"] = tp[np.argmin(tp[:, 2])]
        P["mastoid_lat"] = tb.ext_near(P["mastoid_tip"] + np.array([0, -2.0, 12.0]), 8.0, lat)
        P["mastoid_post"] = tb.ext_near(P["mastoid_tip"] + np.array([0, 8.0, 14.0]), 8.0, post + 0.5 * lat)
        P["mastoid_notch"] = tb.ext_near(P["mastoid_tip"] + np.array([-sx * 9.0, 4.0, 4.0]), 6.0, down)
        # 아래턱뼈
        mb = md.P[sx * md.P[:, 0] > 0]
        low = []
        for xx in np.linspace(6.0, 48.0, 8):
            c = mb[np.abs(sx * mb[:, 0] - xx) < 3.0]
            c = c[c[:, 1] < -95.0]
            if len(c):
                low.append(c[np.argmin(c[:, 2])])
        P["mand_lower"] = np.asarray(low)
        P["digastric_fossa"] = md.ext_near(LM["M"]["menton"] + np.array([sx * 9.0, 6.0, 3.0]), 5.0, post + down)
        # 턱목뿔근선: 몸통 안쪽면(아래 1/3 높이) 앞 → 뒤
        myl = []
        for yy in np.linspace(LM["M"]["genial"][1] - 2.0, LM["M"]["genial"][1] + 38.0, 6):
            c = mb[(np.abs(mb[:, 1] - yy) < 3.0) & (mb[:, 2] < LM["M"]["menton"][2] + 16.0)]
            c = c[sx * c[:, 0] > 4.0] if len(c) else c
            if len(c):
                myl.append(c[np.argmin(sx * c[:, 0])])
        P["mylohyoid_line"] = np.asarray(myl)
        # 목뿔뼈·방패연골
        hs = hy.P[sx * hy.P[:, 0] > 2.0]
        P["hyoid_body_low"] = hy.ext_near(np.array([sx * 8.0, LM["M"]["hyoid_ant"][1] + 3.0, LM["M"]["hyoid_low"][2]]), 5.0, down + 0.3 * ant)
        P["hyoid_body_ant"] = hy.ext_near(np.array([sx * 6.0, LM["M"]["hyoid_ant"][1], LM["M"]["hyoid_ant"][2]]), 5.0, ant)
        P["hyoid_horn_tip"] = hs[np.argmax(hs[:, 1] + 0.3 * sx * hs[:, 0])]
        P["hyoid_horn_mid"] = hy.snap(0.5 * (P["hyoid_horn_tip"] + P["hyoid_body_low"]))
        th = Bn["thyroid"].P
        tl = th[sx * th[:, 0] > 0.55 * np.max(sx * th[:, 0])]
        zt = tl[:, 2]
        hi_ = tl[zt > np.percentile(zt, 70)]
        lo_ = tl[zt < np.percentile(zt, 30)]
        P["thyroid_oblique"] = np.vstack([hi_[np.argmax(hi_[:, 1] + sx * hi_[:, 0])], lo_[np.argmin(lo_[:, 1] - sx * lo_[:, 0])]])
        # 목뼈
        for k in range(1, 8):
            v = Bn[f"C{k}"].P
            lx = sx * v[:, 0]
            P[f"tp_C{k}"] = v[np.argmax(lx)]
            tip = v[lx > 0.78 * lx.max()]
            P[f"tp_ant_C{k}"] = tip[np.argmin(tip[:, 1])]
            P[f"tp_post_C{k}"] = tip[np.argmax(tip[:, 1])]
            pil = v[(lx > 11.0) & (lx < 24.0)]
            P[f"pillar_C{k}"] = pil[np.argmax(pil[:, 1])] if len(pil) else P[f"tp_post_C{k}"]
        for k in range(1, 11):
            v = Bn[f"T{k}"].P
            lx = sx * v[:, 0]
            pv = v[v[:, 1] > np.percentile(v[:, 1], 35)]
            P[f"tp_T{k}"] = pv[np.argmax(sx * pv[:, 0])]
        # 복장뼈
        P["manub_ant"] = man.ext_near(np.array([sx * 9.0, -170.0, LM["M"]["jugular_notch"][2] - 8.0]), 6.0, ant)
        P["manub_post"] = man.ext_near(np.array([sx * 10.0, -140.0, LM["M"]["jugular_notch"][2] - 10.0]), 7.0, post)
        P["manub_post_low"] = man.ext_near(np.array([sx * 9.0, -140.0, LM["M"]["jugular_notch"][2] - 26.0]), 7.0, post)
        st = np.vstack([man.P, Bn["sternum"].P])
        stn = Bone("st", st, np.zeros_like(st))
        P["stern_edge"] = np.asarray([stn.ext_near(np.array([sx * 11.0, -200.0, z]), 6.0, ant + 0.4 * lat)
                                      for z in np.linspace(man.P[:, 2].max() - 14.0, Bn["sternum"].P[:, 2].min() + 12.0, 7)])
        # 빗장뼈
        cl = Bn[f"clav_{s}"].P
        e = np.linalg.svd(cl - cl.mean(0), full_matrices=False)[2][0]
        e = e if sx * e[0] > 0 else -e
        CF = LongFrame(cl, e, s, lat_ref=np.array([0, 0, 1.0]))
        P["_clav"] = CF
        P["clav_med"] = cl[np.argmin(cl @ e)]
        P["clav_lat"] = cl[np.argmax(cl @ e)]

        def clav(f, d, CF=CF):
            return CF.surf_d(f * CF.L, d)
        P["_clavf"] = clav
        # 위팔뼈 (어깨벌림 28°)
        hu = Bn[f"hum_{s}"].P
        z = hu[:, 2]
        topc, botc = hu[z > np.percentile(z, 92)].mean(0), hu[z < np.percentile(z, 8)].mean(0)
        H = LongFrame(hu, botc - topc, s)
        P["_hum"] = H
        prox = hu[H.t < 0.12 * H.L]
        hc, hr = _sphere_fit(prox[(prox - prox.mean(0)) @ H.lat < 0])
        P["head_c"], P["head_r"] = hc, hr
        P["gt_sup"] = H.surf(0.035 * H.L, 120.0)
        P["gt_mid"] = H.surf(0.055 * H.L, 60.0)
        P["gt_inf"] = H.surf(0.095 * H.L, 25.0)
        P["lesser_tub"] = H.surf(0.075 * H.L, -155.0)
        P["sulcus_lat_lip"] = np.asarray([H.surf(f * H.L, 140.0) for f in (0.11, 0.16, 0.21, 0.26)])
        P["sulcus_floor"] = np.asarray([H.surf(f * H.L, 178.0) for f in (0.10, 0.14, 0.18)])
        P["sulcus_med_lip"] = np.asarray([H.surf(f * H.L, -150.0) for f in (0.11, 0.15, 0.20)])
        P["deltoid_tub"] = np.asarray([H.surf(f * H.L, 100.0) for f in (0.34, 0.38, 0.42)])
        P["hum_mid_med"] = np.asarray([H.surf(f * H.L, -95.0) for f in (0.40, 0.45, 0.50)])
        # 어깨뼈
        S = ScapFrame(Bn[f"scap_{s}"].P, s, hc, hr)
        P["_scap"] = S
        P["scap_SA"], P["scap_IA"], P["coracoid"] = S.SA, S.IA, S.coracoid
        P["glenoid"], P["acr_lat"], P["acr_ant"], P["acr_post"] = S.glenoid, S.acr_lat, S.acr_ant, S.acr_post
        P["spine"], P["spine_root"] = S.spine, S.spine_root
        P["medial_border"], P["lateral_border"] = S.medial_border, S.lateral_border
        # 갈비뼈
        for k in range(1, 10):
            if f"rib{k}_{s}" not in Bn:
                continue
            rb = Bn[f"rib{k}_{s}"].P
            ph = phi_of(rb, s)
            P[f"_rib{k}"] = (rb, ph)
        for k in range(1, 8):
            key = f"cc{k}_{s}"
            if key in Bn:
                P[f"cc{k}"] = Bn[key].P
    return LM


def rib_pt(LM, s, k, phi, mode="out"):
    """갈비뼈 k의 φ(도) 위치 표면점. mode: out(바깥)·top(위모서리)·in(안쪽)·bot(아래모서리)."""
    rb, ph = LM[s][f"_rib{k}"]
    for w in (4.0, 7.0, 12.0, 20.0):
        m = np.abs(ph - phi) < w
        if m.sum() >= 2:
            break
    Q = rb[m]
    r = np.hypot(Q[:, 0], Q[:, 1] - YC)
    if mode == "out":
        return Q[np.argmax(r)]
    if mode == "in":
        return Q[np.argmin(r)]
    if mode == "top":
        return Q[np.argmax(Q[:, 2] + 0.2 * r)]
    return Q[np.argmin(Q[:, 2] - 0.2 * r)]


def rib_phi_range(LM, s, k):
    rb, ph = LM[s][f"_rib{k}"]
    return float(ph.min()), float(ph.max())


# ───────────────────────── 3. 안내 메쉬·흉곽 포락면 ─────────────────────────
class Guide:
    """근육 안내 메쉬(표시 parts 또는 BP3D 요소). 근복 구간 경유점을 근육 부피 안으로 끌어당긴다."""

    def __init__(self, V, F, name, max_faces=4000):
        V, F = np.asarray(V, float), np.asarray(F, np.int64)
        if len(F) > max_faces:
            mo = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(V), o3d.utility.Vector3iVector(F))
            mo = mo.simplify_quadric_decimation(max_faces)
            V, F = np.asarray(mo.vertices, float), np.asarray(mo.triangles, np.int64)
        self.V, self.F, self.name = V, F, name
        self.solid = R.Solid([trimesh.Trimesh(V, F, process=False)], cand_mm=1e9)
        self.sc = o3d.t.geometry.RaycastingScene()
        self.sc.add_triangles(o3d.core.Tensor(V.astype(np.float32)), o3d.core.Tensor(F.astype(np.uint32)))
        self.tree = cKDTree(V)

    def closest(self, P):
        r = self.sc.compute_closest_points(o3d.core.Tensor(np.asarray(P, np.float32)))
        return r["points"].numpy().astype(float)

    def pull(self, P, w, depth=0.8):
        """안내 메쉬 밖 점을 표면 안쪽 depth mm 쪽으로 w 비율만큼 이동."""
        P = P.copy()
        m = w > 1e-3
        if not np.any(m):
            return P
        ins = self.solid.inside(P[m])
        cp = self.closest(P[m])
        tgt = cp + unit(cp - P[m]) * depth
        mv = (~ins)[:, None] * w[m][:, None]
        P[m] = P[m] + mv * (tgt - P[m])
        return P

    def near_frac(self, P, mm=3.0):
        ins = self.solid.inside(P)
        d = np.linalg.norm(self.closest(P) - P, axis=1)
        return ins | (d < mm)


def blend_pose(P, o_c, i_c_posed, sc, s):
    """BP3D 근육 요소에 기시(0°) → 정지(28°) 비율만큼 어깨벌림을 섞는다(표시 위팔뼈 = 강체 28°, 어깨뼈·흉곽 = 0°)."""
    sh = sc.bpj[("shoulder", SIDE_NAME[s])]
    sg = 1.0 if s == "R" else -1.0
    i_c = B.rot_about_y(np.asarray(i_c_posed, float)[None], sh, -sg * B.ABDUCT_DEG)[0]
    a = i_c - o_c
    t = (P - o_c) @ a / (a @ a)
    w = smoothstep(t)
    return B._rot_y_weighted(np.asarray(P, float), sh, sg * B.ABDUCT_DEG * w)


class Cage:
    """갈비뼈·복장뼈·늑연골 바깥 포락면: 측면별 (φ, z) 격자 반지름. 흉곽 안으로 들어간 경유점을 밖으로 낸다."""

    def __init__(self, sc):
        self.env = {}
        for s in SIDES:
            pts = [sc.bones[f"rib{k}_{s}"].P for k in range(1, 11) if f"rib{k}_{s}" in sc.bones]
            pts += [sc.bones[k].P for k in ("manub", "sternum")]
            pts += [sc.bones[f"cc{k}_{s}"].P for k in range(1, 8) if f"cc{k}_{s}" in sc.bones]
            P = np.vstack(pts)
            P = P[SX[s] * P[:, 0] > -3.0]
            ph, r, z = phi_of(P, s), np.hypot(P[:, 0], P[:, 1] - YC), P[:, 2]
            pg, zg = np.arange(10.0, 182.0, 3.0), np.arange(1040.0, 1380.0, 3.0)
            G = np.full((len(pg), len(zg)), np.nan)
            for i, p0 in enumerate(pg):
                m = np.abs(ph - p0) < 3.0
                if m.sum() < 3:
                    continue
                zz, rr = z[m], r[m]
                prof = np.full(len(zg), np.nan)
                for j, z0 in enumerate(zg):
                    mm = np.abs(zz - z0) < 3.0
                    if mm.any():
                        prof[j] = rr[mm].max()
                ok = np.isfinite(prof)
                if ok.sum() >= 2:
                    zi = zg[ok]
                    inside = (zg >= zi.min()) & (zg <= zi.max())
                    G[i, inside] = np.interp(zg[inside], zi, prof[ok])   # 갈비사이 틈은 위아래 갈비뼈로 보간
            self.env[s] = (pg, zg, G)

    def radius(self, P, s):
        pg, zg, G = self.env[s]
        ph = phi_of(P, s)
        i = np.clip(np.round((ph - pg[0]) / 3.0).astype(int), 0, len(pg) - 1)
        j = np.clip(np.round((P[:, 2] - zg[0]) / 3.0).astype(int), 0, len(zg) - 1)
        out = G[i, j]
        out[(ph < pg[0] + 12.0) | (ph > pg[-1]) | (P[:, 2] < zg[0]) | (P[:, 2] > zg[-1])] = np.nan
        return out

    def push(self, P, s, need):
        """포락면 반지름 + need 안쪽 점을 지름 방향으로 밖으로."""
        P = P.copy()
        re = self.radius(P, s)
        r = np.hypot(P[:, 0], P[:, 1] - YC)
        bad = np.isfinite(re) & (r < re + need)
        if np.any(bad):
            d = np.column_stack([P[bad, 0], P[bad, 1] - YC])
            d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-9
            k = (re[bad] + need[bad])
            P[bad, 0] = d[:, 0] * k
            P[bad, 1] = YC + d[:, 1] * k
        return P, bad

    def inside(self, P, s, tol=2.0):
        re = self.radius(P, s)
        r = np.hypot(P[:, 0], P[:, 1] - YC)
        return np.isfinite(re) & (r < re - tol)


# ───────────────────────── 4. 가닥(중심선) 생성·골 이격 ─────────────────────────
def radius_profile(n, r_mid, r_end):
    t = np.linspace(0.0, 1.0, n)
    return r_end + (r_mid - r_end) * np.sin(np.pi * t) ** 0.6


def face_toward(sc, p, other, r=3.0):
    """부착점을 같은 뼈의 r mm 안에서 반대쪽 부착점(근복) 쪽을 향한 면으로 옮긴다(뼈 뒤쪽 면에 붙어 갈고리가 생기지 않게).
    옆(접선) 이동에는 벌점을 주어 서로 가까운 부착점들이 한 정점으로 모이지 않게 한다."""
    p = np.asarray(p, float)
    cand = [b for b in sc.bones.values() if b.tree is not None]
    best = min(cand, key=lambda b: b.tree.query(p)[0])
    if best.tree.query(p)[0] > r:
        return p
    d = unit(np.asarray(other, float) - p)
    S = best.near(p, r)
    if not len(S):
        return p
    v = S - p
    along = v @ d
    tang = np.linalg.norm(v - along[:, None] * d, axis=1)
    return S[np.argmax(along - 2.0 * tang)]


def snap_end(sc, p, toward):
    """끝점을 최근접 뼈 표면 + 바깥 법선 END_OFF 로(법선이 가닥 반대쪽이면 가닥 쪽으로)."""
    cp, n, _ = closest_bone(sc, p[None])
    cp, n = cp[0], n[0]
    if n @ (toward - cp) < 0 and np.linalg.norm(toward - cp) > 1e-6:
        n = unit(toward - cp)
    return cp + n * END_OFF, cp


def _smooth_interior(p, lam=0.5, it=2, mask=None):
    p = p.copy()
    for _ in range(it):
        q = p.copy()
        q[1:-1] = (1 - lam) * p[1:-1] + lam * 0.5 * (p[:-2] + p[2:])
        if mask is None:
            p[1:-1] = q[1:-1]
        else:
            p[mask] = q[mask]
    return p


def need_profile(rad):
    """골 이격 요구량: 근복 = 반지름 + MARGIN, 기시·정지 쪽 15% 구간은 힘줄처럼 뼈면에 붙을 수 있게 0.5 mm까지 줄인다."""
    n = len(rad)
    t = np.linspace(0.0, 1.0, n)
    w = smoothstep(np.minimum(t, 1.0 - t) / 0.15)
    return np.maximum(0.5, (rad + MARGIN) * w)


def relax(p, need, sc, cage=None, s=None, iters=8, lam=0.35):
    """골 이격·흉곽 조건을 지키는 점만 라플라시안 완화(꺾임 해소). 끝점 고정."""
    p = p.copy()
    for _ in range(iters):
        q = p.copy()
        q[1:-1] = (1 - lam) * p[1:-1] + lam * 0.5 * (p[:-2] + p[2:])
        sd, _ = sc.solid.signed(q)
        ok = sd >= need - 1e-6
        if cage is not None:
            ok[1:-1] &= ~(np.isfinite(cage.radius(q[1:-1], s)) &
                          (np.hypot(q[1:-1, 0], q[1:-1, 1] - YC) < cage.radius(q[1:-1], s) + need[1:-1] - 1e-6))
        ok[0] = ok[-1] = False
        if not ok.any():
            break
        p[ok] = q[ok]
    return p


def clear_strand(sp, rad, sc, cage=None, s=None, n_iter=8):
    """내부 경유점 골 이격(감김수 부호 거리) + 흉곽 포락면. 양 끝점은 고정."""
    p = sp.copy()
    need = need_profile(rad)
    e0, e1 = p[0].copy(), p[-1].copy()
    for it in range(n_iter):
        badc = np.zeros(len(p), bool)
        if cage is not None:
            q, badc = cage.push(p[1:-1], s, need[1:-1])
            p[1:-1] = q
            badc = np.r_[False, badc, False]
        sd, cp = sc.solid.signed(p)
        p, bad = R.push_out(p, sd, cp, need, sc.solid)
        p[0], p[-1] = e0, e1
        bad[0] = bad[-1] = False
        bad |= badc
        if not np.any(bad):
            break
        zone = np.convolve(bad.astype(float), np.ones(5), "same") > 0
        zone[0] = zone[-1] = False
        p = _smooth_interior(p, 0.5, 2, zone)
    # 마무리: 스무딩 없이 밀어내기만 (스무딩이 점을 다시 뼈 안으로 끌어들이지 않게)
    for _ in range(4):
        sd, cp = sc.solid.signed(p)
        p, bad = R.push_out(p, sd, cp, need, sc.solid)
        p[0], p[-1] = e0, e1
        if cage is not None:
            q, badc = cage.push(p[1:-1], s, need[1:-1])
            p[1:-1] = q
        sd, _ = sc.solid.signed(p)
        if not np.any(sd[1:-1] < need[1:-1] - 0.05):
            break
    sd, _ = sc.solid.signed(p)
    if np.any(sd[1:-1] < 0):
        # 뼈 사이 좁은 틈에 끼인 구간: 자유 공간 격자 A* 재경로(R.replan_runs) 후 다시 밀어내기
        p = R.replan_runs(p, need, sc.solid)
        p[0], p[-1] = e0, e1
        for _ in range(3):
            sd, cp = sc.solid.signed(p)
            p, bad = R.push_out(p, sd, cp, need, sc.solid)
            p[0], p[-1] = e0, e1
            if not np.any(bad[1:-1]):
                break
    return p


def build_spine(sc, o, i, vias, rad_mid, rad_end, guide=None, guide_w=1.0, cage=None, s=None):
    ctrl = np.vstack([o] + [v for v in vias] + [i])
    dense = B._catmull_rom_centripetal(ctrl, ds=1.5) if len(ctrl) > 2 else ctrl
    sp = resample(dense, 31)
    t = np.linspace(0.0, 1.0, len(sp))
    if guide is not None and guide_w > 0:
        w = guide_w * smoothstep(t / 0.22) * smoothstep((1.0 - t) / 0.22)
        for _ in range(3):
            sp = guide.pull(sp, w)
            sp = _smooth_interior(sp, 0.5, 2)
    rad31 = radius_profile(len(sp), rad_mid, rad_end)
    sp = clear_strand(sp, rad31, sc, cage, s, n_iter=8)
    sp = resample(_smooth_interior(sp, 0.4, 1), N_PTS)
    rad = radius_profile(N_PTS, rad_mid, rad_end)
    sp = clear_strand(sp, rad, sc, cage, s, n_iter=6)
    need = need_profile(rad)
    sp = R.despike(sp, need, sc.solid)
    sp = relax(sp, need, sc, cage, s)
    return sp, rad


def tube_mesh(spine, rad, n_rad=N_RAD):
    """R.tube_mesh와 같은 평행이동 프레임·면 순서(단면 n_rad, 양 끝 캡)."""
    ns = len(spine)
    d = np.zeros_like(spine)
    d[1:-1], d[0], d[-1] = spine[2:] - spine[:-2], spine[1] - spine[0], spine[-1] - spine[-2]
    tg = unit(d)
    ref = np.array([1.0, 0.0, 0.0]) if abs(tg[0][0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    nrm = unit(np.cross(tg[0], ref))
    ang = np.linspace(0.0, 2.0 * np.pi, n_rad, endpoint=False)
    V = np.empty((ns * n_rad + 2, 3))
    for k in range(ns):
        if k > 0:
            nrm = unit(nrm - (nrm @ tg[k]) * tg[k])
        bn = np.cross(tg[k], nrm)
        V[k * n_rad:(k + 1) * n_rad] = spine[k] + rad[k] * (np.cos(ang)[:, None] * nrm + np.sin(ang)[:, None] * bn)
    V[-2], V[-1] = spine[0], spine[-1]
    F = []
    for k in range(ns - 1):
        a, b = k * n_rad, (k + 1) * n_rad
        for j in range(n_rad):
            jn = (j + 1) % n_rad
            F += [[a + j, a + jn, b + jn], [a + j, b + jn, b + j]]
    ic0, ic1, last = ns * n_rad, ns * n_rad + 1, (ns - 1) * n_rad
    for j in range(n_rad):
        jn = (j + 1) % n_rad
        F += [[ic0, jn, j], [ic1, last + j, last + jn]]
    return V, np.asarray(F, dtype=np.int64)


# ───────────────────────── 5. 문맥(안내 메쉬·접촉 띠) ─────────────────────────
UP, DOWN, ANT, POST = np.array([0, 0, 1.0]), np.array([0, 0, -1.0]), np.array([0, -1.0, 0]), np.array([0, 1.0, 0])


def LAT(s):
    return np.array([SX[s], 0.0, 0.0])


class Ctx:
    def __init__(self, sc, LM):
        self.sc, self.LM, self.M = sc, LM, LM["M"]
        self.cage = Cage(sc)
        self._dec, self._el, self._g = {}, {}, {}

    def disp_part(self, layer, ko, s):
        if layer not in self._dec:
            v, f = R.dec(self.sc.L[layer])
            self._dec[layer] = (R.view2bp(v), f)
        vb, f = self._dec[layer]
        for p in self.sc.L[layer]["parts"]:
            if p["ko"] == ko and p["side"] == s:
                F = f[p["f0"]:p["f1"]]
                u, inv = np.unique(F.ravel(), return_inverse=True)
                return vb[u], inv.reshape(-1, 3)
        raise KeyError(f"{layer}:{ko}:{s}")

    def bp3d_el(self, el):
        if el not in self._el:
            path = M.BP3D_DIR / "isa_BP3D_4.0_obj_99" / f"{el}.obj"
            m = trimesh.load(str(path), force="mesh", process=False)
            self._el[el] = (np.asarray(m.vertices, float), np.asarray(m.faces, np.int64))
        return self._el[el]

    def guide_src(self, g, s):
        """안내 메쉬 원본 정점·면 (자세 적용 전)."""
        if g[0] == "disp":
            return self.disp_part(g[1], g[2], s)
        el = g[1] + ("" if s == "R" else "M")
        return self.bp3d_el(el)

    def guide(self, g, s, o_c=None, i_c=None):
        if g is None:
            return None
        key = (g, s)
        if key not in self._g:
            V, F = self.guide_src(g, s)
            if g[0] == "bp3d" and len(g) > 2 and g[2] == "blend":
                V = blend_pose(V, o_c, i_c, self.sc, s)
            self._g[key] = Guide(V, F, f"{g}:{s}")
        return self._g[key]

    def contact(self, g, s, bone_keys, order, nb=4, thr=3.0, filt=None, fallback=None):
        """안내 메쉬 정점 중 뼈(bone_keys)에서 thr mm 이내 = 부착 띠 → order 방향으로 nb 구간 평균 → 뼈 정점 스냅."""
        try:
            G, _ = self.guide_src(g, s)
        except KeyError:
            return fallback
        bones = [self.sc.bones[k] for k in bone_keys if k in self.sc.bones]
        if not bones:
            return fallback
        BP = np.vstack([b.P for b in bones])
        tree = cKDTree(BP)
        d = tree.query(G)[0]
        if filt is not None:
            d = np.where(filt(G), d, np.inf)
        for th in (thr, 4.5, 6.0):
            m = d < th
            if m.sum() >= 10:
                break
        if m.sum() < 6:
            return fallback
        Q = G[m]
        t = Q @ unit(order)
        edges = np.quantile(t, np.linspace(0.0, 1.0, nb + 1))
        out = []
        for a, b in zip(edges[:-1], edges[1:]):
            mm = (t >= a) & (t <= b)
            if mm.any():
                out.append(BP[tree.query(Q[mm].mean(0))[1]])
        return np.asarray(out)


def P2(*a):
    return np.vstack([np.asarray(x, float).reshape(-1, 3) for x in a])


def soft(P):
    P = np.atleast_2d(np.asarray(P, float))
    return np.column_stack([P[:, :3], np.ones(len(P))])


def spread(p, d, half):
    d = unit(d)
    return P2(p - d * half, p + d * half)


def lig_pt(C, s, k, x=1.5):
    """목덜미인대 뒤모서리(바깥뒤통수융기 → C7 가시돌기 끝 직선)의 C{k} 높이 점."""
    e, c7 = C.M["EOP"], C.M["spin_C7"]
    z = C.M[f"spin_C{k}"][2]
    f = (e[2] - z) / (e[2] - c7[2])
    p = e + f * (c7 - e)
    p[0] = SX[s] * x
    return p


def clav(C, s, f, d):
    return C.LM[s]["_clavf"](f, np.asarray(d, float))


def hum(C, s, f, phi):
    H = C.LM[s]["_hum"]
    return H.surf(f * H.L, phi)


def hum_axis(C, s, f):
    H = C.LM[s]["_hum"]
    return H.sl(f * H.L).mean(0)


def scap(C, s, a, b, side="post"):
    return C.LM[s]["_scap"].surf(a, b, side)


def scap_spine_pt(C, s, frac, db=0.0, side="post"):
    """어깨뼈가시 능선의 호길이 비 frac 지점(db > 0이면 아래쪽(아래입술)으로)."""
    S = C.LM[s]["_scap"]
    p = polyline_at(S.spine, frac)
    a, b, _ = S.ab(p)
    return S.surf(a, b + db, side, r=5.0) if db else p


def rib(C, s, k, phi, mode="out"):
    return rib_pt(C.LM, s, k, phi, mode)


def spin(C, s, lvl, dx=2.5, dz=0.0):
    """가시돌기 끝(정중)에서 해당 쪽으로 dx mm 옆면 근처 정점."""
    key = "C" if lvl[0] == "C" else "T"
    b = C.sc.bones[lvl]
    p = C.M[f"spin_{lvl}"] + np.array([SX[s] * dx, -1.0, dz])
    return b.ext_near(p, 4.0, POST + 0.4 * LAT(s))


def hyoid_tendon(C, s):
    """두힘살근 중간힘줄: 목뿔뼈 몸통–큰뿔 이음부 위 가쪽 (연부 고정점)."""
    L = C.LM[s]
    return L["hyoid_horn_mid"] + np.array([SX[s] * 3.0, -2.0, 6.0])


def omohyoid_tendon(C, s):
    """어깨목뿔근 중간힘줄: 표시 어깨목뿔근 메쉬 중심선 중 |x| ≈ 34 mm 지점(목빗근 깊은면, 속목정맥 앞)."""
    try:
        G, _ = C.disp_part("muscle_neck_anterior", "어깨목뿔근", s)
    except KeyError:
        return C.LM[s]["tp_ant_C6"] + np.array([SX[s] * 12.0, -25.0, 0.0])
    m = np.abs(np.abs(G[:, 0]) - 34.0) < 3.0
    return G[m].mean(0) if m.sum() >= 3 else G.mean(0)


# 경유점: ("wrap", t, 중심 fn, 반지름 fn) — 직선 o→i의 t 지점을 구 밖으로 / ("cage", t, 여유) — 흉곽 포락면 + 여유 /
#         ("pt", t, fn(C, s, u)) — 지정점 / ("off", t, fn(C, s, u)) — 직선점 + 벡터
def head_c(C, s):
    return C.LM[s]["head_c"]


def head_r(pad):
    return lambda C, s: C.LM[s]["head_r"] + pad


def medial_border_pt(C, s, b):
    """어깨뼈 안쪽모서리의 평면 높이 b 지점(등쪽 입술)."""
    S = C.LM[s]["_scap"]
    m = np.abs(S.b - b) < 3.5
    idx = np.nonzero(m)[0]
    idx = idx[np.argsort(S.a[idx])[:4]]
    return S.P[idx[np.argmax(S.w[idx])]]


def lateral_a(C, s, b):
    S = C.LM[s]["_scap"]
    m = np.abs(S.b - b) < 3.5
    return float(S.a[m].max()) if m.any() else float(S.a.max())


def supra_fossa(C, s, a):
    """가시위오목: 위모서리와 가시 능선 사이 가운데 높이의 등쪽 표면."""
    S = C.LM[s]["_scap"]
    b_top = float(S.ab(S.edge(a, "top"))[1])
    b_sp = S.spine_b(a)
    return S.surf(a, 0.5 * (b_top + b_sp), "post", r=6.0)


def infra_fossa(C, s, a, f):
    """가시아래오목: 가시 능선(f=0) → 아래각 높이(f=1) 사이 f 지점의 등쪽 표면."""
    S = C.LM[s]["_scap"]
    b_sp = S.spine_b(a) + 12.0
    return S.surf(a, b_sp + f * (S.b_IA - 18.0 - b_sp), "post", r=6.0)


def acr_border(C, s):
    """봉우리 가쪽모서리(앞 → 뒤)."""
    S = C.LM[s]["_scap"]
    A = S.acr
    ys = np.quantile(A[:, 1], [0.12, 0.4, 0.65, 0.9])
    out = []
    for y0 in ys:
        c = A[np.abs(A[:, 1] - y0) < 4.0]
        if len(c):
            out.append(c[np.argmax(SX[s] * c[:, 0] + 0.3 * c[:, 2])])
    return np.asarray(out)


def platysma_low(C, s):
    """넓은목근 아래모서리(표시 메쉬의 x 구간별 최저점, 안쪽 → 가쪽) = 가슴 위쪽 근막 기시(연부)."""
    G, _ = C.disp_part("muscle_neck_anterior", "넓은목근", s)
    lx = SX[s] * G[:, 0]
    out = []
    for x0 in np.linspace(np.percentile(lx, 8), np.percentile(lx, 95), 5):
        c = G[np.abs(lx - x0) < 6.0]
        if len(c):
            out.append(c[np.argmin(c[:, 2])])
    return np.asarray(out)


def genial(C, s, dz=0.0):
    return C.sc.bones["mand"].ext_near(C.M["menton"] + np.array([SX[s] * 3.5, 9.0, 8.0 + dz]), 4.0, POST)


def nuchal_between(C, s, f):
    """위·아래목덜미선 사이(f: 0 안쪽 → 1 가쪽)의 뒤통수뼈 표면."""
    p = 0.5 * (polyline_at(C.LM[s]["SNL"], f) + polyline_at(C.LM[s]["INL"], f))
    return C.sc.bones["occ"].ext_near(p, 5.0, POST + 0.2 * DOWN)


def occ_crest(C, arc):
    """정중 뒤통수 윤곽(큰구멍뒤점 → 바깥뒤통수융기)의 호길이 arc mm 지점 = 바깥뒤통수능선."""
    prof = C.M["occ_profile"]
    a = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(prof, axis=0), axis=1))]
    return prof[np.argmin(np.abs(a - arc))]


def Hd(key, ko, en, fma, n, r, o=None, i=None, o_ko="", i_ko="", **kw):
    return dict(key=key, ko=ko, en=en, fma=fma, n=n, r=r, o=o, i=i, o_ko=o_ko, i_ko=i_ko, **kw)


def Mu(mid, ko, en, fma, group, excel, guide, heads, side="RL"):
    return dict(id=mid, ko=ko, en=en, fma=fma, group=group, excel=excel, guide=guide, heads=heads, side=side)


NA, NP = "muscle_neck_anterior", "muscle_neck_posterior"
L_ = lambda C, s: C.LM[s]  # noqa: E731

MUSCLES = [
    # ═════════════ 목 (muscle_neck_linear) ═════════════
    Mu("scm", "목빗근", "sternocleidomastoid", 13407, "neck", ["목빗근", "목빗근앞쪽", "목빗근의복장갈래", "목빗근의복장뼈갈래"],
       ("disp", NA, "목빗근"), [
           Hd("sternal", "복장갈래", "sternal head", 13460, 3, 1.6,
              o=lambda C, s: P2(L_(C, s)["manub_ant"], C.sc.bones["manub"].ext_near(L_(C, s)["manub_ant"] + np.array([SX[s] * 5, 0, -7.0]), 5.0, ANT)),
              i=lambda C, s: P2(polyline_at(L_(C, s)["SNL"], 0.55), polyline_at(L_(C, s)["SNL"], 0.85), L_(C, s)["mastoid_post"]),
              o_ko="복장뼈자루 앞면 위쪽", i_ko="위목덜미선 가쪽 1/2·꼭지돌기 뒤면"),
           Hd("clavicular", "빗장갈래", "clavicular head", 45776, 3, 1.6,
              o=lambda C, s: P2(clav(C, s, 0.06, UP + 0.5 * ANT), clav(C, s, 0.18, UP + 0.3 * ANT), clav(C, s, 0.30, UP)),
              i=lambda C, s: P2(L_(C, s)["mastoid_tip"], L_(C, s)["mastoid_lat"]),
              o_ko="빗장뼈 안쪽 1/3 위면", i_ko="꼭지돌기 가쪽면(끝 → 위)"),
       ]),
    Mu("platysma", "넓은목근", "platysma", 45738, "neck", ["넓은목근", "넓은목근뒤쪽"], ("disp", NA, "넓은목근"), [
        Hd("main", "", "", 45738, 5, 1.2, o=lambda C, s: soft(platysma_low(C, s)),
           i=lambda C, s: L_(C, s)["mand_lower"][1:], o_ko="큰가슴근·어깨세모근 위 근막(제2갈비뼈 높이 피하, 연부)",
           i_ko="아래턱뼈 아래모서리(턱끝 옆 → 아래턱각 앞)", guide_w=1.0)]),
    Mu("scalenus_anterior", "앞목갈비근", "scalenus anterior", 13385, "neck", ["앞목갈비근"], ("disp", NA, "앞목갈비근"), [
        Hd("main", "", "", 13385, 4, 1.4,
           o=lambda C, s: P2(*[L_(C, s)[f"tp_ant_C{k}"] for k in (3, 4, 5, 6)]),
           i=lambda C, s: C.contact(("disp", NA, "앞목갈비근"), s, [f"rib1_{s}"], ANT, nb=2, fallback=spread(rib(C, s, 1, 112, "top"), ANT, 4)),
           o_ko="C3~C6 가로돌기 앞결절", i_ko="제1갈비뼈 목갈비근결절(안쪽모서리 위면)")]),
    Mu("scalenus_medius", "중간목갈비근", "scalenus medius", 13386, "neck", ["중간목갈비근"], ("disp", NA, "중간목갈비근"), [
        Hd("main", "", "", 13386, 5, 1.4,
           o=lambda C, s: P2(*[L_(C, s)[f"tp_post_C{k}"] for k in (2, 3, 4, 5, 6, 7)]),
           i=lambda C, s: C.contact(("disp", NA, "중간목갈비근"), s, [f"rib1_{s}"], ANT, nb=3, fallback=spread(rib(C, s, 1, 85, "top"), ANT, 6)),
           o_ko="C2~C7 가로돌기 뒤결절", i_ko="제1갈비뼈 위면(빗장밑동맥고랑 뒤)")]),
    Mu("scalenus_posterior", "뒤목갈비근", "scalenus posterior", 13387, "neck", [], ("disp", NA, "뒤목갈비근"), [
        Hd("main", "", "", 13387, 3, 1.3,
           o=lambda C, s: P2(*[L_(C, s)[f"tp_post_C{k}"] for k in (4, 5, 6)]),
           i=lambda C, s: C.contact(("disp", NA, "뒤목갈비근"), s, [f"rib2_{s}"], ANT, nb=2, fallback=spread(rib(C, s, 2, 62, "out"), ANT, 5)),
           o_ko="C4~C6 가로돌기 뒤결절", i_ko="제2갈비뼈 바깥면")]),
    Mu("sternohyoid", "복장목뿔근", "sternohyoid", 13341, "neck", ["복장목뿔근"], ("disp", NA, "복장목뿔근"), [
        Hd("main", "", "", 13341, 3, 1.2,
           o=lambda C, s: C.contact(("disp", NA, "복장목뿔근"), s, ["manub", f"clav_{s}"], LAT(s), nb=3,
                                    fallback=P2(L_(C, s)["manub_post"], L_(C, s)["clav_med"])),
           i=lambda C, s: C.contact(("disp", NA, "복장목뿔근"), s, ["hyoid"], LAT(s), nb=2, fallback=spread(L_(C, s)["hyoid_body_low"], LAT(s), 4)),
           o_ko="복장뼈자루 뒤면·빗장뼈 안쪽끝", i_ko="목뿔뼈 몸통 아래모서리(안쪽)")]),
    Mu("sternothyroid", "복장방패근", "sternothyroid", 13343, "neck", ["복장방패근"], ("disp", NA, "복장방패근"), [
        Hd("main", "", "", 13343, 3, 1.2,
           o=lambda C, s: C.contact(("disp", NA, "복장방패근"), s, ["manub", f"cc1_{s}"], LAT(s), nb=3,
                                    fallback=P2(L_(C, s)["manub_post_low"], L_(C, s)["manub_post"])),
           i=lambda C, s: C.contact(("disp", NA, "복장방패근"), s, ["thyroid"], UP, nb=2, fallback=L_(C, s)["thyroid_oblique"]),
           o_ko="복장뼈자루 뒤면·제1늑연골", i_ko="방패연골 빗선")]),
    Mu("thyrohyoid", "방패목뿔근", "thyrohyoid", 13344, "neck", ["방패목뿔근"], ("disp", NA, "방패목뿔근"), [
        Hd("main", "", "", 13344, 3, 1.1,
           o=lambda C, s: C.contact(("disp", NA, "방패목뿔근"), s, ["thyroid"], ANT, nb=2, fallback=L_(C, s)["thyroid_oblique"]),
           i=lambda C, s: C.contact(("disp", NA, "방패목뿔근"), s, ["hyoid"], ANT, nb=2,
                                    fallback=P2(L_(C, s)["hyoid_horn_mid"], L_(C, s)["hyoid_body_low"])),
           o_ko="방패연골 빗선", i_ko="목뿔뼈 큰뿔·몸통 아래모서리")]),
    Mu("omohyoid", "어깨목뿔근", "omohyoid", 13342, "neck", ["어깨목뿔근"], ("disp", NA, "어깨목뿔근"), [
        Hd("inferior", "아래힘살", "inferior belly", 46341, 3, 1.2,
           o=lambda C, s: P2(*[L_(C, s)["_scap"].edge(L_(C, s)["_scap"].ab(L_(C, s)["coracoid"])[0] - d, "top") for d in (32.0, 24.0, 17.0)]),
           i=lambda C, s: soft(spread(omohyoid_tendon(C, s), UP, 3.0)),
           o_ko="어깨뼈 위모서리(어깨위패임 안쪽)", i_ko="중간힘줄(목빗근 깊은면, 연부)"),
        Hd("superior", "위힘살", "superior belly", 46340, 3, 1.1,
           o=lambda C, s: soft(spread(omohyoid_tendon(C, s), UP, 3.0)),
           i=lambda C, s: C.contact(("disp", NA, "어깨목뿔근"), s, ["hyoid"], LAT(s), nb=2,
                                    fallback=spread(L_(C, s)["hyoid_body_low"] + np.array([SX[s] * 6, 0, 0]), LAT(s), 3)),
           o_ko="중간힘줄(연부)", i_ko="목뿔뼈 몸통 아래모서리(가쪽)"),
    ]),
    Mu("mylohyoid", "턱목뿔근", "mylohyoid", 46320, "neck", ["턱목뿔근"], ("disp", NA, "턱목뿔근"), [
        Hd("main", "", "", 46320, 5, 1.1,
           o=lambda C, s: C.contact(("disp", NA, "턱목뿔근"), s, ["mand"], POST, nb=4, fallback=L_(C, s)["mylohyoid_line"]),
           i=lambda C, s: soft(P2(genial(C, s, -7.0) + np.array([-SX[s] * 2.0, 4.0, -2.0]),
                                   0.5 * (genial(C, s, -7.0) + C.M["hyoid_ant"]) + np.array([-SX[s] * 2.5, 6.0, 0.0]),
                                   C.sc.bones["hyoid"].ext_near(C.M["hyoid_ant"] + np.array([SX[s] * 3.0, 0, 4.0]), 4.0, UP + 0.5 * ANT))),
           o_ko="아래턱뼈 턱목뿔근선(앞 → 뒤)", i_ko="정중솔기(턱끝 → 목뿔뼈)·목뿔뼈 몸통 앞위면")]),
    Mu("geniohyoid", "턱끝목뿔근", "geniohyoid", 46325, "neck", ["턱끝목뿔근"], ("disp", NA, "턱끝목뿔근"), [
        Hd("main", "", "", 46325, 3, 1.1,
           o=lambda C, s: P2(genial(C, s, -3.0), genial(C, s, 1.0)),
           i=lambda C, s: C.contact(("disp", NA, "턱끝목뿔근"), s, ["hyoid"], LAT(s), nb=2, fallback=spread(L_(C, s)["hyoid_body_ant"], LAT(s), 3)),
           o_ko="아래턱뼈 아래턱끝가시", i_ko="목뿔뼈 몸통 앞면")]),
    Mu("digastric", "두힘살근", "digastric", 46291, "neck", ["두힘살근", "두힘살근의뒤힘살"], ("disp", NA, "두힘살근"), [
        Hd("anterior", "앞힘살", "anterior belly", 46302, 3, 1.2,
           o=lambda C, s: spread(L_(C, s)["digastric_fossa"], LAT(s), 3.0),
           i=lambda C, s: soft(spread(hyoid_tendon(C, s), ANT, 2.5)),
           o_ko="아래턱뼈 두힘살근오목", i_ko="중간힘줄(목뿔뼈 몸통·큰뿔 이음부 위 섬유고리, 연부)"),
        Hd("posterior", "뒤힘살", "posterior belly", 46303, 3, 1.3,
           o=lambda C, s: spread(L_(C, s)["mastoid_notch"], POST, 4.0),
           i=lambda C, s: soft(spread(hyoid_tendon(C, s), UP, 2.5)),
           o_ko="관자뼈 꼭지패임(두힘살근패임)", i_ko="중간힘줄(연부)"),
    ]),
    Mu("splenius_capitis", "머리널판근", "splenius capitis", 22653, "neck", ["머리널판근"], ("disp", NP, "머리널판근"), [
        Hd("main", "", "", 22653, 5, 1.5,
           o=lambda C, s: np.vstack([soft(P2(0.5 * (lig_pt(C, s, 4, 3.0) + spin(C, s, "C4")), 0.5 * (lig_pt(C, s, 6, 3.0) + spin(C, s, "C6")))),
                                     np.column_stack([P2(*[spin(C, s, v) for v in ("C7", "T1", "T2", "T3")]), np.zeros(4)])]),
           i=lambda C, s: P2(polyline_at(L_(C, s)["SNL"], 0.62), polyline_at(L_(C, s)["SNL"], 0.85), L_(C, s)["mastoid_post"], L_(C, s)["mastoid_lat"]),
           o_ko="목덜미인대 아래 1/2(연부)·C7~T3 가시돌기", i_ko="위목덜미선 가쪽 1/3·꼭지돌기")]),
    Mu("splenius_cervicis", "목널판근", "splenius cervicis", 22681, "neck", ["목널판근"], ("disp", NP, "목널판근"), [
        Hd("main", "", "", 22681, 3, 1.3,
           o=lambda C, s: P2(*[spin(C, s, v) for v in ("T3", "T4", "T5", "T6")]),
           i=lambda C, s: P2(*[L_(C, s)[f"tp_post_C{k}"] for k in (1, 2, 3)]),
           o_ko="T3~T6 가시돌기", i_ko="C1~C3 가로돌기 뒤결절")]),
    Mu("semispinalis_capitis", "머리반가시근", "semispinalis capitis", 22830, "neck", ["머리반가시근"], ("disp", NP, "머리반가시근"), [
        Hd("main", "", "", 22830, 5, 1.5,
           o=lambda C, s: P2(L_(C, s)["pillar_C4"], L_(C, s)["pillar_C6"], L_(C, s)["tp_T1"], L_(C, s)["tp_T3"], L_(C, s)["tp_T5"]),
           i=lambda C, s: P2(*[nuchal_between(C, s, f) for f in (0.62, 0.42, 0.22, 0.04)]),
           o_ko="C4~C6 관절돌기·C7~T6 가로돌기", i_ko="위·아래목덜미선 사이 안쪽")]),
    Mu("semispinalis_cervicis", "목반가시근", "semispinalis cervicis", 22829, "neck", ["목반가시근"], ("disp", NP, "목반가시근"), [
        Hd("main", "", "", 22829, 4, 1.3,
           o=lambda C, s: P2(*[L_(C, s)[f"tp_T{k}"] for k in (1, 2, 3, 4, 5)]),
           i=lambda C, s: P2(*[spin(C, s, f"C{k}", dx=4.0) for k in (2, 3, 4, 5)]),
           o_ko="T1~T5 가로돌기", i_ko="C2~C5 가시돌기")]),
    Mu("spinalis_cervicis", "목가시근", "spinalis cervicis", 22770, "neck", ["목가시근"], ("disp", NP, "목가시근"), [
        Hd("main", "", "", 22770, 3, 1.1,
           o=lambda C, s: P2(*[spin(C, s, v, dx=3.0) for v in ("C7", "T1", "T2")]),
           i=lambda C, s: P2(*[spin(C, s, f"C{k}", dx=3.0) for k in (2, 3, 4)]),
           o_ko="목덜미인대 아래·C7~T2 가시돌기", i_ko="C2~C4 가시돌기")]),
    Mu("interspinales_cervicis", "목가시사이근", "interspinales cervicis", 71309, "neck", ["목가시사이근"], ("disp", NP, "목가시사이근"), [
        Hd("main", "", "", 71309, 5, 1.0,
           pairs=lambda C, s: [(C.sc.bones[f"C{k + 1}"].ext_near(C.M[f"spin_C{k + 1}"] + np.array([SX[s] * 2.5, -5.0, 3.0]), 4.0, UP),
                                C.sc.bones[f"C{k}"].ext_near(C.M[f"spin_C{k}"] + np.array([SX[s] * 2.5, -5.0, -3.0]), 4.0, DOWN))
                               for k in (2, 3, 4, 5, 6)],
           guide_w=0.0, o_ko="아래 목뼈 가시돌기 위면(C3~C7)", i_ko="바로 위 목뼈 가시돌기 아래면(C2~C6)")]),
    Mu("iliocostalis_cervicis", "목엉덩갈비근", "iliocostalis cervicis", 22704, "neck", ["목엉덩갈비근"], ("disp", NP, "목엉덩갈비근"), [
        Hd("main", "", "", 22704, 4, 1.2,
           o=lambda C, s: P2(*[rib(C, s, k, 30.0, "out") for k in (3, 4, 5, 6)]),
           i=lambda C, s: P2(*[L_(C, s)[f"tp_post_C{k}"] for k in (4, 5, 6)]),
           o_ko="제3~6갈비뼈 갈비뼈각", i_ko="C4~C6 가로돌기 뒤결절")]),
    Mu("rcp_major", "큰뒤머리곧은근", "rectus capitis posterior major", 32525, "neck", ["큰뒤머리곧은근"], ("disp", NP, "큰뒤머리곧은근"), [
        Hd("main", "", "", 32525, 3, 1.2,
           o=lambda C, s: P2(spin(C, s, "C2", dx=3.0, dz=2.0), spin(C, s, "C2", dx=5.0, dz=-2.0)),
           i=lambda C, s: P2(*[C.sc.bones["occ"].ext_near(polyline_at(L_(C, s)["INL"], f), 4.0, POST + 0.3 * DOWN) for f in (0.35, 0.55, 0.75)]),
           o_ko="C2 가시돌기", i_ko="아래목덜미선 가쪽부")]),
    Mu("rcp_minor", "작은뒤머리곧은근", "rectus capitis posterior minor", 32526, "neck", ["작은뒤머리곧은근"], ("disp", NP, "작은뒤머리곧은근"), [
        Hd("main", "", "", 32526, 3, 1.1,
           o=lambda C, s: spread(spin(C, s, "C1", dx=3.0), UP, 2.5),
           i=lambda C, s: P2(*[C.sc.bones["occ"].ext_near(polyline_at(L_(C, s)["INL"], f) + np.array([0, -2.0, -3.0]), 4.0, POST + 0.4 * DOWN)
                               for f in (0.0, 0.15, 0.3)]),
           o_ko="C1 뒤결절", i_ko="아래목덜미선 안쪽 1/3 아래")]),
    Mu("obl_cap_sup", "위머리빗근", "obliquus capitis superior", 32527, "neck", ["위머리빗근"], ("disp", NP, "위머리빗근"), [
        Hd("main", "", "", 32527, 3, 1.2,
           o=lambda C, s: spread(L_(C, s)["tp_C1"], POST, 3.0),
           i=lambda C, s: P2(nuchal_between(C, s, 0.75), nuchal_between(C, s, 0.95)),
           o_ko="C1 가로돌기", i_ko="위·아래목덜미선 사이 가쪽")]),
    Mu("obl_cap_inf", "아래머리빗근", "obliquus capitis inferior", 32528, "neck", ["아래머리빗근", "아랫머리빗근"], ("disp", NP, "아래머리빗근"), [
        Hd("main", "", "", 32528, 3, 1.3,
           o=lambda C, s: P2(spin(C, s, "C2", dx=5.0, dz=1.0), spin(C, s, "C2", dx=7.0, dz=-4.0)),
           i=lambda C, s: spread(L_(C, s)["tp_C1"], POST, 3.0),
           o_ko="C2 가시돌기 가쪽면", i_ko="C1 가로돌기")]),
    Mu("nuchal_ligament", "목덜미인대", "nuchal ligament", 13427, "neck", ["목덜미인대"], ("disp", NP, "목덜미인대"), [
        Hd("main", "", "", 13427, 4, 1.3,
           pairs=lambda C, s: [(C.M["EOP"], C.M["spin_C7"]), (occ_crest(C, 38.0), C.M["spin_C6"]),
                               (occ_crest(C, 28.0), C.M["spin_C4"]), (occ_crest(C, 18.0), C.M["spin_C2"])],
           guide_w=0.0, o_ko="바깥뒤통수융기·바깥뒤통수능선", i_ko="C7 가시돌기(끈부분)·C2~C6 가시돌기(판부분)")], side="M"),

    # ═════════════ 어깨 (muscle_shoulder_linear) ═════════════
    Mu("trapezius", "등세모근", "trapezius", 9626, "shoulder", ["등세모근", "등세모근의힘줄"], None, [
        Hd("descending", "내림부(위섬유)", "descending part", 32557, 5, 1.6, guide=("disp", NP, "등세모근 내림부"),
           o=lambda C, s: np.vstack([np.column_stack([P2(polyline_at(L_(C, s)["SNL"], 0.45), polyline_at(L_(C, s)["SNL"], 0.2), C.M["EOP"]), np.zeros(3)]),
                                     soft(P2(lig_pt(C, s, 3, 3.0), lig_pt(C, s, 5, 3.0), lig_pt(C, s, 6, 3.0)))]),
           i=lambda C, s: P2(*[clav(C, s, f, POST + UP) for f in (0.62, 0.72, 0.82, 0.93)]),
           o_ko="위목덜미선 안쪽 1/3·바깥뒤통수융기·목덜미인대(연부)", i_ko="빗장뼈 가쪽 1/3 뒤모서리"),
        Hd("transverse", "가로부(중간섬유)", "transverse part", 32556, 4, 1.6, guide=("bp3d", "FJ1554"),
           o=lambda C, s: P2(*[spin(C, s, v, dx=2.0) for v in ("C7", "T1", "T2", "T3")]),
           i=lambda C, s: P2(L_(C, s)["acr_post"], *[scap_spine_pt(C, s, f, db=-3.0) for f in (0.85, 0.7, 0.55)]),
           o_ko="C7~T3 가시돌기", i_ko="봉우리 안쪽모서리·어깨뼈가시 위입술"),
        Hd("ascending", "오름부(아래섬유)", "ascending part", 32555, 4, 1.5, guide=("bp3d", "FJ1520"),
           o=lambda C, s: P2(*[spin(C, s, v, dx=2.0) for v in ("T4", "T6", "T8", "T10")]),
           i=lambda C, s: P2(scap_spine_pt(C, s, 0.16, db=2.0), scap_spine_pt(C, s, 0.0)),
           o_ko="T4~T10 가시돌기", i_ko="어깨뼈가시 안쪽끝 결절"),
    ]),
    Mu("levator_scapulae", "어깨올림근", "levator scapulae", 32519, "shoulder", ["어깨올림근"], ("disp", NP, "어깨올림근"), [
        Hd("main", "", "", 32519, 4, 1.5,
           o=lambda C, s: P2(*[L_(C, s)[f"tp_post_C{k}"] for k in (1, 2, 3, 4)]),
           i=lambda C, s: P2(L_(C, s)["scap_SA"], medial_border_pt(C, s, 0.45 * L_(C, s)["_scap"].ab(L_(C, s)["spine_root"])[1]),
                             medial_border_pt(C, s, L_(C, s)["_scap"].ab(L_(C, s)["spine_root"])[1] - 3.0)),
           o_ko="C1~C4 가로돌기 뒤결절", i_ko="어깨뼈 위각 ~ 가시뿌리 사이 안쪽모서리")]),
    Mu("rhomboid_minor", "작은마름근", "rhomboid minor", 13380, "shoulder", ["작은마름근"], ("bp3d", "FJ1537"), [
        Hd("main", "", "", 13380, 3, 1.4,
           o=lambda C, s: P2(spin(C, s, "C7"), spin(C, s, "T1")),
           i=lambda C, s: P2(*[medial_border_pt(C, s, L_(C, s)["_scap"].ab(L_(C, s)["spine_root"])[1] + d) for d in (-8.0, 4.0)]),
           o_ko="목덜미인대 아래끝·C7~T1 가시돌기", i_ko="어깨뼈 가시뿌리 높이 안쪽모서리")]),
    Mu("rhomboid_major", "큰마름근", "rhomboid major", 13379, "shoulder", ["큰마름근"], ("bp3d", "FJ1536"), [
        Hd("main", "", "", 13379, 5, 1.5,
           o=lambda C, s: P2(*[spin(C, s, v) for v in ("T2", "T3", "T4", "T5")]),
           i=lambda C, s: P2(*[medial_border_pt(C, s, b) for b in np.linspace(L_(C, s)["_scap"].ab(L_(C, s)["spine_root"])[1] + 8.0,
                                                                                 L_(C, s)["_scap"].b_IA - 6.0, 4)]),
           o_ko="T2~T5 가시돌기", i_ko="가시뿌리 아래 ~ 아래각 안쪽모서리")]),
    Mu("deltoid", "어깨세모근", "deltoid", 32521, "shoulder", ["어깨세모근"], None, [
        Hd("clavicular", "빗장부(앞섬유)", "clavicular part", 34677, 4, 1.6, guide=("bp3d", "FJ1468", "blend"),
           o=lambda C, s: P2(*[clav(C, s, f, ANT + UP) for f in (0.64, 0.74, 0.84, 0.94)]),
           i=lambda C, s: P2(*[hum(C, s, f, ph) for f, ph in ((0.33, 125.0), (0.37, 120.0), (0.41, 115.0))]),
           vias=[("wrap", 0.28, head_c, head_r(10.0)), ("wrap", 0.5, head_c, head_r(8.0))],
           o_ko="빗장뼈 가쪽 1/3 앞모서리", i_ko="위팔뼈 세모근거친면(앞쪽)"),
        Hd("acromial", "봉우리부(중간섬유)", "acromial part", 34678, 4, 1.7, guide=("bp3d", "FJ1467", "blend"),
           o=lambda C, s: acr_border(C, s),
           i=lambda C, s: P2(*[hum(C, s, f, ph) for f, ph in ((0.34, 100.0), (0.38, 95.0), (0.42, 90.0))]),
           vias=[("wrap", 0.25, head_c, head_r(10.0)), ("wrap", 0.5, head_c, head_r(8.0))],
           o_ko="봉우리 가쪽모서리", i_ko="위팔뼈 세모근거친면(가쪽)"),
        Hd("spinal", "가시부(뒤섬유)", "spinal part", 34679, 4, 1.6, guide=("bp3d", "FJ1513", "blend"),
           o=lambda C, s: P2(*[scap_spine_pt(C, s, f, db=6.0) for f in (0.92, 0.75, 0.55, 0.35)]),
           i=lambda C, s: P2(*[hum(C, s, f, ph) for f, ph in ((0.34, 75.0), (0.38, 70.0), (0.42, 65.0))]),
           vias=[("wrap", 0.4, head_c, head_r(10.0)), ("wrap", 0.6, head_c, head_r(8.0))],
           o_ko="어깨뼈가시 아래입술", i_ko="위팔뼈 세모근거친면(뒤쪽)"),
    ]),
    Mu("supraspinatus", "가시위근", "supraspinatus", 9629, "shoulder", ["가시위근"], ("bp3d", "FJ1506", "blend"), [
        Hd("main", "", "", 9629, 4, 1.5,
           o=lambda C, s: P2(*[supra_fossa(C, s, a) for a in (6.0, 24.0, 42.0, 58.0)]),
           i=lambda C, s: P2(hum(C, s, 0.025, 150.0), hum(C, s, 0.03, 125.0), hum(C, s, 0.035, 100.0)),
           vias=[("wrap", 0.82, head_c, head_r(4.0))],
           o_ko="가시위오목 안쪽 2/3", i_ko="큰결절 위면")]),
    Mu("infraspinatus", "가시아래근", "infraspinatus", 32546, "shoulder", ["가시아래근"], ("bp3d", "FJ1500", "blend"), [
        Hd("main", "", "", 32546, 5, 1.5,
           o=lambda C, s: P2(infra_fossa(C, s, 22.0, 0.0), infra_fossa(C, s, 12.0, 0.3), infra_fossa(C, s, 8.0, 0.55),
                             infra_fossa(C, s, 10.0, 0.8), infra_fossa(C, s, 18.0, 1.0)),
           i=lambda C, s: P2(hum(C, s, 0.045, 65.0), hum(C, s, 0.055, 55.0), hum(C, s, 0.065, 45.0)),
           vias=[("wrap", 0.82, head_c, head_r(4.0))],
           o_ko="가시아래오목 안쪽 2/3", i_ko="큰결절 중간면")]),
    Mu("teres_minor", "작은원근", "teres minor", 32550, "shoulder", ["작은원근"], ("bp3d", "FJ1508", "blend"), [
        Hd("main", "", "", 32550, 3, 1.4,
           o=lambda C, s: P2(*[scap(C, s, lateral_a(C, s, b) - 7.0, b, "post") for b in
                               (L_(C, s)["_scap"].b_gl + 22.0, L_(C, s)["_scap"].b_gl + 38.0, L_(C, s)["_scap"].b_gl + 54.0)]),
           i=lambda C, s: P2(hum(C, s, 0.085, 32.0), hum(C, s, 0.1, 25.0), hum(C, s, 0.115, 20.0)),
           vias=[("wrap", 0.85, head_c, head_r(3.0))],
           o_ko="어깨뼈 가쪽모서리 위 2/3 등쪽면", i_ko="큰결절 아래면")]),
    Mu("teres_major", "큰원근", "teres major", 32549, "shoulder", ["큰원근", "작은원근->큰원근"], ("bp3d", "FJ1507", "blend"), [
        Hd("main", "", "", 32549, 4, 1.5,
           o=lambda C, s: P2(*[scap(C, s, lateral_a(C, s, b) - 6.0, b, "post") for b in
                               np.linspace(L_(C, s)["_scap"].b_IA - 42.0, L_(C, s)["_scap"].b_IA - 8.0, 3)]),
           i=lambda C, s: L_(C, s)["sulcus_med_lip"],
           vias=[("pt", 0.75, lambda C, s, u: hum_axis(C, s, 0.15 + 0.04 * u) + L_(C, s)["_hum"].dirp(-100.0) * 15.0)],
           o_ko="어깨뼈 아래각 등쪽면", i_ko="결절사이고랑 안쪽입술(작은결절능선)")]),
    Mu("subscapularis", "어깨밑근", "subscapularis", 13413, "shoulder", ["어깨밑근"], ("bp3d", "FJ1504", "blend"), [
        Hd("main", "", "", 13413, 5, 1.6,
           o=lambda C, s: P2(*[scap(C, s, a, b, "ant") for a, b in ((22.0, 28.0), (12.0, 50.0), (8.0, 72.0), (10.0, 94.0), (14.0, 116.0))]),
           i=lambda C, s: P2(hum(C, s, 0.055, -150.0), hum(C, s, 0.075, -155.0), hum(C, s, 0.095, -160.0)),
           vias=[("wrap", 0.85, head_c, head_r(4.0))],
           o_ko="어깨밑오목", i_ko="작은결절")]),
    Mu("pectoralis_major", "큰가슴근", "pectoralis major", 9627, "shoulder", ["큰가슴근"], None, [
        Hd("clavicular", "빗장부", "clavicular part", 34687, 4, 1.6, guide=("bp3d", "FJ1447", "blend"),
           o=lambda C, s: P2(*[clav(C, s, f, ANT) for f in (0.08, 0.2, 0.32, 0.45)]),
           i=lambda C, s: P2(*[hum(C, s, f, 140.0) for f in (0.2, 0.24, 0.28)]),
           vias=[("wrap", 0.78, head_c, head_r(12.0))],
           o_ko="빗장뼈 안쪽 1/2 앞면", i_ko="결절사이고랑 가쪽입술(아래쪽)"),
        Hd("sternocostal", "복장갈비부", "sternocostal part", 34696, 6, 1.6, guide=("bp3d", "FJ1464", "blend"), twist=True, cage=True,
           o=lambda C, s: P2(L_(C, s)["stern_edge"], C.sc.bones[f"cc6_{s}"].ext(ANT + 0.25 * LAT(s)) if f"cc6_{s}" in C.sc.bones else rib(C, s, 6, 150)),
           i=lambda C, s: P2(*[hum(C, s, f, 145.0) for f in (0.11, 0.15, 0.19)]),
           vias=[("wrap", 0.8, head_c, head_r(12.0))],
           o_ko="복장뼈 앞면·제1~6늑연골", i_ko="결절사이고랑 가쪽입술(위쪽, 아래섬유가 위로 꼬여 정지)"),
    ]),
    Mu("pectoralis_minor", "작은가슴근", "pectoralis minor", 13109, "shoulder", ["작은가슴근"], ("bp3d", "FJ1456"), [
        Hd("main", "", "", 13109, 3, 1.4, cage=True,
           o=lambda C, s: C.contact(("bp3d", "FJ1456"), s, [f"rib{k}_{s}" for k in (3, 4, 5)], DOWN, nb=3,
                                    fallback=P2(rib(C, s, 3, 150), rib(C, s, 4, 148), rib(C, s, 5, 145))),
           i=lambda C, s: P2(L_(C, s)["coracoid"], C.sc.bones[f"scap_{s}"].ext_near(L_(C, s)["coracoid"] + np.array([-SX[s] * 5.0, 3.0, -1.0]), 4.0, -LAT(s))),
           o_ko="제3~5갈비뼈 앞면(늑연골 가까이)", i_ko="부리돌기 안쪽모서리·끝")]),
    Mu("subclavius", "빗장밑근", "subclavius", 13410, "shoulder", ["빗장밑근"], ("bp3d", "FJ1460"), [
        Hd("main", "", "", 13410, 3, 1.2,
           o=lambda C, s: P2(rib(C, s, 1, rib_phi_range(C.LM, s, 1)[1] - 3.0, "top"),
                             C.sc.bones[f"cc1_{s}"].ext(UP + 0.3 * ANT) if f"cc1_{s}" in C.sc.bones else rib(C, s, 1, rib_phi_range(C.LM, s, 1)[1], "top")),
           i=lambda C, s: P2(*[clav(C, s, f, DOWN) for f in (0.35, 0.47, 0.6)]),
           o_ko="제1갈비뼈–늑연골 이음부", i_ko="빗장뼈 중간 1/3 아래면(빗장밑근고랑)")]),
    Mu("serratus_anterior", "앞톱니근", "serratus anterior", 13397, "shoulder", ["앞톱니근"], ("bp3d", "FJ1459"), [
        Hd("superior", "위부분", "superior part", 13397, 3, 1.5, cage=True,
           o=lambda C, s: P2(rib(C, s, 1, 100.0), rib(C, s, 2, 108.0), rib(C, s, 2, 116.0)),
           i=lambda C, s: P2(scap(C, s, 6.0, 4.0, "ant"), scap(C, s, 10.0, 12.0, "ant"), scap(C, s, 4.0, 20.0, "ant")),
           vias=[("cage", 0.5, 3.0)],
           o_ko="제1~2갈비뼈 가쪽면", i_ko="어깨뼈 위각 갈비면"),
        Hd("intermediate", "중간부분", "intermediate part", 13397, 3, 1.5, cage=True,
           o=lambda C, s: P2(rib(C, s, 2, 122.0), rib(C, s, 3, 122.0), rib(C, s, 4, 120.0)),
           i=lambda C, s: P2(*[scap(C, s, -4.0, b, "ant") for b in (30.0, 58.0, 86.0)]),
           vias=[("cage", 0.5, 3.0)],
           o_ko="제2~4갈비뼈 가쪽면", i_ko="어깨뼈 안쪽모서리 갈비면"),
        Hd("inferior", "아래부분", "inferior part", 13397, 5, 1.6, cage=True,
           o=lambda C, s: P2(rib(C, s, 5, 116.0), rib(C, s, 6, 112.0), rib(C, s, 7, 108.0), rib(C, s, 8, 102.0), rib(C, s, 9, 96.0)),
           i=lambda C, s: P2(scap(C, s, 0.0, L_(C, s)["_scap"].b_IA - 32.0, "ant"), scap(C, s, 2.0, L_(C, s)["_scap"].b_IA - 18.0, "ant"),
                             scap(C, s, 4.0, L_(C, s)["_scap"].b_IA - 6.0, "ant")),
           vias=[("cage", 0.5, 3.0)],
           o_ko="제5~9갈비뼈 가쪽면(톱니)", i_ko="어깨뼈 아래각 갈비면"),
    ]),
    Mu("coracobrachialis", "부리위팔근", "coracobrachialis", 37664, "shoulder", ["부리위팔근"], ("bp3d", "FJ1488", "blend"), [
        Hd("main", "", "", 37664, 3, 1.5,
           o=lambda C, s: spread(L_(C, s)["coracoid"], DOWN, 3.0),
           i=lambda C, s: L_(C, s)["hum_mid_med"],
           o_ko="부리돌기 끝", i_ko="위팔뼈 몸통 중간 안쪽면")]),
    Mu("serratus_posterior_superior", "위뒤톱니근", "serratus posterior superior", 13401, "shoulder", ["위뒤톱니근"], ("bp3d", "FJ1542"), [
        Hd("main", "", "", 13401, 4, 1.3, cage=True,
           o=lambda C, s: P2(*[spin(C, s, v) for v in ("C7", "T1", "T2", "T3")]),
           i=lambda C, s: P2(*[rib(C, s, k, ph, "top") for k, ph in ((2, 40.0), (3, 43.0), (4, 46.0), (5, 49.0))]),
           o_ko="목덜미인대 아래·C7~T3 가시돌기", i_ko="제2~5갈비뼈 위모서리(갈비뼈각 가쪽)")]),
    Mu("latissimus_dorsi", "넓은등근", "latissimus dorsi", 13357, "shoulder", ["넓은등근"], None, [
        Hd("upper", "위부분(어깨뼈·위팔 섬유)", "upper (scapulohumeral) fibers", 13357, 5, 1.6, cage=True,
           pairs=lambda C, s: [(scap(C, s, 6.0, L_(C, s)["_scap"].b_IA - 4.0, "post"), hum(C, s, 0.12, 178.0)),
                               (spin(C, s, "T7"), hum(C, s, 0.18, 178.0)), (spin(C, s, "T8"), hum(C, s, 0.165, 178.0)),
                               (spin(C, s, "T9"), hum(C, s, 0.15, 178.0)), (spin(C, s, "T10"), hum(C, s, 0.135, 178.0))],
           vias=[("cage", 0.4, 7.0),
                 ("pt", 0.72, lambda C, s, u: hum_axis(C, s, 0.15 + 0.03 * u) + L_(C, s)["_hum"].dirp(-50.0) * 17.0),
                 ("pt", 0.87, lambda C, s, u: hum_axis(C, s, 0.15 + 0.02 * u) + L_(C, s)["_hum"].dirp(-135.0) * 11.0)],
           o_ko="T7~T10 가시돌기(등허리근막)·어깨뼈 아래각", i_ko="결절사이고랑 바닥(큰원근 앞을 감아 돎)")]),
]


# ───────────────────────── 6. 근육별 가닥 생성 ─────────────────────────
def sample_att(A, u):
    """부착 폴리라인(n,3 또는 n,4[연부 플래그])의 u 지점 → (점, 연부 여부)."""
    A = np.atleast_2d(np.asarray(A, float))
    if A.shape[1] == 4:
        P = A[:, :3]
        if len(P) == 1:
            return P[0].copy(), bool(A[0, 3] > 0.5)
        seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
        arc = np.r_[0.0, np.cumsum(seg)]
        t = float(np.clip(u, 0, 1)) * arc[-1]
        return polyline_at(P, u), bool(np.interp(t, arc, A[:, 3]) > 0.5)
    return polyline_at(A, u), False


def eval_vias(C, s, h, o, i, u):
    out = []
    for v in sorted(h.get("vias", []), key=lambda x: x[1]):
        kind, t = v[0], v[1]
        p = (1.0 - t) * o + t * i
        if kind == "wrap":
            c, r = v[2](C, s), v[3](C, s)
            d = p - c
            L = float(np.linalg.norm(d))
            if L < r:
                p = c + d / max(L, 1e-6) * r
        elif kind == "cage":
            re = C.cage.radius(p[None], s)[0]
            if np.isfinite(re):
                dxy = np.array([p[0], p[1] - YC])
                rr = float(np.linalg.norm(dxy))
                k = max(rr, re + v[2])
                p = np.array([dxy[0] / rr * k, YC + dxy[1] / rr * k, p[2]])
        elif kind == "pt":
            p = np.asarray(v[2](C, s, u), float)
        out.append(p)
    return out


def head_pairs(C, s, h):
    """(기시, 정지, 기시 연부, 정지 연부, u) 목록."""
    if h.get("pairs"):
        prs = h["pairs"](C, s)
        k = len(prs)
        return [(np.asarray(a, float)[:3], np.asarray(b, float)[:3], False, False, j / max(k - 1, 1)) for j, (a, b) in enumerate(prs)]
    O, I = h["o"](C, s), h["i"](C, s)
    k = h["n"]
    us = np.linspace(0.06, 0.94, k) if k > 1 else np.array([0.5])
    out = []
    for u in us:
        o, os_ = sample_att(O, u)
        i, is_ = sample_att(I, (1.0 - u) if h.get("twist") else u)
        out.append((o, i, os_ or h.get("o_soft", False), is_ or h.get("i_soft", False), float(u)))
    return out


def _distinct(cand, raw, used, tol=1.2):
    """face_toward 결과가 같은 갈래의 이미 쓴 부착점과 tol mm 안으로 겹치면(원래 점은 떨어져 있었는데) 원래 점을 쓴다."""
    cand, raw = np.asarray(cand, float), np.asarray(raw, float)
    near = lambda q: any(np.linalg.norm(q - x) < tol for x in used)  # noqa: E731
    pick = raw if (near(cand) and not near(raw)) else cand
    used.append(pick)
    return pick


def build_parts(C, only=None, log_every=10):
    sc = C.sc
    parts = []
    n_done = 0
    for mu in MUSCLES:
        if only and mu["id"] not in only:
            continue
        sides = ("M",) if mu["side"] == "M" else SIDES
        for sd in sides:
            s = "R" if sd == "M" else sd
            for h in mu["heads"]:
                prs = head_pairs(C, s, h)
                g = h.get("guide", mu["guide"])
                o_c = np.mean([p[0] for p in prs], axis=0)
                i_c = np.mean([p[1] for p in prs], axis=0)
                guide = C.guide(g, sd if g and g[0] == "disp" else s, o_c, i_c) if g else None
                r_mid = h["r"]
                r_end = max(1.0, r_mid - 0.45)
                strands = []
                used_o, used_i = [], []
                for (o_raw, i_raw, o_soft, i_soft, u) in prs:
                    o_cp = i_cp = None
                    if not o_soft:
                        o_raw = _distinct(face_toward(sc, o_raw, i_raw), o_raw, used_o)
                    if not i_soft:
                        i_raw = _distinct(face_toward(sc, i_raw, o_raw), i_raw, used_i)
                    o = o_raw if o_soft else snap_end(sc, o_raw, i_raw)[0]
                    i = i_raw if i_soft else snap_end(sc, i_raw, o_raw)[0]
                    if not o_soft:
                        o_cp = closest_bone(sc, o[None])[0][0]
                    if not i_soft:
                        i_cp = closest_bone(sc, i[None])[0][0]
                    vias = eval_vias(C, s, h, o, i, u)
                    sp, rad = build_spine(sc, o, i, vias, r_mid, r_end, guide, h.get("guide_w", 1.0),
                                          C.cage if h.get("cage") else None, s)
                    strands.append(dict(sp=sp, rad=rad, o_soft=o_soft, i_soft=i_soft, u=u, o_cp=o_cp, i_cp=i_cp))
                ko = mu["ko"] + (f" · {h['ko']}" if h["ko"] else "")
                en = mu["en"] + (f" · {h['en']}" if h["en"] else "")
                parts.append(dict(mid=mu["id"], head=h["key"], group=mu["group"], side=sd, ko=ko, en=en, fma=h["fma"] or mu["fma"],
                                  muscle_fma=mu["fma"], o_ko=h["o_ko"], i_ko=h["i_ko"], r_mid=r_mid, r_end=r_end,
                                  guide=(None if g is None else ":".join(str(x) for x in g)), guide_obj=guide,
                                  cage=bool(h.get("cage")), strands=strands))
                n_done += 1
                if n_done % log_every == 0:
                    log(f"  [build] {n_done} parts ({mu['id']}:{h['key']}:{sd})")
    return parts


# ───────────────────────── 7. 그림 ─────────────────────────
def _setup_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["font.family"] = "Malgun Gothic" if "Malgun Gothic" in names else "DejaVu Sans"
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def part_palette(parts):
    import matplotlib
    import matplotlib.pyplot as plt
    pal = [matplotlib.colors.to_rgb(c) for c in plt.get_cmap("tab20").colors + plt.get_cmap("tab20b").colors + plt.get_cmap("Set1").colors]
    keys = []
    for p in parts:
        k = (p["mid"], p["head"])
        if k not in keys:
            keys.append(k)
    return {k: np.array(pal[j % len(pal)]) for j, k in enumerate(keys)}


def render(sc, parts, path, title, views, box, layout=(1, 2), figsize=(22, 13), dpi=110, legend=True, extra=None):
    """표시 뼈(연회색) + 근섬유 관(근육별 색) 정사영 다각도 렌더. box = (lo, hi) BP3D mm 자르기 상자."""
    plt = _setup_mpl()
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    import matplotlib.patches as mpatches
    lo, hi = np.asarray(box[0], float), np.asarray(box[1], float)
    bv, bf = sc.bone_V, sc.bone_F
    tri = bv[bf]
    keep = np.all((tri >= lo - 5) & (tri <= hi + 5), axis=(1, 2))
    polys = [tri[keep]]
    cols = [np.tile([0.88, 0.87, 0.83], (keep.sum(), 1))]
    kind = [np.zeros(keep.sum(), bool)]
    pal = part_palette(parts)
    for p in parts:
        c = pal[(p["mid"], p["head"])]
        for st in p["strands"]:
            V, F = tube_mesh(st["sp"], st["rad"], 6)
            polys.append(V[F])
            cols.append(np.tile(c, (len(F), 1)))
            kind.append(np.ones(len(F), bool))
    if extra:
        for V, F, c in extra:
            polys.append(V[F])
            cols.append(np.tile(c, (len(F), 1)))
            kind.append(np.zeros(len(F), bool))
    P, Cc, K = np.vstack(polys), np.vstack(cols), np.concatenate(kind)
    nrm = unit(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]))
    fig = plt.figure(figsize=figsize)
    for k, view in enumerate(views):
        name, elev, azim = view[:3]
        mid, half = (lo + hi) / 2, (hi - lo).max() / 2
        if len(view) > 3 and view[3] is not None:
            vlo, vhi = np.asarray(view[3][0], float), np.asarray(view[3][1], float)
            mid, half = (vlo + vhi) / 2, (vhi - vlo).max() / 2
        ax = fig.add_subplot(layout[0], layout[1], k + 1, projection="3d")
        ax.set_proj_type("ortho")
        e, a = np.deg2rad(elev), np.deg2rad(azim)
        cam = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
        sh = 0.35 + 0.65 * np.abs(nrm @ cam)
        fc = np.clip(Cc * sh[:, None], 0, 1)
        alpha = np.where(K, 1.0, 0.55)
        pc = Poly3DCollection(P, facecolors=np.column_stack([fc, alpha]), edgecolors="none", linewidths=0)
        ax.add_collection3d(pc)
        for i, sxyz in enumerate("xyz"):
            getattr(ax, f"set_{sxyz}lim")(mid[i] - half, mid[i] + half)
        ax.set_box_aspect((1, 1, 1), zoom=1.25)
        ax.view_init(elev=elev, azim=azim)
        ax.set_axis_off()
        ax.set_title(name, fontsize=15)
        if len(view) > 4 and view[4]:
            ax.text2D(0.02, 0.02, view[4], transform=ax.transAxes, fontsize=10.5, va="bottom",
                      bbox=dict(boxstyle="round", fc="white", ec="#999", alpha=0.85))
    if legend:
        seen, hd = set(), []
        for p in parts:
            k = (p["mid"], p["head"])
            if k in seen:
                continue
            seen.add(k)
            hd.append(mpatches.Patch(color=pal[k], label=p["ko"]))
        fig.legend(handles=hd, loc="lower center", ncol=min(6, max(1, len(hd))), fontsize=9.5, frameon=False)
    fig.suptitle(title, fontsize=17)
    fig.subplots_adjust(left=0, right=1, top=0.94, bottom=0.13 if legend else 0.02, wspace=0, hspace=0.04)
    fig.savefig(path, dpi=dpi)
    plt.close(fig)


# ───────────────────────── 8. 품질 측정 ─────────────────────────
def qa_parts(C, parts):
    """가닥별 골 관통·끝점 간격·흉곽·안내 메쉬 일치 → 부위 행 + 요약."""
    sc = C.sc
    rows = []
    agg = dict(strands=0, spine_int=0, spine_int_in=0, tube_v=0, tube_v_in=0, tube_v_int=0, tube_v_int_in=0,
               seg=0, seg_cross=0, strands_cross=0, cage_pts=0, cage_in=0, guide_pts=0, guide_ok=0, nan=0)
    gaps = []
    for p in parts:
        r = dict(id=p["mid"], head=p["head"], ko=p["ko"], side=p["side"], strands=len(p["strands"]), r_mid=p["r_mid"], r_end=p["r_end"])
        sp_int = np.vstack([st["sp"][1:-1] for st in p["strands"]])
        ins = sc.solid.inside(sp_int)
        Vt, Vi = [], []
        for st in p["strands"]:
            V, _ = tube_mesh(st["sp"], st["rad"])
            Vt.append(V)
            Vi.append(V[N_RAD:(N_PTS - 1) * N_RAD])          # 끝 링·캡 제외
        Vt, Vi = np.vstack(Vt), np.vstack(Vi)
        vin = sc.solid.inside(Vt)
        vin_i = sc.solid.inside(Vi)
        A = np.vstack([st["sp"][:-1] for st in p["strands"]])
        Bq = np.vstack([st["sp"][1:] for st in p["strands"]])
        cr = seg_crossings(sc, A, Bq)
        cr_s = cr.reshape(len(p["strands"]), -1)
        e_gap = []
        for st in p["strands"]:
            for end, soft_, cp in ((0, st["o_soft"], st["o_cp"]), (-1, st["i_soft"], st["i_cp"])):
                if not soft_:
                    e_gap.append(float(closest_bone(sc, st["sp"][end][None])[2][0]))
        gaps += e_gap
        nan = int(sum(np.isnan(st["sp"]).sum() for st in p["strands"]))
        r.update(spine_interior_in_bone=int(ins.sum()), spine_interior=int(len(sp_int)),
                 tube_verts=int(len(Vt)), tube_verts_in_bone=int(vin.sum()),
                 tube_verts_interior=int(len(Vi)), tube_verts_interior_in_bone=int(vin_i.sum()),
                 segments=int(len(cr)), segments_crossing_bone=int((cr > 0).sum()), strands_crossing=int((cr_s > 0).any(1).sum()),
                 end_gap_mm_max=round(max(e_gap), 2) if e_gap else None, nan=nan,
                 length_mm=[round(float(np.linalg.norm(np.diff(st["sp"], axis=0), axis=1).sum()), 1) for st in p["strands"]])
        if p["cage"]:
            s = "R" if p["side"] in ("R", "M") else "L"
            ci = C.cage.inside(sp_int, s)
            r["cage_interior_inside"] = int(ci.sum())
            agg["cage_pts"] += len(sp_int)
            agg["cage_in"] += int(ci.sum())
        g = p.get("guide_obj")
        if g is not None:
            ok = g.near_frac(sp_int, 3.0)
            r["guide_within_3mm_pct"] = round(100.0 * ok.mean(), 1)
            agg["guide_pts"] += len(sp_int)
            agg["guide_ok"] += int(ok.sum())
        mids = np.array([st["sp"][N_PTS // 2] for st in p["strands"]])
        if len(mids) > 1:
            d = np.linalg.norm(mids[:, None] - mids[None], axis=2) + np.eye(len(mids)) * 1e9
            r["min_strand_sep_mid_mm"] = round(float(d.min()), 2)
        rows.append(r)
        agg["strands"] += len(p["strands"])
        agg["spine_int"] += len(sp_int)
        agg["spine_int_in"] += int(ins.sum())
        agg["tube_v"] += len(Vt)
        agg["tube_v_in"] += int(vin.sum())
        agg["tube_v_int"] += len(Vi)
        agg["tube_v_int_in"] += int(vin_i.sum())
        agg["seg"] += len(cr)
        agg["seg_cross"] += int((cr > 0).sum())
        agg["strands_cross"] += int((cr_s > 0).any(1).sum())
        agg["nan"] += nan
    gaps = np.asarray(gaps)
    summ = dict(
        strands=agg["strands"], parts=len(parts),
        spine_interior_points=agg["spine_int"], spine_interior_in_bone=agg["spine_int_in"],
        spine_interior_in_bone_pct=round(100.0 * agg["spine_int_in"] / max(agg["spine_int"], 1), 3),
        tube_verts=agg["tube_v"], tube_verts_in_bone=agg["tube_v_in"],
        tube_verts_in_bone_pct=round(100.0 * agg["tube_v_in"] / max(agg["tube_v"], 1), 3),
        tube_verts_interior_in_bone_pct=round(100.0 * agg["tube_v_int_in"] / max(agg["tube_v_int"], 1), 3),
        segments=agg["seg"], segments_crossing_bone=agg["seg_cross"],
        segments_crossing_bone_pct=round(100.0 * agg["seg_cross"] / max(agg["seg"], 1), 3),
        strands_with_crossing=agg["strands_cross"],
        cage_interior_inside=f"{agg['cage_in']}/{agg['cage_pts']}",
        guide_within_3mm_pct=round(100.0 * agg["guide_ok"] / max(agg["guide_pts"], 1), 1),
        bone_end_gap_mm=dict(n=int(len(gaps)), p50=round(float(np.median(gaps)), 3) if len(gaps) else None,
                             p95=round(float(np.percentile(gaps, 95)), 3) if len(gaps) else None,
                             max=round(float(gaps.max()), 3) if len(gaps) else None),
        nan=agg["nan"])
    return rows, summ


def symmetry(parts):
    """오른쪽 가닥을 X 거울상으로 뒤집어 왼쪽 가닥과 같은 번호끼리 평균 점 거리."""
    by = {}
    for p in parts:
        by.setdefault((p["mid"], p["head"]), {})[p["side"]] = p
    out, allv = [], []
    for k, d in by.items():
        if "R" not in d or "L" not in d:
            continue
        R_, L_s = d["R"]["strands"], d["L"]["strands"]
        n = min(len(R_), len(L_s))
        dd = [float(np.linalg.norm(R_[j]["sp"] * np.array([-1, 1, 1.0]) - L_s[j]["sp"], axis=1).mean()) for j in range(n)]
        out.append(dict(id=k[0], head=k[1], strands_R=len(R_), strands_L=len(L_s), mirror_mean_mm=round(float(np.mean(dd)), 2),
                        mirror_max_mm=round(float(np.max(dd)), 2)))
        allv += dd
    return out, dict(pairs=len(out), equal_counts=all(o["strands_R"] == o["strands_L"] for o in out),
                     mirror_mean_mm=round(float(np.mean(allv)), 2) if allv else None,
                     mirror_p95_mm=round(float(np.percentile(allv, 95)), 2) if allv else None)


# ───────────────────────── 9. 엑셀 대응 ─────────────────────────
def _nk(s):
    return "".join(str(s or "").split())


def excel_mapping():
    import openpyxl  # pandas는 일부 PC 애플리케이션 제어 정책에 막히므로 openpyxl
    ws = openpyxl.load_workbook(XLSX, read_only=True, data_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [str(h).strip() if h is not None else "" for h in next(it)]
    ik, ie = head.index("한글용어"), head.index("영문용어")
    cnt, nrows = {}, 0
    for r in it:
        if r is None or all(x is None for x in r):
            continue
        nrows += 1
        key = (None if r[ik] is None else str(r[ik]).strip(), None if r[ie] is None else str(r[ie]).strip())
        cnt[key] = cnt.get(key, 0) + 1
    muscles = []
    used = set()
    for mu in MUSCLES:
        keys = {_nk(k) for k in mu["excel"]}
        hits = [dict(ko=k, en=e, count=n) for (k, e), n in cnt.items() if _nk(k) in keys]
        for (k, e), n in cnt.items():
            if _nk(k) in keys:
                used.add((k, e))
        muscles.append(dict(id=mu["id"], ko=mu["ko"], en=mu["en"], group=mu["group"], excel=bool(hits),
                            rows=int(sum(h["count"] for h in hits)), pairs=hits,
                            heads=[h["ko"] or "(전체)" for h in mu["heads"]]))
    n_ex = sum(m["excel"] for m in muscles)
    summ = dict(excel_rows=nrows, unique_pairs=len(cnt), muscles=len(muscles), muscles_in_excel=n_ex,
                muscles_not_in_excel=[m["ko"] for m in muscles if not m["excel"]],
                matched_pairs=len(used), matched_rows=int(sum(cnt[k] for k in used)),
                coverage_pct=round(100.0 * n_ex / len(muscles), 1))
    return muscles, summ


# ───────────────────────── 10. 레이어·HTML ─────────────────────────
def layer_obj(parts, lid, label, color, opacity, excel_ok):
    Vs, Fs, meta, off, fo = [], [], [], 0, 0
    for p in parts:
        f_start = fo
        for st in p["strands"]:
            V, F = tube_mesh(st["sp"], st["rad"])
            Vs.append(V)
            Fs.append(F + off)
            off += len(V)
            fo += len(F)
        meta.append({"ko": p["ko"], "en": p["en"], "fma": f"FMA:{p['fma']}",
                     "src": f"{SRC_PREFIX}: {p['o_ko']} → {p['i_ko']}", "excel": bool(excel_ok.get(p["mid"], False)),
                     "side": p["side"], "f0": f_start, "f1": fo, "id": p["mid"], "head": p["head"],
                     "origin": p["o_ko"], "insertion": p["i_ko"], "strands": len(p["strands"])})
    V, F = np.vstack(Vs), np.vstack(Fs)
    fmas = []
    for p in parts:
        s_ = f"FMA:{p['muscle_fma']}"
        if s_ not in fmas:
            fmas.append(s_)
    fstr = ", ".join(fmas[:5]) + (f" 외 {len(fmas) - 5}종" if len(fmas) > 5 else "") + f" ({SRC_BASIS}, {TODAY})"
    obj = {"id": lid, "group": "muscle", "label": label, "fma": fstr, "color": color, "opacity": opacity, "visible": True,
           "pos": R.b64(R.bp2view(V), "<f4"), "idx": R.b64(F, "<u4"), "parts": meta}
    return obj, V, F


def _ser(L):
    return json.dumps(L, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def inject(text, m, data, new_objs):
    """새 레이어 2종을 muscle_neck_posterior 뒤에 넣거나(처음) 같은 자리에서 교체(재실행). 기존 레이어 문자열 불변 확인."""
    layers = data["layers"]
    old_strs = [_ser(L) for L in layers if L["id"] not in NEW_IDS]
    existing = [k for k, L in enumerate(layers) if L["id"] in NEW_IDS]
    base = [L for L in layers if L["id"] not in NEW_IDS]
    if existing:
        pos = existing[0] - sum(1 for k in existing if k < existing[0])
        mode = "replaced_in_place"
    else:
        pos = [L["id"] for L in base].index(ANCHOR) + 1
        mode = "inserted_after_" + ANCHOR
    data2 = {k: v for k, v in data.items()}
    data2["layers"] = base[:pos] + new_objs + base[pos:]
    payload = _ser(data2)
    new_text = text[:m.start(2)] + payload + text[m.end(2):]
    # 검증: 머리·꼬리 텍스트 동일, 기존 레이어 직렬화 문자열이 같은 순서로 그대로 존재
    assert new_text[:m.start(2)] == text[:m.start(2)] and new_text.endswith(text[m.end(2):])
    cur = 0
    for s_ in old_strs:
        j = payload.find(s_, cur)
        if j < 0:
            raise RuntimeError("기존 레이어 문자열이 바뀌었습니다")
        cur = j + len(s_)
    for k in data:
        if k != "layers" and _ser(data[k]) != _ser(data2[k]):
            raise RuntimeError(f"{k} 변경됨")
    return new_text, dict(mode=mode, position=pos, layers_before=len(layers), layers_after=len(data2["layers"]),
                          old_layers_unchanged=len(old_strs), ids=[L["id"] for L in data2["layers"]])


def validate_html(path):
    t = path.read_text(encoding="utf-8")
    m = re.search(r'(<script id="atlas-data" type="application/json">)(.*?)(</script>)', t, re.S)
    data = json.loads(m.group(2))
    probs = []
    stats = {}
    for L in data["layers"]:
        v, f = R.dec(L)
        if len(f) and (f.max() >= len(v) or f.min() < 0):
            probs.append(L["id"] + ":idx")
        if not np.all(np.isfinite(v)):
            probs.append(L["id"] + ":nan")
        if L.get("parts"):
            ps = L["parts"]
            if ps[0]["f0"] != 0 or ps[-1]["f1"] != len(f) or any(a["f1"] != b["f0"] for a, b in zip(ps[:-1], ps[1:])):
                probs.append(L["id"] + ":parts")
        if L["id"] in NEW_IDS:
            stats[L["id"]] = dict(verts=int(len(v)), faces=int(len(f)), parts=len(L["parts"]),
                                  strands=int(sum(p["strands"] for p in L["parts"])),
                                  pos_b64_bytes=len(L["pos"]), idx_b64_bytes=len(L["idx"]),
                                  json_bytes=len(_ser(L).encode("utf-8")))
    # JS 구문: 모듈 스크립트 node --check, importmap JSON 파싱
    js = dict(node=None, importmap_json=None)
    for mm in re.finditer(r"<script([^>]*)>(.*?)</script>", t, re.S):
        attrs, body = mm.group(1), mm.group(2)
        if 'type="importmap"' in attrs:
            try:
                json.loads(body)
                js["importmap_json"] = "ok"
            except Exception as e:  # noqa: BLE001
                js["importmap_json"] = f"error: {e}"
        elif 'type="module"' in attrs or "type=" not in attrs:
            tmp = Path(tempfile.gettempdir()) / "nsl_viewer_check.mjs"
            tmp.write_text(body, encoding="utf-8")
            try:
                r = subprocess.run(["node", "--check", str(tmp)], capture_output=True, text=True, timeout=60)
                js["node"] = "ok" if r.returncode == 0 else ("error: " + (r.stderr or r.stdout)[:400])
            except FileNotFoundError:
                js["node"] = "node 없음"
    return dict(layers=len(data["layers"]), problems=probs, new_layers=stats, js_syntax=js, size_bytes=path.stat().st_size)


# ───────────────────────── 11. 위팔뼈 벌림 정렬 ─────────────────────────
HUMERAL_INSERTIONS = {"deltoid", "supraspinatus", "infraspinatus", "teres_minor", "teres_major", "subscapularis",
                      "pectoralis_major", "coracobrachialis", "latissimus_dorsi"}


def humerus_alignment(C, parts):
    """위팔뼈 벌림 정렬 확인: 원본 BP3D 위팔뼈를 같은 강체 회전으로 옮겨 표시 메쉬와 맞는지(표면 거리),
    같은 축 정의(위·아래 8% 정점 중심을 잇는 선)로 잰 벌림각, 위팔뼈 정지 끝점–표시 위팔뼈 표면 거리."""
    out = {}
    idx = M._bp3d_index()
    names = {e["name"]: k for k, e in idx.items()}

    def ang(u):
        return float(np.degrees(np.arctan2(abs(u[0]), -u[2])))
    for s in SIDES:
        H = C.LM[s]["_hum"]
        mm, _ = M.load_mesh(int(names[f"{SIDE_NAME[s]} humerus"]))
        P0 = np.asarray(mm.vertices, float)
        P1 = B.abduct_arm_vertices(P0, C.sc.bpj, B.ABDUCT_DEG, smooth_trunk=False)
        hb = C.sc.bones[f"hum_{s}"]
        tree = hb.tree
        gaps = []
        for p in parts:
            if p["side"] != s or p["mid"] not in HUMERAL_INSERTIONS:
                continue
            for st in p["strands"]:
                e = st["sp"][-1]
                cp, _, d = closest_bone(C.sc, e[None])
                gaps.append(float(np.linalg.norm(e - cp[0])))
        g = np.asarray(gaps)
        d_pose = tree.query(P1)[0]
        # 축 = 원본 위팔뼈의 위·아래 8% 정점 중심을 잇는 선. 같은 정점을 회전 전·후에 써서 벌림각 차이를 잰다
        z = P0[:, 2]
        lo, hi = z < np.percentile(z, 8), z > np.percentile(z, 92)
        u0 = unit(P0[lo].mean(0) - P0[hi].mean(0))
        u1 = unit(P1[lo].mean(0) - P1[hi].mean(0))
        out[s] = dict(display_axis_abduction_deg=round(ang(u1), 2), raw_bp3d_axis_abduction_deg=round(ang(u0), 2),
                      added_abduction_deg=round(float(np.degrees(np.arccos(np.clip(u0 @ u1, -1.0, 1.0)))), 2),
                      posed_raw_to_display_vertex_mm=dict(p50=round(float(np.median(d_pose)), 2), p95=round(float(np.percentile(d_pose, 95)), 2)),
                      display_pca_axis_abduction_deg=round(ang(H.u), 2), humerus_length_mm=round(H.L, 1),
                      head_center=[round(float(x), 1) for x in C.LM[s]["head_c"]], head_radius_mm=round(float(C.LM[s]["head_r"]), 2),
                      humeral_insertion_strands=int(len(g)),
                      insertion_to_bone_surface_mm=dict(p50=round(float(np.median(g)), 2), max=round(float(g.max()), 2)) if len(g) else None)
    return out


# ───────────────────────── 12. 주 흐름 ─────────────────────────
def specs_json(C, parts, excel_rows, excel_summ):
    LMr = {}
    for s in ("M", "R", "L"):
        LMr[s] = {}
        for k, v in C.LM[s].items():
            if k.startswith("_") or k in ("occ_profile",) or (k.startswith("cc") and s != "M"):
                continue
            if isinstance(v, (float, int)):
                LMr[s][k] = round(float(v), 2)
            else:
                LMr[s][k] = np.round(np.asarray(v, float), 1).tolist()
    mus = []
    for mu in MUSCLES:
        heads = []
        for h in mu["heads"]:
            hs = dict(key=h["key"], ko=h["ko"], en=h["en"], fma=h["fma"], strands_per_side=h["n"], r_mid=h["r"],
                      r_end=max(1.0, h["r"] - 0.45), origin=h["o_ko"], insertion=h["i_ko"],
                      src=f"{SRC_PREFIX}: {h['o_ko']} → {h['i_ko']}", guide=h.get("guide", mu["guide"]),
                      twist=bool(h.get("twist")), cage=bool(h.get("cage")),
                      vias=[dict(kind=v[0], t=v[1]) for v in h.get("vias", [])], sides={})
            for p in parts:
                if p["mid"] == mu["id"] and p["head"] == h["key"]:
                    hs["sides"][p["side"]] = [dict(origin=np.round(st["sp"][0], 2).tolist(), insertion=np.round(st["sp"][-1], 2).tolist(),
                                                   origin_soft=st["o_soft"], insertion_soft=st["i_soft"],
                                                   spine=np.round(st["sp"], 2).tolist(), radius=np.round(st["rad"], 3).tolist())
                                              for st in p["strands"]]
            heads.append(hs)
        mus.append(dict(id=mu["id"], ko=mu["ko"], en=mu["en"], fma=mu["fma"], layer=dict(neck=NEW_IDS[0], shoulder=NEW_IDS[1])[mu["group"]],
                        excel_names=mu["excel"], sides=("M",) if mu["side"] == "M" else SIDES, heads=heads))
    return dict(_meta=dict(generated=TODAY, script="scripts/fma/build_neck_shoulder_linear_muscles.py", excel=str(XLSX.relative_to(REPO)),
                           coords="BP3D mm (X +왼쪽, Y +뒤, Z +위); HTML pos = bp2view (center [1.5876, 780.0139, 103.0002])",
                           tube=dict(sides=N_RAD, points=N_PTS, segments=N_PTS - 1, radius_mm="1.0~1.8 (끝 r_end, 근복 r_mid)",
                                     end_offset_mm=END_OFF, bone_margin_mm=MARGIN),
                           pose="표시 골격: 어깨벌림 28°(위팔뼈 강체), 어깨뼈·빗장뼈·흉곽은 자세 미적용. 어깨 근육 BP3D 안내 메쉬는 기시→정지 비율로 0°→28° 혼합",
                           note="기준점 근사(B1 보조) 절차 생성 근섬유 가닥. 개인차·근막 경계는 반영하지 않음."),
                excel_summary=excel_summ, excel_mapping=excel_rows, landmarks=LMr, muscles=mus)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="HTML 미변경(명세·보고서·그림만)")
    ap.add_argument("--no-figs", action="store_true")
    ap.add_argument("--only", default="", help="쉼표로 구분한 근육 id만(디버그, HTML 미변경)")
    args = ap.parse_args()
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    dry = args.dry_run or bool(only)
    size0 = HTML.stat().st_size
    sc = load_scene()
    log(f"[load] 뼈 {len(sc.bones)}개 라벨 (라벨 최근접 p50 {sc.label_stats})")
    LM = measure_landmarks(sc)
    C = Ctx(sc, LM)
    excel_rows, excel_summ = excel_mapping()
    excel_ok = {m["id"]: m["excel"] for m in excel_rows}
    log(f"[excel] 근육 {excel_summ['muscles']}개 중 엑셀 {excel_summ['muscles_in_excel']}개, 엑셀 외 {excel_summ['muscles_not_in_excel']}")
    parts = build_parts(C, only or None)
    log(f"[build] parts {len(parts)}, strands {sum(len(p['strands']) for p in parts)}")
    rows, summ = qa_parts(C, parts)
    by_group = {g: qa_parts(C, [p for p in parts if p["group"] == g])[1] for g in ("neck", "shoulder")}
    sym_rows, sym_summ = symmetry(parts)
    align = humerus_alignment(C, parts)
    log(f"[qa] {summ}")
    log(f"[sym] {sym_summ}  [humerus] {align}")
    new_objs, layer_stats = [], {}
    for lid, label, color, op, grp in NEW_LAYERS:
        ps = [p for p in parts if p["group"] == grp]
        if not ps:
            continue
        obj, V, F = layer_obj(ps, lid, label, color, op, excel_ok)
        new_objs.append(obj)
        layer_stats[lid] = dict(label=label, color=color, opacity=op, parts=len(ps), muscles=len({p["mid"] for p in ps}),
                                strands=int(sum(len(p["strands"]) for p in ps)), verts=int(len(V)), faces=int(len(F)),
                                excel_parts=int(sum(bool(excel_ok.get(p["mid"])) for p in ps)),
                                nan=int(np.isnan(V).sum()), idx_ok=bool(F.min() >= 0 and F.max() < len(V)))
    log("[layer] " + "; ".join(f"{k}: 근육 {v['muscles']}, 부위 {v['parts']}, 가닥 {v['strands']}, 면 {v['faces']:,}" for k, v in layer_stats.items()))
    figs = []
    if not args.no_figs:
        figs = make_figures(C, parts, align)
        log(f"[fig] {figs}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SPECS.write_text(json.dumps(specs_json(C, parts, excel_rows, excel_summ), ensure_ascii=False, indent=1), encoding="utf-8")
    report = dict(generated=TODAY, script="scripts/fma/build_neck_shoulder_linear_muscles.py", dry_run=dry, only=sorted(only),
                  method=dict(bone_solid="표시 skeleton_axial(Z 990~1700)·skeleton_upper(어깨벌림 28°)·cartilage(Z 1100~1452) 연결성분별 감김수(R.Solid)",
                              bone_labels=sc.label_stats, tube=f"{N_RAD}각 단면, {N_PTS}점({N_PTS - 1}구간), 끝 r_end → 근복 r_mid (sin^0.6)",
                              clearance=f"내부 경유점 부호 거리 ≥ 반지름 + {MARGIN} mm (R.push_out), 끝점 = 뼈 표면 + {END_OFF} mm",
                              cage="갈비뼈 1~10·복장뼈·늑연골 (φ, z) 3° × 3 mm 바깥 포락면 (흉곽 근육만)"),
                  layers=layer_stats, qa_summary=summ, qa_by_group=by_group, symmetry_summary=sym_summ,
                  humerus_alignment=align, excel_summary=excel_summ, parts=rows, symmetry=sym_rows, figures=figs)
    if not dry:
        text, m, data = R.load_html()
        new_text, inj = inject(text, m, data, new_objs)
        HTML.write_text(new_text, encoding="utf-8")
        val = validate_html(HTML)
        val["size_before"] = size0
        val["size_delta_bytes"] = val["size_bytes"] - size0
        report["html"] = dict(inject=inj, validate=val)
        log(f"[html] {inj['mode']} @ {inj['position']}, 레이어 {inj['layers_before']} → {inj['layers_after']}, "
            f"기존 {inj['old_layers_unchanged']}개 불변, 크기 {size0 / 1e6:.2f} → {val['size_bytes'] / 1e6:.2f} MB, "
            f"문제 {val['problems']}, JS {val['js_syntax']}")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    log(f"[done] {SPECS.name}, {REPORT.name}")


def make_figures(C, parts, align):
    sc = C.sc
    box = ([-300.0, -240.0, 1075.0], [300.0, 80.0, 1565.0])
    tot = sum(len(p["strands"]) for p in parts)
    title = (f"목·어깨 근육 선형 근섬유 (기시→정지) — 목 {sum(len(p['strands']) for p in parts if p['group'] == 'neck')}가닥 · "
             f"어깨 {sum(len(p['strands']) for p in parts if p['group'] == 'shoulder')}가닥 (총 {tot}) · 표시 골격(어깨벌림 28°)")
    render(sc, parts, FIG_AP, title, [("앞면 (anterior)", 4, -90), ("뒷면 (posterior)", 4, 90)], box,
           layout=(1, 2), figsize=(26, 15.5), dpi=110)
    note = {}
    for s in SIDES:
        a = align[s]
        ins = a["insertion_to_bone_surface_mm"] or {}
        note[s] = (f"위팔뼈 축 벌림 {a['display_axis_abduction_deg']}° (원본 BP3D {a['raw_bp3d_axis_abduction_deg']}° + {a['added_abduction_deg']}°)\n"
                   f"원본 위팔뼈 28° 회전 → 표시 메쉬 정점 p50 {a['posed_raw_to_display_vertex_mm']['p50']} mm\n"
                   f"위팔뼈 정지 가닥 {a['humeral_insertion_strands']}개: 끝점–뼈 표면 p50 {ins.get('p50')} / 최대 {ins.get('max')} mm")
    shR = ([-300.0, -175.0, 1150.0], [-60.0, 35.0, 1395.0])
    shL = ([60.0, -175.0, 1150.0], [300.0, 35.0, 1395.0])
    views = [("오른쪽 측면", 2, 180), ("왼쪽 측면", 2, 0), ("비스듬 (오른쪽 앞·위)", 22, -128), ("비스듬 (왼쪽 뒤·위)", 22, 52),
             ("오른쪽 어깨 앞면 확대 (위팔뼈 28° 벌림 정렬)", 0, -90, shR, note["R"]),
             ("왼쪽 어깨 앞면 확대 (위팔뼈 28° 벌림 정렬)", 0, -90, shL, note["L"])]
    render(sc, parts, FIG_LAT, "목·어깨 선형 근섬유 — 좌·우 측면, 비스듬, 어깨 확대(세모근·돌림근띠·부리위팔근·큰가슴근·넓은등근 정지)",
           views, box, layout=(2, 3), figsize=(30, 22), dpi=100)
    return [str(FIG_AP.relative_to(REPO)), str(FIG_LAT.relative_to(REPO))]


if __name__ == "__main__":
    main()
