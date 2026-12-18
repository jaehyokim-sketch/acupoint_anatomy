#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fma-3d-acupoint-atlas-bmi25.html 어깨·앞가슴·윗등 근육 BP3D 4.0 부피 메쉬 레이어 2종 생성.

근거: data/근육 명칭.xlsx, muscle_shoulder_linear(선형 근섬유), tools/fma-3d-acupoint-atlas-bmi25-작업지침서-및-보정내역.md (3.6~3.10절)

새 레이어 (group "muscle", muscle_neck_posterior 바로 뒤 · muscle_neck_linear 바로 앞, 레이어 48 → 50)
  muscle_shoulder_anterior   어깨·앞가슴 근육 (어깨세모근·가슴근·어깨밑근·부리위팔근·앞톱니근·빗장밑근)   #c94c4c 0.65
  muscle_shoulder_posterior  어깨·윗등 근육 (등세모근 가로/오름부·마름근·돌림근띠·큰원근·위뒤톱니근·넓은등근) #b84440 0.65
각 레이어에 parts 배열({ko,en,fma,src,excel,side,f0,f1} + id·elements·articulation)을 넣어 3D 클릭 시 부위가 표시된다.
muscle_neck_linear·muscle_shoulder_linear(선형 근섬유)와 나머지 레이어는 바이트 단위로 그대로 둔다(스크립트 안에서 확인).

메쉬 (BodyParts3D 4.0 isa 요소 obj, 오른쪽 = FJxxxx, 왼쪽 = FJxxxxM)
  - 요소마다 20면 미만 떠 있는 잡음 조각 제거 → QEM 경량화(25%, 400~4,500면) + Taubin 4회 (B.smooth_decimate_bone).
  - 축성·어깨뼈 근육(등세모근 가로/오름부, 마름근 2종, 작은가슴근, 빗장밑근, 앞톱니근, 위뒤톱니근): 원위치 그대로(이동·회전 없음).
  - 위팔뼈 정지 근육(어깨세모근 3부, 가시위·가시아래근, 작은·큰원근, 어깨밑근, 큰가슴근 3부, 부리위팔근):
    표시 위팔뼈(skeleton_upper)는 build_fma_3d_atlas.abduct_arm_vertices가 BP3D 위팔뼈를 SMPL-X 어깨관절 중심(bpj shoulder)
    둘레 Y축으로 오른쪽 +28°, 왼쪽 −28° 강체 회전한 것이다(스크립트가 ICP로 다시 확인). 근육 정점마다 기시→정지 가중치
      w0 = smoothstep((d_A − d_B) / (2·10 mm) + 0.5)     d_A = 축성 뼈(어깨뼈·빗장뼈·갈비뼈·복장뼈·척추·늑연골) 표면 거리,
                                                       d_B = 원래 자세 위팔뼈(같은 쪽) 표면 거리
    를 구해 3D 가우시안(σ 5 mm)으로 두께 방향까지 고르게 하고, 기시 접촉(d_A ≤ 2.5, 위팔뼈보다 6 mm 이상 가까움)은 0,
    정지 접촉(d_B ≤ 2.5, 축성 뼈보다 6 mm 이상 가까움)은 1로 매끄럽게 고정한다. 그다음 R(w·±28°)를 같은 어깨관절 중심·Y축으로
    정점별 직교 Rodrigues 회전(B._rot_y_weighted; 한 관절 고정축 회전에서 이중 사원수 혼합 = ScLERP = R(w·θ)라 부피가 줄지 않음)
    → Taubin 4회. 회전 때문에 새로 표시 뼈 안에 들어간 정점(원래 자세에서는 뼈 밖)만 최근접 뼈면 + 0.6 mm로 낸다.
  - 넓은등근: BP3D 4.0에는 넓은등근(FMA:13357) 요소가 없다(isa/partof 목록 어디에도 없음). muscle_shoulder_linear의
    넓은등근 위섬유 가닥(T7~T10 가시돌기 → 결절사이고랑 바닥, 이미 표시 자세)을 로프트한 판(두께 1.6~5 mm)으로 절차 생성하고
    src에 그 사실을 적는다(--no-latissimus-proxy 로 뺄 수 있음).
기존 레이어 정리 (build_head_neck_muscles.py와 같은 방법)
  - muscle_trunk: 9619·9620·19086 + 22594에서 목 요소(HN.MOVED_22594)와 위뒤톱니근(FJ1542/M)을 뺀 요소로 다시 만든다
    (B.decimate_trimesh 7.5 mm, 원래 방식. 같은 방법으로 현재 레이어가 바이트 단위로 재현되는지 먼저 확인).
  - muscle_upper: 표시 정점에 9621 요소 최근접 라벨(요소 정점에 원래 빌드와 같은 abduct_arm_vertices(smooth_trunk) 자세, ≤ 6 mm)을
    붙여 옮긴 요소 22개 꼭짓점이 2개 이상인 면을 빼고, 그 때문에 남은 20면 미만 조각(옮긴 요소 라벨 포함)도 뺀다(나머지 정점 좌표 불변).
멱등: 새 레이어가 이미 있으면 같은 자리에서 교체한다. 처음 실행할 때 원래 muscle_trunk·muscle_upper 객체를 캐시 폴더에 백업하고
다시 실행하면 그 백업에서 출발한다(백업이 없어도 라벨 기준 제거는 같은 결과를 낸다).

사용 (PowerShell, open3d·openpyxl·matplotlib 필요):
  python -X utf8 -W ignore scripts/fma/build_shoulder_fma_muscles.py            # HTML·명세·보고서·그림 갱신
  python -X utf8 -W ignore scripts/fma/build_shoulder_fma_muscles.py --dry-run  # HTML 미변경(명세·보고서·그림만)
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import open3d as o3d
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation as SciRot

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import refine_atlas_nerve_bone_clearance as R  # noqa: E402  (load_html, dec, b64, view2bp, bp2view, Solid, split_tubes, winding_number)
import build_fma_3d_atlas as B  # noqa: E402  (ABDUCT_DEG, rot_about_y, _rot_y_weighted, abduct_arm_vertices, smooth_decimate_bone, decimate_trimesh)
import build_head_neck_muscles as HN  # noqa: E402  (load_el, els_of, MOVED_22594, Scene, slab, smooth_grid, concat)
import mesh3d as M  # noqa: E402
import smplx_skin  # noqa: E402

REPO = HERE.parents[1]
HTML = R.HTML
XLSX = REPO / "data" / "근육 명칭.xlsx"
OUT_DIR = REPO / "data" / "fma_3d_custom"
SPECS = OUT_DIR / "shoulder_fma_muscle_specs.json"
REPORT = OUT_DIR / "shoulder_fma_muscle_report.json"
FIG_AP = OUT_DIR / "shoulder_fma_verify_anterior_posterior.png"
FIG_OV = OUT_DIR / "shoulder_fma_verify_overlay_linear.png"
CACHE = Path(os.environ.get("SHF_CACHE", str(Path(tempfile.gettempdir()) / "acupoint_shoulder_fma_cache")))
BACKUP_HTML = CACHE / "atlas_backup_before_shoulder_fma.html"
BACKUP_LAYERS = CACHE / "layers_before_shoulder_fma.json"
# 정리 전 기준(48레이어, 3.10절 전) 커밋 — 백업 캐시가 없는 PC(편집 PC 등)는 여기서 되살린다(2026-12-07)
BASELINE_COMMIT = os.environ.get("SHF_BASELINE_COMMIT", "4cd242d")
TODAY = "2026-12-04"
OBJ_DIR = M.BP3D_DIR / "isa_BP3D_4.0_obj_99"

ANCHOR = "muscle_neck_posterior"
ANT, POST = "muscle_shoulder_anterior", "muscle_shoulder_posterior"
NEW_LAYERS = [
    (ANT, "어깨·앞가슴 근육 (어깨세모근·가슴근·어깨밑근·부리위팔근·앞톱니근·빗장밑근)", "#c94c4c", 0.65),
    (POST, "어깨·윗등 근육 (등세모근 가로/오름부·마름근·돌림근띠·큰원근·위뒤톱니근·넓은등근)", "#b84440", 0.65),
]
NEW_IDS = [x[0] for x in NEW_LAYERS]
EDITED_IDS = ["muscle_trunk", "muscle_upper"]
SIDES = ("R", "L")
SIDE_NAME = {"R": "right", "L": "left"}
SGN = {"R": +1.0, "L": -1.0}          # abduct_arm_vertices: 오른쪽 +28°, 왼쪽 −28° (BP3D Y축)
DEC = (0.25, 400, 4500)               # QEM 비율, 최소·최대 면
TAUBIN = 4
BLEND_H = 10.0                        # 기시→정지 혼합 반폭 (mm)
W_SIGMA = 5.0                         # 가중치 3D 가우시안 σ (mm)
CLEAR = 0.6                           # 새 골 침범 정점 → 뼈면 + 0.6 mm
SRC_BP3D = "BodyParts3D 4.0"
SRC_PROXY = ("절차 생성(기준점 근사: muscle_shoulder_linear 넓은등근 위섬유 가닥 로프트 판, 두께 1.6~5 mm) "
             "— BodyParts3D 4.0에 넓은등근(FMA:13357) 요소 없음")
ART_AXIAL = "원위치(이동·회전 없음, 축성·어깨뼈 근육)"
ART_HUM = "어깨벌림 28°: 기시(w=0)→정지(w=1) 가중 Rodrigues 회전 R(w·28°), 어깨관절 중심·Y축 (회전각 장 Taubin 4회)"
ART_PROXY = "표시 자세(벌림 28° 위팔뼈에 정지하는 선형 가닥에서 생성)"


# 위팔뼈 정지 근육의 가중치 종류: "fiber" = 근섬유 좌표(기시 접촉면 → 정지 접촉면 거리 비, 자유 근복이 고르게 짧아짐),
# "bone" = 뼈 근접(축성 뼈 vs 위팔뼈 거리 차, 오목에 붙은 근복은 어깨뼈와 함께 두고 관절 가까이에서만 넘어감)
FIBER = {"deltoid_clavicular", "deltoid_acromial", "deltoid_spinal", "pec_major_clavicular", "pec_major_sternocostal",
         "pec_major_abdominal", "teres_major"}


def P_(pid, ko, en, fma, layer, mode, base, excel, linear):
    els = {"R": [base], "L": [base + "M"]} if base else {}
    weight = ("fiber" if pid in FIBER else "bone") if mode == "humeral" else None
    return dict(pid=pid, ko=ko, en=en, fma=fma, layer=layer, mode=mode, weight=weight, elements=els, excel_names=excel, linear=linear)


