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
HOLDOUT = BENCH / "holdout"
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
    """(2M/T, 일치한 글자 수 M). 문자 단위, 공백 제외.
    표가 수만 셀인 문서에서도 끝나도록 두 단계로 맞춘다: ① 줄(문단·셀) 단위로 같은 줄을 먼저 짝짓고
    ② 짝이 안 맞은 구간끼리만 글자 단위(difflib)로 비교한다. 줄 단위로 같은 것은 글자도 전부 일치로 센다."""
    la = [x for x in (squash(l) for l in a.split(chr(10))) if x]
    lb = [x for x in (squash(l) for l in b.split(chr(10))) if x]
    total = sum(map(len, la)) + sum(map(len, lb))
    if not total:
        return 1.0, 0
    if la == lb:
        return 1.0, total // 2
    m = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, la, lb, autojunk=False).get_opcodes():
        if tag == "equal":
            m += sum(len(x) for x in la[i1:i2])
        elif tag == "replace":
            sa, sb = "".join(la[i1:i2]), "".join(lb[j1:j2])
            m += sum(x.size for x in SequenceMatcher(None, sa, sb, autojunk=False).get_matching_blocks())
    return 2 * m / total, m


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


def pairs(folder: Path = BENCH) -> list[tuple[str, Path, Path]]:
    out = []
    for hwp in sorted(folder.glob("*.hwp")):
        n = hwp.stem
        hx = folder / f"{n}.hwpx"
        if folder == BENCH and n in EXTRA:
            hx = next(EXTRA[n].glob("18_*.hwpx"))
        out.append((n, hwp, hx))
    return out


# 차이가 큰 문서의 원인 메모 (결과를 보고 사람이 붙임, 아래 diff 표본으로 확인)
NOTES: dict[str, str] = {
    "156737343": "156737379와 제목·숫자가 같은 사실상 같은 보도자료(파일명 공백만 다름) — 독립 표본 아님",
    "156737379": "156737343과 같은 보도자료(위 참고)",
    "156759501": "HWP에만 있는 그림 설명 글상자 1줄('화면 갈무리'). HWPX 변환기는 그림 설명을 읽지 않아 생긴 차이이고 HWP 쪽 누락은 아님",
}


