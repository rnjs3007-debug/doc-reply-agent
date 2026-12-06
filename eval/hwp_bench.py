"""HWP 파서 정확도 벤치마크 (LLM 호출 0회).

  python -m eval.hwp_bench → eval/outputs/hwp_bench.xlsx, hwp_bench.md

같은 보도자료의 HWP·HWPX 쌍(data/hwp_bench/)에서 HWPX 변환 결과를 정답으로 삼아 HWP 변환 결과를 비교한다.
  글자 일치율   : 공백·줄바꿈을 뺀 글자열의 유사도 2M/T (difflib, 문자 단위). 문서 본문 전체(표 셀 포함).
  숫자 재현율   : HWPX 결과의 숫자·금액·날짜 토큰(verify.normalize_numbers) 중 HWP 결과에도 있는 비율 (같은 토큰은 개수까지).
  표 셀 재현율  : HWPX 데이터 표 셀들의 글자 중 HWP 데이터 표 셀들에 있는 비율(글자 개수 기준). 셀 단위 완전일치율도 함께.
쌍이 맞는지는 제목(없으면 본문 첫 줄)과 글자 일치율로 확인하고, 안 맞으면 제외하고 기록한다.
"""
import json
import re
import sys
import time
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import openpyxl

from src.ingest.common import normalize_for_compare
from src.ingest.hwp import convert_hwp
from src.ingest.hwpx import convert_hwpx
from src.verify import normalize_numbers

BENCH = Path("data/hwp_bench")
OUT = Path("eval/outputs")
EXTRA = {"156791393": Path("data/docs")}      # HWPX 짝이 data/docs에 있는 쌍 (18번 산림청)
MIN_SIM = 0.80                                 # 이보다 낮으면 같은 보도자료가 아닌 것으로 보고 제외


def blocks_text(blocks) -> str:
    """Block 목록 → 비교용 글 (표는 셀 글자를 행 순서대로)."""
    parts = []
    for b in blocks:
        if b.kind in ("heading", "para"):
            parts.append(b.text)
        elif b.kind == "table" and b.rows:
            parts += [c for r in b.rows for c in r if c]
    return "\n".join(parts)


def squash(t: str) -> str:
    return re.sub(r"\s+", "", t)


def char_similarity(a: str, b: str) -> tuple[float, int]:
    """(2M/T, 일치한 글자 수 M). 문자 단위."""
    a, b = squash(a), squash(b)
    if not a and not b:
        return 1.0, 0
    sm = SequenceMatcher(None, a, b, autojunk=False)
    m = sum(x.size for x in sm.get_matching_blocks())
    return 2 * m / (len(a) + len(b)), m


def multiset_recall(truth: Counter, got: Counter) -> float:
    total = sum(truth.values())
    return sum(min(n, got[k]) for k, n in truth.items()) / total if total else 1.0


def number_recall(truth_text: str, got_text: str) -> tuple[float, int]:
    t = Counter(normalize_numbers(truth_text))
    return multiset_recall(t, Counter(normalize_numbers(got_text))), sum(t.values())


def table_cells(blocks) -> list[str]:
    return [normalize_for_compare(c) for b in blocks if b.kind == "table" and b.rows for r in b.rows for c in r if normalize_for_compare(c)]


def table_recall(truth_blocks, got_blocks) -> dict:
    t, g = table_cells(truth_blocks), table_cells(got_blocks)
    ct, cg = Counter("".join(t)), Counter("".join(g))
    cells_got = Counter(g)
    exact = sum(min(n, cells_got[c]) for c, n in Counter(t).items())
    return {"cells": len(t), "char_recall": multiset_recall(ct, cg) if t else None, "cell_exact": exact / len(t) if t else None}


def table_shapes(conv) -> list:
    return [d[0] for d in conv.table_dims]


def title_of(blocks) -> str:
    h = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), None)
    if h:
        return h
    return next((b.text for b in blocks if b.kind == "para" and not re.match(r"(보도\s*시점|배포)", b.text) and len(b.text) >= 5), "")