# (pid, 한글, 영문, FMA(일반 개념, isa_parts_list_e.txt), 레이어, 자세 방식, 오른쪽 요소, 엑셀 이름, muscle_shoulder_linear (id, head))
PARTS = [
    P_("deltoid_clavicular", "어깨세모근 빗장부", "clavicular part of deltoid", 34677, ANT, "humeral", "FJ1468", ["어깨세모근"], [("deltoid", "clavicular")]),
    P_("deltoid_acromial", "어깨세모근 봉우리부", "acromial part of deltoid", 34678, ANT, "humeral", "FJ1467", ["어깨세모근"], [("deltoid", "acromial")]),
    P_("deltoid_spinal", "어깨세모근 가시부", "spinal part of deltoid", 34679, ANT, "humeral", "FJ1513", ["어깨세모근"], [("deltoid", "spinal")]),
    P_("subscapularis", "어깨밑근", "subscapularis", 13413, ANT, "humeral", "FJ1504", ["어깨밑근"], [("subscapularis", "main")]),
    P_("pec_major_clavicular", "큰가슴근 빗장부", "clavicular part of pectoralis major", 34687, ANT, "humeral", "FJ1447", ["큰가슴근"],
       [("pectoralis_major", "clavicular")]),
    P_("pec_major_sternocostal", "큰가슴근 복장갈비부", "sternocostal part of pectoralis major", 34696, ANT, "humeral", "FJ1464", ["큰가슴근"],
       [("pectoralis_major", "sternocostal")]),
    P_("pec_major_abdominal", "큰가슴근 배부", "abdominal part of pectoralis major", 34699, ANT, "humeral", "FJ1446", ["큰가슴근"], []),
    P_("pec_minor", "작은가슴근", "pectoralis minor", 13109, ANT, "axial", "FJ1456", ["작은가슴근"], [("pectoralis_minor", "main")]),
    P_("subclavius", "빗장밑근", "subclavius", 13410, ANT, "axial", "FJ1460", ["빗장밑근"], [("subclavius", "main")]),
    P_("serratus_anterior", "앞톱니근", "serratus anterior", 13397, ANT, "axial", "FJ1459", ["앞톱니근"],
       [("serratus_anterior", "superior"), ("serratus_anterior", "intermediate"), ("serratus_anterior", "inferior")]),
    P_("coracobrachialis", "부리위팔근", "coracobrachialis", 37664, ANT, "humeral", "FJ1488", ["부리위팔근"], [("coracobrachialis", "main")]),
    P_("trapezius_transverse", "등세모근 가로부", "transverse part of trapezius", 32556, POST, "axial", "FJ1554", ["등세모근", "등세모근의힘줄"],
       [("trapezius", "transverse")]),
    P_("trapezius_ascending", "등세모근 오름부", "ascending part of trapezius", 32555, POST, "axial", "FJ1520", ["등세모근", "등세모근의힘줄"],
       [("trapezius", "ascending")]),
    P_("rhomboid_minor", "작은마름근", "rhomboid minor", 13380, POST, "axial", "FJ1537", ["작은마름근"], [("rhomboid_minor", "main")]),
    P_("rhomboid_major", "큰마름근", "rhomboid major", 13379, POST, "axial", "FJ1536", ["큰마름근"], [("rhomboid_major", "main")]),
    P_("supraspinatus", "가시위근", "supraspinatus", 9629, POST, "humeral", "FJ1506", ["가시위근"], [("supraspinatus", "main")]),
    P_("infraspinatus", "가시아래근", "infraspinatus", 32546, POST, "humeral", "FJ1500", ["가시아래근"], [("infraspinatus", "main")]),
    P_("teres_minor", "작은원근", "teres minor", 32550, POST, "humeral", "FJ1508", ["작은원근"], [("teres_minor", "main")]),
    P_("teres_major", "큰원근", "teres major", 32549, POST, "humeral", "FJ1507", ["큰원근", "작은원근->큰원근"], [("teres_major", "main")]),
    P_("serratus_posterior_superior", "위뒤톱니근", "serratus posterior superior", 13401, POST, "axial", "FJ1542", ["위뒤톱니근"],
       [("serratus_posterior_superior", "main")]),
    P_("latissimus_dorsi", "넓은등근", "latissimus dorsi", 13357, POST, "proxy", None, ["넓은등근"], [("latissimus_dorsi", "upper")]),
]
# 이미 muscle_neck_posterior에 있는 어깨 근육(중복 금지)
IN_NECK_POSTERIOR = {"trapezius_descending": ["FJ1521", "FJ1521M"], "levator_scapulae": ["FJ1532", "FJ1532M"]}


def log(s, t0=[time.time()]):  # noqa: B006
    print(f"{s}  [{time.time() - t0[0]:.0f}s]", flush=True)


def unit(v):
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-12)


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def crop_z(V, F, zlo, zhi):
    k = np.all((V[F][:, :, 2] > zlo) & (V[F][:, :, 2] < zhi), axis=1)
    u, inv = np.unique(F[k].ravel(), return_inverse=True)
    return V[u], inv.reshape(-1, 3)


def sub_faces(V, F, keep):
    u, inv = np.unique(F[keep].ravel(), return_inverse=True)
    return V[u], inv.reshape(-1, 3)


def stats(a, nd=2):
    a = np.asarray(a, float)
    if not len(a):
        return None
    return dict(n=int(len(a)), p50=round(float(np.median(a)), nd), p95=round(float(np.percentile(a, 95)), nd),
                max=round(float(a.max()), nd), mean=round(float(a.mean()), nd))


def resample(p, n):
    p = np.asarray(p, float)
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    arc = np.r_[0.0, np.cumsum(seg)]
    t = np.linspace(0.0, arc[-1], n)
    return np.column_stack([np.interp(t, arc, p[:, k]) for k in range(3)])


def _o3d(V, F):
    return o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(np.asarray(V, float)), o3d.utility.Vector3iVector(np.asarray(F, np.int32)))


def taubin(V, F, it=TAUBIN):
    m = _o3d(V, F).filter_smooth_taubin(number_of_iterations=int(it), lambda_filter=0.5, mu=-0.53)
    return np.asarray(m.vertices, float)


def self_intersections(V, F):
    return int(len(np.asarray(_o3d(V, F).get_self_intersecting_triangles())))


def face_normals(V, F):
    return np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])


def components(F, n):
    rows = np.r_[F[:, 0], F[:, 1], F[:, 2]]
    cols = np.r_[F[:, 1], F[:, 2], F[:, 0]]
    _, comp = connected_components(coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n)), directed=False)
    fc = comp[F[:, 0]]
    return fc, np.bincount(fc, minlength=comp.max() + 1)


# ───────────────────────── 1. 문맥: 표시 골격·자세 ─────────────────────────
class Ctx:
    pass


def load_ctx():
    C = Ctx()
    C.text, C.m, C.data = R.load_html()
    C.L = {L["id"]: L for L in C.data["layers"]}
    C.bpj = {k: np.asarray(v, float) for k, v in smplx_skin.bp3d_joints().items()}
    C.pivot = {s: C.bpj[("shoulder", SIDE_NAME[s])] for s in SIDES}

    def bp(lid):
        v, f = R.dec(C.L[lid])
        return R.view2bp(v), f

    C.ax = crop_z(*bp("skeleton_axial"), 980.0, 1720.0)
    C.ca = crop_z(*bp("cartilage"), 980.0, 1500.0)
    uv, uf = bp("skeleton_upper")
    C.up = (uv, uf)
    # 표시 상지 뼈를 원래(벌림 전) 자세로: abduct_arm_vertices(smooth_trunk=False)의 역회전 (X<0 = 오른쪽)
    raw = uv.copy()
    r = raw[:, 0] < 0
    raw[r] = B.rot_about_y(raw[r], C.pivot["R"], -B.ABDUCT_DEG)
    raw[~r] = B.rot_about_y(raw[~r], C.pivot["L"], +B.ABDUCT_DEG)
    C.up_raw = (raw, uf)
    side_face = {"R": uv[uf].mean(1)[:, 0] < 0}
    side_face["L"] = ~side_face["R"]
    C.S_axial = HN.Scene(*HN.concat([C.ax, C.ca]))
    C.S_hum_raw = {s: HN.Scene(*sub_faces(raw, uf, side_face[s])) for s in SIDES}
    C.S_hum_disp = {s: HN.Scene(*sub_faces(uv, uf, side_face[s])) for s in SIDES}
    C.S_disp = HN.Scene(*HN.concat([C.ax, C.ca, C.up]))
    tm = lambda VF: trimesh.Trimesh(VF[0], VF[1], process=False)  # noqa: E731
    C.solid_disp = R.Solid([tm(C.ax), tm(C.ca), tm(C.up)])
    C.solid_raw = R.Solid([tm(C.ax), tm(C.ca), tm(C.up_raw)])
    C.solid_axial = R.Solid([tm(C.ax), tm(C.ca)])
    return C


def verify_pivot(C):
    """build_fma_3d_atlas.abduct_arm_vertices의 어깨관절 회전을 표시 skeleton_upper로 확인: BP3D 위팔뼈 → 표시 정점 거리,
    ICP(Kabsch)로 되찾은 회전축·각, 위팔뼈머리 구 중심과 회전 중심(SMPL-X 어깨관절) 차이."""
    idx = M._bp3d_index()
    names = {e["name"]: k for k, e in idx.items()}
    uv, uf = C.up
    out = {}
    for s in SIDES:
        mm, _ = M.load_mesh(int(names[f"{SIDE_NAME[s]} humerus"]))
        P0 = np.asarray(mm.vertices, float)
        piv = C.pivot[s]
        P1 = B.rot_about_y(P0, piv, SGN[s] * B.ABDUCT_DEG)
        sel = uv[:, 0] < 0 if s == "R" else uv[:, 0] >= 0
        tr = cKDTree(uv[sel])
        d1, j = tr.query(P1)
        d0, _ = tr.query(P0)
        Q = uv[sel][j]
        for _ in range(4):
            m0, m1 = P0.mean(0), Q.mean(0)
            U, _, Vt = np.linalg.svd((P0 - m0).T @ (Q - m1))
            Rm = Vt.T @ U.T
            if np.linalg.det(Rm) < 0:
                Vt[-1] *= -1
                Rm = Vt.T @ U.T
            Q = uv[sel][tr.query((P0 - m0) @ Rm.T + m1)[1]]
        rv = SciRot.from_matrix(Rm).as_rotvec()
        z = P0[:, 2]
        H = P0[z > np.percentile(z, 93)]
        c = np.linalg.lstsq(np.c_[2 * H, np.ones(len(H))], (H ** 2).sum(1), rcond=None)[0]
        cen = c[:3]
        rr = float(np.sqrt(c[3] + cen @ cen))
        th = np.radians(SGN[s] * B.ABDUCT_DEG)
        out[s] = dict(pivot_bp3d_mm=np.round(piv, 2).tolist(), rotation=f"BP3D Y축 {SGN[s] * B.ABDUCT_DEG:+.0f}° (B.rot_about_y)",
                      matrix=np.round([[np.cos(th), 0, np.sin(th)], [0, 1, 0], [-np.sin(th), 0, np.cos(th)]], 5).tolist(),
                      icp_rotvec_deg=np.round(np.degrees(rv), 3).tolist(), icp_angle_deg=round(float(np.degrees(np.linalg.norm(rv))), 3),
                      icp_axis=np.round(rv / max(np.linalg.norm(rv), 1e-12), 4).tolist(),
                      posed_bp3d_to_display_mm=stats(d1), unposed_bp3d_to_display_mm=stats(d0),
                      humeral_head_center=np.round(cen, 2).tolist(), humeral_head_radius_mm=round(rr, 2),
                      pivot_minus_head_center_mm=np.round(piv - cen, 2).tolist(), pivot_offset_mm=round(float(np.linalg.norm(piv - cen)), 2))
    return out