HOLDOUT_NOTES: dict[str, str] = {
    '156750556': '표 크기 불일치 2개: HWP 쪽 일부 표에 열 번호가 비정상(8506 안팎)인 빈 칸이 하나 끼어 열이 8천여 개로 부풀음(내용은 빈 칸이라 글자·숫자·셀 점수에는 안 잡힘). 표를 마크다운으로 쓰면 빈 열이 길게 붙는 결함 — 미수정(측정만), 원인 추정: 셀이 아닌 LIST_HEADER를 셀로 읽음(미확인)',
    '156751968': '표 크기 불일치 1개: HWP 쪽 일부 표에 열 번호가 비정상(8506 안팎)인 빈 칸이 하나 끼어 열이 8천여 개로 부풀음(내용은 빈 칸이라 글자·숫자·셀 점수에는 안 잡힘). 표를 마크다운으로 쓰면 빈 열이 길게 붙는 결함 — 미수정(측정만), 원인 추정: 셀이 아닌 LIST_HEADER를 셀로 읽음(미확인)',
    '156775545': '표 크기 불일치 11개: HWP 쪽 일부 표에 열 번호가 비정상(8506 안팎)인 빈 칸이 하나 끼어 열이 8천여 개로 부풀음(내용은 빈 칸이라 글자·숫자·셀 점수에는 안 잡힘). 표를 마크다운으로 쓰면 빈 열이 길게 붙는 결함 — 미수정(측정만), 원인 추정: 셀이 아닌 LIST_HEADER를 셀로 읽음(미확인)',
    '156786125': "표 크기 불일치 2개: HWP 쪽 일부 표에 열 번호가 비정상(8506 안팎)인 빈 칸이 하나 끼어 열이 8천여 개로 부풀음(내용은 빈 칸이라 글자·숫자·셀 점수에는 안 잡힘). 표를 마크다운으로 쓰면 빈 열이 길게 붙는 결함 — 미수정(측정만), 원인 추정: 셀이 아닌 LIST_HEADER를 셀로 읽음(미확인). 글자 0.9998은 제목 '<표1> …(단위…)'의 줄바꿈이 HWP 쪽에서 <br>로 남은 차이",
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


def run(folder: Path = BENCH) -> list[dict]:
    rows = []
    for n, hwp, hx in pairs(folder):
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


def save(rows: list[dict], stem: str = "hwp_bench", title: str = "HWP 파서 정확도 벤치마크", notes: dict | None = None) -> None:
    notes = NOTES if notes is None else notes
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
                   None if r["cell_exact"] is None else round(r["cell_exact"], 4), notes.get(r["id"], "")])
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
    wb.save(OUT / f"{stem}.xlsx")

    L = [f"# {title}", "",
         f"HWPX 변환 결과를 정답으로 삼아 같은 보도자료의 HWP 변환 결과를 비교 (쌍 {len(rows)}개 중 {len(ok)}개 포함, LLM 호출 0회).", "",
         "| 뉴스ID | 제목 | 글자 일치율 | 숫자 재현율 (토큰) | 표 수 HWPX/HWP | 표 셀 글자 재현율 (셀 수) | 표 셀 완전일치율 | 메모 |", "|---|---|---|---|---|---|---|---|"]
    for r in ok:
        L.append(f"| {r['id']} | {r['title'][:28]} | {r['char_sim']:.3f} | {r['num_recall']:.3f} ({r['num_tokens']}) | {r['tables_hwpx']}/{r['tables_hwp']} | "
                 f"{f(r['cell_char_recall'])} ({r['cells']}) | {f(r['cell_exact'])} | {notes.get(r['id'], '')} |")
    L.append(f"| **평균** | | **{mean(ok, 'char_sim'):.3f}** | **{mean(ok, 'num_recall'):.3f}** | | **{mean(ok, 'cell_char_recall'):.3f}** | **{mean(ok, 'cell_exact'):.3f}** | |")
    L += ["", "※ 평균은 문서별 값의 단순 평균. 숫자 토큰 전체를 합쳐 낸 값은 "
          f"{sum(r['num_recall'] * r['num_tokens'] for r in ok) / sum(r['num_tokens'] for r in ok):.3f}.",
          "※ 정답으로 삼은 HWPX 변환기도 완벽하지 않다(그림 속 글자 못 읽음 등). 이 표는 'HWPX 결과와 얼마나 같은가'이지 '원문과 얼마나 같은가'가 아니다."]
    ex = [r for r in rows if r["status"] != "포함"]
    if ex:
        L += ["", "제외한 쌍: " + ", ".join(f"{r['id']}({r['reason']})" for r in ex)]
    (OUT / f"{stem}.md").write_text("\n".join(L), encoding="utf-8")
    json.dump(rows, open(OUT / f"{stem}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n".join(L))


def compare(dev: list[dict], hold: list[dict]) -> None:
    """개발용 13쌍(파서를 만들며 버그를 고친 문서) vs 홀드아웃 8쌍(파서를 다 만든 뒤 처음 돌린 문서)을 나란히."""
    d, h = [r for r in dev if r["status"] == "포함"], [r for r in hold if r["status"] == "포함"]
    f = lambda v: "-" if v is None else f"{v:.3f}"
    pooled = lambda rs: sum(r["num_recall"] * r["num_tokens"] for r in rs) / sum(r["num_tokens"] for r in rs)
    low = lambda rs, k: min(r[k] for r in rs if r[k] is not None)
    L = ["# HWP 파서: 개발용 13쌍 / 홀드아웃 8쌍", "",
         "개발용 = 파서를 만들며 결과를 보고 버그를 고친 문서. 홀드아웃 = 파서를 다 만든 뒤 처음으로 돌린 문서(파서 코드는 이 측정 중 한 줄도 바꾸지 않음).", "",
         "| 지표 | 개발용 13쌍 | 홀드아웃 8쌍 |", "|---|---|---|",
         f"| 글자 일치율 (평균 / 최저) | {f(mean(d, 'char_sim'))} / {f(low(d, 'char_sim'))} | {f(mean(h, 'char_sim'))} / {f(low(h, 'char_sim'))} |",
         f"| 숫자 재현율 (평균 / 토큰 합산 / 최저) | {f(mean(d, 'num_recall'))} / {f(pooled(d))} / {f(low(d, 'num_recall'))} | {f(mean(h, 'num_recall'))} / {f(pooled(h))} / {f(low(h, 'num_recall'))} |",
         f"| 숫자 토큰 수 | {sum(r['num_tokens'] for r in d):,} | {sum(r['num_tokens'] for r in h):,} |",
         f"| 표 셀 글자 재현율 (평균 / 최저) | {f(mean(d, 'cell_char_recall'))} / {f(low(d, 'cell_char_recall'))} | {f(mean(h, 'cell_char_recall'))} / {f(low(h, 'cell_char_recall'))} |",
         f"| 표 셀 완전일치율 (평균 / 최저) | {f(mean(d, 'cell_exact'))} / {f(low(d, 'cell_exact'))} | {f(mean(h, 'cell_exact'))} / {f(low(h, 'cell_exact'))} |",
         f"| 표 셀 수 | {sum(r['cells'] for r in d):,} | {sum(r['cells'] for r in h):,} |",
         f"| 표 개수가 같은 문서 | {sum(r['tables_hwpx'] == r['tables_hwp'] for r in d)}/{len(d)} | {sum(r['tables_hwpx'] == r['tables_hwp'] for r in h)}/{len(h)} |",
         f"| 표 크기까지 모두 같은 문서 | {sum(r['shape_match'] == r['tables_hwpx'] for r in d)}/{len(d)} | {sum(r['shape_match'] == r['tables_hwpx'] for r in h)}/{len(h)} |"]
    (OUT / "hwp_bench_compare.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--holdout" in sys.argv:
        hold = run(HOLDOUT)
        save(hold, "hwp_holdout", "HWP 파서 홀드아웃 검증 (새 8쌍, 파서 수정 없이 측정)", HOLDOUT_NOTES)
        compare(json.loads((OUT / "hwp_bench.json").read_text(encoding="utf-8")), hold)
    else:
        save(run())
