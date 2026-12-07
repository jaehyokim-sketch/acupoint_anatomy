#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""fma-3d-acupoint-atlas-bmi25.html 얼굴·머리·목 근육 레이어 4종 생성 (근거: data/근육 명칭.xlsx).

근거 문서: tools/fma-3d-acupoint-atlas-bmi25-작업지침서-및-보정내역.md (3.6절)

새 레이어 (group "muscle", muscle_lower 바로 뒤):
  muscle_face            얼굴 근육 (표정근·씹기근·눈확·턱관절)
  muscle_scalp           머리덮개·귓바퀴 근육
  muscle_neck_anterior   앞·옆목 근육 (목뿔위·아래근·혀)
  muscle_neck_posterior  뒤목 근육 (뒤통수밑·널판·반가시)
각 레이어에 parts 배열({ko,en,fma,src,excel,side,f0,f1})을 넣어 3D 클릭 시 부위가 표시되게 한다.

출처
  - BodyParts3D 4.0 메쉬가 있는 근육: 요소 obj를 그대로(원형 유지, 이동 없음) QEM 경량화 + Taubin 4회.
    20면 미만 떠 있는 조각(요소 내 잡음 성분)만 버린다.
  - 메쉬가 없는 근육(표정근·씹기근·머리덮개·귓바퀴근·턱관절 원반·목덜미인대·기관앞막):
    표시 피부(skin_bmi20, SMPL-X)·표시 뼈(skeleton_axial+teeth)·기준점으로 절차 생성(기준점 근사).
    OAP(3D Slicer 두경부 아틀라스) 깨물근·관자근·큰광대근은 형태 불완전·약 20 mm 앞쪽 어긋남으로 쓰지 않는다.
기존 레이어 정리
  - muscle_trunk: 9619·9620·19086 + 22594에서 목 요소를 뺀 것으로 다시 만든다(B.decimate_trimesh 7.5 mm, 원래 방식).
    9616(머리 근육)·9617(목 근육) 요소는 모두 새 레이어로 옮긴다.
  - muscle_upper: 어깨올림근(FJ1532/FJ1532M) 면만 뺀다(나머지 정점 좌표 불변).
뷰어 템플릿: 3D 클릭 시 faceIndex → parts 표시, '순환계 전용' 버튼의 정의되지 않은 변수(layerObjs·L.sl) 수정.

사용 (PowerShell, open3d 필요):
  python -X utf8 scripts/fma/build_head_neck_muscles.py            # HTML 갱신 + 명세·보고서·검증 그림
  python -X utf8 scripts/fma/build_head_neck_muscles.py --dry-run  # HTML 미변경(명세·보고서·그림만)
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
from matplotlib.path import Path as MPath
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import refine_atlas_nerve_bone_clearance as R  # noqa: E402  (load_html, dec, view2bp, bp2view, b64, Solid, winding_number)
import build_fma_3d_atlas as B  # noqa: E402  (smooth_decimate_bone, decimate_trimesh, clear_eyeball_overlap, _catmull_rom_centripetal)
import mesh3d as M  # noqa: E402

REPO = HERE.parents[1]
XLSX = REPO / "data" / "근육 명칭.xlsx"
OUT_DIR = REPO / "data" / "fma_3d_custom"
SPECS = OUT_DIR / "head_neck_muscle_specs.json"
REPORT = OUT_DIR / "head_neck_muscle_report.json"
# 작업 폴더(백업 HTML·캐시): 세션 임시 폴더는 지워질 수 있어 %LOCALAPPDATA%\acupoint_fma\work 로 옮김(2026-12-07)
SCRATCH = Path(os.environ.get("HN_SCRATCH", str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "acupoint_fma" / "work" / "hn")))
CACHE = SCRATCH / "cache"
BACKUP = SCRATCH / "atlas_backup_before_muscles.html"
SMPLX_NPZ = Path(os.environ.get("LOCALAPPDATA", "")) / "acupoint_smplx" / "models" / "SMPLX_MALE.npz"
OBJ_DIR = M.BP3D_DIR / "isa_BP3D_4.0_obj_99"
INVALID = int(o3d.t.geometry.RaycastingScene.INVALID_ID)

SRC_BP3D = "BodyParts3D 4.0"
SRC_SKIN = "절차 생성(기준점 근사: SMPL-X 피부·BP3D 뼈 기준점)"
SRC_BONE = "절차 생성(기준점 근사: BP3D 뼈면 가쪽 투사)"
SRC_SCALP = "절차 생성(기준점 근사: 머리뼈 방사 높이장)"
SRC_TUBE = "절차 생성(기준점 근사: 기시·정지 기준점 방추형 관)"
SRC_MISC = "절차 생성(기준점 근사: BP3D 뼈·연골 기준점)"

NEW_LAYERS = [
    # id, label, color, opacity
    ("muscle_face", "얼굴 근육 (표정근·씹기근·눈확·턱관절)", "#c0504d", 0.7),
    ("muscle_scalp", "머리덮개·귓바퀴 근육 (뒤통수이마근·널힘줄·귓바퀴근)", "#c46a5a", 0.6),
    ("muscle_neck_anterior", "앞·옆목 근육 (목빗근·목뿔위·아래근·혀·목갈비근)", "#b5534f", 0.6),
    ("muscle_neck_posterior", "뒤목 근육 (등세모근 내림부·널판·반가시·뒤통수밑)", "#a94442", 0.6),
]

# ───────────────────────── 부위 목록 ─────────────────────────
# BP3D 부위: (pid, 한글, 영문, FMA(일반 개념), 레이어, 엑셀 근거, {side: [요소]})  side "auto" = 요소별 X 부호로 판정
BP3D_PARTS = [
    ("inferior_oblique_eye", "아래빗근(눈)", "inferior oblique (eye)", 49040, "muscle_face", True, {"R": ["FJ1345"], "L": ["FJ1294"]}),
    ("medial_rectus", "안쪽곧은근", "medial rectus", 49037, "muscle_face", True, {"R": ["FJ1359"], "L": ["FJ1308"]}),
    ("inferior_rectus", "아래곧은근", "inferior rectus", 49036, "muscle_face", False, {"R": ["FJ1346"], "L": ["FJ1295"]}),
    ("lateral_rectus", "가쪽곧은근", "lateral rectus", 49038, "muscle_face", False, {"R": ["FJ1355"], "L": ["FJ1304"]}),
    ("superior_rectus", "위곧은근", "superior rectus", 49035, "muscle_face", False, {"R": ["FJ1374"], "L": ["FJ1323"]}),
    ("superior_oblique_eye", "위빗근(눈)", "superior oblique (eye)", 49039, "muscle_face", False, {"R": ["FJ1373"], "L": ["FJ1322"]}),
    ("levator_palpebrae", "위눈꺼풀올림근", "levator palpebrae superioris", 49041, "muscle_face", False, {"R": ["FJ1357"], "L": ["FJ1306"]}),
    ("levator_veli_palatini", "입천장올림근", "levator veli palatini", 46727, "muscle_face", False, {"R": ["FJ2753"], "L": ["FJ2741"]}),
    ("tensor_veli_palatini", "입천장긴장근", "tensor veli palatini", 46730, "muscle_face", False, {"R": ["FJ2760"], "L": ["FJ2748"]}),
    ("uvula_muscle", "목젖근", "musculus uvulae", 46733, "muscle_face", False, {"M": ["FJ2762"]}),
    # 앞·옆목
    ("scm", "목빗근", "sternocleidomastoid", 13407, "muscle_neck_anterior", True, {"R": ["FJ1595"], "L": ["FJ1573"]}),
    ("platysma", "넓은목근", "platysma", 45738, "muscle_neck_anterior", True, {"R": ["FJ1587"], "L": ["FJ1558"]}),
    ("sternohyoid", "복장목뿔근", "sternohyoid", 13341, "muscle_neck_anterior", True, {"R": ["FJ1596"], "L": ["FJ1574"]}),
    ("sternothyroid", "복장방패근", "sternothyroid", 13343, "muscle_neck_anterior", True, {"R": ["FJ1597"], "L": ["FJ1575"]}),
    ("thyrohyoid", "방패목뿔근", "thyrohyoid", 13344, "muscle_neck_anterior", True, {"R": ["FJ1599"], "L": ["FJ1577"]}),
    ("omohyoid", "어깨목뿔근", "omohyoid", 13342, "muscle_neck_anterior", True, {"R": ["FJ1586"], "L": ["FJ1565"]}),
    ("mylohyoid", "턱목뿔근", "mylohyoid", 46320, "muscle_neck_anterior", True, {"R": ["FJ1583"], "L": ["FJ1562"]}),
    ("geniohyoid", "턱끝목뿔근", "geniohyoid", 46325, "muscle_neck_anterior", True, {"R": ["FJ1580"], "L": ["FJ1559"]}),
    ("digastric", "두힘살근", "digastric", 46291, "muscle_neck_anterior", True, {"R": ["FJ1556", "FJ1579"], "L": ["FJ1555", "FJ1560", "FJ1578"]}),
    ("stylohyoid", "붓목뿔근", "stylohyoid", 9625, "muscle_neck_anterior", False, {"R": ["FJ1598"], "L": ["FJ1576"]}),
    ("stylohyoid_ligament", "붓목뿔인대", "stylohyoid ligament", 72308, "muscle_neck_anterior", True, {"auto": ["FJ2763", "FJ2764"]}),
    ("genioglossus", "턱끝혀근", "genioglossus", 46690, "muscle_neck_anterior", True, {"R": ["FJ2750"], "L": ["FJ2738"]}),
    ("tongue", "혀", "tongue", 54640, "muscle_neck_anterior", True, {"M": ["FJ2761"]}),
    ("scalenus_anterior", "앞목갈비근", "scalenus anterior", 13385, "muscle_neck_anterior", True, {"R": ["FJ1592"], "L": ["FJ1570"]}),
    ("scalenus_medius", "중간목갈비근", "scalenus medius", 13386, "muscle_neck_anterior", True, {"R": ["FJ1593"], "L": ["FJ1571"]}),
    ("scalenus_posterior", "뒤목갈비근", "scalenus posterior", 13387, "muscle_neck_anterior", False, {"R": ["FJ1594"], "L": ["FJ1572"]}),
    ("hyoglossus", "목뿔혀근", "hyoglossus", 46691, "muscle_neck_anterior", False, {"R": ["FJ2751"], "L": ["FJ2739"]}),
    ("sup_constrictor", "위인두수축근", "superior pharyngeal constrictor", 46621, "muscle_neck_anterior", False, {"R": ["FJ2759"], "L": ["FJ2747"]}),
    ("mid_constrictor", "중간인두수축근", "middle pharyngeal constrictor", 46622, "muscle_neck_anterior", False, {"auto": ["FJ2742", "FJ2754"]}),
    ("inf_constrictor", "아래인두수축근", "inferior pharyngeal constrictor", 46623, "muscle_neck_anterior", False, {"R": ["FJ2752"], "L": ["FJ2740"]}),
    ("stylopharyngeus", "붓인두근", "stylopharyngeus", 46664, "muscle_neck_anterior", False, {"R": ["FJ2758"], "L": ["FJ2746"]}),
    ("palatopharyngeus", "입천장인두근", "palatopharyngeus", 46666, "muscle_neck_anterior", False, {"R": ["FJ2755"], "L": ["FJ2743"]}),
    ("salpingopharyngeus", "귀관인두근", "salpingopharyngeus", 46665, "muscle_neck_anterior", False, {"R": ["FJ2757"], "L": ["FJ2745"]}),
    ("thyroarytenoid", "방패모뿔근", "thyro-arytenoid", 46588, "muscle_neck_anterior", False, {"R": ["FJ2802", "FJ2803"], "L": ["FJ2784", "FJ2785"]}),
    ("vocalis", "성대근", "vocalis", 46591, "muscle_neck_anterior", False, {"R": ["FJ2806"], "L": ["FJ2788"]}),
    ("lat_cricoarytenoid", "가쪽반지모뿔근", "lateral crico-arytenoid", 46579, "muscle_neck_anterior", False, {"R": ["FJ2796"], "L": ["FJ2778"]}),
    ("post_cricoarytenoid", "뒤반지모뿔근", "posterior crico-arytenoid", 46576, "muscle_neck_anterior", False, {"R": ["FJ2800"], "L": ["FJ2782"]}),
    ("oblique_arytenoid", "빗모뿔근", "oblique arytenoid", 46583, "muscle_neck_anterior", False, {"M": ["FJ2780", "FJ2798"]}),
    ("transverse_arytenoid", "가로모뿔근", "transverse arytenoid", 46582, "muscle_neck_anterior", False, {"M": ["FJ2809"]}),
    ("longus_capitis", "머리긴근", "longus capitis", 46308, "muscle_neck_anterior", False, {"R": ["FJ1582"], "L": ["FJ1561"]}),
    ("rectus_capitis_anterior", "앞머리곧은근", "rectus capitis anterior", 46312, "muscle_neck_anterior", False, {"R": ["FJ1588"], "L": ["FJ1566"]}),
    ("rectus_capitis_lateralis", "가쪽머리곧은근", "rectus capitis lateralis", 46316, "muscle_neck_anterior", False, {"R": ["FJ1591"], "L": ["FJ1569"]}),
    # 뒤목
    ("trapezius_desc", "등세모근 내림부", "descending part of trapezius", 32557, "muscle_neck_posterior", True, {"R": ["FJ1521"], "L": ["FJ1521M"]}),
    ("splenius_capitis", "머리널판근", "splenius capitis", 22653, "muscle_neck_posterior", True, {"R": ["FJ1545"], "L": ["FJ1545M"]}),
    ("splenius_cervicis", "목널판근", "splenius cervicis", 22681, "muscle_neck_posterior", True, {"R": ["FJ1546"], "L": ["FJ1546M"]}),
    ("levator_scapulae", "어깨올림근", "levator scapulae", 32519, "muscle_neck_posterior", True, {"R": ["FJ1532"], "L": ["FJ1532M"]}),
    ("semispinalis_capitis", "머리반가시근", "semispinalis capitis", 22830, "muscle_neck_posterior", True, {"R": ["FJ1538"], "L": ["FJ1538M"]}),
    ("semispinalis_cervicis", "목반가시근", "semispinalis cervicis", 22829, "muscle_neck_posterior", True, {"R": ["FJ1539"], "L": ["FJ1539M"]}),
    ("spinalis_cervicis", "목가시근", "spinalis cervicis", 22770, "muscle_neck_posterior", True, {"R": ["FJ1543"], "L": ["FJ1543M"]}),
    ("interspinales_cervicis", "목가시사이근", "interspinales cervicis", 71309, "muscle_neck_posterior", True, {"R": ["FJ1552"], "L": ["FJ1552M"]}),
    ("iliocostalis_cervicis", "목엉덩갈비근", "iliocostalis cervicis", 22704, "muscle_neck_posterior", True, {"R": ["FJ1526"], "L": ["FJ1526M"]}),
    ("rcp_major", "큰뒤머리곧은근", "rectus capitis posterior major", 32525, "muscle_neck_posterior", True, {"R": ["FJ1589"], "L": ["FJ1567"]}),
    ("rcp_minor", "작은뒤머리곧은근", "rectus capitis posterior minor", 32526, "muscle_neck_posterior", True, {"R": ["FJ1590"], "L": ["FJ1568"]}),
    ("obl_cap_sup", "위머리빗근", "obliquus capitis superior", 32527, "muscle_neck_posterior", True, {"R": ["FJ1585"], "L": ["FJ1564"]}),
    ("obl_cap_inf", "아래머리빗근", "obliquus capitis inferior", 32528, "muscle_neck_posterior", True, {"R": ["FJ1584"], "L": ["FJ1563"]}),
    ("longissimus_capitis", "머리가장긴근", "longissimus capitis", 22714, "muscle_neck_posterior", False, {"R": ["FJ1533"], "L": ["FJ1533M"]}),
    ("longissimus_cervicis", "목가장긴근", "longissimus cervicis", 22711, "muscle_neck_posterior", False, {"R": ["FJ1534"], "L": ["FJ1534M"]}),
    ("rotatores_cervicis", "목돌림근", "rotatores cervicis", 23082, "muscle_neck_posterior", False, {"R": ["FJ1524"], "L": ["FJ1524M"]}),
]
# 22594(척주 근육)에서 새 목 레이어로 옮기는 요소
MOVED_22594 = sorted({e for p in BP3D_PARTS for els in p[6].values() for e in els
                      if e[:6] in {"FJ1524", "FJ1526", "FJ1533", "FJ1534", "FJ1538", "FJ1539", "FJ1543", "FJ1545", "FJ1546"}
                      or e in {"FJ1561", "FJ1563", "FJ1564", "FJ1566", "FJ1567", "FJ1568", "FJ1569", "FJ1582", "FJ1584",
                               "FJ1585", "FJ1588", "FJ1589", "FJ1590", "FJ1591"}})