# ───────────────────────── 2. BP3D 요소 ─────────────────────────
def dec_el(fj):
    ratio, mn, mx = DEC
    CACHE.mkdir(parents=True, exist_ok=True)
    cp = CACHE / f"el_{fj}_{ratio}_{mn}_{mx}_t{TAUBIN}.npz"
    if cp.exists():
        z = np.load(cp)
        return z["v"].astype(float), z["f"].astype(np.int64), int(z["raw"]), int(z["drop"])
    tm, raw, drop = HN.load_el(fj)
    nf = len(tm.faces)
    target = nf if nf <= mn else int(np.clip(ratio * nf, mn, mx))
    v, f = B.smooth_decimate_bone(tm, target, taubin_iter=TAUBIN)
    np.savez_compressed(cp, v=v, f=f, raw=raw, drop=drop)
    return np.asarray(v, float), np.asarray(f, np.int64), raw, drop


def bp3d_concepts():
    """isa_element_parts.txt: 요소 → [(FMA, 이름)] (명세 기록용)."""
    out = {}
    for line in open(M.BP3D_DIR / "isa_element_parts.txt", encoding="utf-8"):
        a = line.rstrip("\n").split("\t")
        if len(a) == 3 and a[0].startswith("FMA"):
            out.setdefault(a[2], []).append([a[0], a[1]])
    return out


def gauss_smooth(V, w, sigma):
    T = cKDTree(V)
    D = T.sparse_distance_matrix(T, 3.0 * sigma, output_type="coo_matrix")
    off = D.row != D.col
    r, c, d = D.row[off], D.col[off], D.data[off]
    k = np.exp(-(d ** 2) / (2.0 * sigma ** 2))
    num = w + np.bincount(r, weights=k * w[c], minlength=len(V))
    den = 1.0 + np.bincount(r, weights=k, minlength=len(V))
    return num / den


def fiber_coord(V0, dA, dB):
    """근섬유 좌표 t = d_O / (d_O + d_I): d_O = 기시 접촉 정점(축성 뼈 ≤ 2.5 mm) 집합까지 거리,
    d_I = 정지 접촉 정점(위팔뼈 ≤ 3 mm 이면서 기시에서 가장 먼 30% 안) 집합까지 거리."""
    O = dA <= 2.5
    if O.sum() < 5:
        O = dA <= np.percentile(dA, 5)
    dO = cKDTree(V0[O]).query(V0)[0]
    I = (dB <= 3.0) & (dO >= 0.7 * dO.max())
    if I.sum() < 3:
        I = dO >= 0.9 * dO.max()
    dI = cKDTree(V0[I]).query(V0)[0]
    return dO / (dO + dI + 1e-9), int(O.sum()), int(I.sum())


def articulate(C, V0, F, s, kind):
    """위팔뼈 정지 근육: 기시→정지 가중치 w ∈ [0,1] (3D 가우시안 + 메쉬 Taubin 4회) → R(w·±28°) 어깨관절 중심 Y축
    정점별 직교 회전 → 회전 때문에 새로 표시 뼈 안에 든 정점만 최근접 뼈면 + 0.6 mm."""
    dA = C.S_axial.dist(V0)
    dB = C.S_hum_raw[s].dist(V0)
    if kind == "fiber":
        t, nO, nI = fiber_coord(V0, dA, dB)
        w0 = smoothstep(t)
    else:
        w0 = smoothstep((dA - dB) / (2.0 * BLEND_H) + 0.5)
        nO, nI = int(np.sum(dA <= 2.5)), int(np.sum(dB <= 3.0))
    w = gauss_smooth(V0, w0, W_SIGMA)
    # Taubin 4회를 회전 가중치(= 정점별 회전각 w·θ) 장에 적용: 균일 라플라시안은 회전 변위장에 대해 0이 아니라(불균일 메쉬)
    # 위치·변위에 바로 적용하면 얇은 힘줄이 접힌다(큰가슴근 복장갈비부 자기교차 0 → 11). 각도장을 고르면 w가 일정한 곳은
    # 정확히 강체로 남고, 기시→정지 전이 구간만 매끄러워진다.
    w = taubin(np.c_[w, np.zeros((len(w), 2))], F)[:, 0]
    cI = smoothstep((2.5 - dB) / 2.5) * smoothstep((dA - dB - 6.0) / 6.0)
    cO = smoothstep((2.5 - dA) / 2.5) * smoothstep((dB - dA - 6.0) / 6.0)
    w = np.clip(w + (1.0 - w) * cI - w * cO, 0.0, 1.0)
    Vt = B._rot_y_weighted(V0, C.pivot[s], SGN[s] * B.ABDUCT_DEG * w)
    in_raw = C.solid_raw.inside(V0)
    in_now = C.solid_disp.inside(Vt)
    new_in = in_now & ~in_raw
    V1 = Vt.copy()
    if new_in.any():
        cp, _, _ = C.S_disp.closest(V1[new_in])
        V1[new_in] = cp + unit(cp - V1[new_in]) * CLEAR
    return V1, dict(w=w, dA=dA, dB=dB, in_raw=in_raw, in_art=in_now, pushed=int(new_in.sum()), kind=kind,
                    origin_contact_verts=nO, insertion_contact_verts=nI)


def build_bp3d(C, concepts):
    parts = []
    for P in PARTS:
        if P["mode"] == "proxy":
            continue
        for s in SIDES:
            meshes, raw, drop = [], 0, 0
            for fj in P["elements"][s]:
                v, f, r_, d_ = dec_el(fj)
                meshes.append((v, f))
                raw += r_
                drop += d_
            V0, F = HN.concat(meshes)
            rec = dict(P, side=s, src=SRC_BP3D, F=F, V0=V0, raw_faces=raw, dropped_noise_faces=drop, elements_side=P["elements"][s])
            if P["mode"] == "humeral":
                V1, info = articulate(C, V0, F, s, P["weight"])
                rec.update(V=V1, art=info, articulation=ART_HUM)
            else:
                rec.update(V=V0.copy(), art=None, articulation=ART_AXIAL)
            parts.append(rec)
        log(f"[bp3d] {P['pid']:28s} {P['mode']:7s} {P['weight'] or '':5s} R {len(parts[-2]['F']):5d}면 / L {len(parts[-1]['F']):5d}면")
    return parts


# ───────────────────────── 3. 선형 근섬유 가닥·넓은등근 판 ─────────────────────────
def linear_strands(C):
    L = C.L["muscle_shoulder_linear"]
    v, f = R.dec(L)
    vb = R.view2bp(v)
    out = {}
    for p in L["parts"]:
        ff = f[p["f0"]:p["f1"]]
        u = np.unique(ff)
        tubes = R.split_tubes(vb[u], np.searchsorted(u, ff))
        out.setdefault((p["id"], p["head"], p["side"]), []).extend([t["spine"] for t in tubes])
    return out


