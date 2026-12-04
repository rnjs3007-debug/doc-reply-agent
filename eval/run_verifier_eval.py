"""[추가 평가 2] 검증기 판정 정확도: 확정된 문장-근거 쌍 20개(eval/verifier_pairs.xlsx)로 검증기를 돌려 사람 라벨과 비교.

  python -m eval.run_verifier_eval         # 예상 호출 수만 출력
  python -m eval.run_verifier_eval --yes   # 실행 → eval/outputs/verifier_eval.json, verifier_eval.xlsx

검증기 = 그래프의 verify 노드와 같은 두 겹: ① 순수 파이썬(근거 번호·숫자 대조) ② 통과한 것만 LLM 의미 판정(JUDGE_V1, AGENT_MODEL).
호출 수: ①에서 걸린 쌍은 0회, 통과한 쌍만 1회 → 최대 20회.
"""
import argparse
import json
import sys
from pathlib import Path

import openpyxl

OUT = Path("eval/outputs")


def load_pairs(path: str = "eval/verifier_pairs.xlsx") -> list[dict]:
    ws = openpyxl.load_workbook(path).active
    rows = [dict(zip([c.value for c in ws[1]], [c.value for c in r])) for r in ws.iter_rows(min_row=2)]
    return [{"id": r["id"], "sentence": r["sentence"], "chunk": r["evidence_chunk_ids"], "evidence": r["evidence_text"],
             "label": r["확정 라벨 (사람)"], "kind": r["유형"]} for r in rows if r["sentence"]]


def tabulate(rows: list[dict]) -> dict:
    """label: '뒷받침함'|'뒷받침 안 함', verdict: '통과'|'거름'.
    놓침 = 뒷받침 안 하는데 통과 (위험한 쪽), 과잉 거름 = 뒷받침하는데 거름."""
    ok = [r for r in rows if (r["label"] == "뒷받침함") == (r["verdict"] == "통과")]
    miss = [r for r in rows if r["label"] == "뒷받침 안 함" and r["verdict"] == "통과"]
    over = [r for r in rows if r["label"] == "뒷받침함" and r["verdict"] == "거름"]
    return {"n": len(rows), "correct": len(ok), "accuracy": len(ok) / len(rows) if rows else 0.0, "miss": miss, "over_reject": over}


def verify_pair(llm, sentence: str, evidence: str) -> dict:
    from src import prompts
    from src.graph import _text, parse_json
    from src.verify import check_sentence
    s = f"{sentence} [근거1]"
    issues = check_sentence(0, s, {1: evidence})
    if issues:
        return {"verdict": "거름", "layer": "코드(숫자·번호)", "detail": "; ".join(i.detail for i in issues), "llm_calls": 0}
    prompt = prompts.JUDGE_V1.format(notice=prompts.DATA_NOTICE, sentences=f"0. {s}", evidence=f"[근거1] (문서)\n{evidence}")
    try:
        r = parse_json(_text(llm.invoke(prompt)))["results"][0]
    except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError):
        return {"verdict": "거름", "layer": "LLM(판정 못 읽음)", "detail": "판정 결과 없음", "llm_calls": 1}   # 그래프와 같이 못 읽으면 통과시키지 않는다
    return {"verdict": "통과" if r.get("supported") else "거름", "layer": "LLM(의미)", "detail": r.get("reason", ""), "llm_calls": 1}


def run(yes: bool) -> None:
    pairs = load_pairs()
    print(f"쌍 {len(pairs)}개 / 예상 LLM 호출: 코드 검사를 통과한 쌍만 1회 → 최대 {len(pairs)}회")
    if not yes:
        print("--yes 를 붙여야 실행합니다.")
        return
    from src.llm import make_llm
    llm, rows = make_llm("agent"), []
    for p in pairs:
        rows.append({**p, **verify_pair(llm, p["sentence"], p["evidence"])})
        r = rows[-1]
        print(f"  #{p['id']:>2} 라벨={p['label']} → {r['verdict']} ({r['layer']})", flush=True)
    t = tabulate(rows)
    json.dump({"table": {k: (v if not isinstance(v, list) else [x["id"] for x in v]) for k, v in t.items()}, "rows": rows,
               "llm_calls": sum(r["llm_calls"] for r in rows)}, open(OUT / "verifier_eval.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "쌍별"
    ws.append(["id", "유형", "문장", "사람 라벨", "검증기", "판정 층", "근거", "맞음"])
    for r in rows:
        ws.append([r["id"], r["kind"], r["sentence"], r["label"], r["verdict"], r["layer"], r["detail"],
                   "O" if (r["label"] == "뒷받침함") == (r["verdict"] == "통과") else "X"])
    ws2 = wb.create_sheet("요약")
    ws2.append(["정확도", f"{t['correct']}/{t['n']} = {t['accuracy']:.0%}"])
    ws2.append(["놓친 것 (뒷받침 안 하는데 통과)", len(t["miss"]), ", ".join(f"#{r['id']}" for r in t["miss"])])
    ws2.append(["과하게 거른 것 (뒷받침하는데 거름)", len(t["over_reject"]), ", ".join(f"#{r['id']}" for r in t["over_reject"])])
    for layer in ("코드(숫자·번호)", "LLM(의미)"):
        ws2.append([f"{layer}에서 거른 쌍", sum(r["layer"] == layer and r["verdict"] == "거름" for r in rows)])
    wb.save(OUT / "verifier_eval.xlsx")
    print(f"\n정확도 {t['correct']}/{t['n']} = {t['accuracy']:.0%} | 놓침 {len(t['miss'])} | 과잉 거름 {len(t['over_reject'])} | 실제 LLM {sum(r['llm_calls'] for r in rows)}회")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(); ap.add_argument("--yes", action="store_true")
    run(ap.parse_args().yes)