# 절차 생성 부위: (pid, 한글, 영문, FMA, 레이어, 엑셀 근거, 출처)
PROC_PARTS = [
    ("orbicularis_oris", "입둘레근", "orbicularis oris", 46841, "muscle_face", True, SRC_SKIN),
    ("orbicularis_oculi", "눈둘레근", "orbicularis oculi", 46779, "muscle_face", True, SRC_SKIN),
    ("corrugator", "눈썹주름근", "corrugator supercilii", 46794, "muscle_face", True, SRC_SKIN),
    ("dep_supercilii", "눈썹내림근", "depressor supercilii", 46798, "muscle_face", True, SRC_SKIN),
    ("nasalis", "코근", "nasalis", 46770, "muscle_face", True, SRC_SKIN),
    ("dep_septi", "코중격내림근", "depressor septi nasi", 46777, "muscle_face", True, SRC_SKIN),
    ("llsan", "위입술콧방울올림근", "levator labii superioris alaeque nasi", 46802, "muscle_face", True, SRC_SKIN),
    ("lls", "위입술올림근", "levator labii superioris", 46805, "muscle_face", True, SRC_SKIN),
    ("zyg_minor", "작은광대근", "zygomaticus minor", 46811, "muscle_face", True, SRC_SKIN),
    ("zyg_major", "큰광대근", "zygomaticus major", 46810, "muscle_face", True, SRC_SKIN),
    ("lao", "입꼬리올림근", "levator anguli oris", 46822, "muscle_face", True, SRC_SKIN),
    ("risorius", "입꼬리당김근", "risorius", 46838, "muscle_face", True, SRC_SKIN),
    ("dao", "입꼬리내림근", "depressor anguli oris", 46828, "muscle_face", True, SRC_SKIN),
    ("dli", "아래입술내림근", "depressor labii inferioris", 46816, "muscle_face", True, SRC_SKIN),
    ("mentalis", "턱끝근", "mentalis", 46825, "muscle_face", True, SRC_SKIN),
    ("buccinator", "볼근", "buccinator", 46834, "muscle_face", True, SRC_BONE),
    ("masseter", "깨물근", "masseter", 48996, "muscle_face", True, SRC_BONE),
    ("temporalis", "관자근", "temporalis", 49006, "muscle_face", True, SRC_BONE),
    ("medial_pterygoid", "안쪽날개근", "medial pterygoid", 49011, "muscle_face", True, SRC_TUBE),
    ("lateral_pterygoid", "가쪽날개근", "lateral pterygoid", 49015, "muscle_face", True, SRC_TUBE),
    ("lat_pteryg_tendon", "가쪽날개근의 힘줄", "tendon of lateral pterygoid", 54053, "muscle_face", True, SRC_TUBE),
    ("tmj_disc", "턱관절 원반", "articular disc of temporomandibular joint", 57059, "muscle_face", True, SRC_MISC),
    ("frontal_belly", "뒤통수이마근의 이마힘살", "frontal belly of occipitofrontalis", 46757, "muscle_scalp", True, SRC_SCALP),
    ("occipital_belly", "뒤통수이마근의 뒤통수힘살", "occipital belly of occipitofrontalis", 46758, "muscle_scalp", True, SRC_SCALP),
    ("epicranial_aponeurosis", "머리덮개널힘줄", "epicranial aponeurosis", 46768, "muscle_scalp", True, SRC_SCALP),
    ("pericranium", "머리뼈바깥막", "pericranium", 76623, "muscle_scalp", True, SRC_SCALP),
    ("temporal_fascia", "관자근막", "temporal fascia", 76863, "muscle_scalp", True, SRC_BONE),
    ("auricularis_anterior", "앞귓바퀴근", "auricularis anterior", 46856, "muscle_scalp", True, SRC_SKIN),
    ("auricularis_superior", "위귓바퀴근", "auricularis superior", 46855, "muscle_scalp", True, SRC_SKIN),
    ("auricularis_posterior", "뒤귓바퀴근", "auricularis posterior", 46857, "muscle_scalp", True, SRC_SKIN),
    ("pretracheal_fascia", "기관앞막", "pretracheal fascia", 46559, "muscle_neck_anterior", True, SRC_MISC),
    ("nuchal_ligament", "목덜미인대", "nuchal ligament", 13427, "muscle_neck_posterior", True, SRC_MISC),
]

# 표정근 피부 리본(오른쪽 기준, BP3D mm). ctrl: (x, z) → 앞에서 쏜 광선의 피부점, (x, y, z) → 그대로.
# knots: (호길이 비 s, 폭 w, 피부→바깥면 깊이 d_out, 두께 th, 뼈 붙임 a) — a=1이면 안쪽면 = 뼈 − 0.6 mm.
# 근거: 기준점(SMPL-X 얼굴 51점, BP3D 뼈) — 눈썹 L0–4, 콧방울 L14(−11.8, 1479), 코기둥밑 L16(z 1475),
# 안쪽눈구석 L22(−19.9, 1520), 입꼬리 L31(−20.7, 1456.7), 눈확아래구멍(−29.5, 1506.5), 아래턱 아래모서리 z≈1422.
EXPR = {
    "corrugator": [dict(ctrl=[(-9, 1533), (-19, 1539), (-30, 1544), (-39, 1546)],
                        knots=[(0, 8, 3.5, 2.5, 1), (0.3, 8, 3.0, 2.5, 0), (1, 6, 1.5, 2.0, 0)])],
    "dep_supercilii": [dict(ctrl=[(-14, 1525), (-15, 1531), (-16, 1537)],
                            knots=[(0, 6, 1.5, 1.5, 1), (0.4, 6, 1.5, 1.5, 0), (1, 5, 1.2, 1.2, 0)], nt=7)],
    "nasalis": [dict(ctrl=[(-17, 1477), (-14, 1486), (-9, 1492.5), (-3.5, 1495)],      # 가로부: 송곳니 융기 → 콧등 널힘줄
                     knots=[(0, 7, 1.2, 1.2, 1), (0.25, 8, 1.2, 1.2, 0), (1, 9, 1.1, 0.8, 0)]),
                dict(ctrl=[(-18, 1471), (-15, 1476), (-12.5, 1480)],                 # 콧방울부
                     knots=[(0, 5, 1.3, 1.2, 1), (0.4, 5, 1.3, 1.2, 0), (1, 4, 1.2, 1.0, 0)], nt=7)],
    "dep_septi": [dict(ctrl=[(-4, 1464), (-3, 1470), (-1.9, 1475)],
                       knots=[(0, 4, 2.5, 1.5, 1), (0.5, 4, 2.0, 1.5, 0), (1, 3.5, 1.5, 1.2, 0)], nt=7)],
    "llsan": [dict(ctrl=[(-14, 1517), (-16.5, 1503), (-17.5, 1489), (-16, 1476), (-13.5, 1468)],
                   knots=[(0, 5, 1.0, 1.5, 1), (0.2, 6, 1.0, 1.5, 0), (1, 9, 1.5, 1.5, 0)])],
    "lls": [dict(ctrl=[(-29, 1511), (-26, 1497), (-22, 1482), (-19, 1467)],
                 knots=[(0, 16, 2.0, 2.0, 1), (0.25, 15, 2.0, 2.0, 0), (1, 11, 1.5, 2.0, 0)])],
    "zyg_minor": [dict(ctrl=[(-40, 1501), (-33, 1489), (-27, 1477), (-22.5, 1467)],
                       knots=[(0, 7, 2.0, 1.8, 1), (0.25, 7, 2.0, 1.8, 0), (1, 7, 1.6, 1.6, 0)])],
    "zyg_major": [dict(ctrl=[(-53, 1491), (-46, 1480), (-38, 1469), (-30, 1459)],
                       knots=[(0, 10, 3.0, 3.0, 1), (0.25, 10, 3.0, 3.0, 0), (1, 8, 2.5, 2.5, 0)])],
    "lao": [dict(ctrl=[(-27, 1495), (-28, 1482), (-29.5, 1468), (-30, 1460)],
                 knots=[(0, 10, 4.6, 2.0, 1), (0.3, 9, 4.2, 2.0, 0), (1, 7, 3.0, 2.0, 0)])],
    "risorius": [dict(ctrl=[(-62, -128, 1460), (-50, 1459), (-39, 1458), (-31, 1457)],
                      knots=[(0, 8, 1.2, 1.0, 0), (1, 5, 1.2, 1.0, 0)], nt=7)],
    "dao": [dict(ctrl=[(-26, 1428), (-27, 1437), (-28.5, 1447), (-29.5, 1455)],
                 knots=[(0, 25, 1.5, 2.0, 1), (0.25, 20, 1.5, 2.0, 0), (1, 6, 1.5, 1.8, 0)], nt=11)],
    "dli": [dict(ctrl=[(-14, 1430), (-12, 1440), (-9, 1449)],
                 knots=[(0, 12, 3.0, 2.0, 1), (0.3, 13, 2.6, 2.0, 0), (1, 14, 2.0, 1.8, 0)])],
    "mentalis": [dict(ctrl=[(-5, 1443), (-5.5, 1436), (-6.5, 1428)],
                      knots=[(0, 6, 1.0, 3.0, 1), (0.6, 8, 1.0, 3.0, 0), (1, 8, 1.0, 2.5, 0)], nt=7)],
}


# ───────────────────────── 기하 도구 ─────────────────────────
def unit(a, axis=-1):
    return a / (np.linalg.norm(a, axis=axis, keepdims=True) + 1e-12)


def crop(V, F, zmin=None, keep=None):
    if keep is None:
        keep = np.any(V[F][:, :, 2] > zmin, axis=1)
    F2 = F[keep]
    u, inv = np.unique(F2.ravel(), return_inverse=True)
    return V[u], inv.reshape(-1, 3)


def concat(meshes):
    Vs, Fs, o = [], [], 0
    for V, F in meshes:
        Vs.append(np.asarray(V, float))
        Fs.append(np.asarray(F, np.int64) + o)
        o += len(V)
    if not Vs:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    return np.vstack(Vs), np.vstack(Fs)


class Scene:
    """open3d RaycastingScene 래퍼: 광선(첫 교차·전체 교차), 거리, 보간 정점 법선."""

    def __init__(self, V, F):
        self.V = np.asarray(V, np.float64)
        self.F = np.asarray(F, np.int64)
        self.sc = o3d.t.geometry.RaycastingScene()
        self.sc.add_triangles(o3d.core.Tensor(self.V.astype(np.float32)), o3d.core.Tensor(self.F.astype(np.uint32)))
        self.vn = trimesh.Trimesh(self.V, self.F, process=False).vertex_normals.copy()

    @staticmethod
    def _rays(O, D):
        return o3d.core.Tensor(np.hstack([O, unit(D)]).astype(np.float32))

    def normal(self, pid, uv):
        n = np.zeros((len(pid), 3))
        ok = pid >= 0
        f = self.F[pid[ok]]
        u, v = uv[ok, 0:1], uv[ok, 1:2]
        n[ok] = (1 - u - v) * self.vn[f[:, 0]] + u * self.vn[f[:, 1]] + v * self.vn[f[:, 2]]
        return unit(n)

    def cast(self, O, D, tmax=np.inf):
        r = self.sc.cast_rays(self._rays(O, D))
        t = r["t_hit"].numpy().astype(np.float64)
        pid = r["primitive_ids"].numpy().astype(np.int64)
        uv = r["primitive_uvs"].numpy().astype(np.float64)
        bad = ~np.isfinite(t) | (t > tmax) | (pid == INVALID)
        t[bad] = np.inf
        pid[bad] = -1
        return t, pid, uv

    def hits(self, O, D, tmax=np.inf):
        r = self.sc.list_intersections(self._rays(O, D))
        sp = r["ray_splits"].numpy()
        t = r["t_hit"].numpy().astype(np.float64)
        out = []
        for i in range(len(O)):
            ti = np.sort(t[sp[i]:sp[i + 1]])
            out.append(ti[ti < tmax])
        return out

    def dist(self, P):
        return self.sc.compute_distance(o3d.core.Tensor(np.asarray(P, np.float32))).numpy().astype(np.float64)

    def closest(self, P):
        r = self.sc.compute_closest_points(o3d.core.Tensor(np.asarray(P, np.float32)))
        pid = r["primitive_ids"].numpy().astype(np.int64)
        return r["points"].numpy().astype(np.float64), pid, r["primitive_uvs"].numpy().astype(np.float64)


def slab(OUT, IN, valid, periodic=False):
    """격자 바깥면·안쪽면 → 닫힌 판 메쉬(유효 셀의 위·아래 면 + 경계 모서리 옆면)."""
    nu, nv = valid.shape
    idx = -np.ones((nu, nv), np.int64)
    n = int(valid.sum())
    idx[valid] = np.arange(n)
    V = np.vstack([OUT[valid], IN[valid]])
    nci = nu if periodic else nu - 1
    ii = np.arange(nci)
    i2 = (ii + 1) % nu
    a = idx[ii][:, :-1]
    b = idx[i2][:, :-1]
    c = idx[i2][:, 1:]
    d = idx[ii][:, 1:]
    cv = (a >= 0) & (b >= 0) & (c >= 0) & (d >= 0)
    A, Bq, C, D = a[cv], b[cv], c[cv], d[cv]
    F = [np.c_[A, Bq, C], np.c_[A, C, D], np.c_[C, Bq, A] + n, np.c_[D, C, A] + n]
    ncj = nv - 1

    def cell_ok(i, j):
        if periodic:
            i = i % nu
        ok = (i >= 0) & (i < nci) & (j >= 0) & (j < ncj)
        out = np.zeros(i.shape, bool)
        out[ok] = cv[i[ok], j[ok]]
        return out

    ci, cj = np.nonzero(cv)
    walls = []
    for (p, q), (di, dj) in (((a, b), (0, -1)), ((b, c), (1, 0)), ((c, d), (0, 1)), ((d, a), (-1, 0))):
        nb = cell_ok(ci + di, cj + dj)
        P, Q = p[ci, cj][~nb], q[ci, cj][~nb]
        walls += [np.c_[Q, P, P + n], np.c_[Q, P + n, Q + n]]
    F = np.vstack(F + walls)
    return V, F


def smooth_grid(A, periodic=False, it=1, mask=None):
    A = A.copy()
    for _ in range(it):
        P = np.pad(A, [(1, 1), (1, 1)] + [(0, 0)] * (A.ndim - 2), mode="edge")
        if periodic:
            P[0, 1:-1], P[-1, 1:-1] = A[-1], A[0]
        nb = (P[:-2, 1:-1] + P[2:, 1:-1] + P[1:-1, :-2] + P[1:-1, 2:] + 2 * A) / 6.0
        if mask is None:
            A = nb
        else:
            A[mask] = nb[mask]
    return A


def masked_gauss(A, valid, sigma):
    W = ndimage.gaussian_filter(valid.astype(float), sigma, mode="nearest")
    X = ndimage.gaussian_filter(np.where(valid, A, 0.0), sigma, mode="nearest")
    out = A.copy()
    out[valid] = (X / np.maximum(W, 1e-9))[valid]
    return out


