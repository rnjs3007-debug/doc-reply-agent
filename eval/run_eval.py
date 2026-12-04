"""평가 실행. 지금은 --retrieval(검색 Recall@5)만 있다. LLM 호출 없음 (호출 수 0)."""
import argparse
import json
import sys

import openpyxl

QUESTIONS = "eval/questions.xlsx"


def parse_gold(cell, primary_only: bool = False) -> list[list[str]]:
    """'a;b|c;d' → [['a'], ['b','c'], ['d']].
    ';' = 모두 찾아야 하는 근거(각각이 한 칸), '|' = 그중 하나만 찾으면 되는 대체 근거(같은 칸 안).
    primary_only=True면 칸마다 첫 번째 청크만 인정 (채점 수정 '전' 방식을 재현하기 위함)."""
    groups = [[x.strip() for x in g.split("|") if x.strip()] for g in str(cell or "").split(";")]
    groups = [g for g in groups if g]
    return [g[:1] for g in groups] if primary_only else groups


def recall_at_k(retrieved: list[str], gold: list, k: int = 5) -> float:
    """정답 칸 중 상위 k개 안에 들어온 칸의 비율. 칸 안에 대체 근거가 여럿이면 하나만 와도 그 칸은 맞음.
    복합 질문은 칸이 여럿이라 하위 근거가 다 와야 1.0이 된다. (gold 원소가 문자열이면 대체 없는 한 칸으로 본다)"""
    if not gold:
        raise ValueError("gold가 비어 있음")
    top = set(retrieved[:k])
    groups = [[g] if isinstance(g, str) else g for g in gold]
    return sum(bool(top & set(g)) for g in groups) / len(groups)


def summarize(rows: list[dict]) -> dict:
    """rows: {type, recall}. 전체/단일/복합 평균 Recall과 '정답 전부 찾음' 비율."""
    out = {}
    for name, sel in [("전체", rows), ("단일", [r for r in rows if r["type"] == "단일"]),
                      ("복합", [r for r in rows if r["type"] == "복합"])]:
        out[name] = {"n": len(sel),
                     "recall": sum(r["recall"] for r in sel) / len(sel) if sel else None,
                     "all_found": sum(r["recall"] == 1.0 for r in sel) / len(sel) if sel else None}
    return out


def load_questions(path: str = QUESTIONS) -> list[dict]:
    ws = openpyxl.load_workbook(path)["questions"]
    keys = [c.value for c in ws[1]]
    rows = [dict(zip(keys, [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
    return [r for r in rows if r["question"] and r["gold_chunk_ids"]]


def run_retrieval(k: int, with_section: bool) -> None:
    from src.retrieve import build_index, search
    n = build_index(with_section=with_section)
    print(f"색인 {n}청크 (section 포함={with_section}), LLM 호출 0회")
    qs = load_questions()
    hits = {q["id"]: [h["chunk_id"] for h in search(q["question"], k=k)] for q in qs}   # 검색은 한 번만, 채점만 두 방식
    results = {}
    for label, primary in [("수정 전(칸마다 첫 청크만 인정)", True), ("수정 후(| 대체 근거 인정)", False)]:
        rows = [{"id": q["id"], "type": q["type"], "recall": recall_at_k(hits[q["id"]], parse_gold(q["gold_chunk_ids"], primary), k),
                 "gold": q["gold_chunk_ids"], "got": hits[q["id"]]} for q in qs]
        results[label] = rows
        print(f"\n[{label}] Recall@{k}")
        for name, s in summarize(rows).items():
            print(f"  {name}: {s['recall']:.3f} (정답 전부 찾은 문항 {s['all_found']:.0%}, n={s['n']})")
    print("\n수정 후 놓친 문항:")
    for r in results["수정 후(| 대체 근거 인정)"]:
        if r["recall"] < 1:
            print(f"  Q{r['id']:>2} {r['type']} recall={r['recall']:.2f} 정답={r['gold']} 검색={r['got']}")
    json.dump({k_: {"summary": summarize(v), "rows": v} for k_, v in results.items()},
              open("eval/outputs/retrieval_recall.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieval", action="store_true")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--with-section", action="store_true", help="임베딩 글 앞에 section을 붙임")
    a = ap.parse_args()
    if not a.retrieval:
        ap.error("지금은 --retrieval만 지원")
    run_retrieval(a.k, a.with_section)