def build_latissimus(C, strands, s):
    sts = strands[("latissimus_dorsi", "upper", s)]
    spin = sorted([st for st in sts if abs(st[0, 0]) < 30.0], key=lambda st: -st[0, 2])   # T7 → T10 (위 → 아래)
    other = [st for st in sts if abs(st[0, 0]) >= 30.0]                                  # 어깨뼈 아래각 가닥(판에 넣지 않음)
    # 1) 가운데면: 가닥 4개(호길이 61점)를 가로 방향으로 선형 보간 + 안쪽 격자 평활.
    #    넓은등근은 꼬여(T7 섬유가 가장 아래, T10 섬유가 가장 위에 정지) 가로 순서가 정지 쪽에서 뒤집히므로
    #    판(slab) 위·아래면은 스스로 교차한다 → 가운데면 표본 구(두께/2)의 합집합 SDF를 마칭 큐브로 뽑는다.
    nv, nu = 121, 49
    rs = np.array([resample(st, nv) for st in spin])
    us = np.linspace(0.0, 1.0, len(rs))
    uu = np.linspace(0.0, 1.0, nu)
    G = np.stack([np.stack([np.interp(uu, us, rs[:, j, k]) for k in range(3)], -1) for j in range(nv)], 1)  # (nu, nv, 3)
    inner = np.zeros(G.shape[:2], bool)
    inner[:, 1:-1] = True
    G = HN.smooth_grid(G, False, it=3, mask=inner)
    # 바깥 방향: 흉곽 축(x=0, y=−100)에서 나가는 방향을 섬유 접선에 수직으로 (가로 미분이 꼬임에서 0이 되므로 쓰지 않음)
    T = unit(np.gradient(G, axis=1))
    rad = G - np.stack([np.zeros(G.shape[:2]), np.full(G.shape[:2], -100.0), G[..., 2]], -1)
    N = unit(rad - np.einsum("ijk,ijk->ij", rad, T)[..., None] * T)
    t = np.linspace(0.0, 1.0, nv)[None, :].repeat(nu, 0)
    th = 1.6 + 3.4 * np.sin(np.pi * t) ** 0.7
    th = np.where(t > 0.85, 1.6 + (th - 1.6) * smoothstep((1.0 - t) / 0.15), th)
    MID = G + N * (th / 2.0 - np.minimum(th / 2.0, 1.2))[..., None]      # 안쪽면 = 가닥 중심 − 1.2 mm (가닥은 뼈 + r + 0.8 mm 이격)
    # 골 이격(격자 단위 + 평활, 축성 뼈만 — 위팔뼈 정지부는 부착): 가닥 사이 보간면이 볼록한 흉곽·어깨뼈 아래각을 지나므로
    # 안쪽면 점에서 N 방향 광선으로 판 두께 안의 뼈를 찾아 (a) 안쪽면이 뼈 안이면 출구 + 0.6 mm, (b) 얇은 뼈판(< 15 mm,
    # 어깨뼈 아래각·가쪽모서리)이 판 두께 안에 있으면 그 바깥면 + 0.6 mm(넓은등근은 아래각을 얕게 덮음), (c) 뼈면과 0.6 mm
    # 미만이면 0.8 mm까지 바깥(N)으로 밀고 격자를 한 번 고른다. 기시(t < 0.05)·정지(t > 0.92) 끝은 부착부라 제외.
    from scipy.ndimage import gaussian_filter, maximum_filter
    free = ((t > 0.05) & (t < 0.92)).ravel()
    moved = 0
    for _ in range(24):
        P_in = (MID - N * (th / 2.0)[..., None]).reshape(-1, 3)
        D, Lt = N.reshape(-1, 3), th.reshape(-1)
        dd = C.S_axial.dist(P_in)
        ci = np.nonzero(free & (dd < Lt + CLEAR + 2.0))[0]
        if not len(ci):
            break
        ins = C.solid_axial.inside(P_in[ci])
        H = C.S_axial.hits(P_in[ci], D[ci], float(Lt.max() + 25.0))
        need = np.zeros(len(P_in))
        for k, i in enumerate(ci):
            h = H[k]
            if ins[k]:
                need[i] = (h[0] + CLEAR) if len(h) else 0.0
            elif len(h) >= 2 and h[0] < Lt[i] + CLEAR and h[1] - h[0] < 15.0:
                need[i] = h[1] + CLEAR
            elif dd[i] < CLEAR:
                need[i] = CLEAR + 0.2 - dd[i]
        need = np.minimum(need, 12.0)
        if not (need > 1e-3).any():
            break
        moved += int((need > 1e-3).sum())
        ng = need.reshape(MID.shape[:2])
        ng = np.maximum(ng, gaussian_filter(maximum_filter(ng, size=5, mode="nearest"), 1.5, mode="nearest"))   # 이웃이 함께 들리는 매끄러운 들림
        ng = np.where(free.reshape(ng.shape), ng, ng * 0.0)
        MID = MID + N * ng[..., None]
        MID = HN.smooth_grid(MID, False, it=1, mask=inner)
    # 2) 조밀 표본(간격 ≤ 0.5 mm) → 좁은 띠 SDF → 마칭 큐브(0.6 mm)
    seg_v = np.linalg.norm(np.diff(MID, axis=1), axis=2).max()
    seg_u = np.linalg.norm(np.diff(MID, axis=0), axis=2).max()
    fu, fv = int(np.ceil(seg_u / 0.5)), int(np.ceil(seg_v / 0.5))
    ui = np.linspace(0, nu - 1, (nu - 1) * fu + 1)
    vi = np.linspace(0, nv - 1, (nv - 1) * fv + 1)
    from scipy.ndimage import binary_dilation, map_coordinates
    UU, VV = np.meshgrid(ui, vi, indexing="ij")
    Sm = np.stack([map_coordinates(MID[..., k], [UU.ravel(), VV.ravel()], order=1) for k in range(3)], -1)
    Nm = unit(np.stack([map_coordinates(N[..., k], [UU.ravel(), VV.ravel()], order=1) for k in range(3)], -1))
    Rm = map_coordinates(th / 2.0, [UU.ravel(), VV.ravel()], order=1)
    h = 0.6
    lo = Sm.min(0) - 4.0
    dims = np.ceil((Sm.max(0) + 4.0 - lo) / h).astype(int) + 1
    occ = np.zeros(dims, bool)
    ij = np.clip(np.round((Sm - lo) / h).astype(int), 0, dims - 1)
    occ[ij[:, 0], ij[:, 1], ij[:, 2]] = True
    band = binary_dilation(occ, iterations=int(np.ceil((Rm.max() + 1.5) / h)))
    bi = np.argwhere(band)
    d, k = cKDTree(Sm).query(lo + bi * h, k=8)
    sdf = np.full(dims, float(Rm.max() + 1.5), np.float32)
    sdf[bi[:, 0], bi[:, 1], bi[:, 2]] = np.min(d - Rm[k], axis=1)
    from skimage.measure import marching_cubes
    mv, mf, _, _ = marching_cubes(sdf, level=0.0, spacing=(h, h, h))
    tm = trimesh.Trimesh(mv + lo, mf, process=False)
    comps = tm.split(only_watertight=False)
    tm = max(comps, key=lambda c: len(c.faces))
    V, F = B.smooth_decimate_bone(tm, 2400, taubin_iter=TAUBIN)
    V, F = np.asarray(V, float), np.asarray(F, np.int64)
    if trimesh.Trimesh(V, F, process=False).volume < 0:
        F = F[:, ::-1].copy()
    ins = C.solid_disp.inside(V)       # 사후 밀어내기는 하지 않음(얇은 판이 접힘) — 측정만
    V1 = V
    return V1, F, dict(strands_used=len(spin), strands_skipped_inferior_angle=len(other), loft_grid=[nu, nv],
                       samples=int(len(Sm)), grid_clearance_moves=moved, sdf_voxel_mm=h, marching_cubes_faces=int(len(mf)), components=len(comps),
                       thickness_mm=[1.6, 5.0], in_bone_verts=int(ins.sum()), verts=int(len(V1)), faces=int(len(F)),
                       watertight=bool(trimesh.Trimesh(V1, F, process=False).is_watertight))


def build_proxy(C, strands):
    out = []
    P = next(p for p in PARTS if p["mode"] == "proxy")
    for s in SIDES:
        V, F, info = build_latissimus(C, strands, s)
        out.append(dict(P, side=s, src=SRC_PROXY, V0=V.copy(), V=V, F=F, raw_faces=0, dropped_noise_faces=0, elements_side=[],
                        art=None, articulation=ART_PROXY, proxy_info=info))
    log(f"[proxy] 넓은등근 판 R {len(out[0]['F'])}면 / L {len(out[1]['F'])}면 (BP3D 4.0 요소 없음)")
    return out


