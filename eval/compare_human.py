"""사람 채점(human_check.xlsx)과 Judge(J2) 점수 비교. python -m eval.compare_human → eval/outputs/human_vs_judge.md
점수 칸이 비어 있으면 비교하지 않고 그 사실을 알린다 (없는 점수를 지어내지 않음)."""
import json
import sys

import openpyxl

from .judge import CRITERIA
from .run_judge import OUT


def classify(human: int, judge: int) -> str:
    d = abs(human - judge)
    return "일치" if d == 0 else "1점 차이" if d == 1 else "2점 이상 차이"


def compare(rows: list[dict]) -> dict:
    """rows: {id, criterion, human, judge, human_reason, judge_reason} → 칸 수 집계 + 2점 이상 차이 목록 + 기준별 일치 수"""
    cnt = {"일치": 0, "1점 차이": 0, "2점 이상 차이": 0}
    big, by = [], {k: {"일치": 0, "1점 차이": 0, "2점 이상 차이": 0} for k in CRITERIA}
    for r in rows:
        c = classify(r["human"], r["judge"])
        cnt[c] += 1
        by[r["criterion"]][c] += 1
        if c == "2점 이상 차이":
            big.append(r)
    return {"count": cnt, "big": big, "by_criterion": by, "n": len(rows)}


def load_rows() -> tuple[list[dict], list[int]]:
    ws = openpyxl.load_workbook(OUT / "human_check.xlsx")["채점표"]
    judge = {r["id"]: r for r in json.loads((OUT / "judge_v1_j2.json").read_text(encoding="utf-8"))["records"]}
    rows, missing = [], []
    for r in ws.iter_rows(min_row=2, values_only=True):
        qid = r[0]
        for i, k in enumerate(CRITERIA):
            h = r[5 + 2 * i]
            if h is None or str(h).strip() == "":
                missing.append((qid, k))
                continue
            rows.append({"id": qid, "criterion": k, "human": int(h), "human_reason": r[6 + 2 * i] or "",
                         "judge": judge[qid]["scores"][k]["score"], "judge_reason": judge[qid]["scores"][k]["reason"]})
    return rows, missing


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    rows, missing = load_rows()
    if missing:
        print(f"사람 점수 칸이 비어 있음: {len(missing)}칸 (채점표 20칸 중). 비교하지 않음.")
        sys.exit(1)
    res = compare(rows)
    out = ["# 사람 vs Judge(J2) — V1 답변 5개 × 4기준 = 20칸", "",
           f"일치 {res['count']['일치']} / 1점 차이 {res['count']['1점 차이']} / 2점 이상 차이 {res['count']['2점 이상 차이']}", "",
           "| 기준 | 일치 | 1점 차이 | 2점 이상 |", "|---|---|---|---|",
           *[f"| {CRITERIA[k]} | {v['일치']} | {v['1점 차이']} | {v['2점 이상 차이']} |" for k, v in res["by_criterion"].items()], "",
           "## 문항별 점수", "", "| Q | 기준 | 사람 | Judge | 차이 |", "|---|---|---|---|---|",
           *[f"| {r['id']} | {CRITERIA[r['criterion']]} | {r['human']} | {r['judge']} | {classify(r['human'], r['judge'])} |" for r in rows], ""]
    if res["big"]:
        out += ["## 2점 이상 차이 — 이유 나란히", ""]
        for r in res["big"]:
            out += [f"### Q{r['id']} {CRITERIA[r['criterion']]} (사람 {r['human']} / Judge {r['judge']})",
                    f"- 사람: {r['human_reason']}", f"- Judge: {r['judge_reason']}", ""]
    (OUT / "human_vs_judge.md").write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))