def inpaint(A, valid, iters=400):
    A = A.copy()
    miss = valid & ~np.isfinite(A)
    if not miss.any():
        return A
    known = valid & np.isfinite(A)
    if not known.any():
        return A
    A[miss] = np.nanmedian(A[known])
    for _ in range(iters):
        P = np.pad(A, 1, mode="edge")
        Vp = np.pad(valid, 1, mode="constant")
        s = np.zeros_like(A)
        w = np.zeros_like(A)
        for sl in ((slice(None, -2), slice(1, -1)), (slice(2, None), slice(1, -1)),
                   (slice(1, -1), slice(None, -2)), (slice(1, -1), slice(2, None))):
            s += np.where(Vp[sl], P[sl], 0.0)
            w += Vp[sl]
        A[miss] = (s / np.maximum(w, 1))[miss]
    return A


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def adjacency(F, n):
    r = np.r_[F[:, 0], F[:, 1], F[:, 2], F[:, 1], F[:, 2], F[:, 0]]
    c = np.r_[F[:, 1], F[:, 2], F[:, 0], F[:, 0], F[:, 1], F[:, 2]]
    A = coo_matrix((np.ones(len(r)), (r, c)), shape=(n, n)).tocsr()
    A.data[:] = 1.0
    return A


def laplace(V, F, lam=0.4, it=1):
    A = adjacency(F, len(V))
    deg = np.asarray(A.sum(1)).ravel()
    for _ in range(it):
        V = V + lam * ((A @ V) / np.maximum(deg, 1)[:, None] - V)
    return V


# ───────────────────────── 기준 데이터 ─────────────────────────
class Ctx:
    pass


def load_context(log):
    C = Ctx()
    t0 = time.time()
    C.text, C.m, C.data = R.load_html()
    C.L = {L["id"]: L for L in C.data["layers"]}

    def bp(lid):
        v, f = R.dec(C.L[lid])
        return R.view2bp(v), f

    C.skin_v, C.skin_f = bp("skin_bmi20")
    ax_v, ax_f = crop(*bp("skeleton_axial"), zmin=1240)
    th_v, th_f = bp("teeth")
    ca_v, ca_f = crop(*bp("cartilage"), zmin=1240)
    tr_v, tr_f = crop(*bp("trachea"), zmin=1240)
    C.bone = concat([(ax_v, ax_f), (th_v, th_f)])
    C.bone_parts = [(ax_v, ax_f), (th_v, th_f)]
    C.cart = (ca_v, ca_f)
    C.trachea = (tr_v, tr_f)
    C.SB = Scene(*C.bone)
    C.SBC = Scene(*concat([C.bone, C.cart]))
    # 피부 법선 방향(바깥) 확인
    sv, sf = C.skin_v, C.skin_f
    tmp = trimesh.Trimesh(sv, sf, process=False)
    head = sv[:, 2] > 1450
    hc = sv[head].mean(0)
    if np.mean(np.einsum("ij,ij->i", tmp.vertex_normals[head], sv[head] - hc)) < 0:
        sf = sf[:, ::-1].copy()
        C.skin_f = sf
    C.SS = Scene(sv, sf)
    # 투영용 피부: 뼈에서 28 mm 넘는 면, 귓바퀴 면(|x|>58, 뼈 12 mm 밖, 귀 높이) 제외
    cen = sv[sf].mean(1)
    near = cen[:, 2] > 1240
    db = np.full(len(sf), np.inf)
    db[near] = C.SB.dist(cen[near])
    auricle = (np.abs(cen[:, 0]) > 58) & (db > 12) & (cen[:, 2] > 1465) & (cen[:, 2] < 1580) & (cen[:, 1] > -115) & (cen[:, 1] < -5)
    C.skin_sub_keep = near & (db <= 28) & ~auricle
    C.SSS = Scene(sv, sf[C.skin_sub_keep])
    C.auricle_faces = auricle
    # SMPL-X 얼굴 기준점 51
    z = np.load(SMPLX_NPZ, allow_pickle=True)
    lf = z["lmk_faces_idx"].astype(np.int64)
    lb = z["lmk_bary_coords"].astype(np.float64)
    C.lmk = np.einsum("ij,ijk->ik", lb, sv[z["f"].astype(np.int64)[lf]])
    log(f"[기준] HTML·뼈·피부 로드 {time.time() - t0:.1f}s | 뼈(두경부) {len(C.bone[1])}면, 투영 피부 {C.skin_sub_keep.sum()}면, 귓바퀴 제외 {auricle.sum()}면")
    C.BL = bone_landmarks(C, log)
    return C


def bone_landmarks(C, log):
    """BP3D 원본 뼈에서 기시·정지 기준점. 감독자 확인값(bone_landmarks.json의 신뢰 항목) + 잘못 잡힌 항목 재계산."""
    cache = CACHE / "bone_landmarks_v2.json"
    if cache.exists():
        return {k: np.array(v) if isinstance(v[0], (int, float)) else [np.array(p) for p in v]
                for k, v in json.loads(cache.read_text(encoding="utf-8")).items()}

    def ld(fid, side=None):
        return np.asarray(M.load_mesh(fid, side=side)[0].vertices, float)

    mand, front = ld(52748), ld(52734)
    verts = {n: ld(f) for n, f in [("C1", 12519), ("C2", 12520), ("C3", 12521), ("C4", 12522), ("C5", 12523), ("C6", 12524), ("C7", 12525)]}
    BL = {}
    fm = front[(np.abs(front[:, 0]) < 4) & (front[:, 2] > 1528) & (front[:, 2] < 1556)]
    BL["glabella"] = fm[np.argmin(fm[:, 1])]
    for n, v in verts.items():
        vm = v[np.abs(v[:, 0]) < 6]
        BL[f"{n}_spinous"] = vm[np.argmax(vm[:, 1])]
    for k, sg, side in (("R", -1, "right"), ("L", 1, "left")):
        zyg, temp = ld(52747, side), ld(52737, side)
        hm = mand[sg * mand[:, 0] > 15]
        post = hm[hm[:, 1] > np.percentile(hm[:, 1], 80)]
        cond = post[np.argmax(post[:, 2])]
        ram = hm[(hm[:, 1] < cond[1] - 15) & (hm[:, 1] > cond[1] - 45)]
        cor = ram[np.argmax(ram[:, 2])]
        prof = []
        for yb in np.arange(cor[1] + 4, cond[1] - 4, 2.0):
            s = hm[np.abs(hm[:, 1] - yb) < 1.0]
            if len(s):
                prof.append(s[np.argmax(s[:, 2])])
        BL[f"condyle_{k}"], BL[f"coronoid_{k}"] = cond, cor
        BL[f"notch_{k}"] = min(prof, key=lambda p: p[2])
        BL[f"gonion_{k}"] = hm[np.argmax(hm[:, 1] - hm[:, 2])]
        # 아래턱가지 뒤모서리(z별 최대 y)·아래모서리(y별 최소 z)
        BL[f"ramus_post_{k}"] = [np.r_[zb, hm[(np.abs(hm[:, 2] - zb) < 1.5) & (sg * hm[:, 0] > 30)][:, 1].max()]
                                 for zb in np.arange(1452, 1500, 4.0)]
        BL[f"mand_low_{k}"] = [np.r_[yb, hm[(np.abs(hm[:, 1] - yb) < 1.5) & (sg * hm[:, 0] > 20)][:, 2].min()]
                               for yb in np.arange(-136, -100, 4.0)]
        zt = np.vstack([zyg, temp])
        lat = sg * zt[:, 0]
        arch = zt[(zt[:, 1] > -150) & (zt[:, 1] < -94) & (zt[:, 2] > 1468) & (zt[:, 2] < 1522) & (lat > 50)]
        low, top = [], []
        for yb in np.arange(-146, -97, 3.0):
            s = arch[np.abs(arch[:, 1] - yb) < 1.5]
            if len(s):
                low.append(np.r_[yb, s[:, 2].min()])
            s2 = s[(sg * s[:, 0] > 58) & (s[:, 2] < 1516)] if len(s) else s
            if len(s2) and yb > -133:
                top.append(np.r_[yb, s2[:, 2].max()])
        BL[f"arch_low_{k}"], BL[f"arch_top_{k}"] = low, top
        BL[f"arch_lat_{k}"] = arch[np.argmax(sg * arch[:, 0])]
        zb_ = zyg[(zyg[:, 2] > 1486) & (zyg[:, 2] < 1512)]
        BL[f"malar_{k}"] = zb_[np.argmax(-zb_[:, 1] + 0.6 * sg * zb_[:, 0])]
    # 감독자 확인값은 저장소에 보존(data/fma_3d_custom/head_neck_bone_landmarks_confirmed.json = 원래 작업 폴더의 bone_landmarks.json)
    lm = OUT_DIR / "head_neck_bone_landmarks_confirmed.json"
    old = json.loads((lm if lm.exists() else SCRATCH / "bone_landmarks.json").read_text(encoding="utf-8"))
    for key in ("eye_c", "mastoid", "meatus", "front_zygproc", "pteryg_plate", "zyg_lowest", "ramus_lat"):
        for k in "RL":
            BL[f"{key}_{k}"] = np.array(old[f"{key}_{k}"])
    for key in ("menton", "pogonion", "nasion", "rhinion", "ans", "prosthion", "inion", "hyoid_body",
                "jugular_notch", "thyroid_prominence", "opisthion_region"):
        BL[key] = np.array(old[key])
    CACHE.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({k: (v.tolist() if isinstance(v, np.ndarray) else [p.tolist() for p in v])
                                 for k, v in BL.items()}, ensure_ascii=False, indent=1), encoding="utf-8")
    log("[기준] 뼈 기준점 재계산: " + ", ".join(f"{k}={np.round(BL[k], 1).tolist()}" for k in
                                         ("glabella", "malar_R", "arch_lat_R", "notch_R", "condyle_R", "coronoid_R")))
    return BL


# ───────────────────────── 피부 투영 ─────────────────────────
def proj_front(C, XZ):
    XZ = np.asarray(XZ, float)
    O = np.c_[XZ[:, 0], np.full(len(XZ), -330.0), XZ[:, 1]]
    D = np.tile([0.0, 1.0, 0.0], (len(XZ), 1))
    t, pid, uv = C.SSS.cast(O, D, 320)
    S = O + D * np.where(np.isfinite(t), t, 0)[:, None]
    miss = ~np.isfinite(t)
    if miss.any():
        guess = np.c_[XZ[miss, 0], np.full(miss.sum(), -150.0), XZ[miss, 1]]
        S[miss], pid[miss], uv[miss] = C.SSS.closest(guess)
    return S, C.SSS.normal(pid, uv)


def proj_radial(C, P, axis_y=-62.0):
    P = np.asarray(P, float)
    A = np.c_[np.zeros(len(P)), np.full(len(P), axis_y), P[:, 2]]
    u = P - A
    u[:, 2] = 0
    u = unit(u)
    O = A + u * 300
    t, pid, uv = C.SSS.cast(O, -u, 300)
    S = O - u * np.where(np.isfinite(t), t, 0)[:, None]
    miss = ~np.isfinite(t)
    if miss.any():
        S[miss], pid[miss], uv[miss] = C.SSS.closest(P[miss])
    return S, C.SSS.normal(pid, uv)


def resolve_ctrl(C, ctrl, sg):
    """오른쪽 기준 제어점 → 측(sg=-1 오른쪽, +1 왼쪽) 3D 점."""
    out = []
    for p in ctrl:
        if len(p) == 2:
            x, z = (p[0] if sg < 0 else -p[0]), p[1]
            S, _ = proj_front(C, [[x, z]])
            out.append(S[0])
        else:
            out.append(np.array([p[0] if sg < 0 else -p[0], p[1], p[2]]))
    return np.array(out)


def skin_sheet(C, S, N, dout, th, att, periodic=False, info=None):
    """피부점 격자(S,N)에서 안쪽(−N)으로 깊이장(d_out, th, 뼈 붙임 a)을 적용한 바깥·안쪽면."""
    nu, nv = S.shape[:2]
    Nn = unit(smooth_grid(N, periodic, it=2))
    Sf, Nf = S.reshape(-1, 3).copy(), Nn.reshape(-1, 3)
    hb, _, _ = C.SBC.cast(Sf + Nf * 0.05, -Nf, 30.0)
    # 피부 불신뢰(피부점이 뼈 안이거나 뼈와 1.5 mm 미만): 뼈면 + (0.6 + th + d_out)을 가상 피부로 쓴다(뼈 기준 오프셋)
    need = (dout + th).reshape(-1) + 0.6
    near = (C.SB.dist(Sf) < 10.0)
    ins = np.zeros(len(Sf), bool)
    if near.any():
        ins[near] = C.solid.inside(Sf[near])
    # 피부 밖으로 뼈가 나온 곳(피부가 머리뼈 안쪽에 있음): 바깥 법선 방향 광선이 뼈를 만나면 불신뢰
    tout, _, _ = C.SB.cast(Sf + Nf * 0.01, Nf, 30.0)
    ins = ins | np.isfinite(tout)
    hbb, _, _ = C.SB.cast(Sf + Nf * 0.05, -Nf, 30.0)   # 연골(코)은 가상 피부 대상에서 제외 — 뼈만
    close = ~ins & np.isfinite(hbb) & (hbb < 0.9)
    if ins.any():
        tb2, _, _ = C.SB.cast(Sf[ins] + Nf[ins] * 32.0, -Nf[ins], 32.0)   # 바깥에서 들어오며 만나는 뼈 바깥면
        te = np.where(np.isfinite(tb2), 32.0 - tb2, 0.0)
        Sf[ins] = Sf[ins] + Nf[ins] * (te + need[ins])[:, None]
    if close.any():
        Sf[close] = Sf[close] - Nf[close] * (hb[close] - need[close])[:, None]
    if ins.any() or close.any():
        fix = ins | close
        hb[fix], _, _ = C.SBC.cast(Sf[fix] + Nf[fix] * 0.05, -Nf[fix], 30.0)
        S = Sf.reshape(nu, nv, 3)
        if info is not None:
            info["virtual_skin_pts"] = info.get("virtual_skin_pts", 0) + int(fix.sum())
    hb = hb.reshape(nu, nv)
    has = np.isfinite(hb)
    hbv = np.where(has, hb, 99.0)
    a = np.where(has, att, 0.0)
    din_f = dout + th
    din_a = hbv - 0.6
    dout_a = np.maximum(din_a - th, 0.6)
    din = (1 - a) * din_f + a * din_a
    do = (1 - a) * dout + a * dout_a
    do = smooth_grid(do, periodic, 2)
    din = smooth_grid(din, periodic, 2)
    # 제한: 안쪽면 ≤ 뼈 − 0.6, 바깥면 ≥ 피부 − 0.6 (충돌 시 뼈 우선)
    lim = np.where(has, hbv - 0.6, np.inf)
    din = np.minimum(din, lim)
    do = np.maximum(do, 0.6)
    do = np.minimum(do, din - 0.3)
    squeeze = do < 0.6
    din = np.where(squeeze, np.minimum(np.maximum(din, 0.9), lim), din)
    do = np.where(squeeze, din - 0.3, do)   # 뼈 우선(이 경우 바깥면이 피부 − 0.6보다 얕아질 수 있음)
    OUT = S - Nn * do[..., None]
    IN = S - Nn * din[..., None]
    # 오목한 주름(콧방울 고랑 등)에서 법선 오프셋이 이웃 피부를 뚫는 경우: 최근접 피부면 안쪽 0.6 mm로
    fix_n = 0
    for G in (OUT, IN):
        Gf = G.reshape(-1, 3)
        cp, pid, uv = C.SS.closest(Gf)
        n = C.SS.normal(pid, uv)
        sgn = np.einsum("ij,ij->i", Gf - cp, n)
        bad = (sgn > -0.6) & (np.linalg.norm(Gf - cp, axis=1) < 6.0) & ~(ins | close)
        Gf[bad] = cp[bad] - n[bad] * 0.6
        fix_n += int(bad.sum())
    if info is not None:
        info["skin_clamp_pts"] = info.get("skin_clamp_pts", 0) + fix_n
    if info is not None:
        info.setdefault("thick", []).append((din - do).ravel())
        info.setdefault("hb", []).append(hbv.ravel())
    return OUT, IN


