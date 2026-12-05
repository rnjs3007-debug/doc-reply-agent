"""2차 검색 측정 (LLM 호출 0회): 13개 문서·기존 20문항(1차) vs 31개 문서·40문항(2차).

  python -m eval.run_recall_v2  → eval/outputs/retrieval_recall_v2.json

1차는 31개 문서로 만든 색인에서 01~13번 문서의 청크만 남겨 상위 5개를 본다. 같은 코사인 점수 순서에서 다른 문서를 빼는 것이라
13개 문서만 색인한 것과 같은 결과다 (기존 0.933과 같은지로 확인한다).
2차는 31개 문서 전체에서 상위 5개. 묶음: 전체/단일/복합 + 기존 20·새 20.
"""
import json
import sys

from .run_eval import load_questions, parse_gold, recall_at_k, summarize

N_ALL = 235          # 청크 수보다 크면 전체 순위를 얻는다 (정답의 순위를 보려는 것)


def groups(rows: list[dict]) -> dict:
    sel = {"전체": rows, "단일": [r for r in rows if r["type"] == "단일"], "복합": [r for r in rows if r["type"] == "복합"],
           "기존 20": [r for r in rows if r["id"] <= 20], "새 20": [r for r in rows if r["id"] > 20]}
    sel["기존 20 단일"] = [r for r in sel["기존 20"] if r["type"] == "단일"]
    sel["기존 20 복합"] = [r for r in sel["기존 20"] if r["type"] == "복합"]
    sel["새 20 단일"] = [r for r in sel["새 20"] if r["type"] == "단일"]
    sel["새 20 복합"] = [r for r in sel["새 20"] if r["type"] == "복합"]
    return {k: {"n": len(v), "recall": sum(r["recall"] for r in v) / len(v) if v else None,
                "all_found": sum(r["recall"] == 1 for r in v) / len(v) if v else None} for k, v in sel.items()}


def main() -> None:
    from src.retrieve import build_index, search
    n = build_index()
    print(f"색인 {n}청크, LLM 호출 0회")
    qs = load_questions()
    rows1, rows2 = [], []
    for q in qs:
        ranked = [h["chunk_id"] for h in search(q["question"], k=N_ALL)]
        gold = parse_gold(q["gold_chunk_ids"])
        rank_of = lambda g: min((ranked.index(c) + 1 for c in g if c in ranked), default=None)    # 칸마다 가장 앞선 정답의 순위
        r2 = ranked[:5]
        rows2.append({"id": q["id"], "type": q["type"], "recall": recall_at_k(r2, gold, 5), "gold": q["gold_chunk_ids"],
                      "got": r2, "gold_ranks": [rank_of(g) for g in gold]})
        if q["id"] <= 20:
            old = [c for c in ranked if int(c[:2]) <= 13]
            r1 = old[:5]
            rows1.append({"id": q["id"], "type": q["type"], "recall": recall_at_k(r1, gold, 5), "gold": q["gold_chunk_ids"], "got": r1,
                          "gold_ranks": [(lambda g: min((old.index(c) + 1 for c in g if c in old), default=None))(g) for g in gold]})
    out = {"1차 (13개 문서·기존 20문항)": {"summary": groups(rows1), "rows": rows1},
           "2차 (31개 문서·40문항)": {"summary": groups(rows2), "rows": rows2}}
    json.dump(out, open("eval/outputs/retrieval_recall_v2.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for name, v in out.items():
        print(f"\n[{name}]")
        for g, s in v["summary"].items():
            if s["n"]:
                print(f"  {g:<8} n={s['n']:>2} Recall@5={s['recall']:.3f} (정답 전부 찾은 문항 {s['all_found']:.0%})")
    print("\n2차에서 놓친 문항:")
    for r in rows2:
        if r["recall"] < 1:
            print(f"  Q{r['id']:>2} {r['type']} recall={r['recall']:.2f} 정답={r['gold']} 정답순위={r['gold_ranks']} 검색={r['got']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
