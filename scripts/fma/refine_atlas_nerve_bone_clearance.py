#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fma-3d-acupoint-atlas-bmi25.html 말초신경 4대 레이어(nerve_head_neck·trunk·upper·lower) 골격 정합 재생성.

근거: tools/fma-3d-acupoint-atlas-bmi25-작업지침서-및-보정내역.md
  - 1.2-2 관형 구조물은 중심선(spine) 단계에서 골격 이격·안구 회피·피부 내측 클램핑·스무딩 후 관을 만든다.
  - 1.2-3 얇은 연부조직 구간은 피부 클램핑 뒤 골격 이격을 마지막에 적용한다(뼈 관통 최우선 방지).
  - 신경 명세 정본: data/fma_3d_custom/excel_nerve_specs.json

기존 HTML 신경 레이어의 문제(2026-12-03 측정)
  - 중심선 1.5%·정점 1.4~2.1%가 표시 골격 내부: 최근접 정점 법선 + 거리 가드(체간 12 mm·사지 28 mm) 판정은
    가드보다 깊이 들어간 점, 반대편 피질 법선을 잡은 점을 놓쳤다.
  - 정점 단위 클램핑의 흔적: 링 8정점이 한 점으로 뭉친 튜브(반지름 0, 화면에 보이지 않음)와
    같은 위치로 겹친 중심선 점(최대 100%)이 다수.
  - 후지(posterior ramus) C8~S4 명세가 한 개의 틀(X −32→−18, Y −28→−18)을 Z만 바꿔 복제한 것이어서
    전 구간이 척추궁 안에 있고 피부에 닿지 않는다.

이 스크립트
  1. HTML에 실제 표시되는 골격(skeleton_axial·upper·hand·lower·foot·teeth, 어깨벌림·우측 하지 자세 반영)과
     피부(skin_bmi20)를 BP3D 좌표로 복원한다.
  2. 후지 C8~S4 경로를 표시 척추에서 다시 만든다: 척추관 중심 → 추간공(골 이격 최대 격자 탐색) →
     후관절·가로돌기 뒤 → 척주세움근 → 등 피부(C8~T6 내측가지, T7~L4 외측가지; 천골은 후천골공 표면에서 시작).
     명세 JSON의 해당 pts도 같은 값으로 갱신한다.
  3. 모든 신경 중심선을 명세에서 다시 만든다(Catmull-Rom ds=4 → ds=5, B측 X 미러, 하지 B측 pose_right_leg_soft).
  4. 골격 내부 판정: 연결성분별 일반화 감김수(generalized winding number) — 닫히지 않은 두개골에서도 동작.
     부호 거리 s < 링 반지름 + 1.2 mm 인 점을 골 밖으로 이동(내부 점은 신경별 선호 출구 방향 광선, 없으면 최근접 표면),
     피부 내측 클램핑·안구 회피·국소 스무딩을 반복하고, 호길이 재표본화 뒤 최종 패스는 골 이격만 한다.
  5. 분지 시작·끝점이 명세 단계에서 다른 신경 중심선에 ≤4 mm였으면 보정된 모신경 점에 다시 붙인다.
  6. 보정된 중심선에서 재표본화 없이 링(8정점, r0→r1 선형 감소)과 캡을 만들어 pos·idx를 교체한다.

사용:
  python scripts/fma/refine_atlas_nerve_bone_clearance.py             # HTML·명세 JSON 갱신 + 보고서
  python scripts/fma/refine_atlas_nerve_bone_clearance.py --dry-run   # 측정만