def interp_knots(knots, s):
    K = np.asarray(knots, float)
    return [np.interp(s, K[:, 0], K[:, k]) for k in range(1, 5)]


def ribbon(C, ctrl3, knots, nt=9, info=None, axis_y=-62.0):
    Cp, _ = proj_radial(C, ctrl3, axis_y)
    cur = B._catmull_rom_centripetal(Cp, ds=1.5)
    S0, N0 = proj_radial(C, cur, axis_y)
    S0 = smooth_grid(S0[:, None, :], False, 1)[:, 0, :] if len(S0) > 3 else S0
    S0, N0 = proj_radial(C, S0, axis_y)
    seg = np.linalg.norm(np.diff(S0, axis=0), axis=1)
    s = np.r_[0, np.cumsum(seg)] / max(seg.sum(), 1e-6)
    w, dout, th, a = interp_knots(knots, s)
    T = unit(np.gradient(S0, axis=0))
    Bv = unit(np.cross(T, N0))
    t = np.linspace(-1, 1, nt)
    P = S0[:, None, :] + Bv[:, None, :] * (0.5 * w[:, None] * t[None, :])[..., None]
    S, N = proj_radial(C, P.reshape(-1, 3), axis_y)
    S = S.reshape(len(S0), nt, 3)
    N = N.reshape(len(S0), nt, 3)
    S = smooth_grid(S, False, 1)
    prof = np.sqrt(np.clip(1 - t ** 2, 0, 1))
    th2 = np.maximum(th[:, None] * (0.25 + 0.75 * prof[None, :]), 0.3)
    OUT, IN = skin_sheet(C, S, N, np.repeat(dout[:, None], nt, 1), th2, np.repeat(a[:, None], nt, 1), info=info)
    return slab(OUT, IN, np.ones((len(S0), nt), bool))


def polar_quadrant(theta, a_lat, a_med, b_top, b_bot, lat_sign):
    """방향별 사분 타원 반지름(lat_sign: 가쪽이 cos의 부호)."""
    c, s = np.cos(theta), np.sin(theta)
    a = np.where(c * lat_sign > 0, a_lat, a_med)
    b = np.where(s > 0, b_top, b_bot)
    return 1.0 / np.sqrt((c / a) ** 2 + (s / b) ** 2)


def ring_mouth(C, info):
    L = C.lmk
    outer = L[31:43]
    c = np.array([0.5 * (L[31, 0] + L[37, 0]), 0.5 * (L[34, 2] + L[40, 2])])
    ang = np.arctan2(outer[:, 2] - c[1], outer[:, 0] - c[0])
    rad = np.hypot(outer[:, 2] - c[1], outer[:, 0] - c[0])
    o = np.argsort(ang)
    nu = 96
    th_ = np.linspace(-np.pi, np.pi, nu, endpoint=False)
    r_lip = np.interp(th_, ang[o], rad[o], period=2 * np.pi)
    r_in = r_lip * (0.42 + 0.43 * np.cos(th_) ** 2)
    corner = 0.5 * (abs(L[31, 0] - c[0]) + abs(L[37, 0] - c[0]))
    a_out = corner + 11.0
    b_top = (L[16, 2] - 1.5) - c[1]
    b_bot = c[1] - (L[40, 2] - 13.0)
    cs, sn = np.cos(th_), np.sin(th_)
    e = 2.4
    b = np.where(sn > 0, b_top, b_bot)
    r_out = 1.0 / ((np.abs(cs) / a_out) ** e + (np.abs(sn) / b) ** e) ** (1 / e)
    v = np.array([0, 0.12, 0.25, 0.4, 0.55, 0.7, 0.85, 1.0])
    R_ = r_in[:, None] + (r_out - r_in)[:, None] * v[None, :]
    X = c[0] + R_ * cs[:, None]
    Z = c[1] + R_ * sn[:, None]
    S, N = proj_front(C, np.c_[X.ravel(), Z.ravel()])
    S, N = S.reshape(nu, len(v), 3), N.reshape(nu, len(v), 3)
    inlip = R_ <= r_lip[:, None] + 1.0
    th = np.where(inlip, 4.5, 4.5 - 3.3 * np.clip((R_ - r_lip[:, None]) / np.maximum(r_out - r_lip, 1)[:, None], 0, 1))
    dout = np.where(inlip, 1.5, 1.5 + 0.7 * np.clip((R_ - r_lip[:, None]) / np.maximum(r_out - r_lip, 1)[:, None], 0, 1))
    OUT, IN = skin_sheet(C, S, N, dout, th, np.zeros_like(th), periodic=True, info=info)
    return slab(OUT, IN, np.ones(R_.shape, bool), periodic=True)


def ring_eye(C, sg, info):
    """눈둘레근(눈꺼풀부 + 눈확부). 오른쪽 기준점(19–24)으로 만들고 왼쪽은 X 대칭 후 다시 투영."""
    L = C.lmk
    fis = L[19:25].copy()
    brow = L[0:5]
    c = fis[:, [0, 2]].mean(0)
    ang = np.arctan2(fis[:, 2] - c[1], fis[:, 0] - c[0])
    rad = np.hypot(fis[:, 2] - c[1], fis[:, 0] - c[0])
    o = np.argsort(ang)
    nu = 84
    th_ = np.linspace(-np.pi, np.pi, nu, endpoint=False)
    r_f = np.interp(th_, ang[o], rad[o], period=2 * np.pi)
    lat_x = L[19, 0]
    med_x = L[22, 0]
    bo = np.argsort(brow[:, 0])
    brow_top = np.interp(c[0], brow[bo, 0], brow[bo, 2]) + 3.0 - c[1]
    lower = c[1] - (min(L[23, 2], L[24, 2]) - 20.0)
    a_lat = abs(c[0] - (lat_x - 17.0))
    a_med = abs((med_x + 6.0) - c[0])
    r_p = r_f + np.where(np.sin(th_) > 0, 3 + 6 * np.sin(th_) ** 2, 3 + 3 * np.sin(th_) ** 2)
    r_o = np.maximum(polar_quadrant(th_, a_lat, a_med, brow_top, lower, -1), r_p + 3.0)
    v = np.r_[0.0, 0.33, 0.66, 1.0]
    vo = np.r_[0.15, 0.3, 0.45, 0.6, 0.75, 0.88, 1.0]
    r0 = r_f + 2.0
    Rp = r0[:, None] + (r_p - r0)[:, None] * v[None, :]
    Ro = r_p[:, None] + (r_o - r_p)[:, None] * vo[None, :]
    R_ = np.hstack([Rp, Ro])
    X = c[0] + R_ * np.cos(th_)[:, None]
    Z = c[1] + R_ * np.sin(th_)[:, None]
    if sg > 0:
        X = -X
    S, N = proj_front(C, np.c_[X.ravel(), Z.ravel()])
    S, N = S.reshape(R_.shape + (3,)), N.reshape(R_.shape + (3,))
    pal = np.zeros(R_.shape, bool)
    pal[:, :len(v)] = True
    edge = np.zeros(R_.shape)
    edge[:, len(v):] = vo[None, :]
    th = np.where(pal, 0.7, 2.0 - 1.1 * np.clip((edge - 0.75) / 0.25, 0, 1))
    dout = np.where(pal, 0.8, 1.0)
    medial = np.cos(th_) > 0.75   # 오른쪽: 안쪽 = +x 방향(θ≈0)
    att = np.where(~pal & medial[:, None], 0.8, 0.0)
    OUT, IN = skin_sheet(C, S, N, dout, th, att, periodic=True, info=info)
    return slab(OUT, IN, np.ones(R_.shape, bool), periodic=True)


# ───────────────────────── 가쪽 투사 판(깨물근·관자근·볼근) ─────────────────────────
def lateral_sheet(C, poly, sg, thick_fn, rule, step=1.5, inner_off=0.6, skin_gap=3.0, info=None):
    poly = np.asarray(poly, float)
    ys = np.arange(poly[:, 0].min() - step, poly[:, 0].max() + step, step)
    zs = np.arange(poly[:, 1].min() - step, poly[:, 1].max() + step, step)
    Y, Z = np.meshgrid(ys, zs, indexing="ij")
    valid = MPath(poly).contains_points(np.c_[Y.ravel(), Z.ravel()]).reshape(Y.shape)
    lab, nl = ndimage.label(valid)
    if nl > 1:
        sizes = ndimage.sum(valid, lab, range(1, nl + 1))
        valid = lab == (1 + int(np.argmax(sizes)))
    X0 = 140.0
    O = np.c_[np.full(valid.sum(), sg * X0), Y[valid], Z[valid]]
    D = np.tile([-sg, 0.0, 0.0], (len(O), 1))
    H = C.SB.hits(O, D, 140)
    lb = np.full(Y.shape, np.nan)
    cap = np.full(Y.shape, np.inf)
    vi = np.argwhere(valid)
    for k, (i, j) in enumerate(vi):
        ell = X0 - H[k]
        r = rule(ell, Y[i, j], Z[i, j])
        if r is not None:
            lb[i, j], cap[i, j] = r
    ts, spid, suv = C.SSS.cast(O, D, 140)
    ls = np.full(Y.shape, np.nan)
    # 피부까지 법선 거리 기준 여유: 가쪽 방향 간격 = skin_gap / |n_x| (비스듬한 위쪽 관자 부위 보정)
    nx = np.abs(C.SSS.normal(spid, suv)[:, 0])
    ls[valid] = X0 - ts - skin_gap * (1.0 / np.clip(nx, 0.35, 1.0) - 1.0)
    ls[valid & ~np.isfinite(ls)] = np.nan
    lb = inpaint(lb, valid)
    lb = masked_gauss(lb, valid, 1.2)
    ls = inpaint(ls, valid)
    ls = masked_gauss(ls, valid, 1.0)
    dedge = ndimage.distance_transform_edt(np.pad(valid, 1))[1:-1, 1:-1] * step
    th = thick_fn(Y, Z, dedge)
    lin = lb + inner_off
    lout = lin + th
    lout = np.minimum(lout, ls - skin_gap)
    lout = np.minimum(lout, cap)
    lout = masked_gauss(lout, valid, 0.8)
    lout = np.maximum(lout, lin + 0.4)
    OUT = np.stack([sg * lout, Y, Z], -1)
    IN = np.stack([sg * lin, Y, Z], -1)
    if info is not None:
        info.setdefault("thick", []).append((lout - lin)[valid])
    V, F = slab(OUT, IN, valid)
    return (V, F), dict(Y=Y, Z=Z, valid=valid, lin=lin, lout=lout, lb=lb)


def curve_fn(pts):
    p = np.asarray(pts, float)
    o = np.argsort(p[:, 0])
    return lambda y: np.interp(y, p[o, 0], p[o, 1])


def build_masseter(C, sg, info):
    k = "R" if sg < 0 else "L"
    BL = C.BL
    low = np.array(BL[f"arch_low_{k}"])
    low = low[(low[:, 0] >= -146) & (low[:, 0] <= -101)]
    rp = np.array(BL[f"ramus_post_{k}"])  # (z, y)
    ml = np.array(BL[f"mand_low_{k}"])    # (y, z)
    gon = BL[f"gonion_{k}"]
    top = [(y, z - 0.5) for y, z in low]
    post = [(y - 1.5, z) for z, y in rp[::-1] if z < top[-1][1] - 2 and z > gon[2] + 3]
    bottom = [(gon[1] - 1.0, gon[2] + 1.0)] + [(y, z + 1.0) for y, z in ml[::-1] if y < gon[1] - 3 and y >= -132]
    poly = top + post + bottom
    tmax = 9.5

    def thick(Y, Z, de):
        return 0.6 + (tmax - 0.6) * smoothstep(de / 10.0)

    def rule(ell, y, z):
        ok = ell[ell > 28]
        return (ok[0], np.inf) if len(ok) else None

    return lateral_sheet(C, poly, sg, thick, rule, info=info)


def temporal_line_poly(C, sg):
    k = "R" if sg < 0 else "L"
    BL = C.BL
    fz = BL[f"front_zygproc_{k}"]
    at = np.array(BL[f"arch_top_{k}"])
    stl = [(fz[1] + 4, fz[2] + 4), (-130, 1565), (-115, 1585), (-95, 1594), (-70, 1592), (-50, 1581),
           (-36, 1562), (-33, 1540), (-42, 1520), (-60, 1513), (-92, 1509)]
    cor = BL[f"coronoid_{k}"]
    lower = [(-110, 1500), (cor[1] + 8, cor[2] - 4), (cor[1] + 2, cor[2] - 7), (cor[1] - 4, cor[2] - 5),
             (fz[1] + 2, 1500), (fz[1] + 2, 1515)]
    return stl + lower, curve_fn(at), curve_fn(stl[1:9])


def build_temporalis(C, sg, info):
    k = "R" if sg < 0 else "L"
    poly, arch_top, stl_z = temporal_line_poly(C, sg)
    arch_lat = sg * C.BL[f"arch_lat_{k}"][0]

    def thick(Y, Z, de):
        zt = stl_z(Y)
        u = np.clip((zt - Z) / np.maximum(zt - 1508.0, 10.0), 0, 1) ** 1.2
        return np.minimum(1.5 + 9.5 * u, 0.8 + 1.4 * de)

    def rule(ell, y, z):
        if len(ell) == 0:
            return None
        band = z < arch_top(y) + 3.0
        if band and ell[0] > arch_lat - 12:
            if len(ell) >= 3 and ell[2] > 12:
                return ell[2], ell[1] - 0.6
            return np.nan, (ell[1] - 0.6 if len(ell) >= 2 else np.inf)
        return (ell[0], np.inf) if ell[0] > 22 else None

    (V, F), g = lateral_sheet(C, poly, sg, thick, rule, step=2.2, info=info)
    # 관자근막: 관자근 바깥면 + 0.2, 두께 0.5(위관자선)→1.2(활 높이), 광대활 위모서리 위쪽만
    zt = stl_z(g["Y"])
    u = np.clip((zt - g["Z"]) / np.maximum(zt - 1508.0, 10.0), 0, 1)
    fth = 0.5 + 0.7 * u
    fv = g["valid"] & (g["Z"] >= arch_top(g["Y"]) + 1.0)
    fv = ndimage.binary_opening(fv, iterations=1)
    O = np.stack([sg * (g["lout"] + 0.2 + fth), g["Y"], g["Z"]], -1)
    I_ = np.stack([sg * (g["lout"] + 0.2), g["Y"], g["Z"]], -1)
    fascia = slab(O, I_, fv)
    g["fascia_out"] = g["lout"] + 0.2 + fth
    g["fascia_valid"] = fv
    if info is not None:
        info.setdefault("fascia_thick", []).append(fth[fv])
    return (V, F), fascia, g


def build_buccinator(C, sg, info):
    poly = [(-120, 1473), (-140, 1471), (-155, 1467), (-165, 1462), (-169, 1457), (-165, 1451),
            (-152, 1447), (-138, 1443), (-124, 1443)]

    def thick(Y, Z, de):
        return 0.8 + 1.7 * smoothstep(de / 5.0)

    def rule(ell, y, z):
        ent = ell[0::2]
        ok = ent[(ent < 36.5) & (ent > 12)]
        return (ok[0], np.inf) if len(ok) else None

    return lateral_sheet(C, poly, sg, thick, rule, step=1.5, inner_off=1.8, info=info)


