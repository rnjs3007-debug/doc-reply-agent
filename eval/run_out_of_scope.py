"""[추가 평가 1] 근거 부족 기준(MIN_SCORE=0.5) 점검.

  python -m eval.run_out_of_scope              # 예상 호출 수만 출력
  python -m eval.run_out_of_scope --yes        # 실행 → eval/outputs/out_of_scope.json, out_of_scope.md

방법: 범위 밖 질문 4개를 점수 문턱 없이(문턱=0) 그래프에 한 번씩 흘려, 문턱이 없을 때 모델·검증이 스스로 걸러내는지 본다.
그 결과에 문턱값(0.4~0.6)을 얹어 '점수로 걸러짐 / 모델 판단으로 걸러짐 / 통과해 버림'을 계산한다 → LLM 호출을 문턱마다 다시 하지 않는다.
정상 질문(시험지 20개)의 통과율은 검색 점수만으로 계산한다 (LLM 호출 없음).
"""
import argparse
import json
import sys
from pathlib import Path

import openpyxl

from .run_eval import load_questions

OUT = Path("eval/outputs")
THRESHOLDS = [0.40, 0.45, 0.50, 0.55, 0.60]


def load_oos(path: str = "eval/questions_out_of_scope.xlsx") -> list[dict]:
    ws = openpyxl.load_workbook(path).active
    rows = [dict(zip([c.value for c in ws[1]], [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
    return [{"id": r["id"], "question": r["question"], "group": r["group"]} for r in rows if r["question"]]


def classify(max_score: float, model_outcome: str, threshold: float) -> str:
    """점수 문턱에서 먼저 걸리면 '점수', 아니면 문턱 없이 돌린 결과('모델 판단' 또는 '통과')를 따른다."""
    return "점수로 걸러짐" if max_score < threshold else model_outcome


def normal_pass_rate(max_scores: list[float], threshold: float) -> float:
    """정상 질문 중 점수 문턱에서 걸리지 않고 초안 단계로 간 비율 (문턱이 높을수록 정상 질문을 잘못 거를 위험)."""
    return sum(s >= threshold for s in max_scores) / len(max_scores)


def run(yes: bool, tag: str = "") -> None:
    oos = load_oos()
    print(f"범위 밖 질문 {len(oos)}개 / 예상 LLM 호출: 질문당 초안+판정 2회(재작성하면 4회) → 보통 {2*len(oos)}회, 최대 {4*len(oos)}회 (정상 질문 통과율은 검색만, 0회)")
    if not yes:
        print("--yes 를 붙여야 실행합니다.")
        return
    import src.graph as G
    from src.retrieve import search
    G.evidence_insufficient = lambda scores, *a, **k: False     # 문턱 없이: 모델·검증만으로 어떻게 되는지 보려는 것
    g = G.build_graph(prompt="v2")
    res, calls = [], 0
    for q in oos:
        top = search(q["question"], k=5)
        out = G.ask(g, q["question"], f"oos-{q['id']}")
        if "interrupt" in out:
            outcome, calls_q = "모델 판단으로 걸러짐", None
            out = G.resume(g, f"oos-{q['id']}", "approve", "")     # 평가라서 승인으로 이어 가되, 사람 검토로 갔다는 사실이 결과
        else:
            outcome = "통과해 버림"
        calls += out["llm_calls"]
        res.append({**q, "max_score": max(h["score"] for h in top), "scores": [round(h["score"], 3) for h in top],
                    "top_chunk": top[0]["chunk_id"], "outcome": outcome, "answer": out["result"]["text"],
                    "issues": out.get("issues", []), "llm_calls": out["llm_calls"]})
        print(f"  OOS{q['id']} [{q['group']}] 최고점수 {res[-1]['max_score']:.3f} → {outcome} (LLM {out['llm_calls']}회)", flush=True)
    normal = [max(h["score"] for h in search(q["question"], k=5)) for q in load_questions()]
    table = []
    for th in THRESHOLDS:
        cls = [classify(r["max_score"], r["outcome"], th) for r in res]
        table.append({"threshold": th, "score": cls.count("점수로 걸러짐"), "model": cls.count("모델 판단으로 걸러짐"),
                      "passed": cls.count("통과해 버림"), "normal_pass": normal_pass_rate(normal, th)})
    json.dump({"results": res, "normal_max_scores": normal, "table": table, "llm_calls": calls},
              open(OUT / f"out_of_scope{tag}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    lines = ["# 추가 평가 1 — 근거 부족 기준값 점검", "",
             f"범위 밖 질문 {len(res)}개, 실제 LLM 호출 {calls}회. 정상 질문 {len(normal)}개의 통과율은 검색 점수만으로 계산.", "",
             "| 질문 | 구분 | 최고 점수 | 문턱 없이 돌린 결과 |", "|---|---|---|---|"]
    lines += [f"| {r['question']} | {r['group']} | {r['max_score']:.3f} | {r['outcome']} |" for r in res]
    lines += ["", "| 기준값 | 점수로 걸러짐 | 모델 판단으로 걸러짐 | 통과해 버림 | 정상 질문 통과율 |", "|---|---|---|---|---|"]
    lines += [f"| {t['threshold']:.2f} | {t['score']} | {t['model']} | {t['passed']} | {t['normal_pass']:.0%} |" for t in table]
    lines += ["", f"정상 질문 최고 점수: 최소 {min(normal):.3f}, 평균 {sum(normal)/len(normal):.3f}"]
    (OUT / f"out_of_scope{tag}.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--tag", default="", help="결과 파일 이름 뒤에 붙임 (예: _v2). 기존 결과를 덮어쓰지 않기 위함")
    a = ap.parse_args()
    run(a.yes, a.tag)
