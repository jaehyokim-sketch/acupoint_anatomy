"""Build data/acupoint_priority_tier.json from
C:\\workspace\\평가체계\\경혈학실습\\경혈학_경혈 및 경외기혈_표기본.xlsx ('시트1+경외기혈(387혈)').

Regular 361 points map 1:1 by normalized WHO code (verified 0 name mismatches).
Extra points map explicitly by Korean acupoint name/alias to WHO standardized codes
in data/extra_acupoints_merged.json (avoiding legacy non-WHO code offsets in Excel).
"""
import json
import os
import re
from collections import Counter
import openpyxl

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XLSX_PATH = r"C:\workspace\평가체계\경혈학실습\경혈학_경혈 및 경외기혈_표기본.xlsx"
REG_JSON = os.path.join(REPO, "data", "master_361_acupoints_dataset.json")
EXT_JSON = os.path.join(REPO, "data", "extra_acupoints_merged.json")
OUT_JSON = os.path.join(REPO, "data", "acupoint_priority_tier.json")

# Explicit name -> WHO code map for extra points in 표기본 Excel
EXTRA_NAME_TO_CODE = {
    "사신총": "EX-HN1",
    "인당": "EX-HN3",
    "어요": "EX-HN4",
    "태양": "EX-HN5",
    "구후": "EX-HN7",
    "금진": "EX-HN12",
    "옥액": "EX-HN13",
    "예명": "EX-HN14",
    "정천": "EX-B1",
    "협척": "EX-B2",
    "위완하유": "EX-B3",   # 표기본 '위완하유' = 표준 '위완하수(胃脘下兪)'
    "요안": "EX-B7",
    "이백": "EX-UE2",
    "요통점": "EX-UE7",
    "낙침": "EX-UE8",     # 표기본 '낙침' = 표준 '외로궁(外勞宮, 이명: 낙침)'
    "팔사": "EX-UE9",
    "사봉": "EX-UE10",
    "십선": "EX-UE11",
    "학정": "EX-LE2",
    "슬안": "EX-LE5",
    "담낭혈": "EX-LE6",   # 표기본 '담낭혈' = 표준 '담낭(膽囊)'
    "난미혈": "EX-LE7",   # 표기본 '난미혈' = 표준 '난미(闌尾)'
    "팔풍": "EX-LE10",
}

def norm_reg_code(c: str) -> str:
    c = str(c or "").strip().upper()
    m = re.match(r"^([A-Z]{2})0*(\d+)$", c)
    return f"{m.group(1)}{int(m.group(2))}" if m else c

def main():
    with open(REG_JSON, "r", encoding="utf-8") as f:
        reg_pts = json.load(f)
    with open(EXT_JSON, "r", encoding="utf-8") as f:
        ext_pts = json.load(f)

    valid_codes = {p["code"]: p["name"] for p in reg_pts + ext_pts}
    reg_by_norm = {norm_reg_code(p["code"]): p["code"] for p in reg_pts}

    wb = openpyxl.load_workbook(XLSX_PATH, data_only=True)
    ws = wb["시트1+경외기혈(387혈)"]

    mapping = {}
    unmapped_extra = []

    for r in range(2, ws.max_row + 1):
        raw_code = str(ws.cell(r, 2).value or "").strip()
        name = str(ws.cell(r, 3).value or "").strip()
        gubun = str(ws.cell(r, 4).value or "").strip()
        req = str(ws.cell(r, 5).value or "").strip() == "필수"
        pri = str(ws.cell(r, 6).value or "").strip() == "우선순위"

        if not gubun and not req and not pri:
            continue

        # Regular points are rows 2..362
        if r <= 362:
            nc = norm_reg_code(raw_code)
            target_code = reg_by_norm.get(nc)
            if not target_code:
                raise ValueError(f"Row {r}: regular code {raw_code} ({name}) not found")
            if valid_codes[target_code] != name:
                raise ValueError(f"Row {r}: name mismatch {name} != {valid_codes[target_code]}")
        else:
            target_code = EXTRA_NAME_TO_CODE.get(name)
            if not target_code:
                unmapped_extra.append((name, gubun))
                continue
            if target_code not in valid_codes:
                raise ValueError(f"Row {r}: extra target code {target_code} not in handbook")

        mapping[target_code] = {
            "gubun": gubun,
            "required": req,
            "priority": pri,
        }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2)

    cnt = Counter(v["gubun"] for v in mapping.values())
    reg_cnt = sum(1 for k in mapping if not k.startswith("EX-"))
    ext_cnt = sum(1 for k in mapping if k.startswith("EX-"))
    req_cnt = sum(1 for v in mapping.values() if v["required"])
    pri_cnt = sum(1 for v in mapping.values() if v["priority"])
    both_cnt = sum(1 for v in mapping.values() if v["required"] and v["priority"])

    print(f"Saved {OUT_JSON} ({len(mapping)} mapped points: {reg_cnt} regular + {ext_cnt} extra)")
    print(f"Breakdown by 구분: {dict(cnt)}")
    print(f"required={req_cnt}, priority={pri_cnt}, both={both_cnt}")
    print(f"Unmapped extra points (not in 51 standardized EX): {unmapped_extra}")

if __name__ == "__main__":
    main()
