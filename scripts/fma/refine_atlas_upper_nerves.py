#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fma-3d-acupoint-atlas-bmi25.html 팔 신경(nerve_upper) 골격 기준점 재구성.

근거: tools/fma-3d-acupoint-atlas-bmi25-작업지침서-및-보정내역.md 3-1·3.5·3.8절

진단(2026-12-04)
  - excel_nerve_specs.json `upper` 명세는 신경마다 기준점 4~5개뿐이라 위팔·아래팔에서 거의 모든 신경이
    뼈 축을 따라 한 다발로 뭉치고, 노신경고랑·팔꿈치굴·손목굴·외과목 같은 골격 관계가 없다.
  - 손가락신경은 손허리뼈 근처(Z ≈ 845)에서 끝나고 손가락마다 갈라지지 않는다(손가락뼈 끝 Z ≈ 780).
  - BP3D `nerve`(FMA:7157)에는 팔 신경 메쉬가 없다 → 표시 골격 기준점 경로로 절차 생성한다.

이 스크립트
  1. HTML에 표시되는 skeleton_upper·skeleton_hand(어깨벌림 28° 강체 회전)와 skeleton_axial을 읽고,
     BP3D 원본 뼈 요소(FJ obj)를 같은 회전으로 옮겨 표시 정점에 뼈 이름을 붙인다(최근접 요소).
     muscle_upper·artery도 같은 방법으로 근육·동맥 이름을 붙인다.
  2. 양측 각각 표시 뼈에서 기준점을 측정한다(위팔뼈 머리·결절·외과목·노신경고랑·위관절융기·자신경고랑,
     팔꿈치머리·노뼈머리/목·붓돌기, 손목뼈 결절·손목굴·Guyon관, 손허리뼈·손가락뼈 1~5, 빗장뼈·제1갈비뼈·부리돌기).
  3. 4절 주행 규칙(표준 해부학)으로 신경마다 기준점 경유 중심선(분지 `branches`)을 만들고 명세 `upper`를 다시 쓴다.
  4. refine_atlas_nerve_bone_clearance.py(R)의 방법(골 이격 = 링 반지름 + 1.2 mm, 감김수, 국소 스무딩,
     A* 자유 경로, 재표본화 없는 링 튜브)으로 튜브를 만들고 `parts`(ko·en·fma·src·excel·side·f0·f1)를 단다.
     피부 클램핑은 하지 않는다(팔·손 피부는 BP3D 골격을 다 감싸지 못함, 측정만).
  5. 골격 관계 지표·신경 간 분리·품질을 전·후 측정하고 그림을 남긴다.

사용(PowerShell):
  python -X utf8 -W ignore scripts/fma/refine_atlas_upper_nerves.py             # HTML·명세·보고서·그림 갱신
  python -X utf8 -W ignore scripts/fma/refine_atlas_upper_nerves.py --dry-run   # 측정·그림만(HTML·명세 미변경)
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import refine_atlas_nerve_bone_clearance as R  # noqa: E402
import build_fma_3d_atlas as B  # noqa: E402
import mesh3d as M  # noqa: E402

REPO = HERE.parents[1]
HTML = R.HTML
SPECS = R.SPECS
OUT_DIR = REPO / "data" / "fma_3d_custom"
REPORT = OUT_DIR / "upper_nerve_refit_report.json"
# 작업 폴더: %LOCALAPPDATA%\acupoint_fma\work\arm (세션 임시 폴더에서 옮김, 2026-12-07)
SCRATCH = Path(os.environ.get("UPPER_NERVE_SCRATCH", str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "acupoint_fma" / "work" / "arm")))
BACKUP = SCRATCH / "atlas_backup_before_upper_nerves.html"
CACHE = SCRATCH / "upper_nerves_cache.pkl"
TODAY = "2026-12-04"
SIDES = ("A", "B")                      # A = 오른쪽(X<0, 기존 명세 pts), B = 왼쪽(X>0)
SIDE_NAME = {"A": "right", "B": "left"}
SIDE_LR = {"A": "R", "B": "L"}
SRC_PROC = "절차 생성(골격 기준점 경로)"
MARGIN = R.MARGIN


def log(s, t0=[time.time()]):  # noqa: B006
    print(f"{s}  [{time.time() - t0[0]:.0f}s]", flush=True)


def unit(v):
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-12)


# ───────────────────────── 1. 표시 레이어 로드·라벨 ─────────────────────────
def load_html_src():
    """'전' 측정 기준 HTML: 백업(이 스크립트가 처음 덮어쓰기 전 원본)이 있으면 백업, 없으면 현재 HTML."""
    import re
    src = BACKUP if BACKUP.exists() else HTML
    t = src.read_text(encoding="utf-8")
    m = re.search(r'(<script id="atlas-data" type="application/json">)(.*?)(</script>)', t, re.S)
    return t, m, json.loads(m.group(2))


def _bp3d_elements(fids, idx):
    """FMA 개념 → (요소 이름, obj 경로, 가장 구체적인 개념 이름·FMA)."""
    el2 = {}
    for fid, e in idx.items():
        for tree in ("partof", "isa"):
            lst = e[tree]
            if lst and len(lst) <= 2:
                for el in lst:
                    if el not in el2 or len(lst) < el2[el][2]:
                        el2[el] = (int(fid), e["name"], len(lst))
    out = []
    for f in fids:
        e = idx[str(f)]
        tree = "partof" if e["partof"] else "isa"
        for el in e[tree]:
            p = M.BP3D_DIR / f"{tree}_BP3D_4.0_obj_99" / f"{el}.obj"
            if p.exists():
                fm, nm, _ = el2.get(el, (None, el, 0))
                out.append((el, p, nm, fm))
    return out


def pose_rigid(P, bpj):
    """build_fma_3d_atlas.abduct_arm_vertices(smooth_trunk=False)와 같은 강체 어깨벌림(우측 +28°, 좌측 −28°)."""
    return B.abduct_arm_vertices(np.asarray(P, float), bpj, B.ABDUCT_DEG, smooth_trunk=False)


def label_vertices(v, els, bpj, both=False, tol=None):
    """표시 정점 v에 BP3D 요소 이름(최근접 정점) 부여. both=True면 자세 전·후 중 가까운 쪽(부드러운 벌림 레이어)."""
    pts, lab, names = [], [], []
    for k, (el, p, nm, fm) in enumerate(els):
        m = trimesh.load(str(p), force="mesh", process=False)
        P = np.asarray(m.vertices, float)
        pts.append(pose_rigid(P, bpj))
        lab.append(np.full(len(P), k))
        if both:
            pts.append(P)
            lab.append(np.full(len(P), k))
        names.append(nm)
    P, Lb = np.vstack(pts), np.concatenate(lab)
    d, i = cKDTree(P).query(v)
    lab_v = Lb[i]
    if tol is not None:
        lab_v = np.where(d < tol, lab_v, -1)
    return lab_v, names, d


def load_scene():
    """HTML 표시 레이어(BP3D 좌표) + 라벨. 결과는 스크래치에 캐시."""
    if CACHE.exists():
        with open(CACHE, "rb") as fh:
            sc = pickle.load(fh)
        log(f"[load] 캐시 사용 {CACHE.name}")
        if "veins" not in sc or "extra" not in sc:
            if "veins" not in sc:
                _add_veins(sc)
            if "extra" not in sc:
                _add_extra(sc)
            with open(CACHE, "wb") as fh:
                pickle.dump(sc, fh)
        return sc
    import smplx_skin
    bpj = smplx_skin.bp3d_joints()
    text, m, data = load_html_src()
    L = {x["id"]: x for x in data["layers"]}
    sc = {"bpj": {k: np.asarray(v, float) for k, v in bpj.items()}}
    for lid in ("skeleton_upper", "skeleton_hand", "skeleton_axial", "muscle_upper", "muscle_trunk", "artery", "vein",
                "skin_bmi20", "nerve_upper", "nerve_trunk", "nerve_head_neck", "nerve", "posterior_circumflex_humeral_vein"):
        v, f = R.dec(L[lid])
        sc[lid] = (R.view2bp(v), f)
    idx = M._bp3d_index()
    els_u = _bp3d_elements([13303, 23463, 23466], idx)
    els_h = _bp3d_elements([23889, 9612, 23914], idx)
    els_m = _bp3d_elements([9621], idx)
    for lid, els, both, tol in (("skeleton_upper", els_u, False, None), ("skeleton_hand", els_h, False, None),
                                ("muscle_upper", els_m, True, 6.0)):
        lab, names, dd = label_vertices(sc[lid][0], els, sc["bpj"], both, tol)
        sc[lid + "_lab"] = (lab, names)
        log(f"[label] {lid}: 요소 {len(names)}, 최근접 거리 p50 {np.median(dd):.2f} / p95 {np.percentile(dd, 95):.2f} mm")
    # 축성 골격(자세 미적용): 빗장뼈·제1갈비뼈·어깨뼈 요소만
    ax_els = []
    for nm in ("right clavicle", "left clavicle", "right first rib", "left first rib", "right scapula", "left scapula"):
        k = next(k for k, e in idx.items() if e["name"] == nm)
        mm, _ = M.load_mesh(int(k))
        ax_els.append((nm, int(k), np.asarray(mm.vertices, float)))
    av = sc["skeleton_axial"][0]
    P = np.vstack([e[2] for e in ax_els])
    Lb = np.concatenate([np.full(len(e[2]), i) for i, e in enumerate(ax_els)])
    d, i = cKDTree(P).query(av)
    sc["skeleton_axial_lab"] = (np.where(d < 3.0, Lb[i], -1), [e[0] for e in ax_els])
    # 동맥(강체 벌림 적용 요소) 중심선 — 표시 artery 정점으로 스냅
    art_v = sc["artery"][0]
    atree = cKDTree(art_v)
    vessels = {}
    for nm in ("axillary artery", "brachial artery", "radial artery", "ulnar artery", "deep brachial artery",
               "superficial palmar arterial arch", "deep palmar arch"):
        for sd in SIDES:
            side = SIDE_NAME[sd]
            k = next(k for k, e in idx.items() if e["name"] == f"{side} {nm}")
            mm, _ = M.load_mesh(int(k), side)
            Pp = pose_rigid(np.asarray(mm.vertices, float), sc["bpj"])
            cl = _centerline(Pp)
            snapped = []
            for c in cl:
                ii = atree.query_ball_point(c, 6.0)
                snapped.append(art_v[ii].mean(0) if len(ii) >= 8 else c)
            vessels[(nm, sd)] = {"fma": int(k), "pts": np.asarray(snapped), "raw": Pp[::7]}
    sc["vessels"] = vessels
    sc["fma_index_names"] = {e["name"]: int(k) for k, e in idx.items()}
    _add_veins(sc)
    _add_extra(sc)
    with open(CACHE, "wb") as fh:
        pickle.dump(sc, fh)
    log(f"[load] 캐시 저장 {CACHE.name}")
    return sc


def _add_veins(sc):
    """피하 정맥(노쪽·자쪽피부정맥)과 겨드랑정맥: BP3D 요소에 강체 벌림 적용 → 표시 vein 정점으로 스냅."""
    idx = M._bp3d_index()
    vv = sc["vein"][0]
    vt = cKDTree(vv)
    veins = {}
    for nm in ("cephalic vein", "basilic vein", "axillary vein"):
        for sd in SIDES:
            side = SIDE_NAME[sd]
            k = next(k for k, e in idx.items() if e["name"] == f"{side} {nm}")
            mm, _ = M.load_mesh(int(k), side)
            P0 = np.asarray(mm.vertices, float)
            best = None
            for Pp in (pose_rigid(P0, sc["bpj"]), P0):       # 표시 정맥은 부드러운 벌림 → 가까운 쪽
                d = vt.query(Pp[::5])[0]
                if best is None or np.median(d) < best[0]:
                    best = (float(np.median(d)), Pp)
            pts = best[1]
            # 정맥 정점 중 표시 vein 4 mm 이내만 사용(다른 자세 쪽 조각 제외)
            d = vt.query(pts)[0]
            pts = pts[d < 4.0] if (d < 4.0).sum() > 50 else pts
            veins[(nm, sd)] = {"fma": int(k), "pts_all": pts[::3], "match_p50": round(best[0], 2)}
    sc["veins"] = veins


def _add_extra(sc):
    """목갈비근(muscle_neck_anterior parts), 큰가슴근(muscle_trunk 라벨), 다른 신경 레이어 중심선, 기존 nerve_upper 튜브."""
    text, m, data = load_html_src()
    L = {x["id"]: x for x in data["layers"]}
    specs = json.loads(SPECS.read_text(encoding="utf-8"))
    ex = {"scalenes": {}, "spines": {}}
    na = L["muscle_neck_anterior"]
    v, f = R.dec(na)
    vb = R.view2bp(v)
    for p in na["parts"]:
        if p["en"] in ("scalenus anterior", "scalenus medius", "scalenus posterior"):
            sd = "A" if p["side"] == "R" else "B"
            ex["scalenes"][(p["en"], sd)] = vb[np.unique(f[p["f0"]:p["f1"]])]
    for reg in ("trunk", "head_neck", "upper"):
        v, f = R.dec(L["nerve_" + reg])
        tubes = R.split_tubes(R.view2bp(v), f)
        names = [(o["id"], s) for o in specs[reg] for s in SIDES]
        for nm, tb in zip(names, tubes):
            ex["spines"][(reg,) + nm] = {"spine": tb["spine"], "rad": tb["rad"], "v0": tb["v0"], "nv": tb["nv"]}
    # 큰가슴근: muscle_trunk 정점에 BP3D 요소(FJ1446·FJ1464 = right, M = left) 최근접 라벨(자세 전·후 중 가까운 쪽)
    idx = M._bp3d_index()
    mt = sc["muscle_trunk"][0]
    for sd in SIDES:
        k = next(k for k, e in idx.items() if e["name"] == f"{SIDE_NAME[sd]} pectoralis major")
        mm, _ = M.load_mesh(int(k), SIDE_NAME[sd])
        P0 = np.asarray(mm.vertices, float)
        P = np.vstack([P0, pose_rigid(P0, sc["bpj"])])
        d = cKDTree(P).query(mt)[0]
        ex[("pectoralis major", sd)] = mt[(d < 3.0) & ((mt[:, 0] < 0) == (sd == "A"))]
    sc["extra"] = ex


def _centerline(P, step=5.0):
    """혈관 요소 정점 → 주축(PCA) 구간 평균 중심선(곧은 혈관용)."""
    c = P.mean(0)
    u = np.linalg.svd(P - c, full_matrices=False)[2][0]
    if u[2] > 0:
        u = -u                                  # 몸쪽(위) → 먼쪽(아래)
    t = (P - c) @ u
    out = []
    for a in np.arange(t.min(), t.max() + step, step):
        m = (t >= a) & (t < a + step)
        if m.sum() >= 5:
            out.append(P[m].mean(0))
    return np.asarray(out)


# ───────────────────────── 2. 골격 기준점 측정 ─────────────────────────
FINGERS = ("thumb", "index", "middle", "ring", "little")
_ORD = {"thumb": "first", "index": "second", "middle": "third", "ring": "fourth", "little": "fifth"}


class Long:
    """긴뼈(표시 정점) 축 좌표: t = 몸쪽 끝에서 먼쪽으로 거리, (lat, ant) 단면 좌표."""

    def __init__(self, V, u, sx):
        self.V = V
        self.u = unit(u)
        ant = np.array([0.0, -1.0, 0.0])
        self.ant = unit(ant - ant @ self.u * self.u)
        lat = np.array([sx, 0.0, 0.0])
        lat = lat - lat @ self.u * self.u - lat @ self.ant * self.ant
        self.lat = unit(lat)
        self.post = -self.ant
        self.med = -self.lat
        tt = V @ self.u
        self.t0 = tt.min()
        self.t = tt - self.t0
        self.L = float(self.t.max())

    def at(self, t):
        """축 위 t 지점의 단면 중심."""
        S = self.sl(t)
        return S.mean(0)

    def sl(self, t, w=2.5):
        m = np.abs(self.t - t) < w
        while m.sum() < 12 and w < 12:
            w *= 1.5
            m = np.abs(self.t - t) < w
        return self.V[m]

    def surf(self, t, d, w=2.5):
        """t 단면에서 방향 d(단면 평면)로 가장 바깥 표면 정점."""
        S = self.sl(t, w)
        c = S.mean(0)
        d = unit(d - d @ self.u * self.u)
        return S[np.argmax((S - c) @ d)]

    def dirp(self, phi_deg):
        """뒤(0°) → 가쪽(+90°) → 앞(180°) → 안쪽(−90°) 단면 방향."""
        a = np.radians(phi_deg)
        return unit(np.cos(a) * self.post + np.sin(a) * self.lat)

    def width(self, t):
        S = self.sl(t)
        c = S.mean(0)
        q = np.column_stack([(S - c) @ self.lat, (S - c) @ self.ant])
        return float(np.ptp(q[:, 0]) + np.ptp(q[:, 1])) / 2.0