# ───────────────────────── 4. 측정 ─────────────────────────
def measure(C, parts, strands):
    rows = []
    for p in parts:
        V0, V, F, s = p["V0"], p["V"], p["F"], p["side"]
        r = dict(pid=p["pid"], ko=p["ko"], side=s, layer=p["layer"], mode=p["mode"], src=p["src"], elements=p["elements_side"],
                 verts=int(len(V)), faces=int(len(F)), raw_faces=p["raw_faces"], dropped_noise_faces=p["dropped_noise_faces"])
        in_final = C.solid_disp.inside(V)
        in_naive = C.solid_disp.inside(V0)
        in_base = in_final if p["mode"] == "proxy" else C.solid_raw.inside(V0)   # 넓은등근 판은 처음부터 표시 자세
        r["bone_interior_pct"] = dict(baseline_bp3d_raw_pose=round(100 * in_base.mean(), 2),
                                      naive_unarticulated_vs_display=round(100 * in_naive.mean(), 2),
                                      final_vs_display=round(100 * in_final.mean(), 2))
        n0, n1 = face_normals(V0, F), face_normals(V, F)
        a1 = np.linalg.norm(n1, axis=1)
        r["self_intersect_pairs"] = dict(before=self_intersections(V0, F), after=self_intersections(V, F))
        r["degenerate_faces"] = int(np.sum(a1 < 1e-9))
        if p["art"] is not None:
            A = p["art"]
            w = A["w"]
            ang = np.radians(SGN[s] * B.ABDUCT_DEG * w[F].mean(1))
            c, sn = np.cos(ang), np.sin(ang)
            n0r = np.column_stack([c * n0[:, 0] + sn * n0[:, 2], n0[:, 1], -sn * n0[:, 0] + c * n0[:, 2]])
            disp = np.linalg.norm(V - V0, axis=1)
            ins = (w >= 0.98) & (A["dB"] <= 3.0)
            org = (w <= 0.02) & (A["dA"] <= 3.0)
            e = np.vstack([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
            strain = np.linalg.norm(V[e[:, 0]] - V[e[:, 1]], axis=1) / np.maximum(np.linalg.norm(V0[e[:, 0]] - V0[e[:, 1]], axis=1), 1e-6)
            vol0 = trimesh.Trimesh(V0, F, process=False).volume
            vol1 = trimesh.Trimesh(V, F, process=False).volume
            r["articulation"] = dict(
                weight=A["kind"], origin_contact_verts=A["origin_contact_verts"], insertion_contact_verts=A["insertion_contact_verts"],
                w_frac=dict(origin_w_lt_0_05=round(float(np.mean(w < 0.05)), 3), blend=round(float(np.mean((w >= 0.05) & (w <= 0.95))), 3),
                            insertion_w_gt_0_95=round(float(np.mean(w > 0.95)), 3)),
                insertion_verts=int(ins.sum()),
                insertion_to_display_humerus_mm=dict(articulated=stats(C.S_hum_disp[s].dist(V[ins])) if ins.any() else None,
                                                     naive_unarticulated=stats(C.S_hum_disp[s].dist(V0[ins])) if ins.any() else None,
                                                     bp3d_raw_to_raw_humerus=stats(A["dB"][ins]) if ins.any() else None),
                origin_verts=int(org.sum()), origin_displacement_mm=stats(disp[org]), max_displacement_mm=round(float(disp.max()), 2),
                pushed_new_bone_penetration=A["pushed"], bone_interior_after_rotation_before_push_pct=round(100 * A["in_art"].mean(), 2),
                inverted_faces=int(np.sum(np.einsum("ij,ij->i", n0r, n1) < 0)),
                edge_strain=dict(p01=round(float(np.percentile(strain, 1)), 3), p50=round(float(np.median(strain)), 3),
                                 p99=round(float(np.percentile(strain, 99)), 3), max=round(float(strain.max()), 3)),
                volume_ratio=round(float(vol1 / vol0), 4) if abs(vol0) > 1e-6 else None)
        else:
            r["articulation"] = None
        # 선형 근섬유 가닥 대응: 가닥 중심선 안쪽 11점이 메쉬 안 또는 표면 3 mm 이내
        sts = [st for key in p["linear"] for st in strands.get((key[0], key[1], s), [])]
        if sts:
            Pq = np.vstack([st[1:-1] for st in sts])
            res = {}
            for nm, VV in (("naive_unarticulated", V0), ("final", V)):
                inside = R.winding_number(Pq, VV, F) > 0.5
                d = HN.Scene(VV, F).dist(Pq)
                res[nm] = dict(enveloped_3mm_pct=round(100 * float(np.mean(inside | (d <= 3.0))), 1), inside_pct=round(100 * float(inside.mean()), 1),
                               dist_outside_mm=stats(np.where(inside, 0.0, d)))
            r["linear_correspondence"] = dict(strands=len(sts), points=int(len(Pq)), **res)
        else:
            r["linear_correspondence"] = None
        rows.append(r)
    return rows


def summarize(rows):
    def agg(sel):
        rr = [r for r in rows if sel(r)]
        if not rr:
            return None
        v = sum(r["verts"] for r in rr)
        out = dict(parts=len(rr), verts=v, faces=sum(r["faces"] for r in rr),
                   bone_interior_pct={k: round(sum(r["bone_interior_pct"][k] * r["verts"] for r in rr) / v, 3)
                                      for k in ("baseline_bp3d_raw_pose", "naive_unarticulated_vs_display", "final_vs_display")},
                   self_intersect_pairs_before=sum(r["self_intersect_pairs"]["before"] for r in rr),
                   self_intersect_pairs_after=sum(r["self_intersect_pairs"]["after"] for r in rr),
                   degenerate_faces=sum(r["degenerate_faces"] for r in rr))
        lc = [r["linear_correspondence"] for r in rr if r["linear_correspondence"]]
        if lc:
            npnt = sum(x["points"] for x in lc)
            out["linear_strands"] = sum(x["strands"] for x in lc)
            for nm in ("naive_unarticulated", "final"):
                out[f"linear_enveloped_3mm_pct_{nm}"] = round(sum(x[nm]["enveloped_3mm_pct"] * x["points"] for x in lc) / npnt, 2)
                out[f"linear_inside_pct_{nm}"] = round(sum(x[nm]["inside_pct"] * x["points"] for x in lc) / npnt, 2)
        arts = [r["articulation"] for r in rr if r["articulation"]]
        if arts:
            out["inverted_faces"] = sum(a["inverted_faces"] for a in arts)
            out["pushed_new_bone_penetration"] = sum(a["pushed_new_bone_penetration"] for a in arts)
            ins = [a["insertion_to_display_humerus_mm"] for a in arts if a["insertion_verts"]]
            out["insertion_parts"] = len(ins)
            out["insertion_to_display_humerus_p50_mm"] = {k: round(float(np.median([x[k]["p50"] for x in ins])), 2)
                                                          for k in ("articulated", "naive_unarticulated", "bp3d_raw_to_raw_humerus")}
            out["insertion_to_display_humerus_max_mm"] = {k: round(float(max(x[k]["max"] for x in ins)), 2)
                                                          for k in ("articulated", "naive_unarticulated", "bp3d_raw_to_raw_humerus")}
            out["origin_displacement_max_mm"] = round(float(max(a["origin_displacement_mm"]["max"] for a in arts if a["origin_displacement_mm"])), 2)
            out["volume_ratio_min_max"] = [min(a["volume_ratio"] for a in arts), max(a["volume_ratio"] for a in arts)]
            out["edge_strain_p99_max"] = max(a["edge_strain"]["p99"] for a in arts)
            out["edge_strain_max"] = max(a["edge_strain"]["max"] for a in arts)
        return out
    return dict(all=agg(lambda r: True), humeral=agg(lambda r: r["mode"] == "humeral"), axial=agg(lambda r: r["mode"] == "axial"),
                proxy=agg(lambda r: r["mode"] == "proxy"), **{lid: agg(lambda r, lid=lid: r["layer"] == lid) for lid in NEW_IDS})


# ───────────────────────── 5. muscle_trunk·muscle_upper 정리 ─────────────────────────
def moved_sets():
    idx = M._bp3d_index()
    new_els = {e for p in PARTS for es in p["elements"].values() for e in es}
    up = sorted(new_els & set(idx["9621"]["isa"]))
    tr = sorted(new_els & set(idx["22594"]["isa"]))
    return up, tr, sorted(new_els - set(up) - set(tr))


def rebuild_trunk(C, moved_trunk):
    """HN.rebuild_trunk와 같은 방법(요소 목록 순서·B.decimate_trimesh 7.5 mm)에 위뒤톱니근만 더 뺀다."""
    idx = M._bp3d_index()

    def paths(excl):
        out = []
        for g in ("9619", "9620", "19086", "22594"):
            d, es = HN.els_of(idx, g)
            out += [d / f"{e}.obj" for e in es if not (g == "22594" and (e in HN.MOVED_22594 or e in excl))]
        return out

    def build(excl):
        ms = [trimesh.load(str(p), force="mesh", process=False) for p in paths(excl)]
        v, f = B.decimate_trimesh(trimesh.util.concatenate(ms), 7.5)
        return np.asarray(v, float), np.asarray(f, np.int64), len(ms)

    v0, f0, n0 = build(set())
    cur_v, cur_f = R.dec(C.trunk_base)
    same = bool(np.array_equal(R.bp2view(v0).astype("<f4").astype(float), cur_v) and np.array_equal(f0, cur_f))
    v1, f1, n1 = build(set(moved_trunk))
    k0 = {tuple(x) for x in np.round(v0, 4)}
    kept = np.array([tuple(x) in k0 for x in np.round(v1, 4)])
    # 확인: 다시 만든 정점 중 남은 요소 원본 정점보다 옮긴 요소(FJ1542/M) 원본 정점에 2 mm 넘게 더 가까운 것(= 옮긴 요소에서 온 정점)
    kept_pts = np.vstack([np.asarray(m_.vertices) for m_ in (trimesh.load(str(p_), force="mesh", process=False) for p_ in paths(set(moved_trunk)))])
    d22594, _ = HN.els_of(idx, "22594")
    mov_pts = np.vstack([np.asarray(trimesh.load(str(d22594 / f"{e}.obj"), force="mesh", process=False).vertices) for e in moved_trunk])
    dk = cKDTree(kept_pts).query(v1)[0]
    dm = cKDTree(mov_pts).query(v1)[0]
    mv = (dm <= 6.0) & (dk > dm + 2.0)
    info = dict(method="HN.rebuild_trunk 방식(9619·9620·19086 + 22594 − 목 요소 32개 − 옮긴 요소, B.decimate_trimesh 7.5 mm)",
                current_layer_reproduced_by_same_method=same, elements_before=n0, elements_after=n1, removed_elements=moved_trunk,
                faces_before=int(len(cur_f)), faces_after=int(len(f1)), verts_before=int(len(cur_v)), verts_after=int(len(v1)),
                verts_unchanged_pct=round(100 * float(kept.mean()), 2),
                verts_from_moved_elements=int(mv.sum()), faces_with_2plus_moved_verts=int((mv[f1].sum(1) >= 2).sum()),
                nearest_remaining_raw_vertex_mm=stats(dk))
    log(f"[trunk] 현재 레이어 재현 {same}; 요소 {n0} → {n1}, 면 {len(cur_f):,} → {len(f1):,} (Δ {len(f1) - len(cur_f):+,}), "
        f"정점 불변 {info['verts_unchanged_pct']}%, 옮긴 요소 정점 {info['verts_from_moved_elements']}")
    return v1, f1, info


def trim_upper(C, moved_upper):
    """HN.trim_upper와 같은 방법(최근접 라벨 ≤ 6 mm, 꼭짓점 ≥ 2인 면 제거). 표시 muscle_upper는 벌림 자세라 요소 정점에
    원래 빌드와 같은 abduct_arm_vertices(smooth_trunk=True, bone_trees)를 적용해 라벨을 붙인다."""
    v, f = R.dec(C.upper_base)
    vb = R.view2bp(v)
    d9621, e9621 = HN.els_of(M._bp3d_index(), "9621")
    pts, lab = [], []
    for e in e9621:
        P = np.asarray(trimesh.load(str(d9621 / f"{e}.obj"), force="mesh", process=False).vertices, float)
        pts.append(P)
        lab.append(np.full(len(P), e, dtype=object))
    P, lab = np.vstack(pts), np.concatenate(lab)
    Pp = B.abduct_arm_vertices(P, C.bpj, B.ABDUCT_DEG, smooth_trunk=True, bone_trees=B.build_bone_region_trees())
    dist, i = cKDTree(Pp).query(vb)
    mv = np.isin(lab[i], list(moved_upper)) & (dist <= 6.0)
    drop = mv[f].sum(1) >= 2
    keep = ~drop
    # 제거 뒤 20면 미만이고 옮긴 요소 라벨 정점을 가진 조각(고아) 제거
    fk = f[keep]
    fc, size = components(fk, len(v))
    has_mv = np.bincount(fc, weights=mv[fk].any(1).astype(float), minlength=len(size)) > 0
    orphan = (size[fc] < 20) & has_mv[fc]
    keep[np.nonzero(keep)[0][orphan]] = False
    _, size_before = components(f, len(v))
    u, inv = np.unique(f[keep].ravel(), return_inverse=True)
    v2, f2, mv2 = v[u], inv.reshape(-1, 3), mv[u]
    fc2, size2 = components(f2, len(v2))
    hm2 = np.bincount(fc2, weights=mv2[f2].any(1).astype(float), minlength=len(size2)) > 0
    info = dict(method="표시 정점 ← 9621 요소 최근접 라벨(요소 정점에 abduct_arm_vertices(smooth_trunk=True) 자세, ≤ 6 mm), "
                       "옮긴 요소 꼭짓점 ≥ 2인 면 제거 + 20면 미만 고아 조각 제거, 나머지 정점 좌표 불변",
                label_match_mm=stats(dist), removed_elements=moved_upper,
                moved_label_verts_by_element=dict(sorted(collections.Counter(lab[i][mv].tolist()).items())),
                faces_before=int(len(f)), faces_after=int(len(f2)), removed_faces=int(len(f) - len(f2)),
                removed_by_label=int(drop.sum()), removed_orphan_fragments=int(orphan.sum()),
                verts_before=int(len(v)), verts_after=int(len(v2)),
                remaining_faces_with_2plus_moved_label=int((mv2[f2].sum(1) >= 2).sum()),
                remaining_boundary_faces_with_1_moved_label=int((mv2[f2].sum(1) == 1).sum()),
                remaining_small_fragments_with_moved_label=int(np.sum((size2 > 0) & (size2 < 20) & hm2)),
                small_fragments_lt20_before=int(np.sum((size_before > 0) & (size_before < 20))),
                small_fragments_lt20_after=int(np.sum((size2 > 0) & (size2 < 20))))
    log(f"[upper] 면 {len(f):,} → {len(f2):,} (라벨 {drop.sum():,} + 고아 {orphan.sum()}), 정점 {len(v):,} → {len(v2):,}, "
        f"라벨 일치 p50 {info['label_match_mm']['p50']} mm")
    # edited_layer and overlap_old both take BP3D coordinates.
    return vb[u], f2, info


def overlap_old(layers, new_V):
    tree = cKDTree(new_V)
    return {k: int(np.isfinite(tree.query(V[F].mean(1), distance_upper_bound=2.0)[0]).sum()) for k, (V, F) in layers.items()}


# ───────────────────────── 6. 엑셀·목 확인 ─────────────────────────
def _nk(s):
    return "".join(str(s or "").split())


def excel_mapping():
    import openpyxl  # pandas는 이 PC 정책에 막히므로 openpyxl
    ws = openpyxl.load_workbook(XLSX, read_only=True, data_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [str(h).strip() if h is not None else "" for h in next(it)]
    ik, ie = head.index("한글용어"), head.index("영문용어")
    cnt = {}
    for r in it:
        if r is None or all(x is None for x in r):
            continue
        key = (None if r[ik] is None else str(r[ik]).strip(), None if r[ie] is None else str(r[ie]).strip())
        cnt[key] = cnt.get(key, 0) + 1
    rows = []
    for P in PARTS:
        keys = {_nk(k) for k in P["excel_names"]}
        hits = [dict(ko=k, en=e, count=n) for (k, e), n in cnt.items() if _nk(k) in keys]
        rows.append(dict(pid=P["pid"], ko=P["ko"], excel=bool(hits), rows=int(sum(h["count"] for h in hits)), pairs=hits))
    return rows


def neck_check(C):
    """muscle_neck_linear 24개 근육이 muscle_neck_anterior/posterior에 부피 메쉬가 있는지, muscle_shoulder_linear 갈래별 부피 레이어."""
    vol = {}
    for lid in ("muscle_neck_anterior", "muscle_neck_posterior"):
        for p in C.L[lid]["parts"]:
            vol.setdefault(p["en"].strip().lower(), []).append(dict(layer=lid, side=p["side"], src=p["src"]))
    rows, seen = [], []
    for p in C.L["muscle_neck_linear"]["parts"]:
        if p["id"] in seen:
            continue
        seen.append(p["id"])
        base = p["en"].split(" · ")[0].strip().lower()
        hit = vol.get(base, [])
        rows.append(dict(id=p["id"], ko=p["ko"].split(" · ")[0], en=base, volumetric=bool(hit),
                         layers=sorted({h["layer"] for h in hit}), sides=sorted({h["side"] for h in hit}),
                         src=sorted({("BP3D" if h["src"].startswith(SRC_BP3D) else "절차 생성") for h in hit})))
    np_parts = {p["en"].strip().lower() for p in C.L["muscle_neck_posterior"]["parts"]}
    sh = []
    for key in sorted({(p["id"], p["head"]) for p in C.L["muscle_shoulder_linear"]["parts"]}):
        owner = [f"{P['layer']}: {P['ko']}" for P in PARTS if key in [tuple(x) for x in P["linear"]]]
        if not owner and key == ("trapezius", "descending") and "descending part of trapezius" in np_parts:
            owner = ["muscle_neck_posterior: 등세모근 내림부 (FJ1521/M)"]
        if not owner and key[0] == "levator_scapulae" and "levator scapulae" in np_parts:
            owner = ["muscle_neck_posterior: 어깨올림근 (FJ1532/M)"]
        sh.append(dict(linear=list(key), volumetric=owner))
    return dict(neck_linear_muscles=len(rows), neck_missing_volumetric=[r["ko"] for r in rows if not r["volumetric"]],
                neck_procedural_volumetric=[r["ko"] for r in rows if r["src"] == ["절차 생성"]], neck=rows,
                shoulder_linear_heads=len(sh), shoulder_missing_volumetric=[x["linear"] for x in sh if not x["volumetric"]], shoulder=sh)


# ───────────────────────── 7. 레이어·HTML ─────────────────────────
def _ser(L):
    return json.dumps(L, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def layer_obj(lid, label, color, opacity, parts, excel_ok):
    Vs, Fs, meta, off, fo = [], [], [], 0, 0
    for p in parts:
        Vs.append(p["V"])
        Fs.append(p["F"] + off)
        els = p["elements_side"]
        src = f"{p['src']} ({', '.join(els)}) · {p['articulation']}" if els else p["src"]
        meta.append({"ko": p["ko"], "en": p["en"], "fma": f"FMA:{p['fma']}", "src": src, "excel": bool(excel_ok[p["pid"]]),
                     "side": p["side"], "f0": fo, "f1": fo + len(p["F"]), "id": p["pid"], "elements": els, "articulation": p["mode"]})
        off += len(p["V"])
        fo += len(p["F"])
    V, F = np.vstack(Vs), np.vstack(Fs)
    fmas = []
    for p in parts:
        if f"FMA:{p['fma']}" not in fmas:
            fmas.append(f"FMA:{p['fma']}")
    note = "BodyParts3D 4.0, 위팔뼈 정지 근육 어깨벌림 28° 기시→정지 가중 회전"
    if any(p["mode"] == "proxy" for p in parts):
        note += ", 넓은등근 절차 생성(BP3D 요소 없음)"
    fstr = ", ".join(fmas[:5]) + (f" 외 {len(fmas) - 5}종" if len(fmas) > 5 else "") + f" ({note}, {TODAY})"
    obj = {"id": lid, "group": "muscle", "label": label, "fma": fstr, "color": color, "opacity": opacity, "visible": True,
           "pos": R.b64(R.bp2view(V), "<f4"), "idx": R.b64(F, "<u4"), "parts": meta}
    return obj, V, F


def edited_layer(base, V_bp, F, label=None, fma=None):
    obj = dict(base)          # 키 순서 유지
    obj["pos"] = R.b64(R.bp2view(V_bp), "<f4")
    obj["idx"] = R.b64(F, "<u4")
    if label is not None:
        obj["label"] = label
    if fma is not None:
        obj["fma"] = fma
    return obj


def inject(text, m, data, new_objs, edited):
    """새 레이어 2종을 muscle_neck_posterior 뒤에 넣거나(처음) 같은 자리에서 교체(재실행). muscle_trunk·muscle_upper만 교체.
    나머지 레이어 직렬화 문자열이 원본 payload에 있는 그대로 새 payload에 같은 순서로 있는지 확인."""
    layers = data["layers"]
    orig_payload = text[m.start(2):m.end(2)]
    roundtrip = _ser(data) == orig_payload
    untouched = [L for L in layers if L["id"] not in NEW_IDS + EDITED_IDS]
    base = [edited.get(L["id"], L) for L in layers if L["id"] not in NEW_IDS]
    existing = [k for k, L in enumerate(layers) if L["id"] in NEW_IDS]
    if existing:
        pos, mode = existing[0], "replaced_in_place"
    else:
        pos, mode = [L["id"] for L in base].index(ANCHOR) + 1, "inserted_after_" + ANCHOR
    data2 = dict(data)
    data2["layers"] = base[:pos] + new_objs + base[pos:]
    ids2 = [L["id"] for L in data2["layers"]]
    assert ids2.index(NEW_IDS[0]) == ids2.index(ANCHOR) + 1 and ids2.index(NEW_IDS[1]) + 1 == ids2.index("muscle_neck_linear")
    payload = _ser(data2)
    new_text = text[:m.start(2)] + payload + text[m.end(2):]
    assert new_text[:m.start(2)] == text[:m.start(2)] and new_text.endswith(text[m.end(2):])
    cur = 0
    for L in untouched:
        s_ = _ser(L)
        if roundtrip and s_ not in orig_payload:
            raise RuntimeError(f"원본에 없는 직렬화: {L['id']}")
        j = payload.find(s_, cur)
        if j < 0:
            raise RuntimeError(f"기존 레이어 문자열이 바뀌었습니다: {L['id']}")
        cur = j + len(s_)
    for k in data:
        if k != "layers" and _ser(data[k]) != _ser(data2[k]):
            raise RuntimeError(f"{k} 변경됨")
    return new_text, dict(mode=mode, position=pos, layers_before=len(layers), layers_after=len(data2["layers"]),
                          json_roundtrip_identical=roundtrip, untouched_layers_byte_identical=len(untouched), ids=ids2)


def validate_html(path, backup_path=None):
    t = path.read_text(encoding="utf-8")
    m = re.search(r'(<script id="atlas-data" type="application/json">)(.*?)(</script>)', t, re.S)
    data = json.loads(m.group(2))
    probs, st = [], {}
    for L in data["layers"]:
        v, f = R.dec(L)
        if len(f) and (f.max() >= len(v) or f.min() < 0):
            probs.append(L["id"] + ":idx")
        if not np.all(np.isfinite(v)):
            probs.append(L["id"] + ":nan")
        if L.get("parts"):
            ps = L["parts"]
            if ps[0]["f0"] != 0 or ps[-1]["f1"] != len(f) or any(a["f1"] != b["f0"] for a, b in zip(ps[:-1], ps[1:])) \
                    or any(p["f1"] <= p["f0"] for p in ps):
                probs.append(L["id"] + ":parts")
        if L["id"] in NEW_IDS + EDITED_IDS:
            st[L["id"]] = dict(verts=int(len(v)), faces=int(len(f)), parts=len(L.get("parts", [])), json_bytes=len(_ser(L).encode("utf-8")))
    js = dict(node=None, importmap_json=None)
    for mm in re.finditer(r"<script([^>]*)>(.*?)</script>", t, re.S):
        attrs, body = mm.group(1), mm.group(2)
        if 'type="importmap"' in attrs:
            try:
                json.loads(body)
                js["importmap_json"] = "ok"
            except Exception as e:  # noqa: BLE001
                js["importmap_json"] = f"error: {e}"
        elif 'type="module"' in attrs:
            tmp = Path(tempfile.gettempdir()) / "shf_viewer_check.mjs"
            tmp.write_text(body, encoding="utf-8")
            try:
                r = subprocess.run(["node", "--check", str(tmp)], capture_output=True, text=True, timeout=60)
                js["node"] = "ok" if r.returncode == 0 else ("error: " + (r.stderr or r.stdout)[:400])
            except FileNotFoundError:
                js["node"] = "node 없음"
    out = dict(layers=len(data["layers"]), problems=probs, layer_stats=st, js_syntax=js, size_bytes=path.stat().st_size)
    if backup_path is not None and backup_path.exists():
        bt = backup_path.read_text(encoding="utf-8")
        bm = re.search(r'(<script id="atlas-data" type="application/json">)(.*?)(</script>)', bt, re.S)
        bdata = json.loads(bm.group(2))
        same, diff = 0, []
        for L in bdata["layers"]:
            if L["id"] in NEW_IDS + EDITED_IDS:
                continue
            s_ = _ser(L)
            if s_ in bm.group(2) and s_ in m.group(2):
                same += 1
            else:
                diff.append(L["id"])
        out["vs_backup"] = dict(backup=str(backup_path), untouched_layers_identical=same, changed=diff,
                                template_head_identical=t[:m.start(2)] == bt[:bm.start(2)], template_tail_identical=t[m.end(2):] == bt[bm.end(2):],
                                meta_size_identical=_ser(bdata.get("meta")) == _ser(data.get("meta")) and _ser(bdata.get("size")) == _ser(data.get("size")))
    return out


# ───────────────────────── 8. 그림 ─────────────────────────
MUSCLE_COLORS = {
    "deltoid_clavicular": "#e15759", "deltoid_acromial": "#b03a2e", "deltoid_spinal": "#ff9d9a",
    "subscapularis": "#9c755f", "pec_major_clavicular": "#f28e2b", "pec_major_sternocostal": "#d4862a", "pec_major_abdominal": "#ffbe7d",
    "pec_minor": "#b07aa1", "subclavius": "#76b7b2", "serratus_anterior": "#59a14f", "coracobrachialis": "#edc948",
    "trapezius_transverse": "#4e79a7", "trapezius_ascending": "#a0cbe8", "rhomboid_minor": "#8cd17d", "rhomboid_major": "#499894",
    "supraspinatus": "#d37295", "infraspinatus": "#fabfd2", "teres_minor": "#b6992d", "teres_major": "#f1ce63",
    "serratus_posterior_superior": "#86bcb6", "latissimus_dorsi": "#a89c94",
}


def _mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = "Malgun Gothic"
    plt.rcParams["axes.unicode_minus"] = False
    return matplotlib, plt


def _polys(V, F, box=None):
    P = V[F]
    if box is not None:
        c = P.mean(1)
        P = P[np.all((c >= box[0]) & (c <= box[1]), axis=1)]
    return P


def _draw(ax, groups, view, box, title, lines=(), opaque=True):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    elev, azim = view
    e, a = np.radians(elev), np.radians(azim)
    cam = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    ax.set_proj_type("ortho")
    if opaque:
        gs = [g for g in groups if len(g[0])]
        P = np.vstack([g[0] for g in gs])
        Cc = np.vstack([np.tile(g[1], (len(g[0]), 1)) for g in gs])
        n = unit(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]))
        sh = 0.42 + 0.58 * np.abs(n @ cam)
        ax.add_collection3d(Poly3DCollection(P, facecolors=np.clip(Cc * sh[:, None], 0, 1), edgecolors="none", linewidths=0))
    else:
        ax.computed_zorder = False
        for z, (P, rgb, alpha) in enumerate(groups):
            if not len(P):
                continue
            n = unit(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]))
            sh = 0.45 + 0.55 * np.abs(n @ cam)
            fc = np.c_[np.clip(np.tile(rgb, (len(P), 1)) * sh[:, None], 0, 1), np.full(len(P), alpha)]
            ax.add_collection3d(Poly3DCollection(P, facecolors=fc, edgecolors="none", linewidths=0, zorder=1 + z))
        for pts, col, lw in lines:
            ax.plot(pts[:, 0], pts[:, 1], pts[:, 2], color=col, lw=lw, zorder=1000, solid_capstyle="round")
    lo, hi = np.asarray(box[0], float), np.asarray(box[1], float)
    for i, s in enumerate("xyz"):
        getattr(ax, f"set_{s}lim")(lo[i], hi[i])
    ax.set_box_aspect(tuple(hi - lo), zoom=1.3)
    ax.view_init(elev=elev, azim=azim)
    ax.set_axis_off()
    ax.set_title(title, fontsize=15, pad=0)


