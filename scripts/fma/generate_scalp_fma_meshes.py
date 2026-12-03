# -*- coding: utf-8 -*-
"""
generate_scalp_fma_meshes.py
BodyParts3D 4.0에 누락된 두피 6쌍 혈관(occipital a./v., superficial temporal a./v., posterior auricular a./v.)을
공식 FMA ID 18개(양측 6 + 좌/우 12) 기준 BodyParts3D mm 좌표계 3D 메쉬(.obj, .glb) 및 manifest.json으로 생성한다.
"""
import json
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
import numpy as np
from scipy.spatial import cKDTree
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mesh3d as M
import build_fma_3d_atlas as B

OUT_DIR = Path(r"C:\workspace\acupoint_anatomy\data\fma_3d_custom")
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _mx(pts):
    return [[-p[0], p[1], p[2]] for p in pts]


def main():
    skull_tm, _ = M.load_mesh(46565)
    sv = np.asarray(skull_tm.vertices, dtype=np.float64)
    sn = np.asarray(skull_tm.vertex_normals, dtype=np.float64)
    stree = cKDTree(sv)

    # Load BMI 20 head skin (for skull-to-skin clearance clamping)
    skin_tm, _ = B.build_bmi20_male_skin()
    skv = np.asarray(skin_tm.vertices, dtype=np.float64)
    skn = np.asarray(skin_tm.vertex_normals, dtype=np.float64)
    sktree = cKDTree(skv)

    # (bi_fma, right_fma, left_fma, name, slug, ta_id, kind, branches_right)
    # Each branch: (pts, r0, r1, n_rad, clr, snap_outer)
    specs = [
        (49586, 49587, 49588, "Occipital artery", "occipital_artery", "A12.2.05.030", "artery", [
            ([[-35.5, -94.0, 1476.0], [-48.0, -76.0, 1490.0], [-58.0, -34.0, 1508.0], [-50.0, -16.0, 1520.0], [-44.0, -4.0, 1530.0], [-32.0, 15.0, 1556.0], [-26.0, 10.0, 1586.0], [-32.0, -10.0, 1612.0], [-26.0, -36.0, 1631.0], [-18.0, -56.0, 1636.0], [-6.0, -70.0, 1637.0]], 1.15, 0.35, 14, 2.0, True),
            ([[-26.0, -36.0, 1631.0], [-38.0, -44.0, 1628.0], [-52.0, -42.0, 1624.0]], 0.45, 0.32, 10, 2.0, True),
            ([[-32.0, 15.0, 1556.0], [-48.0, 4.0, 1558.0], [-64.0, -24.0, 1562.0]], 0.65, 0.38, 10, 2.0, True),
            ([[-32.0, 15.0, 1556.0], [-16.0, 16.0, 1572.0]], 0.55, 0.32, 10, 2.0, True),
        ]),
        (50802, 51489, 51490, "Occipital vein", "occipital_vein", "A12.3.04.013", "vein", [
            ([[-24.0, -42.0, 1632.0], [-26.0, -14.0, 1614.0], [-24.0, 12.0, 1586.0], [-34.0, 15.0, 1556.0], [-48.0, -4.0, 1528.0], [-57.0, -38.0, 1504.0], [-51.5, -100.5, 1468.0]], 0.45, 1.15, 12, 2.5, True),
            ([[-34.0, 15.0, 1556.0], [-50.0, 4.0, 1558.0], [-64.0, -24.0, 1562.0]], 0.60, 0.38, 10, 2.5, True),
        ]),
        (49650, 49651, 49652, "Superficial temporal artery", "superficial_temporal_artery", "A12.2.05.045", "artery", [
            ([[-67.5, -96.0, 1516.0], [-70.5, -96.0, 1532.0], [-73.5, -95.0, 1550.0], [-74.5, -93.0, 1572.0]], 1.35, 0.90, 14, 2.0, False),
            ([[-74.5, -93.0, 1572.0], [-67.0, -112.0, 1592.0], [-50.0, -134.0, 1612.0], [-26.0, -150.0, 1624.0]], 0.90, 0.42, 12, 2.0, True),
            ([[-67.0, -112.0, 1592.0], [-58.0, -100.0, 1612.0], [-42.0, -92.0, 1628.0]], 0.45, 0.28, 10, 2.0, True),
            ([[-74.5, -93.0, 1572.0], [-71.0, -68.0, 1600.0], [-52.0, -46.0, 1624.0], [-24.0, -38.0, 1634.0]], 0.90, 0.42, 12, 2.0, True),
            ([[-71.0, -68.0, 1600.0], [-58.0, -28.0, 1578.0], [-36.0, 12.0, 1564.0]], 0.45, 0.30, 10, 2.0, True),
            ([[-71.0, -95.5, 1536.0], [-66.5, -108.0, 1536.0], [-62.0, -120.0, 1535.5], [-58.5, -134.0, 1535.0], [-57.5, -145.0, 1535.0], [-56.5, -153.0, 1534.5], [-53.0, -158.0, 1535.0]], 0.50, 0.30, 10, 0.0, False),
        ]),
        (50932, 50933, 50934, "Superficial temporal vein", "superficial_temporal_vein", None, "vein", [
            ([[-74.5, -95.5, 1574.0], [-73.5, -97.0, 1552.0], [-70.5, -98.0, 1532.0], [-67.5, -98.5, 1514.0]], 0.95, 1.55, 12, 2.0, False),
            ([[-74.5, -95.5, 1574.0], [-65.5, -114.0, 1594.0], [-48.0, -136.0, 1614.0], [-24.0, -152.0, 1624.0]], 0.85, 0.42, 12, 2.5, True),
            ([[-74.5, -95.5, 1574.0], [-70.0, -70.0, 1602.0], [-50.0, -48.0, 1626.0], [-22.0, -40.0, 1634.0]], 0.85, 0.42, 12, 2.5, True),
            ([[-70.0, -70.0, 1602.0], [-56.0, -30.0, 1580.0], [-35.0, 13.0, 1564.0]], 0.50, 0.32, 10, 2.5, True),
            ([[-71.0, -97.5, 1534.0], [-66.5, -109.0, 1534.0], [-62.0, -121.0, 1533.5], [-58.5, -135.5, 1533.0], [-57.5, -146.0, 1533.0], [-56.5, -153.5, 1532.5], [-53.0, -158.0, 1533.0]], 0.50, 0.30, 10, 0.0, False),
        ]),
        (49624, 49625, 49626, "Posterior auricular artery", "posterior_auricular_artery", "A12.2.05.037", "artery", [
            ([[-37.0, -90.5, 1498.0], [-69.0, -66.0, 1516.0], [-75.5, -50.0, 1540.0], [-70.0, -33.0, 1572.0]], 0.80, 0.45, 12, 2.0, True),
        ]),
        (50851, 50852, 50853, "Posterior auricular vein", "posterior_auricular_vein", "A12.3.05.046", "vein", [
            ([[-72.0, -35.5, 1570.0], [-75.5, -51.0, 1538.0], [-66.5, -75.0, 1514.0], [-59.0, -99.5, 1490.0]], 0.45, 0.90, 12, 2.5, True),
        ]),
    ]

    manifest = {
        "_metadata": {
            "description": "Custom FMA-indexed 3D scalp vessel meshes generated in BodyParts3D mm coordinate frame (+X=left, -X=right, -Y=anterior, +Z=superior)",
            "skull_reference": "FMA:46565",
            "skin_reference": "SMPL-X male BMI 20.0",
        },
        "concepts": {},
    }

    glb_parts = []
    art_meshes_all, vein_meshes_all = [], []

    for bi_fma, r_fma, l_fma, name, slug, ta_id, kind, branches in specs:
        r_parts, l_parts = [], []
        for pts, r0, r1, n_rad, clr, snap in branches:
            r_parts.append(B.make_catmull_rom_tube(pts, r0, r1, 2.0, n_rad, 1.0, stree, sv, sn, clr, sktree, skv, skn, snap))
            l_parts.append(B.make_catmull_rom_tube(_mx(pts), r0, r1, 2.0, n_rad, 1.0, stree, sv, sn, clr, sktree, skv, skn, snap))
        m_r = trimesh.util.concatenate(r_parts)
        m_l = trimesh.util.concatenate(l_parts)
        m_bi = trimesh.util.concatenate([m_r, m_l])

        if kind == "artery":
            art_meshes_all.append(m_bi)
        else:
            vein_meshes_all.append(m_bi)

        col = np.array([220, 38, 38, 255], dtype=np.uint8) if kind == "artery" else np.array([29, 78, 216, 255], dtype=np.uint8)
        for side_lbl, tm in (("right", m_r), ("left", m_l)):
            tm_col = tm.copy()
            tm_col.visual.vertex_colors = np.tile(col, (len(tm_col.vertices), 1))
            glb_parts.append(tm_col)

        entries = [
            (bi_fma, name, f"FMA{bi_fma}_{slug}.obj", "bilateral", None, m_bi),
            (r_fma, f"Right {name[0].lower()}{name[1:]}", f"FMA{r_fma}_right_{slug}.obj", "right", bi_fma, m_r),
            (l_fma, f"Left {name[0].lower()}{name[1:]}", f"FMA{l_fma}_left_{slug}.obj", "left", bi_fma, m_l),
        ]
        for fid, ename, fname, side, parent_fma, tm in entries:
            out_obj = OUT_DIR / fname
            tm.export(str(out_obj))
            b = tm.bounds
            manifest["concepts"][str(fid)] = {
                "fma_id": fid,
                "name": ename,
                "side": side,
                "kind": kind,
                "ta_id": ta_id,
                "parent_fma": parent_fma,
                "right_fma": r_fma if side == "bilateral" else None,
                "left_fma": l_fma if side == "bilateral" else None,
                "file": fname,
                "verts": int(len(tm.vertices)),
                "faces": int(len(tm.faces)),
                "area_mm2": round(float(tm.area), 2),
                "volume_mm3": round(float(abs(tm.volume)), 2),
                "bbox_mm": [[round(float(x), 2) for x in b[0]], [round(float(x), 2) for x in b[1]]],
            }
            print(f"  Exported FMA:{fid:5d} ({ename:34s}) -> {fname:40s} | {len(tm.verts if hasattr(tm,'verts') else tm.vertices):5d}v {len(tm.faces):5d}f")

    # Export combined GLB
    glb_mesh = trimesh.util.concatenate(glb_parts)
    glb_path = OUT_DIR / "scalp_vessels_6pairs.glb"
    glb_mesh.export(str(glb_path))
    print(f"Exported combined GLB: {glb_path} ({glb_path.stat().st_size / 1024:.1f} KB)")

    man_path = OUT_DIR / "manifest.json"
    man_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved manifest: {man_path} ({len(manifest['concepts'])} FMA entries)")

    # Render 3-view verification on FMA:46565 skull
    art_tm = trimesh.util.concatenate(art_meshes_all)
    vein_tm = trimesh.util.concatenate(vein_meshes_all)
    fig, axes = plt.subplots(1, 3, figsize=(15, 5.5), dpi=160)
    def draw_view(ax, pts_fn, xlim, ylim, title):
        ax.set_facecolor("white")
        ps = pts_fn(sv[::5])
        ax.scatter(ps[:, 0], ps[:, 1], s=0.6, c="#d6c7a9", alpha=0.65, linewidths=0)
        for tm, col in ((vein_tm, "#1d4ed8"), (art_tm, "#dc2626")):
            p2 = pts_fn(np.asarray(tm.vertices))
            tris = p2[np.asarray(tm.faces)]
            pc = PolyCollection(tris, facecolors=col, edgecolors=col, linewidths=0.14, alpha=0.92)
            ax.add_collection(pc)
        ax.set_xlim(*xlim); ax.set_ylim(*ylim); ax.set_aspect("equal"); ax.axis("off"); ax.set_title(title)

    draw_view(axes[0], lambda p: np.column_stack([-p[:, 0], p[:, 2]]), (-95, 95), (1440, 1655), "Posterior View (Occipital A/V)")
    draw_view(axes[1], lambda p: np.column_stack([-p[:, 1], p[:, 2]]), (-20, 195), (1440, 1655), "Right Lateral View (STA/V, Post. Auric., Occipital)")
    draw_view(axes[2], lambda p: np.column_stack([p[:, 0], -p[:, 1]]), (-95, 95), (-20, 195), "Top / Vertex View (Bilateral 6 Pairs)")
    png_path = OUT_DIR / "scalp_fma_meshes_verify.png"
    plt.savefig(str(png_path), bbox_inches="tight")
    print(f"Saved verification render: {png_path}")


if __name__ == "__main__":
    main()