def _sphere_fit(P):
    A = np.column_stack([2 * P, np.ones(len(P))])
    b = (P ** 2).sum(1)
    x = np.linalg.lstsq(A, b, rcond=None)[0]
    return x[:3], float(np.sqrt(x[3] + x[:3] @ x[:3]))


def measure_landmarks(sc):
    """양측 표시 골격 기준점(BP3D mm). 반환 {side: {name: xyz}} + 뼈 좌표계."""
    su, sh = sc["skeleton_upper"][0], sc["skeleton_hand"][0]
    lu, nu = sc["skeleton_upper_lab"]
    lh, nh = sc["skeleton_hand_lab"]
    la, na = sc["skeleton_axial_lab"]
    av = sc["skeleton_axial"][0]
    ml, mn = sc["muscle_upper_lab"]
    mv = sc["muscle_upper"][0]
    LM, FR = {}, {}
    for sd in SIDES:
        side = SIDE_NAME[sd]
        sx = -1.0 if sd == "A" else 1.0

        def bone(nm, V=None, lab=None, names=None):
            V, lab, names = (su, lu, nu) if V is None else (V, lab, names)
            k = names.index(nm)
            return V[lab == k]

        def hb(nm):
            return bone(nm, sh, lh, nh)

        P = {}
        hum, rad, uln = bone(f"{side} humerus"), bone(f"{side} radius"), bone(f"{side} ulna")
        # 위팔뼈 축: 위 10% 중심 → 아래 10% 중심
        z = hum[:, 2]
        top, bot = hum[z > np.percentile(z, 92)].mean(0), hum[z < np.percentile(z, 8)].mean(0)
        H = Long(hum, bot - top, sx)
        prox = hum[H.t < 0.12 * H.L]
        head_pts = prox[(prox - prox.mean(0)) @ H.lat < 0]
        P["humeral_head_center"], r_head = _sphere_fit(head_pts)
        P["greater_tubercle"] = prox[np.argmax(prox @ H.lat)]
        pr2 = hum[(H.t > 0.03 * H.L) & (H.t < 0.12 * H.L)]
        P["lesser_tubercle"] = pr2[np.argmax(pr2 @ H.ant)]
        w_shaft = H.width(0.45 * H.L)
        tt = np.arange(0.10 * H.L, 0.32 * H.L, 2.0)
        ws = np.array([H.width(t) for t in tt])
        t_sn = float(tt[np.argmax(ws <= 1.25 * w_shaft)]) if np.any(ws <= 1.25 * w_shaft) else 0.2 * H.L
        P["surgical_neck_center"] = H.at(t_sn)
        P["surgical_neck_posterior"] = H.surf(t_sn, H.post)
        P["surgical_neck_lateral"] = H.surf(t_sn, H.lat)
        P["surgical_neck_medial"] = H.surf(t_sn, H.med)
        P["surgical_neck_anterior"] = H.surf(t_sn, H.ant)
        dist = hum[H.t > 0.85 * H.L]
        P["medial_epicondyle"] = dist[np.argmax(dist @ H.med)]
        P["lateral_epicondyle"] = dist[np.argmax(dist @ H.lat)]
        near_me = hum[np.linalg.norm(hum - P["medial_epicondyle"], axis=1) < 10.0]
        P["medial_epicondyle_posterior"] = near_me[np.argmax(near_me @ H.post)]
        t_ep = float(0.5 * (P["medial_epicondyle"] + P["lateral_epicondyle"]) @ H.u - H.t0)
        P["t_epicondyle"] = np.array([t_ep, t_sn, H.L])        # (위관절융기 t, 외과목 t, 위팔뼈 길이) mm
        # 노신경고랑: 위팔뼈 몸통 뒤면을 안쪽 뒤 → 가쪽으로 비스듬히(표준 주행 각도로 단면 표면점 측정)
        groove = []
        for f_, ph in ((0.28, -55.0), (0.33, -40.0), (0.38, -25.0), (0.43, -10.0), (0.48, 5.0), (0.53, 20.0),
                       (0.58, 35.0), (0.62, 50.0)):
            groove.append(H.surf(f_ * H.L, H.dirp(ph)))
        P["radial_groove"] = np.asarray(groove)
        t_sep = t_ep - 100.0                       # 가쪽위관절융기 약 10 cm 위: 가쪽근육사이막 관통
        P["lateral_septum_point"] = H.surf(t_sep, H.lat)
        P["lateral_supracondylar_anterior"] = H.surf(t_ep - 35.0, H.dirp(135.0))
        P["humerus_anterior_distal"] = H.surf(t_ep - 12.0, H.ant)
        P["humerus_mid_medial"] = H.surf(0.5 * H.L, H.med)
        P["humerus_mid_center"] = H.at(0.5 * H.L)
        P["deltoid_region_lateral"] = H.surf(0.30 * H.L, H.lat)
        FR[("hum", sd)] = H
        # 아래팔 축: 팔꿈치(위관절융기 중점) → 손목(노·자뼈 먼쪽 끝 중점)
        elb = 0.5 * (P["medial_epicondyle"] + P["lateral_epicondyle"])
        uz = uln @ unit(bot - top)
        rz = rad @ unit(bot - top)
        wr = 0.5 * (rad[rz > np.percentile(rz, 97)].mean(0) + uln[uz > np.percentile(uz, 97)].mean(0))
        Fa = Long(np.vstack([rad, uln]), wr - elb, sx)
        Rb, Ub = Long(rad, wr - elb, sx), Long(uln, wr - elb, sx)
        FR[("fore", sd)], FR[("rad", sd)], FR[("uln", sd)] = Fa, Rb, Ub
        P["elbow_center"], P["wrist_center"] = elb, wr
        top_u = uln[Ub.t < 8.0]
        P["olecranon"] = top_u[np.argmax(top_u @ Ub.post)]
        P["radial_head_center"] = Rb.at(4.0)
        tn = np.arange(8.0, 26.0, 1.0)
        t_neck = float(tn[np.argmin([Rb.width(t) for t in tn])])
        P["radial_neck_center"] = Rb.at(t_neck)
        P["radial_neck_lateral"] = Rb.surf(t_neck, Rb.lat)
        P["radial_neck_posterior"] = Rb.surf(t_neck, Rb.post)
        P["radial_neck_anterior"] = Rb.surf(t_neck, Rb.ant)
        P["radial_head_anterior"] = Rb.surf(4.0, Rb.ant)
        dr = rad[Rb.t > Rb.L - 10.0]
        P["radial_styloid"] = dr[np.argmax(dr @ Rb.u + 0.5 * (dr @ Rb.lat))]
        du = uln[Ub.t > Ub.L - 8.0]
        P["ulnar_styloid"] = du[np.argmax(du @ Ub.u)]
        P["ulna_distal_medial"] = Ub.surf(Ub.L - 25.0, Ub.med)
        P["ulna_distal_posterior"] = Ub.surf(Ub.L - 12.0, Ub.post)
        P["radius_distal_lateral"] = Rb.surf(Rb.L - 75.0, Rb.lat)
        # 뼈사이막: 노·자뼈 마주 보는 면 중점(아래팔 길이 비율)
        mem = []
        for f_ in (0.2, 0.35, 0.5, 0.65, 0.8, 0.92):
            t_ = f_ * Fa.L
            pr = Rb.surf(t_ + (Fa.t0 - Rb.t0), Rb.med)
            pu = Ub.surf(t_ + (Fa.t0 - Ub.t0), Ub.lat)
            mem.append(0.5 * (pr + pu))
        P["interosseous_membrane"] = np.asarray(mem)
        # 손목뼈 결절·손목굴·Guyon관 (손바닥 = 앞 −Y)
        ant = np.array([0.0, -1.0, 0.0])
        for nm, key in (("scaphoid", "scaphoid_tubercle"), ("trapezium", "trapezium_tubercle"),
                        ("pisiform", "pisiform"), ("hamate", "hamate_hook"), ("capitate", "capitate_anterior"),
                        ("lunate", "lunate_anterior")):
            V = hb(f"{side} {nm}" if nm != "triquetral" else f"{side} triquetral")
            P[key] = V[np.argmax(V @ ant)]
            P[nm + "_center"] = V.mean(0)
        # 손 좌표계: 손목(달 뼈 중심) → 셋째 손허리뼈 머리, 가쪽 = 엄지 쪽
        mcs = {f: hb(f"{side} {_ORD[f]} metacarpal bone") for f in FINGERS}
        mc3 = mcs["middle"]
        u_h = unit(mc3.mean(0) - P["lunate_center"])
        mc3_head = mc3[np.argmax(mc3 @ u_h)]
        lat_h = unit(mcs["thumb"].mean(0) - mcs["little"].mean(0))
        lat_h = unit(lat_h - lat_h @ u_h * u_h)
        ant_h = unit(np.cross(u_h, lat_h))
        if ant_h @ ant < 0:
            ant_h = -ant_h
        FR[("hand", sd)] = {"u": u_h, "lat": lat_h, "ant": ant_h}
        P["mc3_head"] = mc3_head
        roof_p = 0.5 * (P["scaphoid_tubercle"] + P["pisiform"])
        roof_d = 0.5 * (P["trapezium_tubercle"] + P["hamate_hook"])
        P["carpal_tunnel_proximal"] = roof_p + 0.4 * (P["lunate_anterior"] - roof_p)
        P["carpal_tunnel_distal"] = roof_d + 0.4 * (P["capitate_anterior"] - roof_d)
        P["guyon_proximal"] = P["pisiform"] + 6.0 * lat_h + 2.0 * ant_h
        P["guyon_distal"] = P["hamate_hook"] - 3.0 * lat_h + 2.5 * ant_h
        # 손허리뼈·손가락뼈: 축·끝점·단면 크기, 손가락별 바닥쪽 방향
        fing = {}
        for f in FINGERS:
            chain = [("mc", mcs[f]), ("pp", hb(f"proximal phalanx of {side} {f} finger" if f != "thumb" else f"proximal phalanx of {side} thumb"))]
            if f != "thumb":
                chain.append(("mp", hb(f"middle phalanx of {side} {f} finger")))
            chain.append(("dp", hb(f"distal phalanx of {side} {f} finger" if f != "thumb" else f"distal phalanx of {side} thumb")))
            bones = []
            for j, (bn, V) in enumerate(chain):
                c = V.mean(0)
                a = np.linalg.svd(V - c, full_matrices=False)[2][0]
                ref = (chain[j + 1][1].mean(0) - c) if j + 1 < len(chain) else (c - chain[j - 1][1].mean(0))
                if a @ ref < 0:
                    a = -a
                tt = (V - c) @ a
                bones.append({"name": bn, "V": V, "c": c, "a": a, "p0": c + a * tt.min(), "p1": c + a * tt.max(),
                              "len": float(np.ptp(tt))})
            # 손가락 측면축 s(노쪽), 바닥쪽 p
            if f == "thumb":
                tow = unit(mcs["index"].mean(0) - bones[0]["c"])
                for b in bones:
                    pp_ = unit(tow - tow @ b["a"] * b["a"])
                    b["p"] = unit(0.75 * pp_ + 0.25 * unit(ant_h - ant_h @ b["a"] * b["a"]))
                    s = unit(np.cross(b["a"], b["p"]))
                    b["s"] = s if s @ ant_h > 0 else -s           # 엄지 노쪽 모서리 = 앞쪽(해부학 자세)
            else:
                sgn = None
                for b in bones:
                    s = unit(lat_h - lat_h @ b["a"] * b["a"])
                    p = unit(np.cross(b["a"], s))
                    if sgn is None:
                        sgn = 1.0 if p @ ant_h > 0 else -1.0
                    b["s"], b["p"] = s, sgn * p
            for b in bones:
                q = b["V"] - b["c"]
                b["ws"] = float(np.percentile(np.abs(q @ b["s"]), 95))
                b["hp"] = float(np.percentile(q @ b["p"], 98))
                b["hd"] = float(np.percentile(-(q @ b["p"]), 98))
            fing[f] = bones
            P[f"{f}_mc_head"] = bones[0]["p1"]
            P[f"{f}_mc_base"] = bones[0]["p0"]
            P[f"{f}_dp_tip"] = bones[-1]["p1"]
            for b in bones[1:]:
                P[f"{f}_{b['name']}_mid"] = 0.5 * (b["p0"] + b["p1"])
        FR[("fingers", sd)] = fing
        # 빗장뼈·제1갈비뼈·부리돌기
        cl = av[la == na.index(f"{side} clavicle")]
        P["clavicle_mid"] = cl[np.argsort(np.abs(cl[:, 0] - np.median(cl[:, 0])))[:40]].mean(0)
        cm = cl[np.abs(cl[:, 0] - P["clavicle_mid"][0]) < 6]
        P["clavicle_mid_posterior"] = cm[np.argmax(cm[:, 1])]
        P["clavicle_mid_inferior"] = cm[np.argmin(cm[:, 2])]
        r1 = av[la == na.index(f"{side} first rib")]
        lat_r1 = r1[np.argsort(-(sx * r1[:, 0]))[:60]]
        P["first_rib_lateral_top"] = lat_r1[np.argmax(lat_r1[:, 2])]
        # 제1갈비뼈 위면(빗장뼈 중간 X 근처에서 가장 높은 점)
        near = r1[np.abs(r1[:, 0] - (P["clavicle_mid"][0] + sx * -10.0)) < 8.0]
        P["first_rib_superior"] = near[np.argmax(near[:, 2])] if len(near) else P["first_rib_lateral_top"]
        FR[("rib1", sd)], FR[("clav", sd)] = r1, cl
        scp = av[la == na.index(f"{side} scapula")]
        cand = scp[scp[:, 1] < np.percentile(scp[:, 1], 3)]
        P["coracoid_tip"] = cand[np.argmin(cand[:, 1])]
        LM[sd] = {k: np.asarray(v, float) for k, v in P.items()}
        # 근육 중심(표시 정점 라벨)
        mus = {}
        for k, nm in enumerate(mn):
            V = mv[ml == k]
            if len(V) == 0:
                continue
            if (V[:, 0].mean() < 0) != (sd == "A"):
                continue
            key = nm.replace("right ", "").replace("left ", "").replace(" of right hand", "").replace(" of left hand", "")
            mus[key] = np.vstack([mus[key], V]) if key in mus else V
        FR[("muscles", sd)] = mus
    return LM, FR


# ───────────────────────── 3. 주행 규칙(경로) ─────────────────────────
def _interp_curve(pts, tv, t):
    o = np.argsort(tv)
    return np.array([np.interp(t, tv[o], pts[o, k]) for k in range(3)])


