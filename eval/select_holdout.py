"""홀드아웃 8쌍 선정·내려받기 (LLM 호출 0회). 선정 규칙은 find_hwp_pairs.py 머리말과 같다.

  python -m eval.select_holdout → data/hwp_bench/holdout/{뉴스ID}.hwp|.hwpx, eval/outputs/hwp_holdout_selection.json

후보 전부를 내려받아 HWPX만 변환하고(HWP 파서는 돌리지 않음), HWPX 데이터 표 수가 많은 순으로 8개를 고른다.
같은 제목이 여럿이면(같은 보도자료의 재배포) 하나만 쓴다. 고르지 않은 후보와 이유도 JSON에 남긴다.
"""
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

from src.ingest.hwpx import convert_hwpx

N = 8
HOLD = Path("data/hwp_bench/holdout")
CAND = Path("eval/outputs/hwp_pair_candidates.json")
OUT = Path("eval/outputs/hwp_holdout_selection.json")


def download(file_id: str, dest: Path) -> bool:
    req = urllib.request.Request(f"https://www.korea.kr/common/download.do?fileId={file_id}&tblKey=GMN",
                                 headers={"User-Agent": "Mozilla/5.0 (research; hwp-parser-holdout)"})
    data = urllib.request.urlopen(req, timeout=120).read()
    dest.write_bytes(data)
    sig = data[:4]
    return sig == b"PK\x03\x04" if dest.suffix == ".hwpx" else data[:8] == bytes.fromhex("d0cf11e0a1b11ae1")


def main() -> None:
    HOLD.mkdir(parents=True, exist_ok=True)
    cands = json.loads(CAND.read_text(encoding="utf-8"))
    # 1단계: HWPX만 내려받아 표 수를 센다 (HWP 파서는 돌리지 않음). 같은 계열(숫자만 다른 제목: 매월 나오는 통계 등)은 하나만.
    seen, rows = set(), []
    for c in cands:
        key = re.sub(r"[\d\W]", "", html.unescape(c["title"]))
        if key in seen:
            rows.append({**c, "status": "제외", "reason": "같은 제목·같은 계열 중복"})
            continue
        seen.add(key)
        hx = HOLD / f"{c['newsId']}.hwpx"
        try:
            if not download(c["hwpx_fileId"], hx):
                raise ValueError("HWPX 서명이 아님")
            conv = convert_hwpx(hx)
            rows.append({**c, "status": "후보", "hwpx_data_tables": conv.stats.get("표_데이터", 0),
                         "hwpx_cells": sum(len(b.rows) * len(b.rows[0]) for b in conv.blocks if b.kind == "table" and b.rows)})
        except Exception as e:
            rows.append({**c, "status": "제외", "reason": f"{type(e).__name__}: {e}"})
        time.sleep(0.3)
    # 2단계: 표가 많은 순으로 HWP를 받아 N개를 채운다 (HWP가 OLE가 아니면 다음 후보로)
    ok = sorted((r for r in rows if r["status"] == "후보"), key=lambda r: (-r["hwpx_data_tables"], -r["hwpx_cells"], r["newsId"]))
    chosen = []
    for r in ok:
        if len(chosen) == N:
            break
        hwp = HOLD / f"{r['newsId']}.hwp"
        try:
            if download(r["hwp_fileId"], hwp):
                chosen.append(r["newsId"])
                r["status"], r["reason"] = "선정", ""
                continue
            r["reason"] = "HWP 서명이 OLE가 아님"
        except Exception as e:
            r["reason"] = f"HWP 내려받기 실패 {type(e).__name__}"
        r["status"] = "제외"
        hwp.unlink(missing_ok=True)
    for r in rows:
        if r["status"] == "후보":
            r["status"], r["reason"] = "제외", f"HWPX 데이터 표 수 순위 밖 ({N}개만 사용)"
    for r in rows:
        if r["status"] != "선정":
            (HOLD / f"{r['newsId']}.hwpx").unlink(missing_ok=True)
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        if r["status"] == "선정":
            print("선정", r["newsId"], "표", r["hwpx_data_tables"], "셀", r["hwpx_cells"], html.unescape(r["title"])[:40])
    print("후보 쌍", len(cands), "→ 계열 중복 제외 후 표 수 순위로", len(chosen), "개 선정")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