# ───────────────────────── 관·원반·인대·근막 ─────────────────────────
def ellip_tube(spine, a, b, ref, n=14):
    T = unit(np.gradient(spine, axis=0))
    U = unit(ref[None, :] - np.einsum("ij,j->i", T, ref)[:, None] * T)
    W = np.cross(T, U)
    ph = np.linspace(0, 2 * np.pi, n, endpoint=False)
    ns = len(spine)
    V = (spine[:, None, :] + a[:, None, None] * np.cos(ph)[None, :, None] * U[:, None, :]
         + b[:, None, None] * np.sin(ph)[None, :, None] * W[:, None, :]).reshape(-1, 3)
    V = np.vstack([V, spine[0], spine[-1]])
    F = []
    for i in range(ns - 1):
        for j in range(n):
            jn = (j + 1) % n
            p, q, r, s = i * n + j, i * n + jn, (i + 1) * n + jn, (i + 1) * n + j
            F += [[p, q, r], [p, r, s]]
    c0, c1, last = ns * n, ns * n + 1, (ns - 1) * n
    for j in range(n):
        jn = (j + 1) % n
        F += [[c0, jn, j], [c1, last + j, last + jn]]
    return V, np.asarray(F, np.int64)


def push_out(V, F, solid, clear=0.5, iters=5):
    V = V.copy()
    for it in range(iters):
        s, cp = solid.signed(V)
        bad = s < clear
        if not bad.any():
            break
        ins = s < 0
        d = np.where(ins[:, None], cp - V, V - cp)
        d = unit(d)
        V[bad] = cp[bad] + d[bad] * clear
        if it < iters - 1:
            V = laplace(V, F, 0.35, 1)
    return V


def build_pterygoids(C, sg, solid, info):
    def m(p):
        return np.array([p[0] if sg < 0 else -p[0], p[1], p[2]])
    out = {}
    lat = np.array([m(p) for p in [(-21, -118, 1490), (-28, -111, 1496), (-35, -104, 1499), (-40.5, -99, 1501)]])
    sp = B._catmull_rom_centripetal(lat, ds=1.5)
    n = len(sp)
    k = int(round(0.75 * (n - 1)))
    u = np.linspace(0, 1, n)
    a = 7.0 - 2.5 * u
    b = 3.8 - 0.8 * u
    V1, F1 = ellip_tube(sp[:k + 1], a[:k + 1], b[:k + 1], np.array([0, 0, 1.0]))
    V2, F2 = ellip_tube(sp[k:], np.linspace(3.5, 2.6, n - k), np.linspace(1.6, 1.3, n - k), np.array([0, 0, 1.0]))
    out["lateral_pterygoid"] = (push_out(V1, F1, solid), F1)
    out["lat_pteryg_tendon"] = (push_out(V2, F2, solid, clear=0.4), F2)
    med = np.array([m(p) for p in [(-15, -119, 1478), (-22, -113, 1469), (-29, -108, 1461), (-35.5, -104, 1455)]])
    sp = B._catmull_rom_centripetal(med, ds=1.5)
    u = np.linspace(0, 1, len(sp))
    V3, F3 = ellip_tube(sp, 8.0 + 1.0 * u, 4.0 + 0 * u, np.array([0, -1.0, 0.0]))
    out["medial_pterygoid"] = (push_out(V3, F3, solid), F3)
    if info is not None:
        info["tube_min_thick"] = {"lateral_pterygoid": float(2 * b.min()), "lat_pteryg_tendon": 2.6,
                                  "medial_pterygoid": 8.0}
    return out


def build_tmj_disc(C, sg, solid):
    k = "R" if sg < 0 else "L"
    cond = C.BL[f"condyle_{k}"]
    t, _, _ = C.SB.cast(cond[None, :] + [0, 0, 0.8], np.array([[0, 0, 1.0]]), 25)
    gap = float(t[0]) + 0.8 if np.isfinite(t[0]) else 4.0
    c = cond + np.array([0, 0, 0.5 * gap])
    thick = float(np.clip(gap - 1.2, 0.8, 2.0))
    ico = trimesh.creation.icosphere(subdivisions=2)
    V = np.asarray(ico.vertices) * np.array([10.0, 5.0, 0.5 * thick]) + c
    F = np.asarray(ico.faces, np.int64)
    return push_out(V, F, solid, clear=0.3, iters=4), F, dict(center=c.tolist(), gap=gap, thick=thick)


def build_auriculars(C, sg, info):
    sv = C.skin_v
    cen = sv[C.skin_f[C.auricle_faces]].mean(1)
    ear = cen[(np.sign(cen[:, 0]) == sg)]
    yf, yb_ = ear[:, 1].min(), ear[:, 1].max()
    zt, zb = ear[:, 2].max(), ear[:, 2].min()
    yc, zc = 0.5 * (yf + yb_), 0.5 * (zt + zb)
    x0 = sg * 66.0
    meshes = {}

    def P(y, z):
        return (-66.0, y, z)  # 오른쪽 기준; resolve_ctrl이 측 반전
    specs = {
        "auricularis_anterior": dict(ctrl=[P(yf - 24, zc + 9), P(yf - 12, zc + 8), P(yf - 1.5, zc + 6)],
                                     knots=[(0, 12, 1.0, 0.8, 0), (1, 5, 1.0, 0.8, 0)], nt=7),
        "auricularis_superior": dict(ctrl=[P(yc, zt + 38), P(yc, zt + 20), P(yc, zt + 2.5)],
                                     knots=[(0, 32, 1.0, 0.8, 0), (1, 9, 1.0, 1.0, 0)], nt=11),
        "auricularis_posterior": dict(ctrl=[P(yb_ + 20, zc - 6), P(yb_ + 10, zc - 3), P(yb_ + 1.5, zc)],
                                      knots=[(0, 7, 2.0, 1.5, 1), (0.5, 6, 2.0, 1.5, 0), (1, 5, 1.6, 1.3, 0)], nt=7),
    }
    for pid, sp in specs.items():
        c3 = resolve_ctrl(C, sp["ctrl"], sg)
        meshes[pid] = ribbon(C, c3, sp["knots"], sp["nt"], info=info, axis_y=-62.0)
    _ = x0
    return meshes, dict(ear_front_y=float(yf), ear_back_y=float(yb_), ear_top_z=float(zt), ear_bottom_z=float(zb)), specs


def build_scalp(C, temporal_grids, info):
    Cc = np.array([0.0, -80.0, 1530.0])
    step = np.deg2rad(2.2)
    g = np.arange(-1.75, 1.75 + 1e-9, step)
    Pg, Qg = np.meshgrid(g, g, indexing="ij")
    rho = np.hypot(Pg, Qg)
    az = np.arctan2(Qg, Pg)
    within = rho <= 1.75
    Dd = np.stack([np.sin(rho) * np.cos(az), np.sin(rho) * np.sin(az), np.cos(rho)], -1)
    Df = Dd.reshape(-1, 3)
    O = np.tile(Cc, (len(Df), 1))
    ts, _, _ = C.SS.cast(O, Df, 220)
    H = C.SB.hits(O, Df, 220)
    rs = ts.reshape(Pg.shape)
    rb = np.full(len(Df), np.nan)
    for i, h in enumerate(H):
        lim = ts[i] + 25 if np.isfinite(ts[i]) else 220
        hh = h[h < lim]
        if len(hh):
            rb[i] = hh[-1]
    rb = rb.reshape(Pg.shape)
    ok = within & np.isfinite(rb)
    rb = inpaint(rb, within)
    rb = np.where(within, ndimage.median_filter(np.nan_to_num(rb), size=3), rb)
    rs = np.where(np.isfinite(rs), rs, rb + 6.0)
    rs = np.where(within, ndimage.median_filter(rs, size=3), rs)
    gap = rs - rb
    unrel = gap < 3.0
    Pb = Cc + Dd * rb[..., None]
    x, y, z = Pb[..., 0], Pb[..., 1], Pb[..., 2]
    L = C.lmk
    brow = L[0:10]
    o = np.argsort(brow[:, 0])
    brow_z = np.interp(x, brow[o, 0], brow[o, 2])
    inion = C.BL["inion"]
    z_snl = inion[2] - 0.006 * x ** 2
    # 관자 구역: 관자근 안쪽면(가쪽 투사 격자) 4 mm 이내
    tpts, toff = [], []
    for sg, gr in temporal_grids:
        v = gr["valid"]
        tpts.append(np.c_[sg * gr["lin"][v], gr["Y"][v], gr["Z"][v]])
        fo = np.where(gr["fascia_valid"], gr["fascia_out"], gr["lout"])
        toff.append((fo - gr["lb"])[v])
    tpts = np.vstack(tpts)
    toff = np.concatenate(toff)
    dT, iT = cKDTree(tpts).query(np.where(np.isfinite(Pb), Pb, 1e4).reshape(-1, 3))
    temporal = (dT < 4.0).reshape(Pg.shape)
    off_t = toff[iT].reshape(Pg.shape)
    w = np.clip((y + 130.0) / 120.0, 0, 1)
    z_low = (1 - w) * 1533.0 + w * z_snl
    vault = within & ok & (z >= z_low)
    frontal = vault & (y < -100) & (z >= brow_z - 1) & (z <= brow_z + 56 - 0.004 * x ** 2) & ~temporal
    frontal &= ~((np.abs(x) < 1.75) & (z < brow_z + 20))
    occip = vault & (y > -45) & (z >= z_snl) & (z <= z_snl + 35) & (np.abs(x) >= 10) & (np.abs(x) <= 55) & ~temporal
    peri = vault & ~temporal
    apo = (vault & ~frontal & ~occip & ~temporal) | (within & ok & temporal & (z >= 1560))

    def clean(mk):
        mk = ndimage.binary_opening(mk, iterations=1)
        lab, nl = ndimage.label(mk)
        if nl:
            sz = ndimage.sum(mk, lab, range(1, nl + 1))
            mk = np.isin(lab, 1 + np.nonzero(sz >= 30)[0])
        return mk

    base = rb + np.clip(0.3 * gap, 1.2, 1.8)
    base = np.where(unrel, rb + 1.2, base)
    base = np.where(temporal, rb + off_t + 0.4, base)
    cap = np.where(unrel, np.inf, rs - np.maximum(1.2, 0.3 * gap))
    out = {}

    def layer(mk, thick, lift=None):
        b0 = base.copy()
        if lift is not None:
            sk = np.where(np.isfinite(cap), cap - thick, b0)
            b0 = np.where(lift > 0, (1 - 0.7 * lift) * b0 + 0.7 * lift * np.maximum(b0, sk), b0)
        rin = b0
        rout = np.minimum(rin + thick, cap)
        low = rout < rin + 0.3
        rin = np.where(low, np.maximum(rb + 0.9, rout - 0.3), rin)
        rout = np.maximum(rout, rin + 0.3)
        rin = masked_gauss(rin, mk, 1.0)
        rout = masked_gauss(rout, mk, 1.0)
        rout = np.maximum(rout, rin + 0.3)
        if info is not None:
            info.setdefault("thick", []).append((rout - rin)[mk])
        return slab(Cc + Dd * rout[..., None], Cc + Dd * rin[..., None], mk)

    lift = smoothstep((brow_z + 15 - z) / 17.0)
    for side, sm in (("R", x < 0), ("L", x >= 0)):
        out[("frontal_belly", side)] = layer(clean(frontal & sm), 2.2, lift)
        out[("occipital_belly", side)] = layer(clean(occip & sm), 2.5)
    out[("epicranial_aponeurosis", "M")] = layer(clean(apo), 1.0)
    pm = clean(peri)
    r_in, r_out = rb + 0.3, rb + 0.9
    if info is not None:
        info.setdefault("thick", []).append((r_out - r_in)[pm])
    out[("pericranium", "M")] = slab(Cc + Dd * r_out[..., None], Cc + Dd * r_in[..., None], pm)
    stats = dict(rays=int(within.sum()), unreliable_rays=int((within & ok & unrel).sum()),
                 cells=dict(frontal=int(frontal.sum()), occipital=int(occip.sum()), aponeurosis=int(apo.sum()),
                            pericranium=int(pm.sum()), temporal_excluded=int((within & temporal).sum())))
    return out, stats


def build_nuchal_ligament(C, info):
    BL = C.BL
    inion = BL["inion"]
    zs = np.arange(BL["C7_spinous"][2], inion[2] + 0.1, 2.0)
    # 피부 뒷면(정중)
    O = np.c_[np.zeros(len(zs)), np.full(len(zs), 200.0), zs]
    D = np.tile([0.0, -1.0, 0.0], (len(zs), 1))
    ts, _, _ = C.SS.cast(O, D, 400)
    y_skin = 200.0 - ts
    tb, _, _ = C.SB.cast(O, D, 400)
    y_bone = 200.0 - tb  # 뒤에서 처음 만나는 뼈면
    y_post = np.interp(zs, [BL["C7_spinous"][2], inion[2]], [BL["C7_spinous"][1] + 1.0, inion[1] + 0.8])
    reliable = ~np.isfinite(y_bone) | (y_skin - y_bone >= 3.0)
    y_post = np.where(reliable & np.isfinite(y_skin), np.minimum(y_post, y_skin - 6.0), y_post)
    anc = [(BL[f"C{i}_spinous"][2], BL[f"C{i}_spinous"][1] + 1.0) for i in (7, 6, 5, 4, 3, 2, 1)]
    z_op = BL["opisthion_region"][2]
    crest = (zs >= z_op) & np.isfinite(y_bone) & (zs <= inion[2]) & (y_bone > -45)   # 큰구멍 너머(비탈) 광선 제외
    za = [a[0] for a in anc] + list(zs[crest])
    ya = [a[1] for a in anc] + list(y_bone[crest] + 0.8)
    o = np.argsort(za)
    y_ant = np.interp(zs, np.array(za)[o], np.array(ya)[o])
    # 가시돌기는 아래로 기울어 끝–끝 직선이 돌기 몸통을 지나므로, x = −1·0·+1에서 뒤에서 처음 만나는 뼈면 + 0.8 mm 뒤로 제한
    yb3 = []
    for xx in (-1.2, 0.0, 1.2):
        tq, _, _ = C.SB.cast(np.c_[np.full(len(zs), xx), np.full(len(zs), 200.0), zs], D, 400)
        yb3.append(200.0 - tq)
    yb3 = np.nanmax(np.where(np.isfinite(yb3), yb3, -np.inf), axis=0)
    y_ant = np.maximum(y_ant, np.where(np.isfinite(yb3), yb3 + 0.8, -np.inf))
    # 피부 불신뢰(뒤통수뼈가 피부 밖) 높이: 뼈 기준 오프셋 — 깊은 모서리에서 12 mm 이내로
    y_post = np.where(reliable, y_post, np.minimum(y_post, y_ant + 12.0))
    y_post = np.maximum(y_post, y_ant + 1.5)
    y_ant = np.minimum(y_ant, y_post - 1.5)
    nv = 7
    v = np.linspace(0, 1, nv)
    Yg = y_ant[:, None] + (y_post - y_ant)[:, None] * v[None, :]
    Zg = np.repeat(zs[:, None], nv, 1)
    OUT = np.stack([np.full(Yg.shape, 1.0), Yg, Zg], -1)
    IN = np.stack([np.full(Yg.shape, -1.0), Yg, Zg], -1)
    if info is not None:
        info.setdefault("thick", []).append(np.full(Yg.size, 2.0))
    return slab(OUT, IN, np.ones(Yg.shape, bool)), dict(z=[float(zs[0]), float(zs[-1])], y_ant=np.round(y_ant, 1).tolist(), y_post=np.round(y_post, 1).tolist(), zs=zs.tolist())