class SideCtx:
    """한쪽 팔의 기준점·뼈 좌표계·근육·혈관 + 경로 보조 함수."""

    def __init__(self, sc, LM, FR, sd, solid):
        self.sd, self.sx = sd, (-1.0 if sd == "A" else 1.0)
        self.P = LM[sd]
        self.H, self.Fa, self.Rb, self.Ub = FR[("hum", sd)], FR[("fore", sd)], FR[("rad", sd)], FR[("uln", sd)]
        self.hf, self.fing, self.mus = FR[("hand", sd)], FR[("fingers", sd)], FR[("muscles", sd)]
        self.rib1, self.clav = FR[("rib1", sd)], FR[("clav", sd)]
        self.sc, self.solid, self.ex = sc, solid, sc["extra"]
        self.art = {nm: sc["vessels"][(nm, sd)]["pts"] for nm, s_ in sc["vessels"] if s_ == sd}
        self.vein = {nm: sc["veins"][(nm, sd)]["pts_all"] for nm, s_ in sc["veins"] if s_ == sd}
        # 겨드랑·위팔동맥 연속 중심선(몸쪽 → 먼쪽, 호길이 s)
        ax_, br_ = self.art["axillary artery"], self.art["brachial artery"]
        axbr = np.vstack([ax_, br_[np.linalg.norm(br_ - ax_[-1], axis=1) > 4.0]])
        self.axbr = R.resample_arclength(axbr, max(20, int(np.linalg.norm(np.diff(axbr, axis=0), axis=1).sum() / 3.0)))
        self.axbr_s = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(self.axbr, axis=0), axis=1))]
        allm = np.vstack(list(self.mus.values()))
        self._fpol = self._polar(self.Fa, allm)
        self._vpol = {nm: self._polar(self.H, self.vein[nm]) for nm in ("cephalic vein", "basilic vein")}

    # ── 좌표 보조
    def _polar(self, B_, p):
        t = p @ B_.u - B_.t0
        tc = np.clip(t, 1.0, B_.L - 1.0)
        grid = np.arange(0.0, B_.L + 4.0, 4.0)
        cen = np.array([B_.at(min(max(g, 1.0), B_.L - 1.0)) for g in grid])
        c = np.column_stack([np.interp(tc, grid, cen[:, k]) for k in range(3)])
        r = p - c
        r = r - (r @ B_.u)[:, None] * B_.u
        ang = np.degrees(np.arctan2(r @ B_.lat, r @ B_.post))
        return t, np.linalg.norm(r, axis=1), ang

    def tH(self, p):
        return float(np.asarray(p) @ self.H.u - self.H.t0)

    def tF(self, p):
        return float(np.asarray(p) @ self.Fa.u - self.Fa.t0)

    def hpt(self, t, phi, r):
        return self.H.at(t) + self.H.dirp(phi) * r

    def hsurf(self, t, phi, gap):
        d = self.H.dirp(phi)
        return self.H.surf(t, d) + d * gap

    def fsurf(self, B_, t, phi, gap):
        d = B_.dirp(phi)
        return B_.surf(t, d) + d * gap

    def env_arm(self, t):
        """위팔 피하 깊이 = 같은 높이 노쪽·자쪽피부정맥의 위팔뼈 축 거리(표시 vein). 위팔 근육(두갈래·세갈래·어깨세모근)
        BP3D 메쉬가 없고 SMPL-X 피부가 위팔뼈 기준 안쪽으로 약 20 mm 어긋나 있어(가쪽 15 mm·안쪽 59 mm) 둘 다 쓸 수 없다."""
        rs = []
        for nm, (tv, r, a) in self._vpol.items():
            m = np.abs(tv - t) < 10.0
            if m.sum() >= 5:
                rs.append(float(np.median(r[m])))
        return float(np.clip(np.mean(rs) if rs else 30.0, 24.0, 40.0))

    def sub_arm(self, t, phi, depth=3.0):
        return self.hpt(t, phi, self.env_arm(t) - depth)

    def menv_fore(self, t, phi, w=6.0, sector=25.0):
        tv, r, a = self._fpol
        m = (np.abs(tv - t) < w) & (np.abs(((a - phi + 180.0) % 360.0) - 180.0) < sector)
        if m.sum() < 3:
            return None
        return float(r[m].max())

    def sub_fore(self, t, phi, gap=2.0):
        """아래팔 피하: 같은 단면·방향 근육 외곽(표시 muscle_upper) + gap(1.5~3 mm 규칙)."""
        rr = self.menv_fore(t, phi)
        if rr is None:
            d = self.Fa.dirp(phi)
            return self.Fa.surf(t, d) + d * 8.0
        return self.Fa.at(t) + self.Fa.dirp(phi) * (rr + gap)

    def mslice(self, nm, B_, t, w=6.0):
        V = self.mus[nm]
        tv = V @ B_.u - B_.t0
        m = np.abs(tv - t) < w
        while m.sum() < 8 and w < 30:
            w *= 1.5
            m = np.abs(tv - t) < w
        return V[m]

    def mcent(self, nm, B_, t):
        return self.mslice(nm, B_, t).mean(0)

    def msurf(self, nm, B_, t, d, gap=2.0):
        S = self.mslice(nm, B_, t)
        d = unit(d)
        return S[np.argmax(S @ d)] + d * gap

    # ── 혈관
    def axbr_at(self, s):
        return np.array([np.interp(s, self.axbr_s, self.axbr[:, k]) for k in range(3)])

    def axbr_frame(self, s):
        p0, p1 = self.axbr_at(s - 4.0), self.axbr_at(s + 4.0)
        tg = unit(p1 - p0)
        post = np.array([0.0, 1.0, 0.0])
        post = unit(post - post @ tg * tg)
        lat = self.H.lat - self.H.lat @ tg * tg - self.H.lat @ post * post
        return tg, unit(lat), post

    def axbr_off(self, s, lat=0.0, post=0.0):
        tg, la, po = self.axbr_frame(s)
        return self.axbr_at(s) + la * lat + po * post

    def axbr_s_at_tH(self, t):
        tv = self.axbr @ self.H.u - self.H.t0
        return float(np.interp(t, tv, self.axbr_s)) if np.all(np.diff(tv) > -1.0) else \
            float(self.axbr_s[np.argmin(np.abs(tv - t))])

    def vessel_at(self, nm, B_, t):
        pts = self.art[nm]
        return _interp_curve(pts, pts @ B_.u - B_.t0, t)

    # ── 손가락
    def dig(self, f, bi, frac, sigma, palmar=True, gap=1.6, side_k=0.85, depth_k=0.6):
        b = self.fing[f][bi]
        tt = (b["V"] - b["c"]) @ b["a"]
        tq = tt.min() + frac * np.ptp(tt)
        S = b["V"][np.abs(tt - tq) < 2.5]
        if len(S) < 6:
            S = b["V"][np.argsort(np.abs(tt - tq))[:12]]
        cs = S.mean(0)
        q = S - cs
        pd_ = b["p"] if palmar else -b["p"]
        ws = float(np.abs(q @ b["s"]).max())
        h = float((q @ pd_).max())
        return cs + sigma * b["s"] * (side_k * ws + gap) + pd_ * (depth_k * h + gap)

    def dig_tip(self, f, sigma):
        b = self.fing[f][-1]
        return b["p1"] - b["a"] * 1.8 + b["p"] * 2.2 + sigma * b["s"] * 1.2

    def web(self, fa, fb):
        """손가락 사이(fa, fb) 온바닥쪽손가락신경 갈림점: 손허리뼈 머리 사이 중점의 바닥쪽 5 mm, 몸쪽 6 mm."""
        ha = self.fing[fa][1]["p0"] if fa == "thumb" else self.fing[fa][0]["p1"]
        hb_ = self.fing[fb][0]["p1"]
        hp = max(self.fing[fa][0]["hp"], self.fing[fb][0]["hp"])
        return 0.5 * (ha + hb_) + self.hf["ant"] * (hp + 5.0) - self.hf["u"] * 6.0

    def mc_mid(self, f, palmar=True, gap=4.0, frac=0.5):
        b = self.fing[f][0]
        c = b["p0"] + b["a"] * b["len"] * frac
        d = b["p"] if palmar else -b["p"]
        return c + d * ((b["hp"] if palmar else b["hd"]) + gap)


def _foramen(solid, z0, sx):
    """R(3.5절) 후지 재구성과 같은 방법: 척추관 중심 Y(정중 주사) 기준 X 12~30·Y ±8·Z ±8 격자에서 골 이격 최대점."""
    cy, _ = R._canal_y(solid, z0)
    if not np.isfinite(cy):
        cy = -55.0
    gx, gy, gz = np.meshgrid(sx * np.arange(12.0, 31.0, 2.0), np.arange(cy - 8.0, cy + 9.0, 2.0),
                             np.arange(z0 - 8.0, z0 + 9.0, 2.0), indexing="ij")
    G = np.column_stack([gx.ravel(), gy.ravel(), gz.ravel()])
    s, _ = solid.signed(G)
    score = np.minimum(s, 6.0) - 0.08 * np.abs(np.abs(G[:, 0]) - 20.0) - 0.05 * np.abs(G[:, 2] - z0)
    return G[np.argmax(score)]


def _br(key, kr, en, pts, parent=None, basis="", r=None):
    return {"key": key, "kr": kr, "en": en, "pts": np.asarray(pts, float), "parent": parent, "basis": basis, "r": r}


