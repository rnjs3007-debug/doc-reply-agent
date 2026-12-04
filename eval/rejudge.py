"""4단계 보강: V1 답변은 그대로 두고 (재생성 안 함) 바뀐 Judge(J2)로 다시 채점 + Judge 일관성 점검 + 사람 채점표.

  python -m eval.rejudge            # 예상 호출 수만 출력
  python -m eval.rejudge --yes      # 실행
산출: judge_v1_j2.json(J2로 다시 채점한 V1) / judge_consistency.json / human_check.xlsx
"""
import argparse
import json
import sys
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from .format_check import check_format
from .judge import CRITERIA, JUDGE_PROMPT
from .run_judge import OUT, _append, _evidence_text, _judge, _load_partial

N_CONSISTENCY = 5


def pick_diverse(recs: list[dict], n: int) -> list[dict]:
    """전체 점수 순으로 줄 세워 고르게 n개 (가장 낮은 것 ~ 가장 높은 것)."""
    from .judge import total
    ranked = sorted(recs, key=lambda r: (total({k: r["scores"][k]["score"] for k in CRITERIA}), r["id"]))
    idx = [round(i * (len(ranked) - 1) / (n - 1)) for i in range(n)]
    return [ranked[i] for i in idx]


def human_sheet(recs: list[dict]) -> None:
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "채점표"
    cols = ["id", "질문", "필수 요점", "답변서", "근거 원문(검색된 5개)"]
    for k in CRITERIA:
        cols += [f"{CRITERIA[k]} 점수(1~5)", f"{CRITERIA[k]} 이유"]
    ws.append(cols)
    for r in recs:
        ws.append([r["id"], r["question"], r["gold_points"], r["answer"], _evidence_text(r["hits"]), *[None] * (2 * len(CRITERIA))])
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="D9E1F2")
    for col, w in zip("ABCDE", (5, 36, 30, 60, 70)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for row in ws.iter_rows(min_row=2, min_col=6):
        for c in row:
            c.fill = PatternFill("solid", fgColor="FFF2CC")
    g = wb.create_sheet("채점 기준")
    g.column_dimensions["A"].width = 130
    start = JUDGE_PROMPT.index("기준마다 먼저"); end = JUDGE_PROMPT.index("JSON만 출력")
    for line in ["※ Judge(AI 채점관)와 같은 기준표입니다. Judge 점수는 일부러 이 파일에 넣지 않았습니다 (먼저 보면 따라가게 됨).",
                 "※ 근거 정확성은 답변 속 사실·숫자가 '근거 원문'과 맞는지로 판단하세요.", "", *JUDGE_PROMPT[start:end].splitlines()]:
        g.append([line])
        g.cell(g.max_row, 1).alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(OUT / "human_check.xlsx")


def main(yes: bool) -> None:
    v1 = json.loads((OUT / "judge_v1.json").read_text(encoding="utf-8"))["records"]
    n = len(v1)
    print(f"예상 LLM 호출(JUDGE_MODEL만, 에이전트 호출 0회): V1 {n}개 J2 재채점 {n}회 + 일관성 {N_CONSISTENCY}개 재채점 {N_CONSISTENCY}회 "
          f"= {n + N_CONSISTENCY}회 (JSON 재시도 포함 최대 {2 * (n + N_CONSISTENCY)}회)")
    if not yes:
        return
    from src.llm import make_llm
    llm = make_llm("judge")
    part = OUT / "judge_v1_j2.partial.jsonl"
    done = _load_partial(part)
    errors = 0
    for r in v1:
        if r["id"] in done:
            continue
        rec = {k: v for k, v in r.items() if k not in ("scores", "judge_calls", "answer_chars")} | {"judge_calls": 0}
        try:
            _judge(llm, rec)
            rec["code_format"] = check_format(rec["answer"])
            _append(part, rec)
            done[rec["id"]] = rec
            errors = 0
            print(f"  J2 Q{rec['id']:>2} " + " ".join(f"{k}={rec['scores'][k]['score']}" for k in CRITERIA) + f" | 코드검사 {rec['code_format']}", flush=True)
        except Exception as ex:
            errors += 1
            print(f"  Q{r['id']} 오류 {errors}/3: {type(ex).__name__}: {str(ex)[:200]}", flush=True)
            if errors >= 3:
                sys.exit("연속 오류 3회 → 중단. 다시 실행하면 끝난 문항은 건너뜀")
    recs = sorted(done.values(), key=lambda r: r["id"])
    (OUT / "judge_v1_j2.json").write_text(json.dumps({"version": "v1", "judge": "J2", "records": recs}, ensure_ascii=False, indent=1), encoding="utf-8")

    picks = pick_diverse(recs, N_CONSISTENCY)
    again = []
    for r in picks:
        rec = {k: v for k, v in r.items() if k not in ("scores",)} | {"judge_calls": 0}
        _judge(llm, rec)
        again.append({"id": r["id"], "first": {k: r["scores"][k]["score"] for k in CRITERIA},
                      "second": {k: rec["scores"][k]["score"] for k in CRITERIA},
                      "first_reason": {k: r["scores"][k]["reason"] for k in CRITERIA},
                      "second_reason": {k: rec["scores"][k]["reason"] for k in CRITERIA}})
        print(f"  일관성 Q{r['id']:>2} 1차 {list(again[-1]['first'].values())} → 2차 {list(again[-1]['second'].values())}", flush=True)
    (OUT / "judge_consistency.json").write_text(json.dumps(again, ensure_ascii=False, indent=1), encoding="utf-8")
    human_sheet(picks)
    calls = sum(r["judge_calls"] for r in recs) + len(again)
    print(f"\nJudge 호출 약 {calls}회(재시도 포함 개수는 파일 기준). 저장: judge_v1_j2.json / judge_consistency.json / human_check.xlsx")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(); ap.add_argument("--yes", action="store_true")
    main(ap.parse_args().yes)