def build_pretracheal(C, infra_meshes, info):
    zs = np.arange(1332.0, 1427.0, 2.0)
    thetas = np.deg2rad(np.arange(-70, 71, 5.0))
    av = np.vstack([C.trachea[0], C.cart[0]])
    af = concat([C.trachea, C.cart])
    sel = (np.abs(av[:, 0]) < 22) & (av[:, 1] > -140) & (av[:, 1] < -70)
    cen = np.full((len(zs), 2), np.nan)
    for i, z in enumerate(zs):
        s = av[sel & (np.abs(av[:, 2] - z) < 3)]
        if len(s) > 10:
            cen[i] = [s[:, 0].mean(), s[:, 1].mean()]
    for k in range(2):
        ok = np.isfinite(cen[:, k])
        cen[:, k] = np.interp(zs, zs[ok], cen[ok, k])
    keep = np.any((af[0][af[1]][:, :, 2] > 1300) & (af[0][af[1]][:, :, 2] < 1440), axis=1)
    SA = Scene(*crop(af[0], af[1], keep=keep))
    SM = Scene(*concat(infra_meshes))
    Zg, Tg = np.meshgrid(zs, thetas, indexing="ij")
    Cg = np.stack([np.interp(Zg, zs, cen[:, 0]), np.interp(Zg, zs, cen[:, 1]), Zg], -1)
    Dg = np.stack([np.sin(Tg), -np.cos(Tg), np.zeros_like(Tg)], -1)
    Of, Df = Cg.reshape(-1, 3), Dg.reshape(-1, 3)
    H = SA.hits(Of, Df, 35)
    ra = np.array([h[-1] if len(h) else np.nan for h in H]).reshape(Zg.shape)
    tm, _, _ = SM.cast(Of, Df, 60)
    tm = tm.reshape(Zg.shape)
    valid = np.ones(Zg.shape, bool)
    ra = inpaint(ra, valid)
    ra = masked_gauss(ra, valid, 1.0)
    rin, rout = ra + 1.0, ra + 1.6
    lim = np.where(np.isfinite(tm) & (tm > ra), tm - 0.3, np.inf)
    rout = np.minimum(rout, lim)
    rin = np.minimum(rin, rout - 0.3)
    if info is not None:
        info.setdefault("thick", []).append((rout - rin).ravel())
    return slab(Cg + Dg * rout[..., None], Cg + Dg * rin[..., None], valid), \
        dict(clamped_by_infrahyoid=int(np.sum(np.isfinite(lim) & (ra + 1.6 > lim))))


# ───────────────────────── BP3D 요소 ─────────────────────────
def load_el(fj):
    m = trimesh.load(str(OBJ_DIR / f"{fj}.obj"), force="mesh", process=False)
    comps = [c for c in m.split(only_watertight=False) if len(c.faces) >= 20]
    dropped = len(m.faces) - sum(len(c.faces) for c in comps)
    return (trimesh.util.concatenate(comps) if comps else m), int(len(m.faces)), dropped


def dec_el(fj, ratio=0.25, mn=400, mx=5000):
    CACHE.mkdir(parents=True, exist_ok=True)
    cp = CACHE / f"el_{fj}_{ratio}_{mn}_{mx}.npz"
    if cp.exists():
        z = np.load(cp)
        return z["v"].astype(float), z["f"].astype(np.int64), int(z["raw"]), int(z["drop"])
    tm, raw, drop = load_el(fj)
    nf = len(tm.faces)
    target = nf if nf <= mn else int(np.clip(ratio * nf, mn, mx))
    v, f = B.smooth_decimate_bone(tm, target, taubin_iter=4)
    np.savez_compressed(cp, v=v, f=f, raw=raw, drop=drop)
    return np.asarray(v, float), np.asarray(f, np.int64), raw, drop


def build_bp3d_parts(log):
    out = []
    for pid, ko, en, fma, layer, excel, sides in BP3D_PARTS:
        groups = {}
        # 엑셀 근육: 25%(400~5000면), 엑셀 외(인두·후두·외안근 등): 18%(400~3000면) — 면 수 예산(합계 ≈ 25만) 때문
        dec_args = (0.25, 400, 5000) if excel else (0.18, 400, 3000)
        if "auto" in sides:
            for fj in sides["auto"]:
                v, f, raw, drop = dec_el(fj, *dec_args)
                s = "R" if v[:, 0].mean() < 0 else "L"
                groups.setdefault(s, []).append((fj, v, f, raw, drop))
        else:
            for s, els in sides.items():
                for fj in els:
                    v, f, raw, drop = dec_el(fj, *dec_args)
                    groups.setdefault(s, []).append((fj, v, f, raw, drop))
        for s in ("R", "L", "M"):
            if s not in groups:
                continue
            V, F = concat([(g[1], g[2]) for g in groups[s]])
            out.append(dict(pid=pid, ko=ko, en=en, fma=fma, layer=layer, excel=excel, side=s, src=SRC_BP3D,
                            V=V, F=F, elements=[g[0] for g in groups[s]], raw_faces=sum(g[3] for g in groups[s]),
                            dropped_faces=sum(g[4] for g in groups[s])))
    log(f"[BP3D] 부위 {len(out)}개, 면 {sum(len(p['F']) for p in out):,} (원본 {sum(p['raw_faces'] for p in out):,})")
    return out


def eye_clear(C, V, margin=0.3):
    """안구(BP3D 12514/12515 실제 메쉬) 안의 정점만 안구 중심에서 방사 방향으로 표면 + margin.
    B.clear_eyeball_overlap(최대 반지름 구)는 눈꺼풀 근육을 피부 밖으로 밀어내므로 대신 실제 메쉬로 판정한다."""
    if not hasattr(C, "eyes"):
        C.eyes = []
        for fid in (12514, 12515):
            tm, _ = M.load_mesh(fid)
            tm = max(tm.split(only_watertight=False), key=lambda c: len(c.faces))   # 본체(잡음 조각 제외)
            C.eyes.append((np.asarray(tm.vertices).mean(0), R.Solid([tm], cand_mm=1e9), Scene(tm.vertices, tm.faces)))
    V = V.copy()
    for c, sol, sc in C.eyes:
        roi = np.nonzero(np.linalg.norm(V - c, axis=1) < 16)[0]
        if not len(roi):
            continue
        ins = roi[sol.inside(V[roi])]
        if len(ins):
            d = unit(V[ins] - c)
            hs = sc.hits(np.tile(c, (len(ins), 1)), d, 30)
            t = np.array([h[-1] if len(h) else 12.5 for h in hs])
            V[ins] = c + d * (t + margin)[:, None]
    return V


# ───────────────────────── 절차 생성 전체 ─────────────────────────
def build_procedural(C, solid, log):
    info = {}
    parts = []
    meta = {p[0]: p for p in PROC_PARTS}
    t0 = time.time()

    def add(pid, side, V, F, **extra):
        _, ko, en, fma, layer, excel, src = meta[pid]
        parts.append(dict(pid=pid, ko=ko, en=en, fma=fma, layer=layer, excel=excel, side=side, src=src,
                          V=np.asarray(V, float), F=np.asarray(F, np.int64), **extra))

    def pinfo(pid):
        return info.setdefault(pid, {})

    V, F = ring_mouth(C, pinfo("orbicularis_oris"))
    add("orbicularis_oris", "M", V, F)
    temporal_grids = []
    aur_meta = {}
    for sg, side in ((-1, "R"), (1, "L")):
        V, F = ring_eye(C, sg, pinfo("orbicularis_oculi"))
        add("orbicularis_oculi", side, eye_clear(C, V), F)
        for pid, subs in EXPR.items():
            ms = []
            for sp in subs:
                c3 = resolve_ctrl(C, sp["ctrl"], sg)
                ms.append(ribbon(C, c3, sp["knots"], sp.get("nt", 9), info=pinfo(pid)))
            V, F = concat(ms)
            add(pid, side, eye_clear(C, V), F)
        (V, F), g = build_masseter(C, sg, pinfo("masseter"))
        add("masseter", side, V, F)
        (V, F), (fV, fF), g = build_temporalis(C, sg, pinfo("temporalis"))
        add("temporalis", side, V, F)
        add("temporal_fascia", side, fV, fF)
        temporal_grids.append((sg, g))
        (V, F), _ = build_buccinator(C, sg, pinfo("buccinator"))
        add("buccinator", side, V, F)
        for pid, (V, F) in build_pterygoids(C, sg, solid, pinfo("pterygoid")).items():
            add(pid, side, V, F)
        V, F, dm = build_tmj_disc(C, sg, solid)
        add("tmj_disc", side, V, F)
        pinfo("tmj_disc")[side] = dm
        am, ear, aspecs = build_auriculars(C, sg, pinfo("auricular"))
        aur_meta[side] = ear
        for pid, (V, F) in am.items():
            add(pid, side, V, F)
    log(f"[절차] 얼굴·씹기근·귓바퀴 {time.time() - t0:.1f}s")
    sc, sstats = build_scalp(C, temporal_grids, pinfo("scalp"))
    for (pid, side), (V, F) in sc.items():
        add(pid, side, V, F)
    (V, F), nm = build_nuchal_ligament(C, pinfo("nuchal_ligament"))
    add("nuchal_ligament", "M", V, F)
    infra = []
    for fj in ("FJ1596", "FJ1574", "FJ1597", "FJ1575", "FJ1599", "FJ1577"):
        tm, _, _ = load_el(fj)
        infra.append((np.asarray(tm.vertices), np.asarray(tm.faces)))
    (V, F), pm = build_pretracheal(C, infra, pinfo("pretracheal_fascia"))
    add("pretracheal_fascia", "M", V, F)
    # 마지막 골 이격: 뼈 안 정점만 최근접 뼈면 + 0.4 mm로(뼈 관통 최우선 방지, 지침 1.2-3)
    moved = 0
    for p in parts:
        V = p["V"]
        for _ in range(3):
            c = np.nonzero(C.SB.dist(V) < 12)[0]
            if not len(c):
                break
            ins = c[solid.inside(V[c])]
            if not len(ins):
                break
            cp, _, _ = C.SB.closest(V[ins])
            V[ins] = cp + unit(cp - V[ins]) * 0.4
            moved += len(ins)
        # 겹친 성분(치아–이틀뼈 등)에서 최근접 이동이 실패한 정점: 출구 뒤가 실제 외부인 최단 방향(14방향)
        c = np.nonzero(C.SB.dist(V) < 12)[0]
        rest = c[solid.inside(V[c])] if len(c) else c
        if len(rest):
            best_t = np.full(len(rest), np.inf)
            best_d = np.zeros((len(rest), 3))
            for d in R._DIRS14:
                t = solid.ray_exit(V[rest], d, max_t=25.0)
                b = t < best_t
                best_t[b], best_d[b] = t[b], d
            ok = np.isfinite(best_t)
            V[rest[ok]] += best_d[ok] * (best_t[ok] + 0.4)[:, None]
            moved += int(ok.sum())
        p["V"] = V
    for p in parts:
        if p["layer"] == "muscle_face" and p["src"] == SRC_SKIN:
            p["V"] = eye_clear(C, p["V"])
    log(f"[절차] 전체 {time.time() - t0:.1f}s, 부위 {len(parts)}개, 면 {sum(len(p['F']) for p in parts):,}, 골 이격 이동 정점 {moved}")
    info["_final_bone_clear_moved"] = moved
    gen = dict(scalp=sstats, nuchal=nm, pretracheal=pm, auricle=aur_meta,
               tmj_disc=info.get("tmj_disc", {}), auricular_specs=aspecs)
    return parts, info, gen


# ───────────────────────── 엑셀 대응 ─────────────────────────
EXCEL_RULES = [
    # (한글(공백 제거), 영문 조건(None=모두), part id, 판정, 주석)
    ("목빗근의복장갈래", None, "scm", "다른 근육 메쉬에 포함", "BP3D 목빗근 메쉬는 복장·빗장 갈래를 구분하지 않음"),
    ("목빗근의복장뼈갈래", None, "scm", "다른 근육 메쉬에 포함", "BP3D 목빗근 메쉬는 복장·빗장 갈래를 구분하지 않음(영문 비어 있음)"),
    ("목빗근", None, "scm", "포함", "영문 'sternocledimastoid'(철자 오기) 포함"),
    ("목빗근앞쪽", None, "scm", "다른 근육 메쉬에 포함", "'SCM' 약어, 앞모서리 부위 → 목빗근 메쉬"),
    ("복장목뿔근", None, "sternohyoid", "포함", ""),
    ("복장방패근", None, "sternothyroid", "포함", ""),
    ("기관앞막", None, "pretracheal_fascia", "포함", "절차 생성(기관·후두 연골 바깥 1.0~1.6 mm)"),
    ("턱목뿔근", None, "mylohyoid", "포함", ""),
    ("턱끝목뿔근", None, "geniohyoid", "포함", ""),
    ("턱끝혀근", None, "genioglossus", "포함", ""),
    ("혀", None, "tongue", "포함", ""),
    ("입둘레근", None, "orbicularis_oris", "포함", ""),
    ("아래입술내림근", None, "dli", "포함", ""),
    ("턱끝근", None, "mentalis", "포함", ""),
    ("목가시근", None, "spinalis_cervicis", "포함",
     "BP3D 'spinalis'(FMA:77179)의 이름 없는 요소 FJ1543/FJ1543M이 C2~T1 가시돌기 옆(Z 1329~1435)에 있어 목가시근(FMA:22770)으로 판정"),
    ("목가시사이근", None, "interspinales_cervicis", "포함", ""),
    ("등세모근", None, "trapezius_desc", "포함(목 부분만)", "목 부위 내림부(FMA:32557)만 표시. 가로·오름부는 등 부위라 이번 범위 아님"),
    ("등세모근의힘줄", None, None, "제외", "등 경혈 맥락의 등세모근 힘줄널(가시돌기 부착부). 목 범위 밖"),
    ("목덜미인대", None, "nuchal_ligament", "포함", "절차 생성(정중 시상판 2 mm)"),
    ("머리반가시근", None, "semispinalis_capitis", "포함", ""),
    ("아래머리빗근", None, "obl_cap_inf", "포함", ""),
    ("아랫머리빗근", None, "obl_cap_inf", "포함", "'아랫'은 '아래'의 이표기"),
    ("큰뒤머리곧은근", None, "rcp_major", "포함", ""),
    ("작은뒤머리곧은근", None, "rcp_minor", "포함", ""),
    ("위머리빗근", None, "obl_cap_sup", "포함", ""),
    ("머리덮개널힘줄", None, "epicranial_aponeurosis", "포함", ""),
    ("뒤통수이마근의뒤통수힘살", None, "occipital_belly", "포함", ""),
    ("머리뼈바깥막", None, "pericranium", "포함", ""),
    ("뒤통수이마근널힘줄(aponeurosis)", None, "epicranial_aponeurosis", "다른 근육 메쉬에 포함",
     "영문은 'occipitofrontalis or epicranius'이나 한글이 '널힘줄(aponeurosis)'을 지칭 → 머리덮개널힘줄"),
    ("뒤통수이마근의이마힘살", None, "frontal_belly", "포함", ""),
    ("코중격내림근", None, "dep_septi", "포함", ""),
    ("윗입술주름띠", None, None, "제외", "근육 아님(윗입술 점막 주름띠, FMA:59821)"),
    ("넓은목근", None, "platysma", "포함", ""),
    ("넓은목근뒤쪽", None, "platysma", "다른 근육 메쉬에 포함", "넓은목근 뒤쪽 부위"),
    ("어깨목뿔근", None, "omohyoid", "포함", ""),
    ("앞목갈비근", None, "scalenus_anterior", "포함", "영문 'anteiror scalene'(철자 오기) 포함"),
    ("중간목갈비근", None, "scalenus_medius", "포함", ""),
    ("코입술올림근", None, "llsan", "포함(동의어)", "levator nasolabialis = 위입술콧방울올림근(levator labii superioris alaeque nasi)"),
    ("위입술올림근", None, "lls", "포함", ""),
    ("코근", None, "nasalis", "포함", "가로부·콧방울부를 한 부위로"),
    ("눈둘레근", None, "orbicularis_oculi", "포함", "눈꺼풀부·눈확부를 한 부위로"),
    ("눈돌레근", None, "orbicularis_oculi", "포함(오기 정정)", "'눈돌레근'은 '눈둘레근'의 오기"),
    ("아래빗근", "inferior oblique muscle", "inferior_oblique_eye", "포함",
     "엑셀 고유 목록에서 얼굴 근육(눈둘레근·작은광대근) 사이에 있고 영문이 'inferior oblique muscle' → 눈의 아래빗근(뒤통수밑 아래머리빗근은 별도 행)"),
    ("작은광대근", "zygomaticus minor", "zyg_minor", "포함", ""),
    ("작은광대근", "zygomaticus major", "zyg_major", "포함(오기 정정)",
     "한글 '작은광대근'·영문 'zygomaticus major' 불일치. 작은광대근은 별도 행(zygomaticus minor)에 있으므로 감독자 지시대로 큰광대근으로 판정"),
    ("입꼬리올림근", None, "lao", "포함", ""),
    ("볼근", None, "buccinator", "포함", ""),
    ("입꼬리당김근", None, "risorius", "포함", ""),
    ("입꼬리내림근", None, "dao", "포함", ""),
    ("깨물근", None, "masseter", "포함", ""),
    ("안쪽날개근", None, "medial_pterygoid", "포함", ""),
    ("큰광대근", None, "zyg_major", "포함", ""),
    ("가쪽날개근", None, "lateral_pterygoid", "포함", ""),
    ("관자근", None, "temporalis", "포함", ""),
    ("방패목뿔근", None, "thyrohyoid", "포함", ""),
    ("어깨올림근", None, "levator_scapulae", "포함", "영문 levator scapular/scapulae/scapularis 표기 차이"),
    ("머리널판근", None, "splenius_capitis", "포함", ""),
    ("목널판근", None, "splenius_cervicis", "포함", ""),
    ("위뒤톱니근", None, None, "제외", "등 위쪽 근육(C7~T3 가시돌기 → 2~5갈비뼈). 체간 레이어(muscle_trunk)에 그대로 둠"),
    ("목엉덩갈비근", None, "iliocostalis_cervicis", "포함", ""),
    ("두힘살근의뒤힘살", None, "digastric", "다른 근육 메쉬에 포함", "BP3D 두힘살근 요소(앞·뒤힘살·중간힘줄)를 한 부위로 묶음"),
    ("두힘살근", None, "digastric", "포함", ""),
    ("붓목뿔인대", None, "stylohyoid_ligament", "포함", ""),
    ("앞귓바퀴근", None, "auricularis_anterior", "포함", ""),
    ("턱관절의관절원반", None, "tmj_disc", "포함", ""),
    ("가쪽날개근의힘줄", None, "lat_pteryg_tendon", "포함", "가쪽날개근 관의 끝 25%"),
    ("안쪽곧은근", None, "medial_rectus", "포함", ""),
    ("눈썹내림근", None, "dep_supercilii", "포함", ""),
    ("눈썹주름근", None, "corrugator", "포함", ""),
    ("목반가시근", None, "semispinalis_cervicis", "포함", ""),
    ("뒤귓바퀴근", None, "auricularis_posterior", "포함", ""),
    ("위귓바퀴근", None, "auricularis_superior", "포함", ""),
    ("관자근막", None, "temporal_fascia", "포함", ""),
]
for _k in ("가장긴근", "가장긴근", "깊은층에가장긴근", "엉덩갈비근", "뭇갈래근"):
    EXCEL_RULES.append((_k, None, None, "제외",
                        "등·허리 일반 명칭(전체 근육). 목 부분(머리·목가장긴근, 목엉덩갈비근)은 BP3D 부위로 따로 표시"))


