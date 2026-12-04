"""7단계 완료 기준: 조사 에이전트 적용 전/후 비교표 (복합 질문의 Recall@5와 Judge 점수).
  python -m eval.compare_research → eval/outputs/research_vs_baseline.md
전 = judge_v2_limit8k.json(새 한도, 프롬프트 V2, 검색 한 번), 후 = judge_v2_research.json(같은 프롬프트·Judge, 조사 에이전트).
Recall은 저장된 hits(초안에 실제로 넘어간 근거) 순서로 계산한다 → 전: 상위 5개, 후: 앞 5개와 전체(최대 8개) 두 가지."""
import json
import sys

from .judge import CRITERIA, average
from .run_eval import load_questions, parse_gold, recall_at_k
from .run_judge import OUT


def main() -> None:
    load = lambda f: {r["id"]: r for r in json.loads((OUT / f).read_text(encoding="utf-8"))["records"]}
    before, after = load("judge_v2_limit8k.json"), load("judge_v2_research.json")
    qs = {q["id"]: q for q in load_questions()}
    ids = lambda r, k: [h["chunk_id"] for h in r["hits"]][:k]
    rec = lambda r, q, k: recall_at_k(ids(r, k), parse_gold(q["gold_chunk_ids"]), k)
    groups = {"전체": list(qs), "복합": [i for i in qs if qs[i]["type"] == "복합"], "단일": [i for i in qs if qs[i]["type"] == "단일"]}
    sc = lambda recs, sel: average([{k: recs[i]["scores"][k]["score"] for k in CRITERIA} for i in sel])
    lines = ["# 7단계 — 조사 에이전트 적용 전/후", "",
             "전: 프롬프트 V2·새 한도·검색 한 번(상위 5). 후: 같은 설정 + 조사 에이전트(하위 질문 분해·보충 검색, 근거 최대 8개). Judge J2 동일.", "",
             "| 구분 | n | Recall@5 전 | Recall@5 후 | Recall(후, 근거 전체≤8) | 정확성 전→후 | 관련성 전→후 | 양식 전→후 | 약속 전→후 | 전체 평균 전→후 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, sel in groups.items():
        r5b = sum(rec(before[i], qs[i], 5) for i in sel) / len(sel)
        r5a = sum(rec(after[i], qs[i], 5) for i in sel) / len(sel)
        r8a = sum(rec(after[i], qs[i], 8) for i in sel) / len(sel)
        b, a = sc(before, sel), sc(after, sel)
        lines.append(f"| {name} | {len(sel)} | {r5b:.3f} | {r5a:.3f} | {r8a:.3f} | " + " | ".join(f"{b[k]:.2f}→{a[k]:.2f}" for k in [*CRITERIA, "total"]) + " |")
    lines += ["", "## 문항별 (Recall@5 전→후 / Recall 후 전체 / 전체 점수 전→후)", "", "| Q | 유형 | R@5 전 | R@5 후 | R 후(≤8) | 점수 전 | 점수 후 | 호출 전→후 | 조사 종료 사유 |", "|---|---|---|---|---|---|---|---|---|"]
    from .judge import total
    for i in sorted(qs):
        b, a = before[i], after[i]
        tb, ta = total({k: b["scores"][k]["score"] for k in CRITERIA}), total({k: a["scores"][k]["score"] for k in CRITERIA})
        lines.append(f"| {i} | {qs[i]['type']} | {rec(b, qs[i], 5):.2f} | {rec(a, qs[i], 5):.2f} | {rec(a, qs[i], 8):.2f} | {tb:.2f} | {ta:.2f} | "
                     f"{b['agent_calls']}→{a['agent_calls']} | {(a.get('research') or {}).get('stop', '-')} |")
    n = len(qs)
    lines += ["", f"에이전트 호출 합계: 전 {sum(r['agent_calls'] for r in before.values())} → 후 {sum(r['agent_calls'] for r in after.values())}"
              f" / 사람 검토: 전 {sum(r['route'].startswith('사람') for r in before.values())} → 후 {sum(r['route'].startswith('사람') for r in after.values())}"
              f" / 평균 검색 횟수(후) {sum((r['research'] or {}).get('searches', 0) for r in after.values()) / n:.1f}",
              "※ 같은 질의라도 모델 출력이 실행마다 달라 점수 변동(±1)이 있다. 평균 차이가 작으면 개선이라 단정하지 않는다."]
    (OUT / "research_vs_baseline.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


def three_way() -> None:
    """공정한 비교: 조사 에이전트는 근거를 최대 8개 넘기므로, '검색 한 번으로 8개를 넘기는' 기준선(k=8)과도 비교한다."""
    load = lambda f: {r["id"]: r for r in json.loads((OUT / f).read_text(encoding="utf-8"))["records"]}
    runs = {"검색 한 번 k=5": load("judge_v2_limit8k.json"), "검색 한 번 k=8": load("judge_v2_k8.json"), "조사 에이전트(≤8)": load("judge_v2_research.json")}
    qs = {q["id"]: q for q in load_questions()}
    groups = {"전체": list(qs), "복합": [i for i in qs if qs[i]["type"] == "복합"], "단일": [i for i in qs if qs[i]["type"] == "단일"]}
    lines = ["# 7단계 — 세 설정 비교 (프롬프트 V2·새 한도·Judge J2 동일)", "",
             "| 설정 | 구분 | Recall(넘긴 근거 전체) | 정확성 | 관련성 | 양식 | 약속 | 전체 평균 | 에이전트 호출 합계 | 사람 검토 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, recs in runs.items():
        for g, sel in groups.items():
            r = sum(recall_at_k([h["chunk_id"] for h in recs[i]["hits"]], parse_gold(qs[i]["gold_chunk_ids"]), 8) for i in sel) / len(sel)
            a = average([{k: recs[i]["scores"][k]["score"] for k in CRITERIA} for i in sel])
            lines.append(f"| {name} | {g} | {r:.3f} | " + " | ".join(f"{a[k]:.2f}" for k in [*CRITERIA, "total"]) + f" | {sum(recs[i]['agent_calls'] for i in sel)} | {sum(recs[i]['route'].startswith('사람') for i in sel)} |")
    lines += ["", "※ Recall은 초안에 실제로 넘어간 근거 전체(5개 또는 8개)로 계산. 근거가 많을수록 Recall이 유리하므로 k=8 기준선과 비교해야 공정하다."]
    (OUT / "research_three_way.md").write_text(chr(10).join(lines), encoding="utf-8")
    print(chr(10).join(lines))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
    print()
    three_way()
