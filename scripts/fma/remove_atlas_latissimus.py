"""아틀라스 HTML에서 넓은등근(FMA:13357)을 제거한다.

대상: muscle_shoulder_posterior(좌우 표면)와 muscle_shoulder_linear(좌우 위섬유 가닥).
넓은등근 부위는 두 레이어의 마지막 부위이므로 pos·idx 버퍼를 앞쪽 부위의 끝에서 자른다.
기본은 점검만 하고, --write를 주면 HTML을 고친다.

    python -X utf8 scripts/fma/remove_atlas_latissimus.py [--html <경로>] [--write]
"""
import argparse
import base64
import json
import struct
from pathlib import Path

LAT_FMA = "FMA:13357"
TAG = '<script id="atlas-data" type="application/json">'
DEFAULT_HTML = Path(__file__).resolve().parents[2] / "tools" / "fma-3d-acupoint-atlas-bmi25.html"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", type=Path, default=DEFAULT_HTML)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    text = args.html.open(encoding="utf-8", newline="").read()
    start = text.index(TAG) + len(TAG)
    end = text.index("</script>", start)
    data = json.loads(text[start:end])

    changed = 0
    for layer in data["layers"]:
        parts = layer.get("parts") or []
        keep = [p for p in parts if p.get("fma") != LAT_FMA]
        if len(keep) == len(parts):
            continue
        if any(p.get("fma") != LAT_FMA for p in parts[len(keep):]):
            raise SystemExit(f"{layer['id']}: 넓은등근 부위가 레이어 끝에 있지 않다")
        nf, nv = keep[-1]["f1"], keep[-1]["v1"]
        pos = base64.b64decode(layer["pos"])
        idx = base64.b64decode(layer["idx"])
        if max(struct.unpack(f"<{nf * 3}I", idx[: nf * 12])) >= nv:
            raise SystemExit(f"{layer['id']}: 남는 면이 제거할 정점을 참조한다")
        layer["pos"] = base64.b64encode(pos[: nv * 12]).decode()
        layer["idx"] = base64.b64encode(idx[: nf * 12]).decode()
        layer["parts"] = keep
        if layer["id"] == "muscle_shoulder_posterior":
            layer["label"] = layer["label"].replace("·넓은등근", "")
            layer["fma"] = layer["fma"].replace("외 5종", "외 4종").replace(", 넓은등근 절차 생성(BP3D 요소 없음)", "")
        elif layer["id"] == "muscle_shoulder_linear":
            layer["fma"] = layer["fma"].replace("외 12종", "외 11종")
        print(f"{layer['id']}: 부위 {len(parts)}→{len(keep)}, 면 {parts[-1]['f1']}→{nf}, 정점 {parts[-1]['v1']}→{nv}")
        changed += 1

    if not changed:
        print("넓은등근 부위가 없다(이미 제거됨)")
        return
    new = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    assert "넓은등근" not in new and "atissimus" not in new
    if args.write:
        args.html.write_text(text[:start] + new + text[end:], encoding="utf-8", newline="")
        print("HTML 갱신:", args.html)


if __name__ == "__main__":
    main()