def excel_mapping(log):
    import openpyxl  # pandas는 이 PC 애플리케이션 제어 정책에 DLL이 막혀 openpyxl로 읽는다
    ws = openpyxl.load_workbook(XLSX, read_only=True, data_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [str(h).strip() if h is not None else "" for h in next(it)]
    ik, ie = head.index("한글용어"), head.index("영문용어")
    cnt, nrows = {}, 0
    for r in it:
        if r is None or all(x is None for x in r):
            continue
        nrows += 1
        ko = None if r[ik] is None else str(r[ik])
        en = None if r[ie] is None else str(r[ie])
        cnt[(ko, en)] = cnt.get((ko, en), 0) + 1
    rows = [(k[0], k[1], n) for k, n in cnt.items()]
    df = [None] * nrows
    out = []
    for ko, en, n in sorted(rows, key=lambda r: (-r[2], str(r[0]))):
        kk = "".join((ko or "").split())
        en_n = " ".join("".join(ch for ch in (en or "") if ord(ch) < 128).lower().split())
        hit = None
        for rk, ren, pid, verdict, note in EXCEL_RULES:
            if rk == kk and (ren is None or ren == en_n):
                hit = (pid, verdict, note)
                break
        if hit is None:
            out.append(dict(ko=ko, en=en, count=n, region="범위 외", part=None, verdict="범위 외(체간·사지)", note=""))
        else:
            out.append(dict(ko=ko, en=en, count=n, region="얼굴·머리·목", part=hit[0], verdict=hit[1], note=hit[2]))
    hn = [r for r in out if r["region"] != "범위 외"]
    inc = [r for r in hn if r["part"]]
    exc = [r for r in hn if not r["part"]]
    summ = dict(excel_rows=int(len(df)), unique_pairs=len(out), head_neck_pairs=len(hn), included_pairs=len(inc),
                excluded_pairs=len(exc), head_neck_rows=int(sum(r["count"] for r in hn)),
                included_rows=int(sum(r["count"] for r in inc)), parts_with_excel=sorted({r["part"] for r in inc}))
    log(f"[엑셀] 행 {len(df)}, 고유 쌍 {len(out)}, 두경부 {len(hn)} (포함 {len(inc)}, 제외 {len(exc)})")
    return out, summ


# ───────────────────────── muscle_trunk·muscle_upper 정리 ─────────────────────────
def els_of(idx, fid):
    """M.load_mesh와 같은 트리 선택(partof 우선) → (obj 폴더, 요소 목록)."""
    e = idx[str(fid)]
    tree = "partof" if e["partof"] else "isa"
    return M.BP3D_DIR / f"{tree}_BP3D_4.0_obj_99", list(e[tree])


def rebuild_trunk(log):
    idx = M._bp3d_index()
    paths = []
    for g in ("9619", "9620", "19086", "22594"):
        d, es = els_of(idx, g)
        if g == "22594" and d != OBJ_DIR:
            raise RuntimeError("22594가 partof 트리로 로드됨 — 요소 대응 확인 필요")
        paths += [d / f"{e}.obj" for e in es if not (g == "22594" and e in MOVED_22594)]
    els = [p.stem for p in paths]
    ms = [trimesh.load(str(p), force="mesh", process=False) for p in paths]
    merged = trimesh.util.concatenate(ms)
    v, f = B.decimate_trimesh(merged, 7.5)
    moved_all = sorted(set(idx["9616"]["isa"]) | set(idx["9617"]["isa"]) | set(MOVED_22594))
    new_els = {e for p in BP3D_PARTS for es in p[6].values() for e in es}
    missing = [e for e in moved_all if e not in new_els]
    log(f"[trunk] 요소 {len(els)}개 → {len(f):,}면 ({len(v):,}정점); 옮긴 요소 {len(moved_all)}개, 새 레이어 누락 {missing}")
    return np.asarray(v, float), np.asarray(f, np.int64), dict(elements=len(els), moved=moved_all, missing=missing)


def trim_upper(C, log):
    idx = M._bp3d_index()
    v, f = R.dec(C.L["muscle_upper"])
    vb = R.view2bp(v)
    pts, lab = [], []
    d9621, e9621 = els_of(idx, "9621")
    for e in e9621:
        m = trimesh.load(str(d9621 / f"{e}.obj"), force="mesh", process=False)
        pts.append(np.asarray(m.vertices))
        lab.append(np.full(len(m.vertices), e in ("FJ1532", "FJ1532M")))
    pts, lab = np.vstack(pts), np.concatenate(lab)
    d, i = cKDTree(pts).query(vb)
    lev = lab[i] & (d <= 6.0)
    drop = lev[f].sum(1) >= 2
    f2 = f[~drop]
    u, inv = np.unique(f2.ravel(), return_inverse=True)
    v2 = v[u]
    log(f"[upper] 어깨올림근 면 {drop.sum():,} 제거: {len(f):,} → {len(f2):,}면, 정점 {len(v):,} → {len(v2):,}")
    return v2, inv.reshape(-1, 3), dict(faces_before=int(len(f)), faces_after=int(len(f2)), removed=int(drop.sum()),
                                        verts_before=int(len(v)), verts_after=int(len(v2)))


# ───────────────────────── 측정 ─────────────────────────
def measure(C, parts, bone_solid, log):
    t0 = time.time()
    sv, sf = crop(C.skin_v, C.skin_f, zmin=1200)
    skin_solid = R.Solid([trimesh.Trimesh(sv, sf, process=False)], cand_mm=1e9)
    # 피부 불신뢰: 피부 정점–뼈 거리 < 3 mm 또는 뼈 안
    hv = C.skin_v[:, 2] > 1240
    sd = np.full(len(C.skin_v), np.inf)
    sd[hv] = C.SB.dist(C.skin_v[hv])
    inb = np.zeros(len(C.skin_v), bool)
    cand = hv & (sd < 30)
    inb[cand] = bone_solid.inside(C.skin_v[cand])
    # 피부 정점에서 바깥 법선 방향으로 뼈를 만나면 = 뼈가 피부 밖(피부가 머리뼈 안쪽)
    tout = np.full(len(C.skin_v), np.inf)
    tout[hv], _, _ = C.SB.cast(C.skin_v[hv] + C.SS.vn[hv] * 0.01, C.SS.vn[hv], 40.0)
    seed = (sd < 3.0) | inb | np.isfinite(tout)
    # 불신뢰 구역: 간격 < 3 mm, 뼈 안, 또는 뼈가 피부 밖인 피부 정점에서 8 mm 이내 피부
    unrel_v = seed.copy()
    if seed.any():
        dd, _ = cKDTree(C.skin_v[seed]).query(C.skin_v, distance_upper_bound=8.0)
        unrel_v |= np.isfinite(dd)
    C.unrel_skin_count = int(unrel_v[hv].sum())
    # 피부 밖으로 나온 뼈 정점(지침 3-1의 불신뢰 기준) 15 mm 이내도 불신뢰
    bv = C.bone[0]
    bc = np.nonzero((bv[:, 2] > 1290) & (C.SS.dist(bv) < 25))[0]
    bout = bc[~skin_solid.inside(bv[bc])]
    btree = cKDTree(bv[bout]) if len(bout) else None
    C.bone_out_skin = int(len(bout))
    stree = cKDTree(C.skin_v)
    eyes = []
    for fid in (12514, 12515):
        tm, _ = M.load_mesh(fid)
        eyes.append(max(tm.split(only_watertight=False), key=lambda c: len(c.faces)))
    eye_solid = R.Solid(eyes, cand_mm=1e9)
    rows = []
    mc = CACHE / "measure_bp3d_v4.json"
    mcache = json.loads(mc.read_text(encoding="utf-8")) if mc.exists() else {}
    for p in parts:
        V = p["V"]
        key = f"{p['pid']}|{p['side']}|{len(V)}|{len(p['F'])}|{float(V.sum()):.3f}"
        if p["src"] == SRC_BP3D and key in mcache:
            rows.append(mcache[key])
            continue
        db = C.SB.dist(V)
        ins = np.zeros(len(V), bool)
        c = db < 12
        if c.any():
            ins[c] = bone_solid.inside(V[c])
        ds = C.SS.dist(V)
        out = np.zeros(len(V), bool)
        c2 = ds < 20
        if c2.any():
            out[c2] = ~skin_solid.inside(V[c2])
        _, si = stree.query(V)
        un = unrel_v[si]
        if btree is not None:
            un = un | (btree.query(V, distance_upper_bound=15.0)[0] < 15.0)
        eye = np.zeros(len(V), bool)
        ce = (V[:, 1] < -110) & (V[:, 2] > 1495) & (V[:, 2] < 1545)
        if ce.any():
            eye[ce] = eye_solid.inside(V[ce])
        rows.append(dict(pid=p["pid"], ko=p["ko"], side=p["side"], layer=p["layer"], src=p["src"],
                         verts=int(len(V)), faces=int(len(p["F"])),
                         in_bone=int(ins.sum()), in_bone_pct=round(100 * ins.mean(), 2),
                         out_skin_trusted=int((out & ~un).sum()), trusted_verts=int((~un).sum()),
                         out_skin_trusted_pct=round(100 * (out & ~un).sum() / max((~un).sum(), 1), 2),
                         out_skin_untrusted=int((out & un).sum()), untrusted_verts=int(un.sum()),
                         eye=int(eye.sum())))
        if p["src"] == SRC_BP3D:
            mcache[key] = rows[-1]
    mc.write_text(json.dumps(mcache, ensure_ascii=False), encoding="utf-8")
    log(f"[측정] {len(parts)}개 부위 {time.time() - t0:.1f}s (피부 불신뢰 정점 {C.unrel_skin_count}, 피부 밖 뼈 정점 {C.bone_out_skin})")
    return rows


def overlap_old(old_faces_layers, new_V):
    tree = cKDTree(new_V)
    res = {}
    for name, (V, F) in old_faces_layers.items():
        c = V[F].mean(1)
        d, _ = tree.query(c, distance_upper_bound=2.0)
        res[name] = int(np.isfinite(d).sum())
    return res


# ───────────────────────── 그림 ─────────────────────────
PART_COLORS = ["#d94f4f", "#e8833a", "#e3c13b", "#7fbf3f", "#3fb8a9", "#3f7fbf", "#7f5fbf", "#bf5fa0",
               "#a0522d", "#ff8c69", "#20b2aa", "#9acd32", "#ba55d3", "#cd5c5c", "#4682b4", "#daa520"]


def render(C, parts, path, title, views, zmin=1300, ylim=None, skin=False, bone=True):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    plt.rcParams["font.family"] = "Malgun Gothic"
    pal = [matplotlib.colors.to_hex(c) for c in plt.get_cmap("tab20").colors + plt.get_cmap("tab20b").colors]
    polys, cols = [], []
    if bone:
        bv, bf = C.bone
        keep = np.all(bv[bf][:, :, 2] > zmin, axis=1)
        polys.append(bv[bf[keep]])
        cols.append(np.tile([0.86, 0.86, 0.84], (keep.sum(), 1)))
    cmap = {}
    for p in parts:
        key = p["pid"]
        if key not in cmap:
            cmap[key] = pal[len(cmap) % len(pal)]
        rgb = np.array(matplotlib.colors.to_rgb(cmap[key]))
        polys.append(p["V"][p["F"]])
        cols.append(np.tile(rgb, (len(p["F"]), 1)))
    if skin:
        sv, sf = C.skin_v, C.skin_f
        keep = np.all(sv[sf][:, :, 2] > zmin, axis=1)
        polys.append(sv[sf[keep]])
        cols.append(np.tile([0.95, 0.8, 0.7], (keep.sum(), 1)))
    P = np.vstack(polys)
    Cc = np.vstack(cols)
    if ylim is not None:
        m = np.all((P[:, :, 1] > ylim[0]) & (P[:, :, 1] < ylim[1]), axis=1)
        P, Cc = P[m], Cc[m]
    nrm = unit(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]))
    fig = plt.figure(figsize=(16, 17))
    lo, hi = P.reshape(-1, 3).min(0), P.reshape(-1, 3).max(0)
    mid, half = (lo + hi) / 2, (hi - lo).max() / 2
    for k, (name, elev, azim) in enumerate(views):
        ax = fig.add_subplot(2, 2, k + 1, projection="3d")
        ax.set_proj_type("ortho")
        e, a = np.deg2rad(elev), np.deg2rad(azim)
        cam = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
        sh = 0.42 + 0.58 * np.abs(nrm @ cam)
        fc = np.clip(Cc * sh[:, None], 0, 1)
        pc = Poly3DCollection(P, facecolors=fc, edgecolors="none", linewidths=0)
        ax.add_collection3d(pc)
        for i, s in enumerate("xyz"):
            getattr(ax, f"set_{s}lim")(mid[i] - half, mid[i] + half)
        ax.set_box_aspect((1, 1, 1), zoom=1.35)
        ax.view_init(elev=elev, azim=azim)
        ax.set_axis_off()
        ax.set_title(name, fontsize=14)
    import matplotlib.patches as mpatches
    names = {p["pid"]: p["ko"] for p in parts}
    hd = [mpatches.Patch(color=c, label=names[k]) for k, c in cmap.items()]
    fig.legend(handles=hd, loc="lower center", ncol=min(7, len(hd)), fontsize=10)
    fig.suptitle(title, fontsize=16)
    fig.subplots_adjust(left=0, right=1, top=0.95, bottom=0.1, wspace=0, hspace=0.02)
    fig.savefig(path, dpi=72)
    plt.close(fig)