def pairs() -> list[tuple[str, Path, Path]]:
    out = []
    for hwp in sorted(BENCH.glob("*.hwp")):
        n = hwp.stem
        hx = BENCH / f"{n}.hwpx"
        if n in EXTRA:
            hx = next(EXTRA[n].glob("18_*.hwpx"))
        out.append((n, hwp, hx))
    return out


# 차이가 큰 문서의 원인 메모 (결과를 보고 사람이 붙임, 아래 diff 표본으로 확인)
NOTES: dict[str, str] = {
    "156737343": "156737379와 제목·숫자가 같은 사실상 같은 보도자료(파일명 공백만 다름) — 독립 표본 아님",
    "156737379": "156737343과 같은 보도자료(위 참고)",
    "156759501": "HWP에만 있는 그림 설명 글상자 1줄('화면 갈무리'). HWPX 변환기는 그림 설명을 읽지 않아 생긴 차이이고 HWP 쪽 누락은 아님",
}


def diff_samples(a: str, b: str, n: int = 3, min_len: int = 6) -> tuple[list[str], list[str]]:
    """(HWPX에만 있는 조각, HWP에만 있는 조각) 중 긴 것 몇 개 — 원인 메모용."""
    a, b = squash(a), squash(b)
    sm = SequenceMatcher(None, a, b, autojunk=False)
    only_x, only_h = [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("delete", "replace") and i2 - i1 >= min_len:
            only_x.append(a[i1:i2])
        if tag in ("insert", "replace") and j2 - j1 >= min_len:
            only_h.append(b[j1:j2])
    key = lambda s: -len(s)
    return sorted(only_x, key=key)[:n], sorted(only_h, key=key)[:n]


def run() -> list[dict]:
    rows = []
    for n, hwp, hx in pairs():
        t0 = time.time()
        if not hx.exists():
            rows.append({"id": n, "status": "제외", "reason": "HWPX 짝 파일 없음"})
            continue
        ch, cx = convert_hwp(hwp), convert_hwpx(hx)
        th, tx = blocks_text(ch.blocks), blocks_text(cx.blocks)
        sim, m = char_similarity(tx, th)
        ttl_x, ttl_h = title_of(cx.blocks), title_of(ch.blocks)
        same_title = normalize_for_compare(ttl_x) == normalize_for_compare(ttl_h)
        if sim < MIN_SIM and not same_title:
            rows.append({"id": n, "status": "제외", "reason": f"제목 불일치·유사도 {sim:.2f}", "title_hwpx": ttl_x, "title_hwp": ttl_h})
            continue
        nr, n_tok = number_recall(tx, th)
        tr = table_recall(cx.blocks, ch.blocks)
        shapes_x, shapes_h = table_shapes(cx), table_shapes(ch)
        ox, oh = diff_samples(tx, th)
        rows.append({"id": n, "status": "포함", "title": ttl_x, "same_title": same_title, "chars_hwpx": len(squash(tx)),
                     "char_sim": sim, "num_recall": nr, "num_tokens": n_tok,
                     "tables_hwpx": len(shapes_x), "tables_hwp": len(shapes_h), "shape_match": sum(a == b for a, b in zip(shapes_x, shapes_h)) if len(shapes_x) == len(shapes_h) else None,
                     "cells": tr["cells"], "cell_char_recall": tr["char_recall"], "cell_exact": tr["cell_exact"],
                     "only_hwpx": ox, "only_hwp": oh, "warn_hwp": ch.warnings, "sec": round(time.time() - t0, 1)})
        print(f"{n}: 글자 {sim:.3f} 숫자 {nr:.3f}({n_tok}) 표 {len(shapes_x)}/{len(shapes_h)} 셀글자 {tr['char_recall']} ({rows[-1]['sec']}초)", flush=True)
    return rows


def mean(rows, k):
    v = [r[k] for r in rows if r.get(k) is not None]
    return sum(v) / len(v) if v else None


def save(rows: list[dict]) -> None:
    ok = [r for r in rows if r["status"] == "포함"]
    f = lambda v: "-" if v is None else f"{v:.3f}"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "문서별"
    ws.append(["뉴스ID", "제목(HWPX)", "글자 수(HWPX)", "글자 일치율", "숫자 재현율", "숫자 토큰 수", "표 수 HWPX", "표 수 HWP", "표 크기 일치",
               "표 셀 수", "표 셀 글자 재현율", "표 셀 완전일치율", "원인 메모"])
    for r in ok:
        ws.append([r["id"], r["title"], r["chars_hwpx"], round(r["char_sim"], 4), round(r["num_recall"], 4), r["num_tokens"], r["tables_hwpx"], r["tables_hwp"],
                   r["shape_match"], r["cells"], None if r["cell_char_recall"] is None else round(r["cell_char_recall"], 4),
                   None if r["cell_exact"] is None else round(r["cell_exact"], 4), NOTES.get(r["id"], "")])
    ws.append(["평균(문서별 평균)", "", "", round(mean(ok, "char_sim"), 4), round(mean(ok, "num_recall"), 4), sum(r["num_tokens"] for r in ok), "", "", "", sum(r["cells"] for r in ok),
               round(mean(ok, "cell_char_recall"), 4), round(mean(ok, "cell_exact"), 4)])
    ws2 = wb.create_sheet("제외·메모")
    ws2.append(["뉴스ID", "상태", "사유"])
    for r in rows:
        if r["status"] != "포함":
            ws2.append([r["id"], r["status"], r["reason"]])
    ws3 = wb.create_sheet("차이 표본")
    ws3.append(["뉴스ID", "구분", "조각(공백 제거, 긴 것 최대 3개)"])
    for r in ok:
        for s in r["only_hwpx"]:
            ws3.append([r["id"], "HWPX에만 있음(HWP가 놓침)", s[:200]])
        for s in r["only_hwp"]:
            ws3.append([r["id"], "HWP에만 있음", s[:200]])
    wb.save(OUT / "hwp_bench.xlsx")

    L = ["# HWP 파서 정확도 벤치마크", "",
         f"HWPX 변환 결과를 정답으로 삼아 같은 보도자료의 HWP 변환 결과를 비교 (쌍 {len(rows)}개 중 {len(ok)}개 포함, LLM 호출 0회).", "",
         "| 뉴스ID | 제목 | 글자 일치율 | 숫자 재현율 (토큰) | 표 수 HWPX/HWP | 표 셀 글자 재현율 (셀 수) | 표 셀 완전일치율 | 메모 |", "|---|---|---|---|---|---|---|---|"]
    for r in ok:
        L.append(f"| {r['id']} | {r['title'][:28]} | {r['char_sim']:.3f} | {r['num_recall']:.3f} ({r['num_tokens']}) | {r['tables_hwpx']}/{r['tables_hwp']} | "
                 f"{f(r['cell_char_recall'])} ({r['cells']}) | {f(r['cell_exact'])} | {NOTES.get(r['id'], '')} |")
    L.append(f"| **평균** | | **{mean(ok, 'char_sim'):.3f}** | **{mean(ok, 'num_recall'):.3f}** | | **{mean(ok, 'cell_char_recall'):.3f}** | **{mean(ok, 'cell_exact'):.3f}** | |")
    L += ["", "※ 평균은 문서별 값의 단순 평균. 숫자 토큰 전체를 합쳐 낸 값은 "
          f"{sum(r['num_recall'] * r['num_tokens'] for r in ok) / sum(r['num_tokens'] for r in ok):.3f}.",
          "※ 정답으로 삼은 HWPX 변환기도 완벽하지 않다(그림 속 글자 못 읽음 등). 이 표는 'HWPX 결과와 얼마나 같은가'이지 '원문과 얼마나 같은가'가 아니다."]
    ex = [r for r in rows if r["status"] != "포함"]
    if ex:
        L += ["", "제외한 쌍: " + ", ".join(f"{r['id']}({r['reason']})" for r in ex)]
    (OUT / "hwp_bench.md").write_text("\n".join(L), encoding="utf-8")
    json.dump(rows, open(OUT / "hwp_bench.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n".join(L))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    save(run())