def build_routes(c: SideCtx):
    """4절 주행 기준(표준 해부학) → 신경 id별 분지 목록. 모든 좌표는 이 쪽 표시 골격에서 측정한 기준점·뼈 좌표계에서 만든다.

    parent = (신경 id, 분지 key) — 분지 첫 점은 모신경 경로 위의 점(보정 후 다시 붙임).
    parent = ("ext", 레이어, 신경 id) — 다른 신경 레이어(nerve_trunk) 중심선에 붙는 시작점."""
    P, H, Fa, Rb, Ub, hf, sx = c.P, c.H, c.Fa, c.Rb, c.Ub, c.hf, c.sx
    t_ep, t_sn, Lh = (float(x) for x in P["t_epicondyle"])
    rt = {}
    # ── 팔신경얼기: 뿌리(C5~T1) → 목갈비근 사이 → 제1갈비뼈 위·빗장뼈 뒤 → 겨드랑동맥 둘째 부분 둘레 신경다발
    sp = c.ex["spines"]
    c8 = sp[("trunk", "post_ramus_c8", c.sd)]["spine"][0]
    t1 = sp[("trunk", "post_ramus_t1", c.sd)]["spine"][0]
    roots = {"C8": c8, "T1": t1}
    for k, nm in enumerate(("C7", "C6", "C5")):
        roots[nm] = _foramen(c.solid, float(c8[2]) + 18.0 * (k + 1), sx)
    AS, MS = c.ex["scalenes"][("scalenus anterior", c.sd)], c.ex["scalenes"][("scalenus medius", c.sd)]

    def gap_at(z):
        a_, m_ = AS[np.abs(AS[:, 2] - z) < 5], MS[np.abs(MS[:, 2] - z) < 5]
        if len(a_) < 5 or len(m_) < 5:
            return None
        return 0.5 * (a_.mean(0) + m_.mean(0))

    r1 = c.rib1
    as_low = AS[np.argmin(AS[:, 2])]                                  # 앞목갈비근 닿는 곳(제1갈비뼈 목갈비근결절)
    band = r1[np.abs(r1[:, 0] - (as_low[0] + sx * 12.0)) < 5.0]
    rib_top = band[np.argmax(band[:, 2])] if len(band) else P["first_rib_superior"]
    T0 = rib_top + np.array([0.0, 4.0, 6.0])                           # 제1갈비뼈 위면 위, 앞목갈비근 닿는 곳 가쪽 12 mm
    # 겨드랑동맥 둘째 부분 = 작은가슴근이 앞을 덮는 구간
    pm = c.mus["pectoralis minor"]
    cover = []
    for s_ in c.axbr_s:
        a_ = c.axbr_at(s_)
        rel = pm - a_
        perp = np.linalg.norm(rel - np.outer(rel @ np.array([0, -1.0, 0]), np.array([0, -1.0, 0])), axis=1)
        cover.append(np.any((perp < 12.0) & (rel[:, 1] < -3.0)))
    cover = np.asarray(cover)
    if cover.any():
        s2a, s2b = float(c.axbr_s[np.argmax(cover)]), float(c.axbr_s[len(cover) - 1 - np.argmax(cover[::-1])])
    else:
        s0 = float(c.axbr_s[np.argmin(np.linalg.norm(c.axbr - P["coracoid_tip"], axis=1))])
        s2a, s2b = s0 - 10.0, s0 + 15.0
    s2b = min(s2b, s2a + 45.0)
    c.s2 = (s2a, s2b)
    SP = c.axbr_off(s2a - 6.0, post=7.0, lat=2.0)                      # 신경다발 갈림(둘째 부분 몸쪽, 동맥 뒤)
    clav_back = P["clavicle_mid_posterior"] + np.array([0.0, 7.0, -7.0])
    sm = 0.5 * (s2a + s2b)
    br = []
    for nm in ("C5", "C6", "C7", "C8", "T1"):
        f0 = roots[nm]
        g = gap_at(f0[2] - 8.0)
        pts = [f0, f0 + np.array([sx * 8.0, -3.0, -3.0])]
        if g is not None:
            pts.append(g + np.array([sx * 3.0, 0.0, 0.0]))
        pts.append(T0 + np.array([0.0, 0.0, 3.0 * (2 - ("C5", "C6", "C7", "C8", "T1").index(nm))]))
        br.append(_br(f"root_{nm}", f"{nm} 뿌리", f"{nm} root", pts,
                      parent=("ext", "nerve_trunk", f"post_ramus_{nm.lower()}") if nm in ("C8", "T1") else None,
                      basis=f"{nm} 척추사이구멍(" + ("nerve_trunk 후지 시작점 공유" if nm in ("C8", "T1") else
                                               "R 후지 재구성과 같은 골 이격 최대 격자 탐색, C8 위 18 mm 간격") +
                      ") → 앞·중간목갈비근 사이(표시 muscle_neck_anterior) → 제1갈비뼈 위", r=(1.5, 1.8)))
    br.insert(0, _br("trunks", "줄기·갈래", "trunks and divisions",
                     [T0, 0.5 * (T0 + clav_back) + np.array([0.0, 2.0, 0.0]), clav_back,
                      c.axbr_off(max(s2a - 25.0, 2.0), post=8.0, lat=3.0), SP],
                     parent=None, basis="제1갈비뼈 위(앞목갈비근 닿는 곳 가쪽) → 빗장뼈 중간 뒤 → 겨드랑동맥 첫째 부분 뒤위", r=(2.2, 2.0)))
    br.append(_br("lateral_cord", "가쪽신경다발", "lateral cord", [SP, c.axbr_off(sm, lat=7.0), c.axbr_off(s2b, lat=7.0)],
                  parent=("brachial_plexus", "trunks"), basis="겨드랑동맥 둘째 부분(작은가슴근 뒤) 가쪽", r=(1.8, 1.6)))
    br.append(_br("medial_cord", "안쪽신경다발", "medial cord", [SP, c.axbr_off(sm, lat=-7.0, post=2.0), c.axbr_off(s2b, lat=-7.0, post=1.0)],
                  parent=("brachial_plexus", "trunks"), basis="겨드랑동맥 둘째 부분 안쪽", r=(1.8, 1.6)))
    br.append(_br("posterior_cord", "뒤신경다발", "posterior cord", [SP, c.axbr_off(sm, post=8.0), c.axbr_off(s2b, post=8.0)],
                  parent=("brachial_plexus", "trunks"), basis="겨드랑동맥 둘째 부분 뒤", r=(1.9, 1.7)))
    rt["brachial_plexus"] = br
    LC, MC, PC = br[-3]["pts"][-1], br[-2]["pts"][-1], br[-1]["pts"][-1]
    c.cords = {"LC": LC, "MC": MC, "PC": PC, "SP": SP, "T0": T0}

    # ── 가슴근신경·빗장밑신경·긴가슴신경
    pmj = c.ex[("pectoralis major", c.sd)]
    cx = float(P["clavicle_mid"][0])

    def pm_deep(z0, z1, xk):
        V = pmj[(pmj[:, 2] > z0) & (pmj[:, 2] < z1) & (np.abs(pmj[:, 0] - xk) < 18.0)]
        if len(V) < 5:
            V = pmj[(pmj[:, 2] > z0 - 20) & (pmj[:, 2] < z1 + 20)]
        return V[np.argmax(V[:, 1])] + np.array([0.0, 2.5, 0.0])

    pm_top = pm[np.argmax(pm[:, 2])]
    lpn_end = pm_deep(1285.0, 1315.0, cx * 1.15)
    rt["lateral_pectoral_nerve"] = [_br("main", "", "", [br[-3]["pts"][1], c.axbr_off(s2a - 8.0, lat=4.0, post=-7.0),
                                                        pm_top + np.array([sx * -6.0, -6.0, 6.0]), lpn_end],
                                        parent=("brachial_plexus", "lateral_cord"),
                                        basis="가쪽신경다발 → 겨드랑동맥 앞 → 작은가슴근 위모서리 안쪽(빗장가슴근막) → 큰가슴근 아래(깊은)면(표시 muscle_trunk 큰가슴근)")]
    mpn_end = pm_deep(1245.0, 1280.0, cx * 1.35)
    rt["medial_pectoral_nerve"] = [_br("main", "", "", [br[-2]["pts"][1], c.axbr_off(sm, lat=-4.0, post=-8.0),
                                                       pm.mean(0), mpn_end],
                                       parent=("brachial_plexus", "medial_cord"),
                                       basis="안쪽신경다발 → 겨드랑동맥 앞 → 작은가슴근 관통(근육 중심) → 큰가슴근 아래면")]
    scl = c.mus["subclavius"]
    scl_post = scl[np.argsort(-scl[:, 1])[:30]].mean(0) + np.array([0.0, 3.0, 0.0])
    rt["subclavian_nerve"] = [_br("main", "", "", [br[0]["pts"][0] + np.array([0, 0, 0.0]), T0 + np.array([sx * 4.0, -10.0, 4.0]),
                                                  scl_post], parent=("brachial_plexus", "trunks"),
                                  basis="위줄기(제1갈비뼈 위 줄기 시작) → 앞으로 → 빗장밑근 뒤면(표시 muscle_upper)")]
    sa = c.mus["serratus anterior"]
    dsa = unit(np.array([sx, 0.35, 0.0]))
    lt = []
    for z in (1290.0, 1255.0, 1220.0, 1185.0, 1150.0):
        S = sa[np.abs(sa[:, 2] - z) < 6.0]
        if len(S):
            lt.append(S[np.argmax(S @ dsa)] + dsa * 2.5)
    c6 = rt["brachial_plexus"][2]["pts"]
    msc = MS[np.abs(MS[:, 2] - (T0[2] + 14.0)) < 6.0]
    ms_pt = msc.mean(0) if len(msc) else c6[-2]
    rt["long_thoracic_nerve"] = [_br("main", "", "", [c6[1], ms_pt, T0 + np.array([sx * 2.0, 14.0, -6.0]),
                                                     0.5 * (T0 + lt[0]) + np.array([0.0, 10.0, 0.0])] + lt,
                                     parent=("brachial_plexus", "root_C6"),
                                     basis="C5~C7 뿌리(C6 뿌리에서 시작) → 중간목갈비근 → 팔신경얼기·겨드랑혈관 뒤 → 앞톱니근 바깥면(겨드랑중간선 약간 뒤, 표시 muscle_upper)")]

    # ── 근육피부신경·가쪽아래팔피부신경
    cb = c.mus["coracobrachialis"]
    cbt = cb @ H.u - H.t0
    cb_mid = cb[np.abs(cbt - np.percentile(cbt, 45)) < 6.0].mean(0)
    bra_t = [0.55 * Lh, 0.70 * Lh, 0.82 * Lh]
    mcn = [LC, c.axbr_off(s2b + 12.0, lat=9.0, post=-2.0), cb_mid]
    for t_ in bra_t:
        mcn.append(c.msurf("brachialis", H, t_, H.dirp(160.0), gap=3.0))
    lacn0 = c.msurf("brachialis", H, t_ep - 22.0, H.dirp(145.0), gap=5.0)
    mcn.append(lacn0)
    rt["musculocutaneous_nerve"] = [_br("main", "", "", mcn, parent=("brachial_plexus", "lateral_cord"),
                                        basis="가쪽신경다발 → 부리위팔근 관통(근육 중심 높이) → 위팔근 앞면 + 3 mm(위팔두갈래근과 위팔근 사이, "
                                              "두갈래근 메쉬 없음) → 팔꿈치 위 위팔두갈래근 힘줄 가쪽(위관절융기 22 mm 위 앞가쪽, 위팔근 앞가쪽 면 + 5 mm)")]
    lacn = [lacn0]
    for f_, ph in ((0.08, 145.0), (0.25, 140.0), (0.45, 130.0), (0.65, 120.0), (0.85, 110.0), (0.97, 110.0)):
        lacn.append(c.sub_fore(f_ * Fa.L, ph, 2.0))
    rt["lateral_antebrachial_cutaneous_nerve"] = [_br("main", "", "", lacn, parent=("musculocutaneous_nerve", "main"),
                                                      basis="근육피부신경 끝 → 아래팔 앞가쪽 피하(같은 단면 근육 외곽 + 2 mm, 노쪽피부정맥 쪽)")]

    # ── 안쪽위팔·안쪽아래팔피부신경, 갈비사이위팔신경
    axv = c.vein["axillary vein"]
    axv_pt = axv[np.argmin(np.linalg.norm(axv - MC, axis=1))]
    mbcn = [MC, axv_pt + np.array([0.0, 2.0, -7.0])]                   # 겨드랑정맥 안쪽(벌림 자세에서 아래)
    for t_, ph in ((0.25, -105.0), (0.40, -110.0), (0.55, -110.0), (0.72, -115.0)):
        mbcn.append(c.sub_arm(t_ * Lh, ph))
    rt["medial_brachial_cutaneous_nerve"] = [_br("main", "", "", mbcn, parent=("brachial_plexus", "medial_cord"),
                                                 basis="안쪽신경다발 → 겨드랑정맥 안쪽(아래) → 위팔 안쪽 피하(깊이 = 같은 높이 피부정맥 축 거리 − 3 mm)")]
    macn = [MC, c.axbr_off(c.axbr_s_at_tH(0.22 * Lh), lat=-7.0, post=-2.0), c.axbr_off(c.axbr_s_at_tH(0.38 * Lh), lat=-7.0, post=-3.0)]
    bas = c.vein["basilic vein"]
    for t_ in (0.55 * Lh, 0.72 * Lh, 0.88 * Lh):
        tv = bas @ H.u - H.t0
        m_ = np.abs(tv - t_) < 8.0
        macn.append(bas[m_].mean(0) + H.dirp(-150.0) * 3.0 if m_.sum() > 5 else c.sub_arm(t_, -120.0))
    macn.append(c.hsurf(t_ep, -140.0, 14.0))
    for f_, ph in ((0.15, -135.0), (0.35, -125.0), (0.55, -120.0), (0.75, -120.0), (0.93, -125.0)):
        macn.append(c.sub_fore(f_ * Fa.L, ph, 2.0))
    rt["medial_antebrachial_cutaneous_nerve"] = [_br("main", "", "", macn, parent=("brachial_plexus", "medial_cord"),
                                                     basis="안쪽신경다발 → 위팔동맥 안쪽 → 위팔 중간에서 자쪽피부정맥(표시 vein)과 함께 피하 → "
                                                           "안쪽위관절융기 앞 → 아래팔 앞안쪽 피하(근육 외곽 + 2 mm)")]
    ic2 = sp[("trunk", "intercostal_n_2", c.sd)]["spine"]
    ic_start = ic2[np.argmax(sx * ic2[:, 0])]
    icb = [ic_start, ic_start + np.array([sx * 18.0, 6.0, -4.0])]
    for t_, ph in ((0.12, -95.0), (0.22, -80.0), (0.34, -70.0), (0.46, -65.0)):
        icb.append(c.sub_arm(t_ * Lh, ph))
    rt["intercostobrachial_nerve"] = [_br("main", "", "", icb, parent=("ext", "nerve_trunk", "intercostal_n_2"),
                                          basis="제2갈비사이신경(nerve_trunk intercostal_n_2) 가쪽 끝(가쪽피부가지) → 겨드랑 바닥 가로질러 → "
                                                "위팔 안쪽 뒤 피하")]

    # ── 겨드랑신경·위가쪽위팔피부신경
    need_ax = 1.5 + MARGIN + 1.0
    qs = P["surgical_neck_medial"] + H.med * 9.0 + H.post * 9.0 + H.u * 4.0   # 네모공간(외과목 안쪽 아래·뒤)
    ax_post = P["surgical_neck_posterior"] + H.post * need_ax
    ax_pl = c.hsurf(t_sn, 55.0, need_ax + 0.5)
    ax_lat = c.hsurf(t_sn - 2.0, 95.0, 9.0)
    ax_ant = c.hsurf(t_sn - 4.0, 140.0, 10.0)
    rt["axillary_nerve"] = [_br("main", "", "", [PC, c.axbr_off(s2b + 8.0, post=12.0, lat=-3.0), qs, ax_post, ax_pl, ax_lat, ax_ant],
                                parent=("brachial_plexus", "posterior_cord"),
                                basis="뒤신경다발 → 네모공간(외과목 안쪽·뒤) → 위팔뼈 외과목 뒤를 감아(뼈면 + 링 반지름 + 2.2 mm) → "
                                      "가쪽 → 어깨세모근 아래면(앞갈래, 뼈 + 9~10 mm; 어깨세모근 메쉬 없음)")]
    rt["superior_lateral_brachial_cutaneous_nerve"] = [_br("main", "", "", [ax_pl, c.hsurf(t_sn + 15.0, 50.0, 14.0),
                                                                           c.sub_arm(0.30 * Lh, 65.0), c.sub_arm(0.40 * Lh, 85.0)],
                                                           parent=("axillary_nerve", "main"),
                                                           basis="겨드랑신경 뒷가지(외과목 뒤가쪽) → 어깨세모근 뒤모서리 → 어깨세모근 아래쪽 피하")]

    # ── 노신경과 가지
    need_r = 1.8 + MARGIN + 0.6
    groove = [g + unit(g - H.at(c.tH(g))) * need_r for g in P["radial_groove"]]
    rad_main = [PC, c.axbr_off(c.axbr_s_at_tH(0.16 * Lh), post=9.0, lat=-2.0),
                c.hsurf(0.24 * Lh, -70.0, 8.0)] + groove + \
        [P["lateral_septum_point"] + H.lat * 5.0 + H.post * 1.0, P["lateral_supracondylar_anterior"] + H.dirp(135.0) * 8.0,
         P["radial_head_anterior"] + Rb.ant * 7.0 + Rb.lat * 4.0]
    rt["radial_nerve"] = [_br("main", "", "", rad_main, parent=("brachial_plexus", "posterior_cord"),
                              basis="뒤신경다발 → 겨드랑·위팔동맥 뒤 → 큰원근 아래 세모틈(위팔뼈 안쪽 뒤) → 노신경고랑(위팔뼈 몸통 뒤면, "
                                    "안쪽 뒤 −50° → 가쪽 +50°, 뼈면 + 링 반지름 + 1.8 mm) → 가쪽위관절융기 100 mm 위 가쪽근육사이막 → "
                                    "가쪽위관절융기 앞(위팔근·위팔노근 사이) → 노뼈머리 앞 갈림")]
    div_r = rad_main[-1]
    sty_t = c.tF(P["radial_styloid"])
    srn = [div_r]
    for f_ in (0.22, 0.40, 0.55):
        a_ = c.vessel_at("radial artery", Fa, f_ * Fa.L)
        srn.append(a_ + Fa.lat * 7.0 + Fa.ant * 1.0)
    srn.append(c.fsurf(Rb, c.tF(P["radial_styloid"]) - 75.0 - (Rb.t0 - Fa.t0), 100.0, 6.0))
    srn.append(c.fsurf(Rb, c.tF(P["radial_styloid"]) - 40.0 - (Rb.t0 - Fa.t0), 60.0, 5.0))
    snuff = P["scaphoid_center"] + unit(-hf["ant"] + 0.6 * hf["lat"]) * 9.0
    srn += [snuff]
    dsplit = c.mc_mid("index", palmar=False, gap=4.0, frac=0.25)
    srn.append(dsplit)
    rt["superficial_branch_radial_nerve"] = [_br("main", "", "", srn, parent=("radial_nerve", "main"),
                                                 basis="노뼈머리 높이 갈림 → 위팔노근 아래·노동맥 가쪽 7 mm(표시 artery) → 노뼈 붓돌기 75 mm 위에서 "
                                                       "손등 쪽으로 → 해부학코담배갑(손배뼈 등쪽 가쪽) → 둘째 손허리뼈 등쪽")]
    ddr = []
    for f, sg, start in (("thumb", +1, snuff), ("thumb", -1, snuff), ("index", +1, dsplit), ("index", -1, dsplit), ("middle", +1, dsplit)):
        pts = [start]
        if f == "thumb":
            pts += [c.dig(f, 0, 0.5, sg, palmar=False, gap=2.0), c.dig(f, 0, 0.9, sg, palmar=False), c.dig(f, 1, 0.5, sg, palmar=False),
                    c.dig(f, 1, 0.95, sg, palmar=False)]
        else:
            pts += [c.mc_mid(f, palmar=False, gap=3.0, frac=0.6) + sg * c.fing[f][0]["s"] * 5.0,
                    c.dig(f, 0, 0.92, sg, palmar=False), c.dig(f, 1, 0.5, sg, palmar=False), c.dig(f, 2, 0.4, sg, palmar=False)]
        nm_ = {"thumb": "엄지", "index": "검지", "middle": "가운뎃손가락"}[f]
        ddr.append(_br(f"{f}_{'radial' if sg > 0 else 'ulnar'}", f"{nm_} {'노쪽' if sg > 0 else '자쪽'}",
                       f"{f} {'radial' if sg > 0 else 'ulnar'} side", pts, parent=("superficial_branch_radial_nerve", "main"),
                       basis="손등 쪽 손가락 옆(등쪽 모서리)을 따라 " + ("첫마디 끝(손가락뼈사이관절)" if f == "thumb" else "중간마디 몸쪽")))
    rt["dorsal_digital_nerves_radial"] = ddr
    pin = [div_r, P["radial_neck_lateral"] + Rb.lat * 5.0 + Rb.ant * 2.0,
           c.fsurf(Rb, c.tF(P["radial_neck_center"]) - (Rb.t0 - Fa.t0) + 6.0, 45.0, 5.0),
           c.fsurf(Rb, c.tF(P["radial_neck_center"]) - (Rb.t0 - Fa.t0) + 16.0, 10.0, 6.0)]
    for mp in P["interosseous_membrane"][1:5]:
        pin.append(mp + Fa.post * 7.0)
    pin.append(c.fsurf(Rb, Rb.L - 8.0, -15.0, 4.0))
    rt["deep_branch_radial_nerve"] = [_br("main", "", "", pin, parent=("radial_nerve", "main"),
                                          basis="노뼈머리 앞 갈림 → 노뼈목 가쪽을 감아(손뒤침근 관통) → 노뼈목 뒤 → 뼈사이막 뒤면 + 7 mm → "
                                                "노뼈 먼쪽 끝 등쪽(손목 등쪽)")]
    rt["posterior_brachial_cutaneous_nerve"] = [_br("main", "", "", [rad_main[1], c.sub_arm(0.22 * Lh, -45.0), c.sub_arm(0.34 * Lh, -25.0),
                                                                    c.sub_arm(0.48 * Lh, -10.0), c.sub_arm(0.60 * Lh, 0.0)],
                                                    parent=("radial_nerve", "main"),
                                                    basis="겨드랑에서 노신경 → 위팔 뒤(안쪽) 피하")]
    rt["inferior_lateral_brachial_cutaneous_nerve"] = [_br("main", "", "", [groove[-1], c.sub_arm(0.66 * Lh, 85.0), c.sub_arm(0.78 * Lh, 110.0),
                                                                           c.sub_arm(0.88 * Lh, 125.0)],
                                                           parent=("radial_nerve", "main"),
                                                           basis="노신경고랑 끝 → 가쪽 → 위팔 아래 앞가쪽 피하")]
    pacn = [groove[-2], c.sub_arm(0.68 * Lh, 55.0), c.hsurf(t_ep - 5.0, 40.0, 14.0)]
    for f_, ph in ((0.15, 25.0), (0.35, 15.0), (0.55, 10.0), (0.75, 10.0), (0.92, 15.0)):
        pacn.append(c.sub_fore(f_ * Fa.L, ph, 2.0))
    rt["posterior_antebrachial_cutaneous_nerve"] = [_br("main", "", "", pacn, parent=("radial_nerve", "main"),
                                                        basis="노신경고랑 구간 → 세갈래근 가쪽갈래 관통 → 가쪽위관절융기 뒤 → 아래팔 뒤 피하(근육 외곽 + 2 mm)")]

    # ── 정중신경과 가지
    M0 = c.axbr_off(s2b + 14.0, post=-6.0)
    med = [M0]
    for f_, la, po in ((0.22, 7.0, -2.0), (0.36, 6.0, -5.0), (0.50, 0.0, -7.0), (0.64, -6.0, -4.0), (0.78, -7.0, -2.0)):
        med.append(c.axbr_off(c.axbr_s_at_tH(f_ * Lh), lat=la, post=po))
    cub = c.axbr_off(c.axbr_s_at_tH(t_ep - 6.0), lat=-7.0, post=-1.0)
    med.append(cub)
    ft = lambda f_: f_ * Fa.L  # noqa: E731
    fds, fdp, fcr = "flexor digitorum superficialis", "flexor digitorum profundus", "flexor carpi radialis"
    med.append(0.5 * (c.vessel_at("ulnar artery", Fa, ft(0.08)) + c.Fa.at(ft(0.10))) + Fa.ant * 6.0)
    for f_ in (0.25, 0.45, 0.65):
        med.append(0.5 * (c.mcent(fds, Fa, ft(f_)) + c.mcent(fdp, Fa, ft(f_))))
    med.append(0.5 * (c.mcent(fds, Fa, ft(0.85)) + c.mcent(fcr, Fa, ft(0.85))) + Fa.post * 2.0)
    ctp, ctd = P["carpal_tunnel_proximal"], P["carpal_tunnel_distal"]
    mdiv = ctd + hf["u"] * 9.0 + hf["ant"] * 2.0
    med += [ctp - hf["u"] * 8.0 + hf["ant"] * 1.0, ctp, ctd, mdiv]
    rt["median_nerve"] = [
        _br("main", "", "", med, parent=("brachial_plexus", "lateral_cord"),
            basis="가쪽뿌리·안쪽뿌리가 겨드랑동맥 앞에서 합침 → 위팔동맥 가쪽(몸쪽) → 중간 앞 → 안쪽(먼쪽) → 팔오금 위팔동맥 안쪽 7 mm → "
                  "원엎침근 두 갈래 사이(원엎침근 메쉬 없음: 자동맥 시작·뼈 사이 앞 6 mm) → 얕은·깊은손가락굽힘근 사이(두 근육 단면 중심의 중점) → "
                  "손목 위 얕은손가락굽힘근·노쪽손목굽힘근 사이 → 손목굴(손배뼈·큰마름뼈 결절과 콩알뼈·갈고리뼈 갈고리 사이, 굽힘근지지띠 아래) → 손바닥 갈림"),
        _br("lateral_root", "가쪽뿌리", "lateral root", [LC, 0.5 * (LC + M0) + c.axbr_frame(s2b)[1] * 3.0, M0],
            parent=("brachial_plexus", "lateral_cord"), basis="가쪽신경다발 끝 → 겨드랑동맥 앞 합류점"),
        _br("medial_root", "안쪽뿌리", "medial root", [MC, 0.5 * (MC + M0) + np.array([0.0, -5.0, 0.0]), M0],
            parent=("brachial_plexus", "medial_cord"), basis="안쪽신경다발 끝 → 겨드랑동맥 앞(셋째 부분)을 가로질러 합류"),
    ]
    rt["median_nerve"][2]["end_parent"] = ("median_nerve", "main@start")
    rt["median_nerve"][0]["parent"] = ("median_nerve", "lateral_root@end")
    ain_start_t = ft(0.15)
    ain = [med[7]]
    for mp in P["interosseous_membrane"][1:5]:
        ain.append(mp + Fa.ant * 5.0)
    ain.append(c.mcent("pronator quadratus", Fa, c.tF(P["interosseous_membrane"][5])))
    rt["anterior_interosseous_nerve"] = [_br("main", "", "", ain, parent=("median_nerve", "main"),
                                             basis="원엎침근 높이 정중신경 → 뼈사이막 앞면 + 5 mm(긴엄지굽힘근·깊은손가락굽힘근 사이) → 네모엎침근")]
    pl = "palmaris longus"
    roof = 0.25 * (P["scaphoid_tubercle"] + P["trapezium_tubercle"] + P["pisiform"] + P["hamate_hook"])
    pcb = [med[-5], 0.5 * (c.mcent(fcr, Fa, ft(0.93)) + c.mcent(pl, Fa, ft(0.93))) + Fa.ant * 2.0,
           roof + hf["ant"] * 4.5 + hf["lat"] * 2.0,
           c.msurf("abductor pollicis brevis", Fa, c.tF(P["trapezium_center"]) + 8.0, hf["ant"], 2.0)]
    rt["palmar_cutaneous_branch_median"] = [_br("main", "", "", pcb, parent=("median_nerve", "main"),
                                                basis="손목 위(손목굴 약 5 cm 위) 정중신경 → 노쪽손목굽힘근·긴손바닥근 힘줄 사이 → 굽힘근지지띠 얕은 쪽 → "
                                                      "엄지두덩 위 피하(짧은엄지벌림근 바닥면 + 2 mm)")]
    thenar = 0.5 * (c.mcent("abductor pollicis brevis", Fa, c.tF(P["thumb_mc_base"]) + 10.0) +
                    c.mcent("flexor pollicis brevis", Fa, c.tF(P["thumb_mc_base"]) + 10.0))
    rt["recurrent_branch_median"] = [_br("main", "", "", [mdiv, mdiv + hf["lat"] * 9.0 + hf["ant"] * 3.0 - hf["u"] * 2.0,
                                                          thenar, c.mcent("opponens pollicis", Fa, c.tF(P["thumb_mc_base"]) + 14.0)],
                                         parent=("median_nerve", "main"),
                                         basis="굽힘근지지띠 바로 먼쪽에서 가쪽·몸쪽으로 되돌아 엄지두덩근(짧은엄지벌림근·짧은엄지굽힘근 사이 → 엄지맞섬근)")]
    W1, W2, W3 = c.web("thumb", "index"), c.web("index", "middle"), c.web("middle", "ring")
    W4 = c.web("ring", "little")
    pal = hf["ant"]
    cpd = []
    for k, (W, fa, fb) in enumerate(((W1, "thumb", "index"), (W2, "index", "middle"), (W3, "middle", "ring")), 1):
        mid = (0.5 * (c.mc_mid(fa, True, 4.0, 0.3 if fa != "thumb" else 0.6) + c.mc_mid(fb, True, 4.0, 0.3))
               if fa != "thumb" else 0.5 * (mdiv + W) + pal * 2.0)
        cpd.append(_br(f"interspace_{k}", f"{k}번째 손가락사이", f"{k} interspace", [mdiv, mid, W],
                       parent=("median_nerve", "main"),
                       basis=f"손목굴 먼쪽 갈림 → 손허리뼈 사이 바닥쪽(뼈 바닥면 + 4 mm) → {k}번째 손가락사이 갈림(손허리뼈 머리 바닥쪽 5 mm·몸쪽 6 mm)"))
    rt["common_palmar_digital_median"] = cpd
    ppd = []

    def proper(f, sg, start, parent, mc_frac=0.85):
        pts = [start]
        bones = c.fing[f]
        if f != "thumb":
            q_ = c.dig(f, 0, mc_frac, sg, palmar=True, gap=2.0)
            if (q_ - start) @ c.hf["u"] > 4.0:          # 갈림점보다 먼쪽일 때만(되돌아가는 고리 방지)
                pts.append(q_)
        for bi in range(1, len(bones)):
            fr_ = (0.2, 0.55, 0.9) if bi < len(bones) - 1 else (0.3, 0.7)
            for x in fr_:
                pts.append(c.dig(f, bi, x, sg, palmar=True))
        pts.append(c.dig_tip(f, sg))
        nm_ = {"thumb": "엄지", "index": "검지", "middle": "가운뎃손가락", "ring": "넷째손가락", "little": "새끼손가락"}[f]
        return _br(f"{f}_{'radial' if sg > 0 else 'ulnar'}", f"{nm_} {'노쪽' if sg > 0 else '자쪽'}",
                   f"{f} {'radial' if sg > 0 else 'ulnar'} side", pts, parent=parent,
                   basis="손가락 바닥쪽 옆 모서리(굽힘힘줄집 양옆, 손가락뼈 단면 옆·바닥 끝 + 1.6 mm) → 끝마디 끝 볼록(끝 1.8 mm 몸쪽·바닥쪽 2.2 mm)")

    th_r_start = cpd[0]["pts"][1]
    ppd.append(proper("thumb", +1, th_r_start, ("common_palmar_digital_median", "interspace_1")))
    ppd.append(proper("thumb", -1, W1, ("common_palmar_digital_median", "interspace_1@end")))
    ppd.append(proper("index", +1, W1, ("common_palmar_digital_median", "interspace_1@end")))
    ppd.append(proper("index", -1, W2, ("common_palmar_digital_median", "interspace_2@end")))
    ppd.append(proper("middle", +1, W2, ("common_palmar_digital_median", "interspace_2@end")))
    ppd.append(proper("middle", -1, W3, ("common_palmar_digital_median", "interspace_3@end")))
    ppd.append(proper("ring", +1, W3, ("common_palmar_digital_median", "interspace_3@end")))
    rt["proper_palmar_digital_median"] = ppd

    # ── 자신경과 가지
    uln = [MC, c.axbr_off(c.axbr_s_at_tH(0.22 * Lh), lat=-9.0, post=3.0), c.axbr_off(c.axbr_s_at_tH(0.38 * Lh), lat=-9.0, post=5.0),
           P["humerus_mid_medial"] + H.med * 12.0 + H.post * 8.0, c.hsurf(0.70 * Lh, -65.0, 9.0), c.hsurf(0.84 * Lh, -50.0, 6.0)]
    need_u = 1.5 + MARGIN + 0.8
    ug = P["medial_epicondyle_posterior"] + H.post * need_u + H.med * 1.0
    uln.append(ug)
    uln.append(c.fsurf(Ub, 22.0, -120.0, 7.0))
    for f_ in (0.30, 0.50, 0.70, 0.85):
        a_ = c.vessel_at("ulnar artery", Fa, f_ * Fa.L)
        uln.append(a_ - Fa.lat * 5.5 + Fa.post * 1.0)
    uln += [P["guyon_proximal"] - hf["u"] * 10.0 + hf["ant"] * 0.5, P["guyon_proximal"], P["guyon_distal"]]
    rt["ulnar_nerve"] = [_br("main", "", "", uln, parent=("brachial_plexus", "medial_cord"),
                             basis="안쪽신경다발 → 위팔동맥 안쪽 9 mm(위팔 몸쪽 절반) → 위팔 중간 안쪽근육사이막 관통 → 위팔뼈 안쪽 뒤(세갈래근 안쪽갈래 앞) → "
                                   "안쪽위관절융기 뒤 자신경고랑(뒤면 + 링 반지름 + 2.0 mm) → 자쪽손목굽힘근 두 갈래 사이(자뼈 앞안쪽) → "
                                   "자동맥 안쪽 5.5 mm(먼쪽 2/3) → Guyon관(콩알뼈 가쪽 → 갈고리뼈 갈고리 안쪽, 굽힘근지지띠 얕은 쪽)")]
    ust_t = c.tF(P["ulnar_styloid"])
    i50 = int(np.argmin([abs(c.tF(p) - (ust_t - 50.0)) for p in uln]))
    dbu = [uln[i50], P["ulna_distal_medial"] + Ub.med * 6.0 + Ub.ant * 2.0, P["ulnar_styloid"] + Ub.med * 4.0 + Ub.post * 5.0,
           c.mc_mid("little", palmar=False, gap=4.0, frac=0.15), c.mc_mid("ring", palmar=False, gap=4.0, frac=0.35) * 0.5 +
           c.mc_mid("little", palmar=False, gap=4.0, frac=0.35) * 0.5]
    rt["dorsal_branch_ulnar"] = [_br("main", "", "", dbu, parent=("ulnar_nerve", "main"),
                                     basis="손목 약 5 cm 위 자신경 → 자뼈 먼쪽 안쪽을 감아 → 자뼈 붓돌기 뒤안쪽 → 손등 넷째·다섯째 손허리뼈 사이")]
    dsu = dbu[-1]
    ddu = []
    for f, sg in (("little", -1), ("little", +1), ("ring", -1)):
        pts = [dsu, c.mc_mid(f, palmar=False, gap=3.0, frac=0.6) + sg * c.fing[f][0]["s"] * 5.0,
               c.dig(f, 0, 0.92, sg, palmar=False), c.dig(f, 1, 0.5, sg, palmar=False), c.dig(f, 2, 0.4, sg, palmar=False)]
        nm_ = {"ring": "넷째손가락", "little": "새끼손가락"}[f]
        ddu.append(_br(f"{f}_{'radial' if sg > 0 else 'ulnar'}", f"{nm_} {'노쪽' if sg > 0 else '자쪽'}",
                       f"{f} {'radial' if sg > 0 else 'ulnar'} side", pts, parent=("dorsal_branch_ulnar", "main@end"),
                       basis="손등 쪽 손가락 옆을 따라 중간마디 몸쪽"))
    rt["dorsal_digital_ulnar"] = ddu
    i60 = int(np.argmin([abs(c.tF(p) - (ust_t - 60.0)) for p in uln]))
    pbu = [uln[i60], c.vessel_at("ulnar artery", Fa, ust_t - 30.0) + Fa.ant * 4.0, P["pisiform"] + hf["ant"] * 5.0 + hf["u"] * 4.0,
           c.msurf("abductor digiti minimi of hand", Fa, c.tF(P["little_mc_base"]) + 12.0, hf["ant"], 2.0)]
    rt["palmar_branch_ulnar"] = [_br("main", "", "", pbu, parent=("ulnar_nerve", "main"),
                                     basis="손목 약 6 cm 위 자신경 → 자동맥 앞 → 콩알뼈 앞 → 새끼두덩 바닥면 + 2 mm")]
    gd = P["guyon_distal"]
    s_end = gd + hf["u"] * 12.0 + hf["ant"] * 3.0 - hf["lat"] * 1.0
    rt["superficial_branch_ulnar"] = [_br("main", "", "", [gd, gd + hf["u"] * 6.0 + hf["ant"] * 2.0, s_end],
                                          parent=("ulnar_nerve", "main@end"),
                                          basis="Guyon관 먼쪽(갈고리 안쪽) → 짧은손바닥근 아래 → 새끼두덩 가쪽 모서리")]
    rt["common_palmar_digital_ulnar"] = [_br("main", "", "", [s_end, 0.5 * (c.mc_mid("ring", True, 4.0, 0.35) +
                                                                           c.mc_mid("little", True, 4.0, 0.35)), W4],
                                             parent=("superficial_branch_ulnar", "main@end"),
                                             basis="얕은가지 → 넷째·다섯째 손허리뼈 사이 바닥쪽 → 4번째 손가락사이 갈림")]
    rt["proper_palmar_digital_ulnar"] = [proper("little", -1, s_end, ("superficial_branch_ulnar", "main@end"), mc_frac=0.6),
                                         proper("little", +1, W4, ("common_palmar_digital_ulnar", "main@end")),
                                         proper("ring", -1, W4, ("common_palmar_digital_ulnar", "main@end"))]
    dpa = c.art["deep palmar arch"]
    # 깊은손바닥활: 자쪽(갈고리) → 노쪽(엄지) 순서
    o = np.argsort(dpa @ hf["lat"])
    dpa = dpa[o]
    dpa = dpa[(dpa - P["hamate_hook"]) @ hf["lat"] > -2.0]             # 갈고리보다 노쪽 구간만
    dbr = [gd, P["hamate_hook"] + hf["u"] * 5.0 - hf["lat"] * 2.0 + hf["ant"] * 1.0,
           P["hamate_hook"] + hf["u"] * 9.0 + hf["lat"] * 3.0 - hf["ant"] * 2.0]
    for q in dpa[1:-1:max(1, len(dpa) // 5)]:
        dbr.append(q - hf["u"] * 2.0 + hf["ant"] * 1.0)
    dbr.append(c.mc_mid("index", palmar=True, gap=2.0, frac=0.2) + hf["lat"] * 4.0)
    rt["deep_branch_ulnar"] = [_br("main", "", "", dbr, parent=("ulnar_nerve", "main@end"),
                                   basis="Guyon관 먼쪽 → 갈고리뼈 갈고리를 돌아 → 깊은손바닥활(표시 artery) 몸쪽 2 mm를 따라 → 엄지 쪽(엄지모음근)")]
    return rt


# ───────────────────────── 4. 명세·튜브 조립 ─────────────────────────
KEEP_AS_IS = {
    "posterior_cutaneous_c7_c8": "팔 신경이 아님(목신경 C7~C8 뒤가지 안쪽 피부가지, 등 위쪽). 3.5절 골 이격 보정 튜브를 그대로 유지(정점 불변).",
    "intercostal_nerves_t2_t4": "팔 신경이 아님(제2~4갈비사이신경 앞피부가지, 엑셀 대응 보존용). nerve_trunk의 intercostal_n_2~4와 "
                                "같은 신경이지만 엑셀 표기 대응이 이 항목에 있어 지우지 않고 3.5절 튜브를 그대로 유지(정점 불변).",
}
NOT_RENDERED = {
    "misc_nonupper_entries": "엑셀 상지 영역에 잘못 분류된 머리·발 신경(귓바퀴관자신경·광대관자신경·아래곧창자신경·발가락신경 등) "
                             "대응 기록. 해당 신경은 nerve_head_neck·nerve_trunk·nerve_lower에 이미 있으므로 튜브를 그리지 않는다"
                             "(이전에는 팔신경얼기 좌표를 복제한 가짜 튜브가 그려졌음).",
}


class _NoSkin:
    """R.refine_spine의 피부 클램핑을 끈다(팔·손 피부는 BP3D 골격을 다 감싸지 못함: 측정만)."""

    def signed(self, P):
        P = np.asarray(P, float)
        return np.full(len(P), -np.inf), P


def build_solid(sc):
    bones = [trimesh.Trimesh(sc[k][0], sc[k][1], process=False) for k in ("skeleton_axial", "skeleton_upper", "skeleton_hand")]
    solid = R.Solid(bones)
    R._REGION_TREES["hand"] = cKDTree(sc["skeleton_hand"][0])
    return solid


# 명세 영문명으로 M.resolve가 못 찾는 항목의 FMA 표준 용어(FMA 색인 term 테이블에서 확인)
FMA_ALIAS = {
    "common_palmar_digital_median": "Common palmar digital branch of median nerve",          # FMA:44840
    "proper_palmar_digital_median": "Proper palmar digital branch of median nerve",          # FMA:44853
    "recurrent_branch_median": "Thenar muscular branch of median nerve",                     # FMA:291308 (되돌이가지 = 엄지두덩근가지)
    "intercostal_nerves_t2_t4": "Anterior cutaneous branch of intercostal nerve",            # FMA:6067
    "posterior_cutaneous_c7_c8": "Medial branch of posterior ramus of eighth cervical nerve",  # FMA:65625
}
FMA_BRANCH = {   # 분지별(손가락별) FMA 용어
    ("dorsal_digital_nerves_radial", "thumb_radial"): "Dorsal digital branch of radial nerve to lateral side of thumb",
    ("dorsal_digital_nerves_radial", "thumb_ulnar"): "Dorsal digital branch of radial nerve to medial side of thumb",
    ("dorsal_digital_nerves_radial", "index_radial"): "Dorsal digital branch of radial nerve to index finger",
    ("dorsal_digital_nerves_radial", "index_ulnar"): "Dorsal digital branch of radial nerve to index finger",
    ("proper_palmar_digital_median", "thumb_radial"): "Lateral proper palmar digital branch of median nerve to thumb",
    ("proper_palmar_digital_median", "thumb_ulnar"): "Medial proper palmar digital branch of median nerve to thumb",
    ("proper_palmar_digital_median", "index_radial"): "Lateral proper palmar digital branch of median nerve to index finger",
    ("proper_palmar_digital_median", "index_ulnar"): "Medial proper palmar digital branch of median nerve to index finger",
    ("proper_palmar_digital_median", "middle_radial"): "Proper palmar digital branch of median nerve to middle finger",
    ("proper_palmar_digital_median", "middle_ulnar"): "Proper palmar digital branch of median nerve to middle finger",
    ("common_palmar_digital_median", "interspace_1"): "First common palmar digital branch of median nerve",
    ("common_palmar_digital_median", "interspace_2"): "Second common palmar digital branch of median nerve",
    ("common_palmar_digital_median", "interspace_3"): "Third common palmar digital branch of median nerve",
}


def fma_lookup(names):
    """M.resolve(영문명) 후보를 차례로 시도. 못 찾으면 None."""
    for q in names:
        if not q:
            continue
        for v in (q, q.replace("nerves", "nerve"), q.replace("branches", "branch"),
                  q.replace("nerves", "nerve").replace("branches", "branch"), q.split(" (")[0]):
            try:
                return int(M.resolve(v)), v
            except SystemExit:
                continue
            except Exception:  # noqa: BLE001
                continue
    return None, None


def assemble(specs, routes):
    """명세 upper 재작성용 항목과 튜브 목록(items)."""
    items = []
    new_upper = []
    for o in specs["upper"]:
        o = {k: v for k, v in o.items()}
        nid = o["id"]
        if nid in KEEP_AS_IS:
            o["route_basis"] = KEEP_AS_IS[nid]
            new_upper.append(o)
            for sd in SIDES:
                items.append({"nid": nid, "key": "main", "sd": sd, "keep": True})
            continue
        if nid in NOT_RENDERED:
            o["render"] = False
            o["route_basis"] = NOT_RENDERED[nid]
            new_upper.append(o)
            continue
        brs = []
        for k, b in enumerate(routes["A"][nid]):
            bB = routes["B"][nid][k]
            r0, r1 = (b["r"] if b["r"] else (float(o.get("r0", 0.8)), float(o.get("r1", 0.4))))
            ent = {"key": b["key"], "kr": b["kr"], "en": b["en"], "r0": r0, "r1": r1,
                   "parent": list(b["parent"]) if b["parent"] else None,
                   "route_basis": b["basis"] or "",
                   "pts": {"A": [[round(float(x), 1) for x in p] for p in b["pts"]],
                           "B": [[round(float(x), 1) for x in p] for p in bB["pts"]]}}
            if b.get("end_parent"):
                ent["end_parent"] = list(b["end_parent"])
            brs.append(ent)
            for sd, bb in (("A", b), ("B", bB)):
                items.append({"nid": nid, "key": b["key"], "sd": sd, "kr": b["kr"], "en": b["en"], "ctrl": bb["pts"],
                              "parent": b["parent"], "end_parent": b.get("end_parent"), "r0": r0, "r1": r1})
        o["pts"] = brs[0]["pts"]["A"]
        o["branches"] = brs
        o["route_basis"] = (f"{SRC_PROC}, {TODAY}, refine_atlas_upper_nerves.py: 표시 골격(어깨벌림 28°) 기준점 경유. "
                            f"분지 {len(brs)}개(branches[].pts.A=오른쪽, .B=왼쪽; pts = branches[0].pts.A 호환용)")
        new_upper.append(o)
    return new_upper, items


def spine_from_ctrl(ctrl):
    ctrl = np.asarray(ctrl, float)
    keep = np.r_[True, np.linalg.norm(np.diff(ctrl, axis=0), axis=1) > 0.5]
    ctrl = ctrl[keep]
    L_ = float(np.linalg.norm(np.diff(ctrl, axis=0), axis=1).sum())
    ds = 2.5 if L_ < 140.0 else 4.0
    if len(ctrl) < 3:
        n = max(12, int(L_ / ds) + 1)
        return R.resample_arclength(ctrl, n)
    sp = B._catmull_rom_centripetal(ctrl, ds=ds)
    if len(sp) < 12:                       # R.refine_spine 국소 스무딩(9점 창)은 9점 이상 필요
        sp = R.resample_arclength(sp, 12)
    return sp


def _parent_index(par_item, key_ref, q):
    if key_ref.endswith("@end"):
        return len(par_item["spine0"]) - 1
    if key_ref.endswith("@start"):
        return 0
    return int(np.argmin(np.linalg.norm(par_item["spine0"] - q, axis=1)))


def _reattach(sp, target, end, need_first, solid, nid, rad, k=8):
    sp = sp.copy()
    delta = target - sp[end]
    k = min(k, len(sp))
    w = np.cos(np.linspace(0, np.pi / 2, k)) ** 2
    idx = np.arange(k) if end == 0 else np.arange(len(sp) - 1, len(sp) - 1 - k, -1)
    sp[idx] += w[:, None] * delta
    need = rad + MARGIN
    need[idx[0]] = min(need[idx[0]], need_first)
    s, cp = solid.signed(sp)
    sp, _ = R.push_out(sp, s, cp, need, solid, R.exit_hint(nid))
    keep0 = sp[idx[0]].copy()
    sp = R.despike(sp, need, solid)          # 재접합으로 생긴 한 점 꺾임 완화(골 이격 만족 시만)
    sp[idx[0]] = keep0                       # 접합점은 고정
    return sp


def refine_items(items, solid, sc, log_every=20):
    by = {(it["nid"], it["key"], it["sd"]): it for it in items}
    for it in items:
        if it.get("keep"):
            ex = sc["extra"]["spines"][("upper", it["nid"], it["sd"])]
            it["spine"], it["rad"], it["spine0"] = ex["spine"], ex["rad"], ex["spine"]
            continue
        it["spine0"] = spine_from_ctrl(it["ctrl"])
        it["rad"] = R.taper(it["spine0"], it["r0"], it["r1"])
    # 부모 먼저(분지 key 참조 해석)
    def pkey(ref, sd):
        nid, key = ref[0], ref[1].split("@")[0]
        return (nid, key, sd)
    done, order = set(), []
    pending = [it for it in items if not it.get("keep")]
    while pending:
        nxt = []
        for it in pending:
            p = it["parent"]
            if p is None or p[0] == "ext" or pkey(p, it["sd"]) in done or pkey(p, it["sd"]) not in by:
                order.append(it)
                done.add((it["nid"], it["key"], it["sd"]))
            else:
                nxt.append(it)
        if len(nxt) == len(pending):
            order += nxt
            break
        pending = nxt
    noskin = _NoSkin()
    for n_, it in enumerate(order):
        nid = it["nid"]
        p = R.refine_spine(it["spine0"], it["rad"], solid, noskin, nid, is_head=False)
        par = it["parent"]
        if par is not None:
            if par[0] == "ext":
                ext = sc["extra"]["spines"][(par[1].replace("nerve_", ""), par[2], it["sd"])]["spine"]
                j = int(np.argmin(np.linalg.norm(ext - it["spine0"][0], axis=1)))
                target, need_first = ext[j], it["rad"][0] + MARGIN
            else:
                pit = by[pkey(par, it["sd"])]
                j = _parent_index(pit, par[1], it["spine0"][0])
                target, need_first = pit["spine"][j], pit["rad"][j] + MARGIN
            p = _reattach(p, target, 0, need_first, solid, nid, it["rad"])
            it["junction"] = {"parent": "/".join(par[:3] if par[0] == "ext" else par), "index": j}
        it["spine"] = p
        if (n_ + 1) % log_every == 0:
            log(f"  [refine] {n_ + 1}/{len(order)}")
    # 끝 접합(정중신경 안쪽뿌리 끝 → 본줄기 시작)
    for it in order:
        ep = it.get("end_parent")
        if ep:
            pit = by[pkey(ep, it["sd"])]
            j = _parent_index(pit, ep[1], it["spine0"][-1])
            it["spine"] = _reattach(it["spine"], pit["spine"][j], -1, pit["rad"][j] + MARGIN, solid, it["nid"], it["rad"])
    return order


# ───────────────────────── 5. 그림 ─────────────────────────
NERVE_COLOR = {
    "brachial_plexus": "#111111", "median_nerve": "#1f4fd6", "anterior_interosseous_nerve": "#5c8dff",
    "palmar_cutaneous_branch_median": "#7aa7ff", "recurrent_branch_median": "#3b6cff", "common_palmar_digital_median": "#2a62ff",
    "proper_palmar_digital_median": "#4f86ff", "ulnar_nerve": "#0d8a3a", "dorsal_branch_ulnar": "#53b36f",
    "dorsal_digital_ulnar": "#7fd08f", "palmar_branch_ulnar": "#2fa35a", "superficial_branch_ulnar": "#18a046",
    "common_palmar_digital_ulnar": "#22b04f", "proper_palmar_digital_ulnar": "#45c66b", "deep_branch_ulnar": "#06602a",
    "radial_nerve": "#d62020", "superficial_branch_radial_nerve": "#ff5a36", "dorsal_digital_nerves_radial": "#ff8c6a",
    "deep_branch_radial_nerve": "#9c0f0f", "posterior_brachial_cutaneous_nerve": "#f08080",
    "inferior_lateral_brachial_cutaneous_nerve": "#e8a0a0", "posterior_antebrachial_cutaneous_nerve": "#c96060",
    "musculocutaneous_nerve": "#f08c00", "lateral_antebrachial_cutaneous_nerve": "#ffb347", "axillary_nerve": "#8b3fd0",
    "superior_lateral_brachial_cutaneous_nerve": "#b88ae6", "medial_brachial_cutaneous_nerve": "#8c6d3a",
    "medial_antebrachial_cutaneous_nerve": "#b08a4a", "intercostobrachial_nerve": "#6d6d6d", "long_thoracic_nerve": "#008b8b",
    "lateral_pectoral_nerve": "#c71585", "medial_pectoral_nerve": "#ff69b4", "subclavian_nerve": "#556b2f",
    "posterior_cutaneous_c7_c8": "#999999", "intercostal_nerves_t2_t4": "#bbbbbb",
}


def _setup_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for fn in ("Malgun Gothic", "NanumGothic", "AppleGothic"):
        if any(f.name == fn for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = fn
            break
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _kr_names(specs):
    return {o["id"]: o["kr"] for o in specs["upper"]}


def plot_overview(sc, FR, LM, curves, fname, kr, title, sd="A"):
    """① 오른팔 앞·뒤·안쪽·가쪽 + ② 손 바닥·등 + ③ 팔꿈치·손목 확대. curves = [(nid, spine)]."""
    plt = _setup_mpl()
    H, hf = FR[("hum", sd)], FR[("hand", sd)]
    sgn = -1 if sd == "A" else 1
    # 표시 뼈는 QEM 경량화로 긴뼈 몸통 정점이 드물다(위팔뼈 몸통 50 mm당 약 50정점) → 표면 균일 표본점으로 그림
    def samp(k, n):
        tm_ = trimesh.Trimesh(*sc[k], process=False)
        return np.asarray(trimesh.sample.sample_surface(tm_, n, seed=1)[0])
    su, sh = samp("skeleton_upper", 60000), samp("skeleton_hand", 60000)
    ax_ = samp("skeleton_axial", 150000)
    bones = np.vstack([su[(su[:, 0] < 0) == (sd == "A")], sh[(sh[:, 0] < 0) == (sd == "A")],
                       ax_[(sgn * ax_[:, 0] > 40) & (ax_[:, 2] > 1150)]])
    hand_b = sh[(sh[:, 0] < 0) == (sd == "A")]
    # 팔을 가로로 눕힘: 가로 = 위팔뼈 축(몸쪽 → 먼쪽), 세로 = 보는 방향에 수직인 단면축
    views = [("앞(바닥쪽)에서 — 세로: 가쪽(+)", H.lat), ("뒤에서 — 세로: 안쪽(+)", -H.lat),
             ("안쪽에서 — 세로: 뒤(+)", -H.ant), ("가쪽에서 — 세로: 앞(+)", H.ant)]
    tb = bones @ H.u - H.t0
    bones = bones[tb > -90]
    fig, axs = plt.subplots(4, 1, figsize=(34, 34))
    o_ = H.at(0.0)
    for ax, (ttl, ey) in zip(axs, views):
        def pr(p):
            return (p - o_) @ H.u, (p - o_) @ ey
        x, y = pr(bones)
        ax.scatter(x, y, s=4.0, c="#c4c4c4", rasterized=True)
        for nm in ("brachial artery", "radial artery", "ulnar artery", "axillary artery"):
            x, y = pr(sc["vessels"][(nm, sd)]["pts"])
            ax.plot(x, y, c="#ffb0b0", lw=4, zorder=1)
        seen = set()
        for nid, spn in curves:
            x, y = pr(spn)
            m = x > -90
            ax.plot(np.where(m, x, np.nan), y, c=NERVE_COLOR.get(nid, "k"), lw=1.6,
                    label=None if nid in seen else kr.get(nid, nid), zorder=3)
            seen.add(nid)
        ax.set_aspect("equal")
        ax.set_xlim(-90, 720)
        ax.set_ylim(-110, 110)
        ax.set_title(("오른팔 " if sd == "A" else "왼팔 ") + ttl + "  (가로: 위팔뼈 위끝에서 먼쪽 거리 mm)", fontsize=18)
        ax.grid(alpha=0.2)
    axs[0].legend(fontsize=10, loc="upper left", bbox_to_anchor=(1.0, 1.0), ncol=1)
    fig.suptitle(title + " — ① 팔 전체 (연회색 = 표시 골격, 분홍 = 동맥)", fontsize=22)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(str(fname).replace("{n}", "1_arm"), dpi=50)
    plt.close(fig)
    # ② 손
    fig, axs = plt.subplots(1, 3, figsize=(39, 15))
    hc = hand_b.mean(0)
    dorsal_ids = {"superficial_branch_radial_nerve", "dorsal_digital_nerves_radial", "deep_branch_radial_nerve",
                  "dorsal_branch_ulnar", "dorsal_digital_ulnar", "posterior_antebrachial_cutaneous_nerve"}
    for ax, (ttl, ex, ey, sel) in zip(axs, (("손바닥쪽(바닥쪽 신경만)", hf["lat"], -hf["u"], "palm"),
                                            ("손등쪽(등쪽 신경만)", -hf["lat"], -hf["u"], "dors"),
                                            ("노쪽 옆모습(굽은 손가락; 가로 = 앞/바닥쪽 +)", hf["ant"], -hf["u"], "all"))):
        q = np.column_stack([(hand_b - hc) @ ex, (hand_b - hc) @ ey])
        ax.scatter(q[:, 0], q[:, 1], s=2.0, c="#bdbdbd", rasterized=True)
        for nm in ("superficial palmar arterial arch", "deep palmar arch"):
            p = sc["vessels"][(nm, sd)]["raw"] - hc
            ax.scatter(p @ ex, p @ ey, s=0.3, c="#ffc8c8")
        seen = set()
        for nid, spn in curves:
            if (sel == "palm" and nid in dorsal_ids) or (sel == "dors" and nid not in dorsal_ids):
                continue
            p = spn - hc
            m = np.linalg.norm(p, axis=1) < 110
            if m.sum() < 2:
                continue
            p = np.where(m[:, None], p, np.nan)
            ax.plot(p @ ex, p @ ey, c=NERVE_COLOR.get(nid, "k"), lw=1.8, label=None if nid in seen else kr.get(nid, nid))
            seen.add(nid)
        for f in FINGERS:
            tip = LM[sd][f"{f}_dp_tip"] - hc
            ax.scatter([tip @ ex], [tip @ ey], marker="x", c="k", s=60)
        ax.set_xlim(-75, 75)
        ax.set_ylim(-125, 60)
        ax.set_aspect("equal")
        ax.set_title(ttl + " (x = 끝마디 끝)", fontsize=18)
    axs[0].legend(fontsize=9, loc="upper left")
    fig.suptitle(title + " — ② 손", fontsize=20)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(str(fname).replace("{n}", "2_hand"), dpi=60)
    plt.close(fig)
    # ③ 팔꿈치(안쪽·가쪽) + 손목(바닥쪽)
    fig, axs = plt.subplots(1, 3, figsize=(33, 13))
    P = LM[sd]
    ec = P["elbow_center"]
    for ax, (ttl, ex, ey, cen, lim, marks) in zip(axs, (
            ("팔꿈치 안쪽에서 (자신경고랑)", -H.ant, -H.u, ec, 55, ("medial_epicondyle", "medial_epicondyle_posterior", "olecranon")),
            ("팔꿈치 가쪽에서 (노뼈머리·목)", H.ant, -H.u, ec, 55, ("lateral_epicondyle", "radial_head_center", "radial_neck_lateral")),
            ("손목 바닥쪽 (손목굴·Guyon관)", hf["lat"], -hf["u"], P["wrist_center"], 40,
             ("scaphoid_tubercle", "trapezium_tubercle", "pisiform", "hamate_hook")))):
        b = bones[np.linalg.norm(bones - cen, axis=1) < lim * 1.6]
        q = np.column_stack([(b - cen) @ ex, (b - cen) @ ey])
        ax.scatter(q[:, 0], q[:, 1], s=1.0, c="#c8c8c8", rasterized=True)
        seen = set()
        for nid, spn in curves:
            p = spn - cen
            m = np.linalg.norm(p, axis=1) < lim * 1.5
            if m.sum() < 2:
                continue
            p = np.where(m[:, None], p, np.nan)
            ax.plot(p @ ex, p @ ey, c=NERVE_COLOR.get(nid, "k"), lw=2.2, label=None if nid in seen else kr.get(nid, nid))
            seen.add(nid)
        for mk in marks:
            v = P[mk] - cen
            ax.scatter([v @ ex], [v @ ey], c="k", s=40, marker="^")
            ax.annotate(mk, (v @ ex, v @ ey), fontsize=10)
        ax.set_xlim(-lim, lim)
        ax.set_ylim(-lim, lim)
        ax.set_aspect("equal")
        ax.set_title(ttl, fontsize=17)
        ax.legend(fontsize=9, loc="lower left")
    fig.suptitle(title + " — ③ 팔꿈치·손목 확대", fontsize=20)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(str(fname).replace("{n}", "3_elbow_wrist"), dpi=55)
    plt.close(fig)


def section_points(spine, cen, nrm):
    """중심선과 평면(cen, nrm) 교점들."""
    d = (spine - cen) @ nrm
    out = []
    for i in range(len(d) - 1):
        if d[i] == 0 or d[i] * d[i + 1] < 0:
            a = d[i] / (d[i] - d[i + 1]) if d[i] != d[i + 1] else 0.0
            out.append(spine[i] + a * (spine[i + 1] - spine[i]))
    return out


SECTION_NERVES = {
    "위팔 중간": ("median_nerve", "ulnar_nerve", "radial_nerve", "musculocutaneous_nerve"),
    "아래팔 중간": ("median_nerve", "ulnar_nerve", "superficial_branch_radial_nerve", "deep_branch_radial_nerve",
                "lateral_antebrachial_cutaneous_nerve", "anterior_interosseous_nerve"),
    "손목": ("median_nerve", "ulnar_nerve", "superficial_branch_radial_nerve", "lateral_antebrachial_cutaneous_nerve"),
}


def sections(FR, LM, sd="A"):
    H, Fa, P = FR[("hum", sd)], FR[("fore", sd)], LM[sd]
    tw = float(P["wrist_center"] @ Fa.u - Fa.t0) - 25.0
    return [("위팔 중간", H.at(0.5 * H.L), H.u, H), ("아래팔 중간", Fa.at(0.5 * Fa.L), Fa.u, Fa), ("손목", Fa.at(tw), Fa.u, Fa)]


def measure_sections(curves_main, FR, LM, sd="A"):
    """주요 신경 가로 단면 교점과 쌍별 거리(mm). curves_main = {nid: spine(본줄기)}."""
    out = {}
    for nm, cen, nrm, fr in sections(FR, LM, sd):
        pts = {}
        for nid in SECTION_NERVES[nm]:
            sp = curves_main.get(nid)
            if sp is None:
                continue
            q = section_points(sp, cen, nrm)
            if q:
                pts[nid] = q[int(np.argmin([np.linalg.norm(x - cen) for x in q]))]
        ids = list(pts)
        dist = {f"{a}~{b}": round(float(np.linalg.norm(pts[a] - pts[b])), 1) for i, a in enumerate(ids) for b in ids[i + 1:]}
        out[nm] = {"present": ids, "pair_mm": dist,
                   "min_pair_mm": (min(dist.values()) if dist else None),
                   "pos_lat_ant_mm": {k: [round(float((v - cen) @ fr.lat), 1), round(float((v - cen) @ fr.ant), 1)] for k, v in pts.items()}}
    return out


def plot_sections(sc, FR, LM, before, after, fname, kr, sd="A"):
    plt = _setup_mpl()
    secs = sections(FR, LM, sd)
    fig, axs = plt.subplots(2, 3, figsize=(30, 19))
    meshes = [(trimesh.Trimesh(*sc["muscle_upper"], process=False), "#e88f80", 1.2),
              (trimesh.Trimesh(*sc["skeleton_upper"], process=False), "#555555", 2.0),
              (trimesh.Trimesh(*sc["skeleton_hand"], process=False), "#555555", 2.0)]
    for row, (lab, curves_main) in enumerate((("전", before), ("후", after))):
        for col, (nm, cen, nrm, fr) in enumerate(secs):
            ax = axs[row, col]
            for tm_, cc, lw in meshes:            # 메쉬 단면선(뼈 = 진회색, 근육 = 분홍)
                sec = tm_.section(plane_origin=cen, plane_normal=nrm)
                if sec is None:
                    continue
                for ent in sec.entities:
                    pts = sec.vertices[ent.points]
                    if np.linalg.norm(pts.mean(0) - cen) > 75:
                        continue
                    ax.plot((pts - cen) @ fr.lat, (pts - cen) @ fr.ant, c=cc, lw=lw)
            for vn in ("brachial artery", "radial artery", "ulnar artery"):
                for q in section_points(sc["vessels"][(vn, sd)]["pts"], cen, nrm):
                    if np.linalg.norm(q - cen) < 70:
                        ax.scatter([(q - cen) @ fr.lat], [(q - cen) @ fr.ant], s=90, c="#ff4040", marker="s")
            for nid, sp in curves_main.items():
                for q in section_points(sp, cen, nrm):
                    if np.linalg.norm(q - cen) < 70:
                        x, y = (q - cen) @ fr.lat, (q - cen) @ fr.ant
                        ax.scatter([x], [y], s=110, c=NERVE_COLOR.get(nid, "k"), edgecolors="k", zorder=4)
                        ax.annotate(kr.get(nid, nid), (x, y), fontsize=10, xytext=(4, 4), textcoords="offset points")
            ax.set_xlim(-60, 60)
            ax.set_ylim(-60, 60)
            ax.set_aspect("equal")
            ax.axhline(0, c="0.85", lw=0.5)
            ax.axvline(0, c="0.85", lw=0.5)
            ax.set_xlabel("가쪽(+) mm")
            ax.set_ylabel("앞(+) mm")
            ax.set_title(f"[{lab}] 오른쪽 {nm} 가로 단면 (회색 뼈, 분홍 근육, 빨강 동맥)", fontsize=15)
    fig.suptitle("④ 가로 단면 3곳: 주요 신경 위치 (위 = 보정 전 HTML, 아래 = 재구성 후)", fontsize=20)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(fname, dpi=55)
    plt.close(fig)


# ───────────────────────── 6. 측정 ─────────────────────────
def _first_contiguous_len(sp, mask):
    best, cur = 0.0, 0.0
    seg = np.linalg.norm(np.diff(sp, axis=0), axis=1)
    for i in range(1, len(sp)):
        if mask[i] and mask[i - 1]:
            cur += seg[i - 1]
            best = max(best, cur)
        else:
            cur = 0.0
    return best


def skeletal_metrics(get, LM, FR, sc, sd):
    """골격 관계 지표. get(nid) → 그 신경의 중심선 목록(본줄기 먼저)."""
    P, H, Rb, Fa, hf = LM[sd], FR[("hum", sd)], FR[("rad", sd)], FR[("fore", sd)], FR[("hand", sd)]
    su = sc["skeleton_upper"][0]
    out = {}
    # 1 자신경 ↔ 안쪽위관절융기 뒤면
    u = get("ulnar_nerve")[0]
    me = P["medial_epicondyle_posterior"]
    i = int(np.argmin(np.linalg.norm(u - me, axis=1)))
    out["ulnar_to_medial_epicondyle_posterior_mm"] = round(float(np.linalg.norm(u[i] - me)), 1)
    out["ulnar_posterior_of_medial_epicondyle"] = bool((u[i] - P["medial_epicondyle"]) @ H.post > 0)
    # 2 노신경 ↔ 위팔뼈 몸통 뒤면 6 mm 이내 연속 길이
    r = get("radial_nerve")[0]
    su_tm = trimesh.Trimesh(su, sc["skeleton_upper"][1], process=False)
    cpt, d, _ = trimesh.proximity.closest_point(su_tm, r)            # 뼈 삼각형 최근접 거리(정점 거리 과대평가 방지)
    tt = r @ H.u - H.t0
    back = ((r - cpt) @ H.post) > 0
    msk = (d <= 6.0) & back & (tt > 0.15 * H.L) & (tt < 0.85 * H.L)
    out["radial_on_posterior_humeral_shaft_len_mm"] = round(_first_contiguous_len(r, msk), 1)
    # 3 겨드랑신경 ↔ 외과목 뒤
    a = get("axillary_nerve")[0]
    out["axillary_to_surgical_neck_posterior_mm"] = round(float(np.linalg.norm(a - P["surgical_neck_posterior"], axis=1).min()), 1)
    # 4 깊은가지 ↔ 노뼈목
    rad = su[np.linalg.norm(su - P["radial_neck_center"], axis=1) < 9.0]
    pin = get("deep_branch_radial_nerve")[0]
    out["deep_radial_to_radial_neck_mm"] = round(float(cKDTree(rad).query(pin)[0].min()), 1)
    # 5 정중신경 손목굴 안
    m_ = get("median_nerve")[0]
    ax = unit(P["carpal_tunnel_distal"] - P["carpal_tunnel_proximal"])
    mid = 0.5 * (P["carpal_tunnel_proximal"] + P["carpal_tunnel_distal"])
    k = int(np.argmin(np.abs((m_ - mid) @ ax) + 1e3 * (np.linalg.norm(m_ - mid, axis=1) > 30)))
    q = m_[k]
    lat, ant = hf["lat"], hf["ant"]
    rad_wall = 0.5 * (P["scaphoid_tubercle"] + P["trapezium_tubercle"]) @ lat
    uln_wall = 0.5 * (P["pisiform"] + P["hamate_hook"]) @ lat
    roof = (0.25 * (P["scaphoid_tubercle"] + P["trapezium_tubercle"] + P["pisiform"] + P["hamate_hook"])) @ ant
    floor = 0.5 * (P["lunate_anterior"] + P["capitate_anterior"]) @ ant
    inside = (min(rad_wall, uln_wall) < q @ lat < max(rad_wall, uln_wall)) and (floor < q @ ant < roof + 1.0)
    out["median_in_carpal_tunnel"] = bool(inside)
    out["median_tunnel_pos"] = {"lat_from_ulnar_wall_mm": round(float(q @ lat - uln_wall), 1), "tunnel_width_mm": round(float(rad_wall - uln_wall), 1),
                                "depth_below_roof_mm": round(float(roof - q @ ant), 1), "tunnel_depth_mm": round(float(roof - floor), 1)}
    # 6 자신경 Guyon (콩알뼈 가쪽·갈고리 안쪽)
    gm = 0.5 * (P["pisiform"] + P["hamate_hook"])
    k = int(np.argmin(np.linalg.norm(u - gm, axis=1)))
    q = u[k]
    out["ulnar_lateral_to_pisiform"] = bool(q @ lat > P["pisiform"] @ lat)
    out["ulnar_medial_to_hamate_hook"] = bool(q @ lat < P["hamate_hook"] @ lat)
    out["ulnar_guyon_dist_mm"] = round(float(np.linalg.norm(q - gm)), 1)
    # 7 손가락 끝: 고유바닥쪽손가락신경 끝이 끝마디 끝 5 mm 이내
    ends = [s_[-1] for nid in ("proper_palmar_digital_median", "proper_palmar_digital_ulnar") for s_ in get(nid)] + \
           [s_[0] for nid in ("proper_palmar_digital_median", "proper_palmar_digital_ulnar") for s_ in get(nid)]
    fin = {}
    for f in FINGERS:
        tip = P[f"{f}_dp_tip"]
        dd = sorted(float(np.linalg.norm(e - tip)) for e in ends)
        fin[f] = {"n_within_5mm": int(sum(x <= 5.0 for x in dd)), "nearest_mm": [round(x, 1) for x in dd[:2]]}
    out["proper_digital_tips"] = fin
    return out


def run(args, sc, LM, FR, solid, specs, new_upper, items, kr):
    t_start = time.time()
    order = refine_items(items, solid, sc)
    log(f"[refine] {len(order)} 튜브 보정 ({time.time() - t_start:.0f}s)")
    # 튜브·parts
    old_v = sc["nerve_upper"][0]
    spec_by = {o["id"]: o for o in new_upper}
    fma_cache = {}
    Vs, Fs, parts = [], [], []
    off = foff = 0
    for it in items:
        o = spec_by[it["nid"]]
        if it.get("keep"):
            ex = sc["extra"]["spines"][("upper", it["nid"], it["sd"])]
            V = old_v[ex["v0"]:ex["v0"] + ex["nv"]]
            F = R.tube_mesh(ex["spine"], ex["rad"])[1]
            src = "기존 경로 유지(3.5절 골 이격 보정 튜브, 팔 신경 아님)"
        else:
            V, F = R.tube_mesh(it["spine"], it["rad"])
            src = SRC_PROC
        key = (it["nid"], it.get("en", ""))
        if key not in fma_cache:
            cands = ([FMA_BRANCH.get((it["nid"], it["key"]))] +
                     ([f"{it['en']} of brachial plexus"] if it["nid"] == "brachial_plexus" and it.get("en") else []) +
                     [o["en"], FMA_ALIAS.get(it["nid"])])
            fma_cache[key] = fma_lookup(cands)
        fid, fname = fma_cache[key]
        ko = o["kr"] + (f" · {it['kr']}" if it.get("kr") else "")
        en = o["en"] + (f" · {it['en']}" if it.get("en") else "")
        parts.append({"ko": ko, "en": en, "fma": f"FMA:{fid}" if fid else "", "src": src,
                      "excel": bool(o.get("excel_matches")), "side": SIDE_LR[it["sd"]], "f0": foff, "f1": foff + len(F),
                      "id": it["nid"], "branch": it["key"]})
        it["v0"], it["nv"] = off, len(V)
        Vs.append(V)
        Fs.append(F + off)
        off += len(V)
        foff += len(F)
    Vn, Fn = np.vstack(Vs), np.vstack(Fs)
    fma_missing = sorted({o_ for (o_, e_), (f_, _) in fma_cache.items() if f_ is None})
    log(f"[tube] 튜브 {len(items)}, 정점 {len(Vn)}, 면 {len(Fn)}, FMA 못 찾음 {fma_missing}")

    # ── 측정(전·후)
    old_sp = sc["extra"]["spines"]

    def get_before(sd):
        return lambda nid: [old_sp[("upper", nid, sd)]["spine"]]

    def get_after(sd):
        def g(nid):
            its = [it for it in items if it["nid"] == nid and it["sd"] == sd]
            return [it["spine"] for it in its]
        return g

    rep = {"date": TODAY, "script": "scripts/fma/refine_atlas_upper_nerves.py",
           "basis": "HTML 표시 골격(skeleton_axial·upper·hand, 어깨벌림 28°) 감김수 판정, 골 이격 = 링 반지름 + 1.2 mm, 피부 클램핑 없음",
           "landmarks": {sd: {k: np.round(v, 1).tolist() for k, v in LM[sd].items()} for sd in SIDES},
           "landmark_method": {
               "bone_labels": "BP3D 원본 뼈 요소(FJ obj)에 abduct_arm_vertices(강체, 우 +28°/좌 −28°)를 적용해 표시 정점 최근접 라벨(중앙 0.3~0.5 mm)",
               "humerus": "축 = 위 8%·아래 8% 정점 중심 연결. 머리 = 몸쪽 12% 안쪽 절반 구 적합, 큰결절 = 몸쪽 12% 가장 가쪽, 작은결절 = 3~12% 가장 앞, "
                          "외과목 = 10~32% 단면 폭이 몸통(45%) 폭의 1.25배 이하가 되는 첫 높이, 위관절융기 = 먼쪽 15% 가장 안쪽/가쪽, "
                          "자신경고랑 = 안쪽위관절융기 10 mm 안 가장 뒤 정점, 노신경고랑 = 30~58% 단면에서 −50°→+50°(뒤 0°, 가쪽 +90°) 방향 표면점",
               "forearm": "축 = 위관절융기 중점 → 노·자뼈 먼쪽 3% 중심 중점. 노뼈목 = 위 8~26 mm 중 단면 폭 최소, 붓돌기 = 먼쪽 끝, 뼈사이막 = 노뼈 안쪽면·자뼈 가쪽면 중점",
               "hand": "손목뼈 결절 = 각 뼈의 가장 앞(−Y) 정점(손바닥 = 앞: 해부학 자세의 BP3D 손을 강체 회전만 했으므로 Y 보존). "
                       "손 좌표계: 달뼈 중심 → 셋째 손허리뼈 중심(먼쪽), 가쪽 = 첫째 − 다섯째 손허리뼈. 손가락뼈마다 PCA 축, "
                       "노쪽 s = 손 가쪽축의 축 직교 성분, 바닥쪽 p = 축 × s(손허리뼈에서 앞쪽이 되게, 굽은 손가락을 따라 회전). 엄지는 바닥쪽 = 검지 쪽(해부학 자세에서 엄지 손톱은 가쪽)",
               "carpal_tunnel": "지붕 = 손배뼈·큰마름뼈 결절과 콩알뼈·갈고리뼈 갈고리, 바닥 = 달뼈·알머리뼈 앞면; 몸쪽/먼쪽 입구 = 지붕 중점에서 바닥 쪽 40%",
               "guyon": "몸쪽 = 콩알뼈 앞점 + 가쪽 6 mm + 앞 2 mm, 먼쪽 = 갈고리 앞점 − 가쪽 3 mm + 앞 2.5 mm",
               "axial": "빗장뼈·제1갈비뼈·어깨뼈 BP3D 요소(자세 미적용, 표시와 중앙 1.2~1.6 mm) 라벨. 빗장뼈 중간 = X 중앙값 근처 40정점 평균, 부리돌기 = 어깨뼈 가장 앞",
               "arm_subcutaneous_depth": "위팔 근육(두갈래·세갈래·어깨세모근)은 BP3D 메쉬가 없고 SMPL-X 위팔 피부는 위팔뼈 기준 안쪽으로 약 20 mm 어긋남"
                                         "(위팔 중간: 가쪽 15 mm·안쪽 59 mm). 위팔 피하 신경 깊이 = 같은 높이 노쪽·자쪽피부정맥(표시 vein)의 위팔뼈 축 거리 평균 − 3 mm",
           }}
    rep["routes_meta"] = {"pectoralis_minor_covered_axillary_artery_s_mm": {sd: [round(x, 1) for x in FR[("s2", sd)]] for sd in SIDES}}
    rep["skeletal_relations"] = {}
    for sd in SIDES:
        rep["skeletal_relations"][sd] = {"before": skeletal_metrics(get_before(sd), LM, FR, sc, sd),
                                         "after": skeletal_metrics(get_after(sd), LM, FR, sc, sd)}
    log(f"[metrics] {json.dumps(rep['skeletal_relations']['A'], ensure_ascii=False)}")
    main_before = {nid: old_sp[("upper", nid, "A")]["spine"] for _, nids in SECTION_NERVES.items() for nid in nids
                   if ("upper", nid, "A") in old_sp}
    main_after = {}
    for it in items:
        if it["sd"] == "A" and it["key"] == "main" and not it.get("keep"):
            main_after[it["nid"]] = it["spine"]
    rep["separation"] = {"before": measure_sections(main_before, FR, LM), "after": measure_sections(main_after, FR, LM)}

    # 품질
    sp_new = [it["spine"] for it in items]
    s_new, _ = solid.signed(np.vstack(sp_new))
    vb_old = old_v
    dv, _ = solid.vtree.query(Vn)
    ins_new = np.zeros(len(Vn), bool)
    ins_new[dv < R.CAND_MM] = solid.inside(Vn[dv < R.CAND_MM])
    dv, _ = solid.vtree.query(vb_old)
    ins_old = np.zeros(len(vb_old), bool)
    ins_old[dv < R.CAND_MM] = solid.inside(vb_old[dv < R.CAND_MM])
    old_tubes = [v_ for (reg, nid, sd), v_ in old_sp.items() if reg == "upper"]
    sp_old = np.vstack([t["spine"] for t in old_tubes])
    s_old, _ = solid.signed(sp_old)
    q_old = [R.spine_quality(t["spine"]) for t in old_tubes]
    q_new = [R.spine_quality(it["spine"]) for it in items]
    def bend_at(sp):
        d = np.diff(sp, axis=0)
        n_ = np.linalg.norm(d, axis=1)
        d = d[n_ > 0.2]
        c_ = np.einsum("ij,ij->i", d[:-1], d[1:]) / (np.linalg.norm(d[:-1], axis=1) * np.linalg.norm(d[1:], axis=1) + 1e-9)
        k_ = int(np.argmin(c_))
        return round(float(np.degrees(np.arccos(np.clip(c_[k_], -1, 1)))), 1), k_ + 1, len(sp)
    bend_new = [f'{it["nid"]}/{it["key"]}_{it["sd"]} {bend_at(it["spine"])}' for it, q in zip(items, q_new) if q[1] > 90]
    jr = []
    for it in items:
        if "junction" not in it:
            continue
        par = it["parent"]
        if par[0] == "ext":
            psp = sc["extra"]["spines"][(par[1].replace("nerve_", ""), par[2], it["sd"])]["spine"]
        else:
            psp = next(x for x in items if x["nid"] == par[0] and x["key"] == par[1].split("@")[0] and x["sd"] == it["sd"])["spine"]
        jr.append({"branch": f'{it["nid"]}/{it["key"]}_{it["sd"]}', "parent": "/".join(par), "gap_mm": round(float(np.linalg.norm(psp - it["spine"][0], axis=1).min()), 2)})
    for it in items:
        if it.get("end_parent"):
            ep = it["end_parent"]
            psp = next(x for x in items if x["nid"] == ep[0] and x["key"] == ep[1].split("@")[0] and x["sd"] == it["sd"])["spine"]
            jr.append({"branch": f'{it["nid"]}/{it["key"]}_{it["sd"]}(끝)', "parent": "/".join(ep),
                       "gap_mm": round(float(np.linalg.norm(psp - it["spine"][-1], axis=1).min()), 2)})
    # 다른 신경 레이어 접합(전: 팔신경얼기 시작점 ↔ nerve_trunk·nerve_head_neck 최근접)
    other = np.vstack([v_["spine"] for (reg, nid, sd), v_ in sc["extra"]["spines"].items() if reg in ("trunk", "head_neck")])
    ot = cKDTree(other)
    ext_before = {sd: round(float(ot.query(old_sp[("upper", "brachial_plexus", sd)]["spine"][0])[0]), 2) for sd in SIDES}
    # 근육 관통(측정만), 피부 밖(신뢰·불신뢰 구역)
    mu = trimesh.Trimesh(sc["muscle_upper"][0], sc["muscle_upper"][1], process=False)
    msol = R.Solid([mu], cand_mm=15.0)
    skin_tm = max(trimesh.Trimesh(sc["skin_bmi20"][0], sc["skin_bmi20"][1], process=False).split(only_watertight=False), key=lambda c_: len(c_.faces))
    ssol = R.Solid([skin_tm], cand_mm=1e9)
    bout_cache = SCRATCH / "bone_out_skin.npy"
    if bout_cache.exists():
        bout = np.load(bout_cache)
    else:
        bv = np.vstack([sc[k][0] for k in ("skeleton_upper", "skeleton_hand")] + [sc["skeleton_axial"][0][sc["skeleton_axial"][0][:, 2] > 1100]])
        bout = bv[~ssol.inside(bv)]
        np.save(bout_cache, bout)
    btree = cKDTree(bout)

    def skin_stats(sp):
        sp = np.vstack(sp)
        out_ = ~ssol.inside(sp)
        trusted = btree.query(sp)[0] > R.SKIN_TRUST_MM
        mi = msol.inside(sp)
        return {"spine_pts": int(len(sp)), "out_skin_trusted": f"{int((out_ & trusted).sum())}/{int(trusted.sum())}",
                "out_skin_trusted_pct": round(100 * float((out_ & trusted).sum()) / max(1, trusted.sum()), 2),
                "out_skin_untrusted": f"{int((out_ & ~trusted).sum())}/{int((~trusted).sum())}",
                "out_skin_untrusted_pct": round(100 * float((out_ & ~trusted).sum()) / max(1, (~trusted).sum()), 2),
                "in_muscle_upper_pct(측정만)": round(100 * float(mi.mean()), 2)}

    rep["quality"] = {
        "before": {"tubes": len(old_tubes), "verts": int(len(vb_old)), "faces": int(len(sc["nerve_upper"][1])),
                   "verts_inside_bone": int(ins_old.sum()), "verts_inside_bone_pct": round(100 * ins_old.mean(), 4),
                   "spine_inside_bone": f"{int((s_old < 0).sum())}/{len(s_old)}",
                   "zero_radius_tubes": int(sum(t["rad"].max() < 0.05 for t in old_tubes)),
                   "tubes_bend_gt90": int(sum(q[1] > 90 for q in q_old)),
                   "plexus_start_to_other_nerve_layers_mm": ext_before, **skin_stats([t["spine"] for t in old_tubes])},
        "after": {"tubes": len(items), "verts": int(len(Vn)), "faces": int(len(Fn)),
                  "verts_inside_bone": int(ins_new.sum()), "verts_inside_bone_pct": round(100 * ins_new.mean(), 4),
                  "spine_inside_bone": f"{int((s_new < 0).sum())}/{len(s_new)}",
                  "zero_radius_tubes": int(sum(it["rad"].max() < 0.05 for it in items)),
                  "tubes_bend_gt90": len(bend_new), "tubes_bend_gt90_list": bend_new,
                  "junctions": len(jr), "junction_gap_max_mm": max(j["gap_mm"] for j in jr),
                  "junctions_gt_1mm": [j for j in jr if j["gap_mm"] > 1.0], **skin_stats(sp_new)},
    }
    # 신뢰 구역 피부 밖 분해(신경별·부위별)
    by_nerve, by_zone = {}, {"위팔": 0, "아래팔": 0, "손": 0, "어깨·가슴": 0}
    for it in items:
        sp = it["spine"]
        out_ = (~ssol.inside(sp)) & (btree.query(sp)[0] > R.SKIN_TRUST_MM)
        if out_.any():
            by_nerve[f'{it["nid"]}/{it["key"]}_{it["sd"]}'] = int(out_.sum())
            H_, F_ = FR[("hum", it["sd"])], FR[("fore", it["sd"])]
            for p_ in sp[out_]:
                th, tf = p_ @ H_.u - H_.t0, p_ @ F_.u - F_.t0
                z = "어깨·가슴" if th < 0 else ("위팔" if tf < 0 else ("아래팔" if tf < F_.L else "손"))
                by_zone[z] += 1
    rep["quality"]["after"]["out_skin_trusted_by_zone"] = by_zone
    rep["quality"]["after"]["out_skin_trusted_top"] = dict(sorted(by_nerve.items(), key=lambda kv: -kv[1])[:15])
    rep["junctions"] = jr
    rep["fma_not_found"] = fma_missing
    rep["fma_resolved"] = {f"{k[0]}|{k[1]}": (f"FMA:{v[0]}" if v[0] else None, v[1]) for k, v in fma_cache.items()}
    rep["not_rendered"] = NOT_RENDERED
    rep["kept_as_is"] = KEEP_AS_IS
    rep["tubes"] = [{"tube": f'{it["nid"]}/{it["key"]}_{it["sd"]}', "spine_pts": int(len(it["spine"])),
                     "max_shift_from_route_mm": (round(float(np.linalg.norm(it["spine"] - it["spine0"], axis=1).max()), 1)
                                                 if not it.get("keep") else 0.0)} for it in items]
    log(f"[quality] {json.dumps(rep['quality']['after'], ensure_ascii=False)[:900]}")

    # 그림
    curves_after = [(it["nid"], it["spine"]) for it in items if it["sd"] == "A"]
    curves_before = [(nid, v_["spine"]) for (reg, nid, sd), v_ in old_sp.items() if reg == "upper" and sd == "A" and nid != "misc_nonupper_entries"]
    figdir = OUT_DIR if not args.dry_run else SCRATCH
    plot_overview(sc, FR, LM, curves_after, figdir / "upper_nerves_verify_{n}.png", kr, "팔 신경 골격 기준점 재구성 후(오른팔)")
    plot_overview(sc, FR, LM, curves_before, SCRATCH / "before_{n}.png", kr, "보정 전 HTML(오른팔)")
    plot_sections(sc, FR, LM, main_before, main_after, figdir / "upper_nerves_verify_4_sections.png", kr)
    rep["figures"] = [f"data/fma_3d_custom/upper_nerves_verify_{n}.png" for n in ("1_arm", "2_hand", "3_elbow_wrist", "4_sections")]
    if args.dry_run:
        REPORT.with_suffix(".dryrun.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"[dry-run] HTML·명세 미변경, 보고서 {REPORT.with_suffix('.dryrun.json').name}")
        return
    # 기록
    if not BACKUP.exists():
        shutil.copyfile(HTML, BACKUP)
        log(f"[backup] {BACKUP}")
    text, m, data = R.load_html()
    Lyr = {x["id"]: x for x in data["layers"]}
    nu = Lyr["nerve_upper"]
    nu["pos"] = R.b64(R.bp2view(Vn), "<f4")
    nu["idx"] = R.b64(Fn, "<u4")
    n_drawn = len({it["nid"] for it in items})
    nu["label"] = f"상지 신경 (Upper Limb Nerves, {n_drawn}종 · 골격 기준점 경로)"
    nu["fma"] = "FMA:7157 (절차 생성: 표시 골격 기준점 경로, 2026-12-04)"
    nu["parts"] = parts
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    HTML.write_text(text[:m.start(2)] + payload + text[m.end(2):], encoding="utf-8")
    specs["upper"] = new_upper
    SPECS.write_text(json.dumps(specs, ensure_ascii=False, indent=2), encoding="utf-8")
    # 다시 읽어 검증
    text2, m2, data2 = R.load_html()
    _, _, data0 = load_html_src()
    L0 = {x["id"]: x for x in data0["layers"]}
    same = all(json.dumps(x, sort_keys=True) == json.dumps(L0[x["id"]], sort_keys=True) for x in data2["layers"] if x["id"] != "nerve_upper")
    nu2 = next(x for x in data2["layers"] if x["id"] == "nerve_upper")
    nf = len(R.dec(nu2)[1])
    pp = nu2["parts"]
    cover = pp[0]["f0"] == 0 and pp[-1]["f1"] == nf and all(a["f1"] == b["f0"] for a, b in zip(pp[:-1], pp[1:]))
    rep["html_check"] = {"json_parse": True, "layers": len(data2["layers"]), "other_layers_unchanged": bool(same),
                         "parts": len(pp), "parts_cover_all_faces": bool(cover), "faces": nf,
                         "template_unchanged": text2[:m2.start(2)] == text[:m.start(2)] and text2[m2.end(2):] == text[m.end(2):],
                         "html_mb": round(HTML.stat().st_size / 1048576, 2)}
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[write] {HTML.name}, {SPECS.name}, {REPORT.name}; 확인 {rep['html_check']}")


# ───────────────────────── 7. 메인 ─────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="측정·그림만(HTML·명세 미변경, 보고서는 .dryrun.json)")
    ap.add_argument("--preview", action="store_true", help="보정 전 경로만 그림(스크래치)")
    args = ap.parse_args()
    sc = load_scene()
    LM, FR = measure_landmarks(sc)
    solid = build_solid(sc)
    log(f"[solid] 골 성분 {len(solid.comps)}")
    specs = json.loads(SPECS.read_text(encoding="utf-8"))
    routes = {}
    for sd in SIDES:
        c = SideCtx(sc, LM, FR, sd, solid)
        routes[sd] = build_routes(c)
        FR[("s2", sd)] = c.s2
    log("[routes] 경로 생성")
    new_upper, items = assemble(specs, routes)
    kr = _kr_names(specs)
    if args.preview:
        for it in items:
            it["spine0"] = spine_from_ctrl(it["ctrl"]) if not it.get("keep") else sc["extra"]["spines"][("upper", it["nid"], it["sd"])]["spine"]
        curves = [(it["nid"], it["spine0"]) for it in items if it["sd"] == "A"]
        plot_overview(sc, FR, LM, curves, SCRATCH / "preview_{n}.png", kr, "미리보기(보정 전 경로)")
        s, _ = solid.signed(np.vstack([it["spine0"] for it in items]))
        log(f"[preview] 중심선 점 {len(s)}, 골 내부 {(s < 0).sum()}, 이격 부족(<2 mm) {(s < 2).sum()}")
        return
    run(args, sc, LM, FR, solid, specs, new_upper, items, kr)


if __name__ == "__main__":
    sys.exit(main())