# ───────────────────────── HTML ─────────────────────────
TPL_PATCHES = [
    ("function selectLayer(idx) {\n  selectedIdx = (selectedIdx === idx) ? -1 : idx;",
     "function selectLayer(idx, faceIndex) {\n  const fromFace = (faceIndex !== undefined && faceIndex !== null);\n"
     "  selectedIdx = (selectedIdx === idx && !(fromFace && layerMeshes[idx].parts)) ? -1 : idx;"),
    ("      `<div class=\"fma\">${L.fma}</div>`;\n  } else {",
     "      `<div class=\"fma\">${L.fma}</div>`;\n"
     "    const P = (fromFace && L.parts) ? L.parts.find(p => faceIndex >= p.f0 && faceIndex < p.f1) : null;\n"
     "    if (P) {\n"
     "      const sideKo = {R: '오른쪽', L: '왼쪽', M: '정중'}[P.side] || '';\n"
     "      info.innerHTML +=\n"
     "        `<div style=\"margin-top:6px;font-weight:700;color:#fde68a\">${P.ko} (${P.en})${sideKo ? ' · ' + sideKo : ''}</div>` +\n"
     "        `<div class=\"fma\">${P.fma}</div>` +\n"
     "        `<div style=\"font-size:12px;color:var(--muted)\">출처: ${P.src}</div>` +\n"
     "        `<div style=\"font-size:12px;color:var(--muted)\">엑셀(근육 명칭.xlsx) 근거: ${P.excel ? '예' : '아니오(엑셀 외 부위)'}</div>`;\n"
     "    }\n  } else {"),
    ("  layerMeshes.push({...L, mesh, mat, cb, rowEl: row});", "  layerMeshes.push({...L, mesh, mat, cb, rng, rowEl: row});"),
    ("  layerObjs.forEach(L => {", "  layerMeshes.forEach(L => {"),
    ("      L.mat.opacity = 0.20;\n      L.sl.value = 20;",
     "      L.mat.opacity = 0.20; L.mat.transparent = true; L.mat.depthWrite = false; L.mat.needsUpdate = true;\n      L.rng.value = 20;"),
    ("  if (hits.length) selectLayer(hits[0].object.userData.idx);",
     "  if (hits.length) selectLayer(hits[0].object.userData.idx, hits[0].faceIndex);"),
]


def patch_template(text):
    done = []
    for old, new in TPL_PATCHES:
        if new in text:
            done.append("이미 적용")
            continue
        if text.count(old) != 1:
            raise RuntimeError(f"템플릿 패치 대상이 1곳이 아님: {old[:60]!r} ({text.count(old)})")
        text = text.replace(old, new)
        done.append("적용")
    return text, done


def layer_obj(lid, label, color, opacity, parts):
    Vs, Fs, meta, off, fo = [], [], [], 0, 0
    order = sorted(parts, key=lambda p: (p["excel"] is False, p["pid"], p["side"]))
    for p in order:
        Vs.append(p["V"])
        Fs.append(p["F"] + off)
        meta.append({"ko": p["ko"], "en": p["en"], "fma": f"FMA:{p['fma']}", "src": p["src"], "excel": bool(p["excel"]),
                     "side": p["side"], "f0": fo, "f1": fo + len(p["F"])})
        off += len(p["V"])
        fo += len(p["F"])
    V, F = np.vstack(Vs), np.vstack(Fs)
    fmas = []
    for p in order:
        s = f"FMA:{p['fma']}"
        if s not in fmas:
            fmas.append(s)
    fstr = ", ".join(fmas[:5]) + (f" 외 {len(fmas) - 5}종" if len(fmas) > 5 else "")
    obj = {"id": lid, "group": "muscle", "label": label, "fma": fstr, "color": color, "opacity": opacity,
           "visible": True, "pos": R.b64(R.bp2view(V), "<f4"), "idx": R.b64(F, "<u4"), "parts": meta}
    return obj, V, F


def validate_html(path, log):
    t, m, data = (lambda: R.load_html())()
    bad = []
    for L in data["layers"]:
        v, f = R.dec(L)
        if len(f) and f.max() >= len(v):
            bad.append(L["id"])
        for p in L.get("parts", []):
            if p["f1"] > len(f) or p["f0"] < 0:
                bad.append(L["id"] + ":parts")
        if L.get("parts") and L["parts"][-1]["f1"] != len(f):
            bad.append(L["id"] + ":parts_total")
    ids = [L["id"] for L in data["layers"]]
    log(f"[검증] HTML 레이어 {len(ids)}개, 문제 {bad}")
    return dict(layers=len(ids), ids=ids, problems=bad, size_bytes=path.stat().st_size)


# ───────────────────────── 주 흐름 ─────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-figs", action="store_true")
    args = ap.parse_args()
    logs = []

    def log(s):
        print(s, flush=True)
        logs.append(s)

    t0 = time.time()
    CACHE.mkdir(parents=True, exist_ok=True)
    if not BACKUP.exists():
        shutil.copy2(R.HTML, BACKUP)
        log(f"[백업] {BACKUP}")
    size0 = R.HTML.stat().st_size
    C = load_context(log)
    ids = [L["id"] for L in C.data["layers"]]
    if "muscle_face" in ids:
        raise SystemExit("이미 새 근육 레이어가 있습니다. 백업에서 복원 후 다시 실행하세요: " + str(BACKUP))
    bone_solid = R.Solid([trimesh.Trimesh(V, F, process=False) for V, F in C.bone_parts])
    excel_rows, excel_summ = excel_mapping(log)
    bp = build_bp3d_parts(log)
    C.solid = bone_solid
    proc, pinfo, gen = build_procedural(C, bone_solid, log)
    parts = bp + proc

    # 엑셀 플래그: 엑셀 대응표에 포함된 part만 excel=True
    exc_parts = set(excel_summ["parts_with_excel"])
    for p in parts:
        p["excel"] = p["pid"] in exc_parts

    tv, tf, tinfo = rebuild_trunk(log)
    uv_view, uf, uinfo = trim_upper(C, log)
    rows = measure(C, parts, bone_solid, log)

    # 겹침: 새 근육 표면 2 mm 이내 옛 면
    newV = np.vstack([p["V"] for p in parts])
    ov_old_trunk_v, ov_old_trunk_f = R.dec(C.L["muscle_trunk"])
    ov_old_up_v, ov_old_up_f = R.dec(C.L["muscle_upper"])
    ov = dict(
        before=overlap_old({"muscle_trunk": (R.view2bp(ov_old_trunk_v), ov_old_trunk_f),
                            "muscle_upper": (R.view2bp(ov_old_up_v), ov_old_up_f)}, newV),
        after=overlap_old({"muscle_trunk": (tv, tf), "muscle_upper": (R.view2bp(uv_view), uf)}, newV))
    # BP3D 부위끼리는 원래 맞닿아 있으므로 겹침 판정은 새 BP3D 부위에 없는 옛 요소 기준으로만 의미가 있다.
    log(f"[겹침] 새 근육 2 mm 이내 옛 면: 전 {ov['before']} → 후 {ov['after']}")

    # 레이어 객체
    new_objs, layer_stats = [], {}
    for lid, label, color, op in NEW_LAYERS:
        ps = [p for p in parts if p["layer"] == lid]
        obj, V, F = layer_obj(lid, label, color, op, ps)
        new_objs.append(obj)
        layer_stats[lid] = dict(parts=len(ps), verts=int(len(V)), faces=int(len(F)),
                                bp3d_parts=sum(p["src"] == SRC_BP3D for p in ps),
                                proc_parts=sum(p["src"] != SRC_BP3D for p in ps),
                                excel_parts=sum(bool(p["excel"]) for p in ps))
    log("[레이어] " + "; ".join(f"{k}: 부위 {v['parts']}, 면 {v['faces']:,}" for k, v in layer_stats.items()))

    # 두께 요약
    thick = {}
    for pid, d in pinfo.items():
        if not isinstance(d, dict):
            continue
        arrs = d.get("thick")
        if arrs:
            a = np.concatenate(arrs)
            thick[pid] = dict(median=round(float(np.median(a)), 2), min=round(float(a.min()), 2),
                              p95=round(float(np.percentile(a, 95)), 2))
        if d.get("fascia_thick"):
            a = np.concatenate(d["fascia_thick"])
            thick["temporal_fascia"] = dict(median=round(float(np.median(a)), 2), min=round(float(a.min()), 2))
        if d.get("tube_min_thick"):
            thick.update({k: dict(min=v) for k, v in d["tube_min_thick"].items()})

    # 요약
    def agg(sel):
        rr = [r for r in rows if sel(r)]
        v = sum(r["verts"] for r in rr)
        tv_ = sum(r["trusted_verts"] for r in rr)
        uv_ = sum(r["untrusted_verts"] for r in rr)
        return dict(parts=len(rr), verts=v, in_bone_pct=round(100 * sum(r["in_bone"] for r in rr) / max(v, 1), 3),
                    out_skin_trusted_pct=round(100 * sum(r["out_skin_trusted"] for r in rr) / max(tv_, 1), 3),
                    out_skin_untrusted_pct=round(100 * sum(r["out_skin_untrusted"] for r in rr) / max(uv_, 1), 3),
                    eye=sum(r["eye"] for r in rr))
    summary = dict(procedural=agg(lambda r: r["src"] != SRC_BP3D), bp3d=agg(lambda r: r["src"] == SRC_BP3D),
                   proc_worst_in_bone=sorted([r for r in rows if r["src"] != SRC_BP3D], key=lambda r: -r["in_bone_pct"])[:6],
                   proc_worst_out_skin=sorted([r for r in rows if r["src"] != SRC_BP3D],
                                              key=lambda r: -r["out_skin_trusted_pct"])[:6])
    log(f"[요약] 절차 생성: {summary['procedural']} | BP3D: {summary['bp3d']}")

    # 그림
    figs = []
    if not args.no_figs:
        V4 = [("정면", 0, -90), ("오른쪽 측면", 0, 180), ("비스듬(오른쪽 앞)", 15, -135), ("뒷면", 5, 90)]
        VF = [("정면", 0, -90), ("오른쪽 측면", 0, 180), ("비스듬(오른쪽 앞 아래)", -12, -125), ("비스듬(왼쪽 앞)", 15, -55)]
        face = [p for p in parts if p["layer"] == "muscle_face"]
        scalp = [p for p in parts if p["layer"] == "muscle_scalp"] + [p for p in face if p["pid"] == "temporalis"]
        neck = [p for p in parts if p["layer"] in ("muscle_neck_anterior", "muscle_neck_posterior")]
        sets = [("1_face", face, "얼굴 근육 레이어 (뼈 연회색)", 1400, VF),
                ("2_scalp", scalp, "머리덮개·귓바퀴 근육 + 관자근 (뼈 연회색)", 1440,
                 [("정면", 5, -90), ("오른쪽 측면", 5, 180), ("뒷면", 10, 90), ("위 비스듬", 50, -130)]),
                ("3_neck", neck, "앞·뒤목 근육 레이어 (뼈 연회색)", 1290, V4),
                ("4_face_procedural", [p for p in face if p["src"] != SRC_BP3D and p["pid"] not in ("temporalis",)],
                 "얼굴 절차 생성 근육 (관자근 제외)", 1410, VF)]
        for name, ps, title, zmin, views in sets:
            path = OUT_DIR / f"head_neck_muscles_verify_{name}.png"
            render(C, ps, path, title, views, zmin=zmin)
            figs.append(str(path.relative_to(REPO)))
        log(f"[그림] {figs}")

    # 명세·보고서
    specs = dict(
        _meta=dict(generated="2026-12-04", script="scripts/fma/build_head_neck_muscles.py",
                   excel=str(XLSX.relative_to(REPO)), coords="BP3D mm (X +왼쪽, Y +뒤, Z +위)",
                   note="절차 생성 근육은 기준점 근사(B1 보조)이며 실측 메쉬가 아니다. OAP 깨물근·관자근·큰광대근은 형태 불완전·약 20 mm 앞쪽 어긋남으로 미사용."),
        excel_summary=excel_summ, excel_mapping=excel_rows,
        parts=[dict(pid=p[0], ko=p[1], en=p[2], fma=p[3], layer=p[4], src=SRC_BP3D, elements=p[6]) for p in BP3D_PARTS]
        + [dict(pid=p[0], ko=p[1], en=p[2], fma=p[3], layer=p[4], src=p[6]) for p in PROC_PARTS],
        expression_ribbons=EXPR, moved_from_22594=MOVED_22594,
        generation=dict(gen, bone_landmarks={k: (np.round(v, 2).tolist() if isinstance(v, np.ndarray) else [np.round(q, 2).tolist() for q in v])
                                             for k, v in C.BL.items()},
                        skin_projection="피부: 뼈 28 mm 넘는 면·귓바퀴 면 제외 후 머리 수직축(0,−62) 방사 광선 투영",
                        bp3d_decimation="요소별 QEM: 엑셀 근육 25%(400~5000면), 엑셀 외 18%(400~3000면) + Taubin 4회, 20면 미만 떠 있는 조각 제거"))
    SPECS.write_text(json.dumps(specs, ensure_ascii=False, indent=1, default=float), encoding="utf-8")

    report = dict(generated="2026-12-04", dry_run=bool(args.dry_run), layers=layer_stats, summary=summary,
                  thickness_procedural=thick, parts=rows, overlap_old_faces_within_2mm=ov,
                  muscle_trunk=dict(faces_before=int(len(ov_old_trunk_f)), faces_after=int(len(tf)),
                                    verts_before=int(len(ov_old_trunk_v)), verts_after=int(len(tv)), **tinfo),
                  muscle_upper=uinfo, figures=figs, log=logs)

    if not args.dry_run:
        data = C.data
        for L in data["layers"]:
            if L["id"] == "muscle_trunk":
                L["pos"], L["idx"] = R.b64(R.bp2view(tv), "<f4"), R.b64(tf, "<u4")
                L["label"] = "체간 근육 (흉부·복부·척주·골반)"
                L["fma"] = "FMA:9619, 9620, 19086, 22594 (목 부분 제외)"
            if L["id"] == "muscle_upper":
                L["pos"], L["idx"] = R.b64(uv_view, "<f4"), R.b64(uf, "<u4")
                L["fma"] = "FMA:9621 (어깨올림근 제외 → muscle_neck_posterior)"
        k = [L["id"] for L in data["layers"]].index("muscle_lower")
        data["layers"] = data["layers"][:k + 1] + new_objs + data["layers"][k + 1:]
        text = C.text
        js = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        text = text[:C.m.start(2)] + js + text[C.m.end(2):]
        text, tp = patch_template(text)
        R.HTML.write_text(text, encoding="utf-8")
        report["template_patches"] = tp
        report["html"] = validate_html(R.HTML, log)
        report["html"]["size_before"] = size0
        log(f"[HTML] {size0 / 1e6:.2f} MB → {R.HTML.stat().st_size / 1e6:.2f} MB")
        report["log"] = logs
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    log(f"[완료] {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