def make_figures(C, parts, strands, summ):
    matplotlib, plt = _mpl()
    import matplotlib.lines as mlines
    import matplotlib.patches as mpatches
    rgb = lambda c: np.array(matplotlib.colors.to_rgb(c))  # noqa: E731
    bone_rgb = np.array([0.88, 0.87, 0.83])
    neck = []
    for lid, col in (("muscle_neck_anterior", "#d7a39f"), ("muscle_neck_posterior", "#c58682")):
        v, f = R.dec(C.L[lid])
        neck.append((R.view2bp(v), f, rgb(col)))
    bones = [C.ax, C.up]
    full = (np.array([-265.0, -215.0, 1075.0]), np.array([265.0, 125.0, 1475.0]))

    def boxc(s, r=120.0):
        c = C.pivot[s] + np.array([SGN[s] * 25.0, 0.0, -30.0])
        return (c - r, c + r)

    def groups_opaque(box):
        g = [(_polys(V, F, box), bone_rgb) for V, F in bones]
        g += [(_polys(V, F, box), c) for V, F, c in neck]
        g += [(_polys(p["V"], p["F"], box), rgb(MUSCLE_COLORS[p["pid"]])) for p in parts]
        return g

    present = [P for P in PARTS if any(p["pid"] == P["pid"] for p in parts)]
    # 그림 1: 앞·뒤 + 양쪽 어깨 확대
    fig = plt.figure(figsize=(27, 18))
    panels = [("앞면 (anterior)", (2, -90), full), ("뒷면 (posterior)", (4, 90), full),
              ("오른쪽 어깨 앞가쪽 확대", (8, -140), boxc("R")), ("왼쪽 어깨 앞가쪽 확대", (8, -40), boxc("L")),
              ("오른쪽 어깨 뒤가쪽 확대", (8, 140), boxc("R")), ("왼쪽 어깨 뒤가쪽 확대", (8, 40), boxc("L"))]
    for k, (title, view, box) in enumerate(panels):
        ax = fig.add_subplot(2, 3, k + 1, projection="3d")
        _draw(ax, groups_opaque(box), view, box, title)
        log(f"[fig] 1/{k + 1}")
    hd = [mpatches.Patch(color=MUSCLE_COLORS[P["pid"]], label=P["ko"] + (" (절차 생성)" if P["mode"] == "proxy" else "")) for P in present]
    hd += [mpatches.Patch(color="#d7a39f", label="muscle_neck_anterior"), mpatches.Patch(color="#c58682", label="muscle_neck_posterior"),
           mpatches.Patch(color=bone_rgb, label="표시 골격 (위팔뼈 벌림 28°)")]
    fig.legend(handles=hd, loc="lower center", ncol=8, fontsize=12, frameon=False)
    h = summ["humeral"]
    fig.suptitle("어깨·앞가슴·윗등 BP3D 4.0 부피 근육 (muscle_shoulder_anterior / posterior) + 목 근육 — 표시 골격 위\n"
                 f"위팔뼈 정지 근육 {h['parts']}개: 기시→정지 가중 회전 R(w·28°) · 정지부–표시 위팔뼈 거리 p50 "
                 f"{h['insertion_to_display_humerus_p50_mm']['articulated']} mm (회전 전 {h['insertion_to_display_humerus_p50_mm']['naive_unarticulated']} mm)",
                 fontsize=18)
    fig.subplots_adjust(left=0, right=1, top=0.93, bottom=0.08, wspace=0, hspace=0.05)
    fig.savefig(FIG_AP, dpi=110)
    plt.close(fig)

    # 그림 2: 반투명 부피 메쉬 + 선형 근섬유 가닥 중심선. 반투명 그룹은 깊이 정렬이 안 되므로 패널마다 보이는 쪽 근육만 그린다
    #   앞면 = muscle_shoulder_anterior, 뒷면 = muscle_shoulder_posterior, 옆면 = 그쪽(R/L) 근육 전부.
    fig = plt.figure(figsize=(25, 21))
    full2 = (np.array([-265.0, -215.0, 1100.0]), np.array([265.0, 125.0, 1430.0]))
    boxR = (np.array([-265.0, -215.0, 1100.0]), np.array([-15.0, 125.0, 1430.0]))
    boxL = (np.array([15.0, -215.0, 1100.0]), np.array([265.0, 125.0, 1430.0]))
    panels = [("앞면 — muscle_shoulder_anterior + 가닥", (2, -90), full2, lambda p: p["layer"] == ANT),
              ("뒷면 — muscle_shoulder_posterior + 가닥", (4, 90), full2, lambda p: p["layer"] == POST),
              ("오른쪽 옆면 — 오른쪽 어깨 근육 전부 + 가닥", (2, 180), boxR, lambda p: p["side"] == "R"),
              ("왼쪽 옆면 — 왼쪽 어깨 근육 전부 + 가닥", (2, 0), boxL, lambda p: p["side"] == "L")]
    for k, (title, view, box, sel) in enumerate(panels):
        ax = fig.add_subplot(2, 2, k + 1, projection="3d")
        ps = [p for p in parts if sel(p)]
        lines = [(st, "#5a2300", 1.6) for p in ps for key in p["linear"] for st in strands.get((key[0], key[1], p["side"]), [])]
        bone_P = np.vstack([_polys(V, F, box) for V, F in bones])
        g = [(bone_P, bone_rgb, 0.16)] + [(_polys(p["V"], p["F"], box), rgb(MUSCLE_COLORS[p["pid"]]), 0.30) for p in ps]
        _draw(ax, g, view, box, title, lines=lines, opaque=False)
        log(f"[fig] 2/{k + 1}")
    a = summ["all"]
    hd = [mpatches.Patch(color=MUSCLE_COLORS[P["pid"]], alpha=0.55, label=P["ko"]) for P in present]
    hd.append(mlines.Line2D([], [], color="#5a2300", lw=2.5, label="muscle_shoulder_linear 근섬유 중심선"))
    fig.legend(handles=hd, loc="lower center", ncol=8, fontsize=12, frameon=False)
    fig.suptitle("반투명 BP3D 4.0 어깨 근육(불투명도 0.3) + 선형 근섬유 가닥 중심선(muscle_shoulder_linear)\n"
                 f"가닥 {a['linear_strands']}개 안쪽 점이 부피 메쉬 안 또는 3 mm 이내: 회전 전 {a['linear_enveloped_3mm_pct_naive_unarticulated']}% → "
                 f"최종 {a['linear_enveloped_3mm_pct_final']}% (메쉬 안 {a['linear_inside_pct_naive_unarticulated']}% → {a['linear_inside_pct_final']}%)",
                 fontsize=18)
    fig.subplots_adjust(left=0, right=1, top=0.93, bottom=0.07, wspace=0, hspace=0.04)
    fig.savefig(FIG_OV, dpi=110)
    plt.close(fig)
    return [str(FIG_AP.relative_to(REPO)), str(FIG_OV.relative_to(REPO))]