"""
from __future__ import annotations

import argparse
import base64
import heapq
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_fma_3d_atlas as B  # noqa: E402  (_catmull_rom_centripetal, pose_right_leg_soft, clear_eyeball_overlap)

REPO = HERE.parents[1]
HTML = REPO / "tools" / "fma-3d-acupoint-atlas-bmi25.html"
SPECS = REPO / "data" / "fma_3d_custom" / "excel_nerve_specs.json"
REPORT = REPO / "data" / "fma_3d_custom" / "nerve_bone_clearance_report.json"
CENTER = np.array([1.5876, 780.0139, 103.0002])
N_RAD = 8
BONE_LAYERS = ("skeleton_axial", "skeleton_upper", "skeleton_hand", "skeleton_lower", "skeleton_foot", "teeth")
NERVE_REGIONS = ("head_neck", "trunk", "upper", "lower")
MARGIN = 1.2         # 링 반지름 위 골표면 여유 (mm)
SKIN_MARGIN = 0.5    # 링 반지름 위 피부 안쪽 여유 (mm)
CAND_MM = 30.0       # 골격 정점에서 이 거리 밖 점은 판정 생략(명백한 외부)
ENVELOPE_MM = 10.0   # 골표면 이 거리 안의 점은 피부 클램핑 제외(SMPL-X 피부가 BP3D 골격보다 작은 체간 대응)
SKIN_CLAMP_MAX = 6.0  # 피부 불신뢰 구역: 클램핑 이동이 이보다 크면 적용하지 않음 (mm)
SKIN_TRUST_MM = 40.0  # 피부 밖으로 나온 골 정점이 이 거리 안에 있으면 그 부위 피부는 불신뢰
_DIRS14 = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]
                   + [[a, b, c] for a in (1, -1) for b in (1, -1) for c in (1, -1)], dtype=np.float64)
_DIRS14 /= np.linalg.norm(_DIRS14, axis=1, keepdims=True)
JUNCTION_MM = 4.0

# 내부 점의 선호 출구 방향(BP3D: +X 왼쪽, +Y 뒤, +Z 위).
# 방향: 벡터 또는 "medial"(정중선 쪽)·"lateral"(바깥쪽)·"lat_post"(바깥+뒤, 볼기면).
# 영역: 점 배열 → bool. 손·발 영역은 표시 골격(어깨벌림 28°·우측 하지 20°)의 손·발뼈 거리로 판정한다.
_REGION_TREES: dict = {}


def _near(key, mm):
    def f(p):
        t = _REGION_TREES.get(key)
        return np.zeros(len(p), bool) if t is None else (t.query(p)[0] < mm)
    return f


_ALL = lambda p: np.ones(len(p), bool)  # noqa: E731
_HINDFOOT = lambda p: _near("foot", 30.0)(p) & (p[:, 1] > -130.0)  # noqa: E731  목말뼈·발꿈치뼈 (Y −24~−130)
_FOREFOOT = lambda p: _near("foot", 30.0)(p) & (p[:, 1] <= -130.0)  # noqa: E731
_HAND = _near("hand", 25.0)
_PLANTAR = ("medial_plantar_nerve", "lateral_plantar_nerve", "lateral_plantar_deep_branch", "medial_calcaneal_branch")
_EXIT_HINTS = [
    # (id 조건, [(방향, 영역), ...]) — 점마다 처음 맞는 영역의 방향
    (lambda n: n.startswith("post_ramus_"), [((0.0, 1.0, 0.0), _ALL)]),
    (lambda n: n == "lingual_nerve", [("medial", _ALL)]),                       # 하악지·하악체 안쪽(혀 쪽)
    # 두렁신경: 무릎 안쪽(넙다리뼈 안쪽관절융기 뒤)·정강뼈 안쪽 모서리를 따라
    (lambda n: n in ("saphenous_nerve", "saphenous_medial_crural_cutaneous"), [("medial", _ALL)]),
    (lambda n: n in ("superior_gluteal_nerve", "inferior_gluteal_nerve"), [("lat_post", _ALL)]),  # 엉덩뼈 볼기면
    (lambda n: n in _PLANTAR, [("medial", _HINDFOOT), ((0.0, 0.0, -1.0), _FOREFOOT)]),  # 발목굴 → 발바닥
    (lambda n: n == "lateral_calcaneal_branch", [("lateral", _HINDFOOT)]),
    (lambda n: n in ("medial_dorsal_cutaneous_nerve", "intermediate_dorsal_cutaneous_nerve",
                     "lateral_dorsal_cutaneous_nerve", "deep_fibular_nerve", "superficial_fibular_nerve"),
     [((0.0, -0.5, 0.87), _FOREFOOT)]),
    (lambda n: n in ("common_palmar_digital_median", "proper_palmar_digital_median", "recurrent_branch_median",
                     "palmar_cutaneous_branch_median", "palmar_branch_ulnar", "superficial_branch_ulnar",
                     "common_palmar_digital_ulnar", "proper_palmar_digital_ulnar", "deep_branch_ulnar"),
     [((0.0, -1.0, 0.0), _HAND)]),
    (lambda n: n in ("dorsal_digital_nerves_radial", "dorsal_branch_ulnar", "dorsal_digital_ulnar"),
     [((0.0, 1.0, 0.0), _HAND)]),
]


# ───────────────────────── 입출력·좌표 ─────────────────────────
def load_html():
    t = HTML.read_text(encoding="utf-8")
    m = re.search(r'(<script id="atlas-data" type="application/json">)(.*?)(</script>)', t, re.S)
    return t, m, json.loads(m.group(2))


def dec(L):
    v = np.frombuffer(base64.b64decode(L["pos"]), "<f4").reshape(-1, 3).astype(np.float64)
    f = np.frombuffer(base64.b64decode(L["idx"]), "<u4").reshape(-1, 3).astype(np.int64)
    return v, f


def view2bp(v):
    vv = v + CENTER
    return np.column_stack([vv[:, 0], -vv[:, 2], vv[:, 1]])


def bp2view(b):
    return np.column_stack([b[:, 0], b[:, 2], -b[:, 1]]) - CENTER


def b64(arr, dt):
    return base64.b64encode(np.ascontiguousarray(arr, dtype=dt).tobytes()).decode("ascii")


# ───────────────────────── 기하 ─────────────────────────
def split_tubes(v, f):
    """concatenate된 튜브(링 8정점 + 캡 중심 2정점)를 연속 정점 블록으로 분리, 중심선·링 반지름 복원."""
    n = len(v)
    rows = np.r_[f[:, 0], f[:, 1], f[:, 2]]
    cols = np.r_[f[:, 1], f[:, 2], f[:, 0]]
    nc, lab = connected_components(coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n)), directed=False)
    starts = np.r_[0, np.nonzero(np.diff(lab))[0] + 1, n]
    tubes = []
    for s, e in zip(starts[:-1], starts[1:]):
        nv = e - s
        if (nv - 2) % N_RAD:
            raise ValueError(f"튜브 구조가 아님: v0={s}, nv={nv}")
        ns = (nv - 2) // N_RAD
        rings = v[s:s + ns * N_RAD].reshape(ns, N_RAD, 3)
        spine = rings.mean(1)
        tubes.append({"v0": int(s), "nv": int(nv), "spine": spine,
                      "rad": np.linalg.norm(rings - spine[:, None, :], axis=2).mean(1)})
    if len(tubes) != nc:
        raise ValueError("연결성분과 정점 블록이 일치하지 않음")
    return tubes


def taper(spine, r0, r1):
    arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(spine, axis=0), axis=1))]
    u = arc / max(arc[-1], 1e-6)
    return r0 * (1.0 - u) + r1 * u


def tube_mesh(spine, rad):
    """make_catmull_rom_tube와 같은 평행이동 프레임·면 순서. 재표본화 없이 주어진 중심선 그대로 사용."""
    ns = len(spine)
    d = np.zeros_like(spine)
    d[1:-1], d[0], d[-1] = spine[2:] - spine[:-2], spine[1] - spine[0], spine[-1] - spine[-2]
    tg = d / (np.linalg.norm(d, axis=1, keepdims=True) + 1e-9)
    ref = np.array([1.0, 0.0, 0.0]) if abs(tg[0][0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    nrm = np.cross(tg[0], ref)
    nrm /= np.linalg.norm(nrm) + 1e-9
    ang = np.linspace(0.0, 2.0 * np.pi, N_RAD, endpoint=False)
    V = np.empty((ns * N_RAD + 2, 3))
    for i in range(ns):
        if i > 0:
            nrm = nrm - np.dot(nrm, tg[i]) * tg[i]
            nrm /= np.linalg.norm(nrm) + 1e-9
        bn = np.cross(tg[i], nrm)
        V[i * N_RAD:(i + 1) * N_RAD] = spine[i] + rad[i] * (np.cos(ang)[:, None] * nrm + np.sin(ang)[:, None] * bn)
    V[-2], V[-1] = spine[0], spine[-1]
    F = []
    for i in range(ns - 1):
        a, b = i * N_RAD, (i + 1) * N_RAD
        for j in range(N_RAD):
            jn = (j + 1) % N_RAD
            F += [[a + j, a + jn, b + jn], [a + j, b + jn, b + j]]
    ic0, ic1, last = ns * N_RAD, ns * N_RAD + 1, (ns - 1) * N_RAD
    for j in range(N_RAD):
        jn = (j + 1) % N_RAD
        F += [[ic0, jn, j], [ic1, last + j, last + jn]]
    return V, np.asarray(F, dtype=np.int64)


def resample_arclength(p, n):
    seg = np.linalg.norm(np.diff(p, axis=0), axis=1)
    arc = np.r_[0.0, np.cumsum(seg)]
    if arc[-1] < 1e-6:
        return p.copy()
    t = np.linspace(0.0, arc[-1], n)
    return np.column_stack([np.interp(t, arc, p[:, k]) for k in range(3)])


def winding_number(P, V, F, chunk=96):
    A, Bv, C = (V[F[:, k]].astype(np.float32) for k in range(3))
    out = np.zeros(len(P))
    for i in range(0, len(P), chunk):
        p = P[i:i + chunk, None, :].astype(np.float32)
        a, b, c = A[None] - p, Bv[None] - p, C[None] - p
        la, lb, lc = (np.sqrt(np.einsum("ijk,ijk->ij", x, x)) for x in (a, b, c))
        det = np.einsum("ijk,ijk->ij", a, np.cross(b, c))
        den = (la * lb * lc + np.einsum("ijk,ijk->ij", a, b) * lc
               + np.einsum("ijk,ijk->ij", b, c) * la + np.einsum("ijk,ijk->ij", c, a) * lb)
        out[i:i + chunk] = np.arctan2(det, den).sum(1) / (2 * np.pi)
    return out


class Solid:
    """연결성분별 감김수 내부 판정 + 삼각형 최근접점 부호 거리(외부 +, 내부 −)."""

    def __init__(self, meshes, cand_mm=CAND_MM):
        self.comps = []
        for tm in meshes:
            for c in tm.split(only_watertight=False):
                if len(c.faces) < 8:
                    continue
                V, F = np.asarray(c.vertices), np.asarray(c.faces)
                self.comps.append((V, F, V.min(0) - 0.5, V.max(0) + 0.5))
        self.mesh = trimesh.util.concatenate([trimesh.Trimesh(V, F, process=False) for V, F, _, _ in self.comps])
        self.vtree = cKDTree(self.mesh.vertices)
        self.cand_mm = cand_mm
        self._ray = None

    def inside(self, P):
        P = np.asarray(P, float)
        w = np.zeros(len(P))
        for V, F, lo, hi in self.comps:
            m = np.all((P >= lo) & (P <= hi), axis=1)
            if np.any(m):
                w[m] += winding_number(P[m], V, F)
        return w > 0.5

    def signed(self, P):
        P = np.asarray(P, float)
        s = np.full(len(P), np.inf)
        cp = P.copy()
        dv, _ = self.vtree.query(P)
        cand = dv < self.cand_mm
        if np.any(cand):
            c, d, _ = trimesh.proximity.closest_point(self.mesh, P[cand])
            ins = self.inside(P[cand])
            s[cand] = np.where(ins, -d, d)
            cp[cand] = c
        return s, cp

    def ray_exit(self, P, d, max_t=45.0):
        """내부 점 P에서 방향 d로 나가는 골표면 출구까지 거리(없으면 inf). 겹친 성분은 출구 뒤가 외부인 첫 교차."""
        if self._ray is None:
            self._ray = trimesh.ray.ray_triangle.RayMeshIntersector(self.mesh)
        P = np.asarray(P, float)
        D = np.tile(np.asarray(d, float), (len(P), 1))
        locs, ri, _ = self._ray.intersects_location(P, D, multiple_hits=True)
        out = np.full(len(P), np.inf)
        if len(ri) == 0:
            return out
        t = np.einsum("ij,ij->i", locs - P[ri], D[ri])
        for k in range(len(P)):
            tk = np.sort(t[(ri == k) & (t > 0) & (t < max_t)])
            if len(tk) == 0:
                continue
            probe = P[k] + D[k] * (tk[:, None] + 0.6)
            ok = ~self.inside(probe)
            if np.any(ok):
                out[k] = tk[np.argmax(ok)]
        return out


# ───────────────────────── 후지(posterior ramus) 경로 재구성 ─────────────────────────
def _scan_bone_y(solid, x, z, y0=-140.0, y1=60.0, step=1.0):
    ys = np.arange(y0, y1 + step, step)
    ins = solid.inside(np.column_stack([np.full(len(ys), x), ys, np.full(len(ys), z)]))
    return ys, ins


def _back_surface_y(skin, muscle_v, x, z, y0=-160.0, y1=140.0, step=1.0):
    """(x, z)의 등쪽(+Y) 체표 Y = max(피부 경계, 체간 근육 후면).

    SMPL-X BMI 20 피부는 체간에서 BP3D 골격보다 앞뒤로 ~20 mm 작아(가시돌기·복장뼈가 피부 밖)
    피부만 쓰면 후지가 척추 앞에서 끝난다. BP3D 근육(muscle_trunk)은 골격과 정합하므로 함께 쓴다."""
    ys, ins = _scan_bone_y(skin, x, z, y0, y1, step)
    idx = np.nonzero(ins)[0]
    y_skin = float(ys[idx[-1]]) if len(idx) else -np.inf
    near = muscle_v[(np.abs(muscle_v[:, 0] - x) < 8.0) & (np.abs(muscle_v[:, 2] - z) < 8.0)]
    y_mus = float(near[:, 1].max()) if len(near) else -np.inf
    return max(y_skin, y_mus)


def _canal_y(solid, z):
    """정중선 X=0에서 척추몸통 뒤 ~ 척추궁 앞 사이(척추관/천골관) 중심 Y. 주변 Z 여러 단면 중 첫 유효값."""
    for dz in (0, -4, 4, -8, 8, -12, 12):
        ys, ins = _scan_bone_y(solid, 0.0, z + dz, -150.0, 40.0)
        runs, cur = [], None
        for y, b in zip(ys, ins):
            if b and cur is None:
                cur = [y, y]
            elif b:
                cur[1] = y
            elif cur is not None:
                runs.append(cur)
                cur = None
        if cur is not None:
            runs.append(cur)
        # Y −125보다 앞에서 끝나는 구간은 복장뼈·복장뼈자루(T2 높이 등)이므로 제외
        runs = [r for r in runs if r[1] - r[0] >= 2.0 and r[1] > -125.0]
        if len(runs) >= 2:
            # 척추몸통 바로 뒤 첫 간격 = 척추관 (마지막 간격은 가시돌기 조각 사이일 수 있음, T6·T7)
            gaps = [(runs[i][1], runs[i + 1][0]) for i in range(len(runs) - 1) if runs[i + 1][0] - runs[i][1] >= 6.0]
            if gaps:
                g = gaps[0]
                return 0.5 * (g[0] + g[1]), runs[-1][1]
    return np.nan, np.nan


def build_posterior_rami(specs, solid, skin, muscle_v, log):
    """C8~S4 후지 명세(A측, X<0)를 표시 척추·피부 기준으로 재구성."""
    changed = []
    for o in specs["trunk"]:
        nid = o["id"]
        if not nid.startswith("post_ramus_"):
            continue
        lvl = nid.split("_")[-1]
        # 분절 높이 기준: 처음 명세의 시작 Z를 level_z로 고정 (재실행해도 같은 경로 = 멱등)
        z0 = float(o.setdefault("level_z", float(o["pts"][0][2])))
        if lvl.startswith("s"):
            k = int(lvl[1:])
            found = None
            for dz in (0.0, 5.0, 10.0, 15.0, 20.0):
                for x in (-(27.0 - 2.5 * k), -(22.0 - 2.5 * k), -(32.0 - 2.5 * k)):
                    ys, ins = _scan_bone_y(solid, x, z0 + dz, -100.0, 40.0)
                    idx = np.nonzero(ins)[0]
                    if len(idx):
                        found = (x, z0 + dz, float(ys[idx[-1]]))
                        break
                if found:
                    break
            if not found:
                log(f"  [rami] {nid}: 천골 표면을 찾지 못해 유지")
                continue
            x, zf, y_dors = found
            p1 = np.array([x, y_dors + o["r0"] + MARGIN + 0.8, zf])
            ex, ez = -42.0 - 4.0 * k, zf - 22.0
            ye = _back_surface_y(skin, muscle_v, ex, ez) - 4.0
            pe = np.array([ex, ye, ez])
            pm = 0.5 * (p1 + pe)
            pm[1] = max(pm[1], y_dors + 6.0)
            pts = [p1, pm, pe]
        else:
            cy, arch_back = _canal_y(solid, z0)
            if not np.isfinite(cy):
                log(f"  [rami] {nid}: 척추관을 찾지 못해 유지")
                continue
            # 추간공: 골 이격이 최대인 격자점 (X −30~−12, 척추관 Y ±8, Z0 ±12)
            gx, gy, gz = np.meshgrid(np.arange(-30.0, -11.0, 2.0), np.arange(cy - 8.0, cy + 9.0, 2.0),
                                     np.arange(z0 - 12.0, z0 + 13.0, 2.0), indexing="ij")
            G = np.column_stack([gx.ravel(), gy.ravel(), gz.ravel()])
            s, _ = solid.signed(G)
            score = np.minimum(s, 6.0) - 0.08 * np.abs(G[:, 0] + 20.0) - 0.05 * np.abs(G[:, 2] - z0)
            pf = G[np.argmax(score)]
            # 후관절·가로돌기 뒤
            xb = -30.0 if not lvl.startswith("l") else -28.0
            ys, ins = _scan_bone_y(solid, xb, pf[2] - 4.0, cy, 60.0)
            idx = np.nonzero(ins)[0]
            yb = float(ys[idx[-1]]) if len(idx) else cy + 8.0
            p2 = np.array([xb, max(yb, cy + 8.0) + o["r0"] + MARGIN + 2.0, pf[2] - 4.0])
            lateral = lvl.startswith("l") or (lvl.startswith("t") and int(lvl[1:]) >= 7)
            ex = -48.0 if lateral else -10.0
            ez = pf[2] - (34.0 if lateral else 26.0)
            pe = np.array([ex, _back_surface_y(skin, muscle_v, ex, ez) - 4.0, ez])
            # 내측가지 말단은 가시돌기 뒤(피부 바로 아래)로
            p3 = np.array([0.5 * (p2[0] + ex), 0.5 * (p2[1] + pe[1]) + 3.0, 0.5 * (p2[2] + ez)])
            pts = [pf, p2, p3, pe]
        o["pts"] = [[round(float(c), 1) for c in p] for p in pts]
        o["route_basis"] = "skeleton-derived (refine_atlas_nerve_bone_clearance.py, 2026-12-03)"
        changed.append(nid)
    return changed


# ───────────────────────── 위·아래볼기신경 경로 재구성 ─────────────────────────
# 명세는 골반 안 시작점에서 볼기 근육 끝점까지 직선이라 엉치엉덩관절(Z 870~920, 엉치뼈 날개와 엉덩뼈 접촉)을
# 관통한다. 표시 골반 가로단면에서 Z 865 아래로 엉치뼈(X<40)와 엉덩·궁둥뼈(X 60~110) 사이가 열린
# 큰궁둥구멍(greater sciatic foramen)이므로 위볼기신경은 궁둥구멍근 위(≈Z 860), 아래볼기신경은 아래(≈Z 846)로
# 빠져나가게 경유점을 둔다. 각 경유점은 ±8 mm 안에서 골 이격이 최대인 격자점으로 옮긴다.
_GLUTEAL_WAYPOINTS = {
    "superior_gluteal_nerve": [[32, -66, 905], [42, -50, 878], [52, -28, 860], [75, -22, 866], [100, -35, 870], [115, -45, 870]],
    "inferior_gluteal_nerve": [[38, -58, 882], [46, -42, 860], [54, -22, 846], [75, -12, 840], [95, -20, 825]],
}


def _clear_waypoint(pt, solid, r=8.0, step=2.0, want=6.0):
    pt = np.asarray(pt, float)
    s0, _ = solid.signed(pt[None])
    if s0[0] >= want:
        return pt
    ax = np.arange(-r, r + step, step)
    G = pt + np.stack(np.meshgrid(ax, ax, ax, indexing="ij"), -1).reshape(-1, 3)
    sg, _ = solid.signed(G)
    score = np.minimum(sg, want) - 0.05 * np.linalg.norm(G - pt, axis=1)
    return G[np.argmax(score)]


def build_gluteal_routes(specs, solid, log):
    changed = []
    for o in specs["lower"]:
        wp = _GLUTEAL_WAYPOINTS.get(o["id"])
        if wp is None:
            continue
        # A측(X>0) 기준 경유점, B측은 빌드 때 X 미러 + 우측 하지 자세
        pts = [_clear_waypoint(q, solid) for q in wp]
        o["pts"] = [[round(float(c), 1) for c in q] for q in pts]
        o["route_basis"] = "greater sciatic foramen waypoints from displayed pelvis sections (2026-12-03)"
        changed.append(o["id"])
    log(f"[gluteal] 재구성 {changed}")
    return changed


# ───────────────────────── 중심선 보정 ─────────────────────────
def exit_hint(nid):
    for cond, rules in _EXIT_HINTS:
        if cond(nid):
            return rules
    return None


def _hint_vec(d, p):
    sx = np.sign(p[0]) or 1.0
    if isinstance(d, str):
        if d == "medial":
            return np.array([-sx, 0.0, 0.0])
        if d == "lateral":
            return np.array([sx, 0.0, 0.0])
        if d == "lat_post":
            return np.array([0.6 * sx, 0.8, 0.0])
        raise ValueError(d)
    v = np.asarray(d, float)
    return v / np.linalg.norm(v)


def push_out(p, s, cp, need, solid, rules=None):
    bad = s < need
    if not np.any(bad):
        return p, bad
    q = p.copy()
    vec = p - cp
    nrm = np.linalg.norm(vec, axis=1, keepdims=True)
    out_dir = np.where(s[:, None] < 0, -vec, vec) / np.maximum(nrm, 1e-6)
    tgt = cp + out_dir * need[:, None]
    done = np.zeros(len(p), bool)
    if rules:
        inside_bad = bad & (s < 0)
        for d, area in rules:
            hm = inside_bad & ~done & area(p)
            for i in np.nonzero(hm)[0]:
                h = _hint_vec(d, p[i])
                ti = solid.ray_exit(p[i:i + 1], h)[0]
                if ti < (-s[i] + 25.0):
                    tgt[i] = p[i] + h * (ti + need[i])
                    done[i] = True
    # 겹친 골 성분(치아-하악골 등) 때문에 최근접 표면 밖이 여전히 골 내부면 14방향 광선 중 최단 출구
    chk = np.nonzero(bad & (s < 0) & ~done)[0]
    if len(chk):
        still = solid.inside(tgt[chk])
        for i in chk[still]:
            ts = np.array([solid.ray_exit(p[i:i + 1], d)[0] for d in _DIRS14])
            order = [k for k in np.argsort(ts) if np.isfinite(ts[k])]
            if not order:
                continue
            cands = np.array([p[i] + _DIRS14[k] * (ts[k] + need[i]) for k in order])
            ok = ~solid.inside(cands)  # 얇은 접힘(sliver): 출구 뒤 need 지점이 다시 골 내부면 다음 방향
            tgt[i] = cands[int(np.argmax(ok))] if np.any(ok) else cands[0]
    q[bad] = tgt[bad]
    return q, bad


def skin_clamp(p, rad, skin, s_bone):
    """피부 바깥(또는 여유 안) 점을 피부 안쪽으로 (작업지침서 1.2-3: 이후 골 이격이 최종 우선).

    SMPL-X BMI 20 피부는 체간·손에서 BP3D 골격을 다 감싸지 못한다(골 정점 피부 밖: 축성 38%·손 47%).
    피부 밖으로 나온 골 정점이 SKIN_TRUST_MM 안에 있는 불신뢰 구역에서는 골표면 ENVELOPE_MM 밖의 점만,
    SKIN_CLAMP_MAX 이하로만 옮긴다. 그렇지 않으면 신경이 작은 피부를 따라 흉곽·척추 안쪽으로 끌려 들어간다."""
    ss, scp = skin.signed(p)
    lim = rad + SKIN_MARGIN
    t = _REGION_TREES.get("bone_out_skin")
    trusted = np.ones(len(p), bool) if t is None else (t.query(p)[0] > SKIN_TRUST_MM)
    out = np.isfinite(ss) & (ss > -lim) & (trusted | (s_bone > ENVELOPE_MM))
    if np.any(out):
        vec = scp[out] - p[out]
        n = np.linalg.norm(vec, axis=1, keepdims=True)
        din = np.where(ss[out, None] > 0, vec, -vec) / np.maximum(n, 1e-6)
        tgt = scp[out] + din * lim[out, None]
        mv = np.linalg.norm(tgt - p[out], axis=1)
        ok = np.where(trusted[out], mv <= 25.0, mv <= SKIN_CLAMP_MAX)
        p = p.copy()
        ids = np.nonzero(out)[0][ok]
        p[ids] = tgt[ok]
    return p


def refine_spine(spine, rad, solid, skin, nid="", is_head=False, n_iter=10):
    p = spine.copy()
    need = rad + MARGIN
    rules = exit_hint(nid)
    for it in range(n_iter):
        s, _ = solid.signed(p)
        p = skin_clamp(p, rad, skin, s)
        if is_head:
            p = B.clear_eyeball_overlap(p, margin_mm=2.0)
        s, cp = solid.signed(p)
        p, bad = push_out(p, s, cp, need, solid, rules)
        if not np.any(bad) and it > 0:
            break
        if len(p) >= 3:
            zone = np.convolve(bad.astype(float), np.ones(9), "same") > 0
            zone[0] = zone[-1] = False
            for _ in range(2):
                sm = p.copy()
                sm[1:-1] = 0.25 * p[:-2] + 0.5 * p[1:-1] + 0.25 * p[2:]
                p[zone] = sm[zone]
    # 뭉친 점 해소: 호길이 균등 재표본화 → 피부 → 최종 골 이격(최우선)
    p = resample_arclength(p, len(p))
    p = skin_clamp(p, rad, skin, solid.signed(p)[0])
    for _ in range(3):
        s, cp = solid.signed(p)
        p, bad = push_out(p, s, cp, need, solid, rules)
        if not np.any(bad):
            break
    # 밀어내기로 풀리지 않은 구간(뼈 사이 좁은 틈에 끼임 등)은 자유 공간 격자 A*로 재경로
    s, _ = solid.signed(p)
    if np.any(s < need - 0.05):
        p = replan_runs(p, need, solid)
        for _ in range(2):
            s, cp = solid.signed(p)
            p, bad = push_out(p, s, cp, need, solid, rules)
            if not np.any(bad):
                break
    return despike(p, need, solid)


def replan_runs(p, need, solid, vox=2.5, pad=25.0, ext=4):
    """골 이격 위반 연속 구간을 앞뒤 ext점 바깥의 정상 점 사이 최단 자유 경로(26-이웃 격자 A*)로 대체.

    격자점 비용 = 길이 × (1 + 2·max(0, 6 − 골정점거리)/6): 두 뼈 사이 가운데(예: 큰궁둥구멍)를 선호."""
    p = p.copy()
    s, _ = solid.signed(p)
    badm = s < need - 0.05
    n = len(p)
    runs, i = [], 0
    while i < n:
        if badm[i]:
            j = i
            while j + 1 < n and badm[j + 1]:
                j += 1
            runs.append((max(0, i - ext), min(n - 1, j + ext)))
            i = j + 1
        else:
            i += 1
    merged = []
    for a, b in runs:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    for a, b in merged:
        if b - a < 2:
            continue
        seg = p[a:b + 1]
        r_need = float(need[a:b + 1].max())
        lo, hi = seg.min(0) - pad, seg.max(0) + pad
        axes = [np.arange(lo[k], hi[k] + vox, vox) for k in range(3)]
        shape = tuple(len(x) for x in axes)
        if np.prod(shape) > 400_000:
            continue
        G = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
        dv, _ = solid.vtree.query(G)
        ins = np.zeros(len(G), bool)
        near = dv < 25.0
        ins[near] = solid.inside(G[near])
        free = (~ins) & (dv >= r_need + 0.6)
        cost_w = 1.0 + 2.0 * np.clip(6.0 - dv, 0.0, None) / 6.0

        def gidx(q):
            return tuple(np.clip(np.round((q - lo) / vox).astype(int), 0, np.array(shape) - 1))

        def nearest_free(q):
            ii = np.nonzero(free)[0]
            if not len(ii):
                return None
            k = ii[np.argmin(np.linalg.norm(G[ii] - q, axis=1))]
            return tuple(np.unravel_index(k, shape))

        st, gl = gidx(p[a]), gidx(p[b])
        if not free[np.ravel_multi_index(st, shape)]:
            st = nearest_free(p[a])
        if not free[np.ravel_multi_index(gl, shape)]:
            gl = nearest_free(p[b])
        if st is None or gl is None:
            continue
        nb = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1) if (dx, dy, dz) != (0, 0, 0)]
        nbl = [vox * np.sqrt(dx * dx + dy * dy + dz * dz) for dx, dy, dz in nb]
        gpos = np.array(gl)
        dist = {st: 0.0}
        prev = {}
        pq = [(0.0, 0.0, st)]
        found = False
        while pq:
            _, d, u = heapq.heappop(pq)
            if u == gl:
                found = True
                break
            if d > dist.get(u, np.inf):
                continue
            for (dx, dy, dz), ln in zip(nb, nbl):
                w = (u[0] + dx, u[1] + dy, u[2] + dz)
                if not (0 <= w[0] < shape[0] and 0 <= w[1] < shape[1] and 0 <= w[2] < shape[2]):
                    continue
                k = np.ravel_multi_index(w, shape)
                if not free[k]:
                    continue
                nd = d + ln * cost_w[k]
                if nd < dist.get(w, np.inf):
                    dist[w] = nd
                    prev[w] = u
                    h = vox * float(np.linalg.norm(np.array(w) - gpos))
                    heapq.heappush(pq, (nd + h, nd, w))
        if not found:
            continue
        path = [gl]
        while path[-1] != st:
            path.append(prev[path[-1]])
        path = np.array([G[np.ravel_multi_index(q, shape)] for q in path[::-1]])
        path = np.vstack([p[a], path, p[b]])
        plen = float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum())
        if plen > 2.0 * float(np.linalg.norm(p[b] - p[a])) + 20.0:
            continue  # 뼈를 크게 돌아가는 우회로는 해부학적이지 않으므로 채택하지 않음
        for _ in range(3):  # 격자 계단 완화(끝점 고정)
            path[1:-1] = 0.25 * path[:-2] + 0.5 * path[1:-1] + 0.25 * path[2:]
        p[a:b + 1] = resample_arclength(path, b - a + 1)
    return p


def despike(p, need, solid, max_deg=75.0, rounds=4):
    """한 점만 튀어나온 꺾임(> max_deg)을 이웃 중점으로 펴되, 골 이격을 만족할 때만 적용."""
    p = p.copy()
    for _ in range(rounds):
        if len(p) < 3:
            break
        a, b = p[1:-1] - p[:-2], p[2:] - p[1:-1]
        c = np.einsum("ij,ij->i", a, b) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1) + 1e-9)
        sp = np.nonzero(np.degrees(np.arccos(np.clip(c, -1, 1))) > max_deg)[0] + 1
        if not len(sp):
            break
        cand = 0.5 * (p[sp - 1] + p[sp + 1])
        s, _ = solid.signed(cand)
        ok = s >= need[sp]
        if not np.any(ok):
            break
        p[sp[ok]] = cand[ok]
    return p


# ───────────────────────── 측정 ─────────────────────────
def measure_vertices(solid, skin_vn, vb, bone=True):
    ins = np.zeros(len(vb), bool)
    if bone:
        dv, _ = solid.vtree.query(vb)
        cand = dv < CAND_MM
        ins[cand] = solid.inside(vb[cand])
    skv, skn, sktree = skin_vn
    _, j = sktree.query(vb)
    out_skin = np.einsum("ij,ij->i", vb - skv[j], skn[j]) > 0
    return ins, out_skin


def spine_quality(sp):
    seg = np.linalg.norm(np.diff(sp, axis=0), axis=1)
    coll = float((seg < 0.2).mean()) if len(seg) else 0.0
    d = np.diff(sp, axis=0)[seg > 0.2]
    if len(d) < 2:
        return coll, 0.0
    c = np.einsum("ij,ij->i", d[:-1], d[1:]) / (np.linalg.norm(d[:-1], axis=1) * np.linalg.norm(d[1:], axis=1) + 1e-9)
    return coll, float(np.degrees(np.arccos(np.clip(c.min(), -1, 1))))


# ───────────────────────── 메인 ─────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default="", help="쉼표로 구분한 신경 id만 처리(검증용)")
    ap.add_argument("--regen", default="",
                    help="쉼표로 구분한 신경 id만 명세에서 다시 만들어 현재 HTML의 해당 튜브(양측)를 교체")
    ap.add_argument("--fixup", action="store_true",
                    help="현재 HTML에서 중심선이 아직 골 내부인 튜브만 반복 횟수를 늘려 다시 보정(명세 미사용, 정점 수 불변)")
    args = ap.parse_args()
    t0 = time.time()
    log = lambda s: print(f"{s}  [{time.time() - t0:.0f}s]", flush=True)  # noqa: E731

    import smplx_skin
    kin = B.get_right_leg_kinematics(smplx_skin.bp3d_joints())
    text, m, data = load_html()
    L = {x["id"]: x for x in data["layers"]}
    specs = json.loads(SPECS.read_text(encoding="utf-8"))
    bones = [trimesh.Trimesh(view2bp(dec(L[k])[0]), dec(L[k])[1], process=False) for k in BONE_LAYERS if k in L]
    solid = Solid(bones)
    for key, lid in (("foot", "skeleton_foot"), ("hand", "skeleton_hand")):
        _REGION_TREES[key] = cKDTree(view2bp(dec(L[lid])[0]))
    sv, sf = dec(L["skin_bmi20"])
    skin_tm = max(trimesh.Trimesh(view2bp(sv), sf, process=False).split(only_watertight=False), key=lambda c: len(c.faces))
    skin = Solid([skin_tm], cand_mm=1e9)
    skn = np.asarray(skin_tm.vertex_normals, dtype=np.float64)
    skin_vn = (np.asarray(skin_tm.vertices), skn / np.maximum(np.linalg.norm(skn, axis=1, keepdims=True), 1e-9),
               cKDTree(skin_tm.vertices))
    _, out_b = measure_vertices(solid, skin_vn, np.asarray(solid.mesh.vertices), bone=False)
    _REGION_TREES["bone_out_skin"] = cKDTree(np.asarray(solid.mesh.vertices)[out_b])
    log(f"[skin] 피부 밖 골 정점 {int(out_b.sum())}/{len(out_b)} ({100 * out_b.mean():.1f}%) → 피부 불신뢰 구역")
    log(f"[load] bone comps={len(solid.comps)}, skin faces={len(skin_tm.faces)}")

    if args.fixup:
        return fixup(args, text, m, data, L, specs, solid, skin, log)
    if args.regen:
        return regen(args, kin, text, m, data, L, specs, solid, skin, log)

    # 0. 기존 HTML 측정
    old = {}
    for reg in NERVE_REGIONS:
        v, f = dec(L["nerve_" + reg])
        old[reg] = {"vb": view2bp(v), "f": f, "tubes": split_tubes(view2bp(v), f)}

    # 1. 후지 재구성
    muscle_v = view2bp(dec(L["muscle_trunk"])[0])
    rami = build_posterior_rami(specs, solid, skin, muscle_v, log)
    log(f"[rami] 재구성 {len(rami)}종: {', '.join(rami)}")
    rami += build_gluteal_routes(specs, solid, log)

    # 2. 명세 → 중심선
    _mx = lambda pts: np.column_stack([-pts[:, 0], pts[:, 1], pts[:, 2]])  # noqa: E731
    items = []  # dict(reg, nid, side, spine0, r0, r1)
    for reg in NERVE_REGIONS:
        for o in specs[reg]:
            pts = np.asarray(o["pts"], dtype=np.float64)
            r0, r1 = float(o.get("r0", 0.8)), float(o.get("r1", 0.45))
            a = B._catmull_rom_centripetal(pts, ds=4.0)
            b = B._catmull_rom_centripetal(_mx(pts), ds=4.0)
            if reg == "lower":
                b = B.pose_right_leg_soft(b, kin)
            for side, sp in (("A", a), ("B", b)):
                sp5 = B._catmull_rom_centripetal(sp, ds=5.0)
                items.append({"reg": reg, "nid": o["id"], "side": side, "spine0": sp5, "r0": r0, "r1": r1})
    only = {s.strip() for s in args.only.split(",") if s.strip()}

    # 접합 관계(명세 단계)
    all_pts = np.vstack([it["spine0"] for it in items])
    owner = np.concatenate([np.full(len(it["spine0"]), i) for i, it in enumerate(items)])
    local = np.concatenate([np.arange(len(it["spine0"])) for it in items])
    jtree = cKDTree(all_pts)
    junctions = {}
    for i, it in enumerate(items):
        for end in (0, -1):
            q = it["spine0"][end]
            best = None
            for j in jtree.query_ball_point(q, JUNCTION_MM):
                o_, l_ = owner[j], local[j]
                if o_ == i:
                    continue
                n_o = len(items[o_]["spine0"])
                if l_ <= 1 or l_ >= n_o - 2:      # 끝-끝 접촉은 분지가 아님
                    continue
                d = float(np.linalg.norm(all_pts[j] - q))
                if best is None or d < best[2]:
                    best = (int(o_), int(l_), d)
            if best:
                junctions[(i, end)] = best
    log(f"[spec] tubes={len(items)}, junctions={len(junctions)}")

    # 3. 보정
    for i, it in enumerate(items):
        it["rad"] = taper(it["spine0"], it["r0"], it["r1"])
        if only and it["nid"] not in only:
            it["spine"] = it["spine0"].copy()
            continue
        it["spine"] = refine_spine(it["spine0"], it["rad"], solid, skin, it["nid"], is_head=(it["reg"] == "head_neck"))
        if (i + 1) % 40 == 0:
            log(f"  refine {i + 1}/{len(items)}")
    log("[refine] done")

    # 4. 접합 유지 (모신경 보정 위치로 분지 끝 재부착, 2회)
    for _ in range(2):
        for (i, end), (par, li, d0) in junctions.items():
            sp = items[i]["spine"].copy()
            target = items[par]["spine"][li]
            delta = target - sp[end]
            if np.linalg.norm(delta) < max(0.3, d0):
                continue
            k = min(8, len(sp))
            w = np.cos(np.linspace(0, np.pi / 2, k)) ** 2
            idx = np.arange(k) if end == 0 else np.arange(len(sp) - 1, len(sp) - 1 - k, -1)
            sp[idx] += w[:, None] * delta
            s, cp = solid.signed(sp)
            need = items[i]["rad"] + MARGIN
            need[idx[0]] = min(need[idx[0]], items[par]["rad"][li] + MARGIN)
            sp, _ = push_out(sp, s, cp, need, solid, exit_hint(items[i]["nid"]))
            items[i]["spine"] = sp
    jrep = []
    for (i, end), (par, li, d0) in junctions.items():
        d1 = float(np.min(np.linalg.norm(items[par]["spine"] - items[i]["spine"][end], axis=1)))
        jrep.append({"branch": f'{items[i]["nid"]}_{items[i]["side"]}', "end": "start" if end == 0 else "end",
                     "parent": f'{items[par]["nid"]}_{items[par]["side"]}', "gap_spec_mm": round(d0, 2), "gap_mm": round(d1, 2)})
    log(f"[junction] {len(jrep)}, gap>4mm: {sum(j['gap_mm'] > JUNCTION_MM for j in jrep)}")

    # 5. 튜브 → 레이어
    report = {"date": time.strftime("%Y-%m-%d"), "basis": "HTML 표시 골격(skeleton_axial·upper·hand·lower·foot·teeth) 감김수 판정",
              "margin_mm": MARGIN, "posterior_rami_rebuilt": rami, "regions": {}, "nerves": [], "junctions": jrep}
    new_layers = {}
    for reg in NERVE_REGIONS:
        Vs, Fs, off = [], [], 0
        for it in items:
            if it["reg"] != reg:
                continue
            V, F = tube_mesh(it["spine"], it["rad"])
            it["v0"], it["nv"] = off, len(V)
            Vs.append(V)
            Fs.append(F + off)
            off += len(V)
        new_layers[reg] = (np.vstack(Vs), np.vstack(Fs))

    # 6. 측정 (전/후)
    for reg in NERVE_REGIONS:
        ob, nb = old[reg], new_layers[reg]
        sp_old = np.vstack([t["spine"] for t in ob["tubes"]])
        sp_new = np.vstack([it["spine"] for it in items if it["reg"] == reg])
        so, _ = solid.signed(sp_old)
        sn, _ = solid.signed(sp_new)
        ib, outb = measure_vertices(solid, skin_vn, ob["vb"])
        ia, outa = measure_vertices(solid, skin_vn, nb[0])
        q_old = [spine_quality(t["spine"]) for t in ob["tubes"]]
        q_new = [spine_quality(it["spine"]) for it in items if it["reg"] == reg]
        zero_old = sum(1 for t in ob["tubes"] if t["rad"].max() < 0.05)
        r = {"tubes": len(q_new),
             "spine_inside_before": f"{int((so < 0).sum())}/{len(so)}", "spine_inside_after": f"{int((sn < 0).sum())}/{len(sn)}",
             "verts_before": len(ob["vb"]), "verts_after": len(nb[0]),
             "inside_bone_before": int(ib.sum()), "inside_bone_after": int(ia.sum()),
             "inside_bone_pct_before": round(100 * ib.mean(), 2), "inside_bone_pct_after": round(100 * ia.mean(), 2),
             "out_skin_before": int(outb.sum()), "out_skin_after": int(outa.sum()),
             "out_skin_pct_before": round(100 * outb.mean(), 2), "out_skin_pct_after": round(100 * outa.mean(), 2),
             "zero_radius_tubes_before": zero_old,
             "collapsed_pts_pct_before": round(100 * np.mean([q[0] for q in q_old]), 1),
             "collapsed_pts_pct_after": round(100 * np.mean([q[0] for q in q_new]), 1),
             "tubes_bend_gt90_before": sum(q[1] > 90 for q in q_old), "tubes_bend_gt90_after": sum(q[1] > 90 for q in q_new)}
        report["regions"][reg] = r
        log(f"[{reg}] {r}")
        k = 0
        for it in items:
            if it["reg"] != reg:
                continue
            s_it = sn[k:k + len(it["spine"])]
            k += len(it["spine"])
            sh = np.linalg.norm(it["spine"] - it["spine0"], axis=1)
            rec = {"tube": f'{it["nid"]}_{it["side"]}', "region": reg, "spine_pts": len(it["spine"]),
                   "spec_inside": int((solid.signed(it["spine0"])[0] < 0).sum()), "inside_after": int((s_it < 0).sum()),
                   "max_shift_mm": round(float(sh.max()), 2)}
            if rec["spec_inside"] or rec["inside_after"] or rec["max_shift_mm"] > 3.0:
                report["nerves"].append(rec)

    if args.dry_run:
        REPORT.with_suffix(".dryrun.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        log("[dry-run] HTML·명세 미변경")
        return
    for reg in NERVE_REGIONS:
        V, F = new_layers[reg]
        L["nerve_" + reg]["pos"] = b64(bp2view(V), "<f4")
        L["nerve_" + reg]["idx"] = b64(F, "<u4")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    HTML.write_text(text[:m.start(2)] + payload + text[m.end(2):], encoding="utf-8")
    SPECS.write_text(json.dumps(specs, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[write] {HTML.name} ({HTML.stat().st_size / 1048576:.2f} MB), {SPECS.name}, {REPORT.name}")


def regen(args, kin, text, m, data, L, specs, solid, skin, log):
    """지정 신경만 (재구성된) 명세에서 중심선 생성·보정 후, 현재 HTML 레이어에서 그 튜브 블록만 교체.

    다른 튜브의 정점은 그대로 두고 면 인덱스만 같은 위상으로 다시 매긴다."""
    ids = {s_.strip() for s_ in args.regen.split(",") if s_.strip()}
    muscle_v = view2bp(dec(L["muscle_trunk"])[0])
    build_posterior_rami(specs, solid, skin, muscle_v, log)
    build_gluteal_routes(specs, solid, log)
    _mx = lambda pts: np.column_stack([-pts[:, 0], pts[:, 1], pts[:, 2]])  # noqa: E731
    rep_ = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    done = []
    for reg in NERVE_REGIONS:
        objs = [o for o in specs[reg]]
        if not any(o["id"] in ids for o in objs):
            continue
        v, f = dec(L["nerve_" + reg])
        vb = view2bp(v)
        tubes = split_tubes(vb, f)
        Vs, Fs, off = [], [], 0
        for k, tb in enumerate(tubes):
            o = objs[k // 2]
            if o["id"] in ids:
                pts = np.asarray(o["pts"], dtype=np.float64)
                sp = B._catmull_rom_centripetal(pts if k % 2 == 0 else _mx(pts), ds=4.0)
                if reg == "lower" and k % 2 == 1:
                    sp = B.pose_right_leg_soft(sp, kin)
                sp = B._catmull_rom_centripetal(sp, ds=5.0)
                rad = taper(sp, float(o.get("r0", 0.8)), float(o.get("r1", 0.45)))
                p = refine_spine(sp, rad, solid, skin, o["id"], is_head=(reg == "head_neck"))
                V, F = tube_mesh(p, rad)
                s_, _ = solid.signed(p)
                done.append({"tube": f'{o["id"]}_{"AB"[k % 2]}', "inside_after": int((s_ < 0).sum())})
                log(f"  [regen] {done[-1]}")
            else:
                V = vb[tb["v0"]:tb["v0"] + tb["nv"]]
                F = tube_mesh(tb["spine"], tb["rad"])[1]
            Vs.append(V)
            Fs.append(F + off)
            off += len(V)
        if not args.dry_run:
            L["nerve_" + reg]["pos"] = b64(bp2view(np.vstack(Vs)), "<f4")
            L["nerve_" + reg]["idx"] = b64(np.vstack(Fs), "<u4")
    if args.dry_run:
        return
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    HTML.write_text(text[:m.start(2)] + payload + text[m.end(2):], encoding="utf-8")
    SPECS.write_text(json.dumps(specs, ensure_ascii=False, indent=2), encoding="utf-8")
    rep_.setdefault("regen", []).extend(done)
    REPORT.write_text(json.dumps(rep_, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[regen] {len(done)} tubes 기록")


def fixup(args, text, m, data, L, specs, solid, skin, log):
    """전체 재생성 뒤 남은 골 내부 중심선 점만 정리: 해당 튜브의 현재 중심선·반지름으로 refine_spine(n_iter=20)."""
    rep = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    fixed = []
    for reg in NERVE_REGIONS:
        v, f = dec(L["nerve_" + reg])
        vb = view2bp(v)
        tubes = split_tubes(vb, f)
        names = [f"{o['id']}_{sd}" for o in specs[reg] for sd in ("A", "B")]
        changed = False
        for nm, tb in zip(names, tubes):
            s, _ = solid.signed(tb["spine"])
            if not np.any(s < 0):
                continue
            nid = nm.rsplit("_", 1)[0]
            p = refine_spine(tb["spine"], tb["rad"], solid, skin, nid, is_head=(reg == "head_neck"), n_iter=20)
            s2, _ = solid.signed(p)
            vb[tb["v0"]:tb["v0"] + tb["nv"]] = tube_mesh(p, tb["rad"])[0]
            fixed.append({"tube": nm, "inside_before": int((s < 0).sum()), "inside_after": int((s2 < 0).sum())})
            changed = True
            log(f"  [fixup] {nm}: {fixed[-1]}")
        if changed and not args.dry_run:
            L["nerve_" + reg]["pos"] = b64(bp2view(vb), "<f4")
    if args.dry_run or not fixed:
        log(f"[fixup] {len(fixed)} tubes (미기록)")
        return
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    HTML.write_text(text[:m.start(2)] + payload + text[m.end(2):], encoding="utf-8")
    rep["fixup"] = fixed
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[fixup] {len(fixed)} tubes 기록")


if __name__ == "__main__":
    sys.exit(main())