# ───────────────────────── 9. 주 흐름 ─────────────────────────
def restore_baseline():
    """백업 캐시가 없을 때 BASELINE_COMMIT의 HTML에서 정리 전 muscle_trunk·muscle_upper를 되살려 캐시에 쓴다.
    캐시는 처음 실행한 PC의 %TEMP%에만 생기므로, 다른 PC에서 다시 돌려도 같은 정리 기준·'정리 전' 겹침 값을 쓰게 한다."""
    rel = HTML.relative_to(REPO).as_posix()
    r = subprocess.run(["git", "-C", str(REPO), "show", f"{BASELINE_COMMIT}:{rel}"], capture_output=True)
    if r.returncode != 0:
        log(f"[기준] git show {BASELINE_COMMIT}:{rel} 실패 — {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
        return False
    m = re.search(r'<script id="atlas-data" type="application/json">(.*?)</script>', r.stdout.decode("utf-8"), re.S)
    L = {x["id"]: x for x in json.loads(m.group(1))["layers"]} if m else {}
    if any(i in L for i in NEW_IDS) or not all(k in L for k in EDITED_IDS):
        log(f"[기준] {BASELINE_COMMIT}는 정리 전 판이 아님(새 레이어 있음 또는 {EDITED_IDS} 없음) — 되살리지 않음")
        return False
    BACKUP_HTML.write_bytes(r.stdout)
    BACKUP_LAYERS.write_text(json.dumps({k: L[k] for k in EDITED_IDS}, ensure_ascii=False), encoding="utf-8")
    log(f"[기준] 백업 캐시가 없어 커밋 {BASELINE_COMMIT}의 {EDITED_IDS}로 되살림 → {BACKUP_LAYERS}")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="HTML 미변경(명세·보고서·그림만)")
    ap.add_argument("--no-figs", action="store_true")
    ap.add_argument("--no-latissimus-proxy", action="store_true", help="넓은등근 절차 생성 판을 넣지 않음")
    args = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    size0 = HTML.stat().st_size
    C = load_ctx()
    ids = [L["id"] for L in C.data["layers"]]
    already = any(i in ids for i in NEW_IDS)
    if not already:
        if not args.dry_run:
            shutil.copy2(HTML, BACKUP_HTML)
            BACKUP_LAYERS.write_text(json.dumps({k: C.L[k] for k in EDITED_IDS}, ensure_ascii=False), encoding="utf-8")
            log(f"[백업] {BACKUP_HTML}, {BACKUP_LAYERS}")
        C.trunk_base, C.upper_base, base_src = C.L["muscle_trunk"], C.L["muscle_upper"], "현재 레이어(처음 실행)"
    elif BACKUP_LAYERS.exists() or restore_baseline():
        bk = json.loads(BACKUP_LAYERS.read_text(encoding="utf-8"))
        C.trunk_base, C.upper_base, base_src = bk["muscle_trunk"], bk["muscle_upper"], f"백업 {BACKUP_LAYERS}"
    else:
        C.trunk_base, C.upper_base, base_src = C.L["muscle_trunk"], C.L["muscle_upper"], "현재 레이어(백업 없음, 라벨 제거는 멱등)"
    log(f"[load] 레이어 {len(ids)}개, 새 레이어 있음 {already}, 정리 기준 {base_src}")

    pivot = verify_pivot(C)
    log("[pivot] " + "; ".join(f"{s}: ICP {pivot[s]['icp_angle_deg']}° 축 {pivot[s]['icp_axis']}, 표시 일치 p50 "
                               f"{pivot[s]['posed_bp3d_to_display_mm']['p50']} mm, 머리 중심 차 {pivot[s]['pivot_offset_mm']} mm" for s in SIDES))
    concepts = bp3d_concepts()
    strands = linear_strands(C)
    parts = build_bp3d(C, concepts)
    if not args.no_latissimus_proxy:
        parts += build_proxy(C, strands)
    order = {P["pid"]: k for k, P in enumerate(PARTS)}
    parts.sort(key=lambda p: (order[p["pid"]], SIDES.index(p["side"])))
    rows = measure(C, parts, strands)
    summ = summarize(rows)
    for k in ("humeral", "axial", "proxy"):
        log(f"[측정] {k}: {json.dumps(summ[k], ensure_ascii=False)}")

    moved_upper, moved_trunk, moved_none = moved_sets()
    tv, tf, tinfo = rebuild_trunk(C, moved_trunk)
    uv_bp, uf, uinfo = trim_upper(C, moved_upper)
    newV = np.vstack([p["V"] for p in parts if p["src"] == SRC_BP3D])
    tbv, tbf = R.dec(C.trunk_base)
    ubv, ubf = R.dec(C.upper_base)
    ov = dict(before=overlap_old({"muscle_trunk": (R.view2bp(tbv), tbf), "muscle_upper": (R.view2bp(ubv), ubf)}, newV),
              after=overlap_old({"muscle_trunk": (tv, tf), "muscle_upper": (uv_bp, uf)}, newV),
              note="새 BP3D 근육 정점 2 mm 이내 옛 면 수. 남은 것은 맞닿은 이웃 근육(위팔세갈래근·척주세움근·갈비사이근 등)")
    log(f"[겹침] {ov['before']} → {ov['after']}")
    neck = neck_check(C)
    log(f"[목] 선형 목 근육 {neck['neck_linear_muscles']}개 중 부피 메쉬 없음 {neck['neck_missing_volumetric']}, "
        f"절차 생성 부피 {neck['neck_procedural_volumetric']}; 어깨 선형 갈래 {neck['shoulder_linear_heads']}개 중 부피 없음 {neck['shoulder_missing_volumetric']}")
    excel_rows = excel_mapping()
    excel_ok = {r["pid"]: r["excel"] for r in excel_rows}

    new_objs, layer_stats = [], {}
    for lid, label, color, op in NEW_LAYERS:
        ps = [p for p in parts if p["layer"] == lid]
        obj, V, F = layer_obj(lid, label, color, op, ps, excel_ok)
        new_objs.append(obj)
        layer_stats[lid] = dict(label=label, color=color, opacity=op, parts=len(ps), muscles=len({p["pid"] for p in ps}),
                                bp3d_parts=sum(p["src"] == SRC_BP3D for p in ps), proxy_parts=sum(p["mode"] == "proxy" for p in ps),
                                humeral_articulated_parts=sum(p["mode"] == "humeral" for p in ps),
                                verts=int(len(V)), faces=int(len(F)), nan=int((~np.isfinite(V)).sum()),
                                excel_parts=sum(bool(excel_ok[p["pid"]]) for p in ps))
    log("[레이어] " + "; ".join(f"{k}: 부위 {v['parts']}, 정점 {v['verts']:,}, 면 {v['faces']:,}" for k, v in layer_stats.items()))
    edited = {"muscle_trunk": edited_layer(C.trunk_base, tv, tf, fma="FMA:9619, 9620, 19086, 22594 (목 부분·위뒤톱니근 제외)"),
              "muscle_upper": edited_layer(C.upper_base, uv_bp, uf, label="상지 근육 (위팔·아래팔·손)",
                                           fma="FMA:9621 (어깨올림근 → muscle_neck_posterior, 어깨·가슴 근육 11종 → muscle_shoulder_anterior/posterior)")}

    figs = [] if args.no_figs else make_figures(C, parts, strands, summ)
    if figs:
        log(f"[fig] {figs}")

    spec_parts = [dict(pid=P["pid"], ko=P["ko"], en=P["en"], fma=P["fma"], layer=P["layer"], mode=P["mode"], elements=P["elements"],
                       bp3d_concepts={fj: concepts.get(fj, []) for es in P["elements"].values() for fj in es},
                       excel_names=P["excel_names"], linear_heads=P["linear"], src=SRC_PROXY if P["mode"] == "proxy" else SRC_BP3D,
                       articulation={"humeral": ART_HUM, "axial": ART_AXIAL, "proxy": ART_PROXY}[P["mode"]])
                  for P in PARTS if not (P["mode"] == "proxy" and args.no_latissimus_proxy)]
    specs = dict(
        _meta=dict(generated=TODAY, script="scripts/fma/build_shoulder_fma_muscles.py", excel=str(XLSX.relative_to(REPO)), obj_dir=str(OBJ_DIR),
                   coords="BP3D mm (X +왼쪽, Y +뒤, Z +위); HTML pos = bp2view",
                   decimation=f"요소별 20면 미만 조각 제거 → QEM {int(DEC[0] * 100)}%({DEC[1]}~{DEC[2]}면) + Taubin {TAUBIN}회 (B.smooth_decimate_bone)",
                   articulation=dict(pivot="SMPL-X 어깨관절 중심(smplx_skin.bp3d_joints shoulder) = abduct_arm_vertices 회전 중심",
                                     axis="BP3D Y(앞뒤)축, 오른쪽 +28°, 왼쪽 −28°",
                                     weight=f"w0 = smoothstep((d_A − d_B)/(2·{BLEND_H}) + 0.5) (d_A 축성 뼈·늑연골, d_B 원래 자세 같은 쪽 위팔뼈), "
                                            f"3D 가우시안 σ {W_SIGMA} mm, 기시 접촉(d_A ≤ 2.5 & d_B − d_A ≥ 6) → 0, 정지 접촉(d_B ≤ 2.5 & d_A − d_B ≥ 6) → 1",
                                     rotation="정점별 R(w·θ) 직교 Rodrigues(B._rot_y_weighted) — 고정축 한 관절에서 이중 사원수 혼합(ScLERP)과 같음, 선형 행렬 평균 아님",
                                     post=f"Taubin {TAUBIN}회, 회전으로 새로 표시 뼈 안에 든 정점만 최근접 뼈면 + {CLEAR} mm"),
                   corrections=["어깨세모근 빗장부 = FMA:34677 (요청서의 34679는 가시부)",
                                "큰가슴근 복장갈비부 = FMA:34696 (79978은 'Zone of sternocostal part of pectoralis major')",
                                "큰가슴근 배부 = FMA:34699 (45873은 'Left anterior rectus sheath')",
                                "넓은등근 FMA:13357은 BP3D 4.0 isa/partof 목록·obj 어디에도 없음 → 선형 가닥 로프트 판(절차 생성)"],
                   in_neck_posterior=IN_NECK_POSTERIOR),
        moved_elements=dict(from_muscle_upper_9621=moved_upper, from_muscle_trunk_22594=moved_trunk, not_in_existing_layers=moved_none),
        pivot_verification=pivot, layers={k: dict(label=v["label"], color=v["color"], opacity=v["opacity"]) for k, v in layer_stats.items()},
        parts=spec_parts, excel_mapping=excel_rows,
        latissimus_proxy=[dict(side=p["side"], **p["proxy_info"]) for p in parts if p["mode"] == "proxy"])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SPECS.write_text(json.dumps(specs, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    report = dict(generated=TODAY, script="scripts/fma/build_shoulder_fma_muscles.py", dry_run=bool(args.dry_run), cleanup_base=base_src,
                  layers=layer_stats, summary=summ, pivot_verification=pivot, neck_check=neck,
                  muscle_trunk=tinfo, muscle_upper=uinfo, overlap_old_faces_within_2mm_of_new=ov, parts=rows, figures=figs)
    if not args.dry_run:
        text, m, data = R.load_html()
        new_text, inj = inject(text, m, data, new_objs, edited)
        HTML.write_text(new_text, encoding="utf-8")
        val = validate_html(HTML, BACKUP_HTML)
        val["size_before_this_run"] = size0
        val["size_delta_this_run_bytes"] = val["size_bytes"] - size0
        if BACKUP_HTML.exists():
            val["size_original"] = BACKUP_HTML.stat().st_size
            val["size_delta_vs_original_bytes"] = val["size_bytes"] - val["size_original"]
        report["html"] = dict(inject=inj, validate=val)
        log(f"[html] {inj['mode']} @ {inj['position']}, 레이어 {inj['layers_before']} → {inj['layers_after']}, 불변 {inj['untouched_layers_byte_identical']}, "
            f"크기 {size0 / 1e6:.2f} → {val['size_bytes'] / 1e6:.2f} MB, 문제 {val['problems']}, JS {val['js_syntax']}, 백업 대비 {val.get('vs_backup')}")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    log(f"[done] {SPECS.name}, {REPORT.name}")


if __name__ == "__main__":
    main()
