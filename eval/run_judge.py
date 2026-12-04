"""4단계: 시험지(questions.xlsx) 20문항 → 에이전트 답변(AGENT_MODEL) → Judge 채점(JUDGE_MODEL) → 비교표.

  python -m eval.run_judge --version v1            # 예상 호출 수만 출력 (실행 안 함)
  python -m eval.run_judge --version v1 --yes      # 실제 실행 → eval/outputs/judge_v1.json
  python -m eval.run_judge --compare               # judge_v1.json + judge_v2.json → judge_v1_v2.xlsx
구조는 reference/03 노트북과 같다: 같은 시험지 → 같은 Judge → 프롬프트만 바꿔 V1/V2 비교 → 문항별 하락 확인.
"""
import argparse
import json
import sys
from pathlib import Path

import openpyxl

from .format_check import check_format
from .judge import CRITERIA, JUDGE_PROMPT, average, find_drops, parse_scores, total
from .run_eval import load_questions

OUT = Path("eval/outputs")


def expected_calls(n: int) -> dict:
    """질의당 에이전트: 근거 부족이면 0~1회, 보통 2회(초안+문장 판정), 재작성하면 4회까지. Judge: 1회(JSON이 깨지면 재시도 1회)."""
    return {"agent_typical": 2 * n, "agent_max": 4 * n, "judge_typical": n, "judge_max": 2 * n,
            "total_typical": 3 * n, "total_max": 6 * n}


def _evidence_text(rec_hits: list[dict]) -> str:
    return "\n\n".join(f"[근거{n}] ({h['source_file']} · {h['section']})\n{h['text']}" for n, h in enumerate(rec_hits, 1))


MAX_CONSECUTIVE_ERRORS = 3


def _load_partial(path: Path) -> dict[int, dict]:
    """문항마다 한 줄씩 덧붙여 저장한 파일을 읽는다. 같은 id가 여러 줄이면 마지막이 최신."""
    if not path.exists():
        return {}
    return {r["id"]: r for r in map(json.loads, path.read_text(encoding="utf-8").splitlines() if path.exists() else []) if r}


def _append(path: Path, rec: dict) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _answer(g, version: str, q: dict) -> dict:
    from src.graph import ask, resume
    tid = f"{version}-{q['id']}"
    out = ask(g, q["question"], tid)
    route = "자동 검증 통과"
    if "interrupt" in out:      # 평가에서는 사람이 없으므로 승인으로 이어 가되, 어느 경로였는지 기록한다
        route = f"사람 검토 요청({out['interrupt']['reason']})"
        out = resume(g, tid, "approve", "")
    return {"id": q["id"], "type": q["type"], "question": q["question"], "gold_points": q["gold_points"],
            "route": route, "status": out["result"]["status"], "answer": out["result"]["text"],
            "verify_issues": out.get("issues", []),           # 마지막 검증에서 남은 문제 (비어 있으면 통과)
            "agent_calls": out["llm_calls"], "judge_calls": 0,
            "hits": [{k: h[k] for k in ("chunk_id", "source_file", "section", "text")} for h in out["hits"]]}


def _judge(llm, rec: dict) -> None:
    from src.graph import _text
    prompt = JUDGE_PROMPT.format(question=rec["question"], gold_points=rec["gold_points"], evidence=_evidence_text(rec["hits"]),
                                 answer=rec["answer"])
    for attempt in range(2):          # JSON이 깨졌을 때만 한 번 더. 그래도 못 읽으면 점수를 지어내지 않고 실패시킨다
        rec["judge_calls"] += 1
        try:
            rec["scores"] = parse_scores(_text(llm.invoke(prompt)))
            break
        except (ValueError, json.JSONDecodeError) as e:
            if attempt == 1:
                raise RuntimeError(f"Q{rec['id']} 채점 응답을 읽지 못함: {e}") from e
    rec["answer_chars"] = len(rec["answer"])


def run(version: str, yes: bool) -> None:
    from src.graph import build_graph
    from src.llm import make_llm
    qs = load_questions()
    e = expected_calls(len(qs))
    print(f"[프롬프트 {version}] 문항 {len(qs)}개 / 예상 LLM 호출: 에이전트 보통 {e['agent_typical']}회(최대 {e['agent_max']}) "
          f"+ Judge 보통 {e['judge_typical']}회(최대 {e['judge_max']}) = 보통 {e['total_typical']}회, 최대 {e['total_max']}회")
    if not yes:
        print("--yes 를 붙여야 실행합니다.")
        return
    OUT.mkdir(parents=True, exist_ok=True)
    part = OUT / f"judge_{version}.partial.jsonl"
    done = _load_partial(part)
    g, llm, errors = build_graph(prompt=version), make_llm("judge"), 0
    for q in qs:
        rec = done.get(q["id"])
        if rec and "scores" in rec:
            print(f"  Q{q['id']:>2} 이미 끝남 → 건너뜀", flush=True)
            continue
        try:
            if not rec:                    # 답변이 아직 없을 때만 에이전트 호출. 있으면(채점만 실패했던 경우) 채점만 다시
                rec = _answer(g, version, q)
                _append(part, rec)         # 답변 단계 저장: 채점에서 멈춰도 에이전트를 다시 부르지 않는다
            _judge(llm, rec)
            rec["code_format"] = check_format(rec["answer"])   # 코드가 만드는 양식 부분은 O/X로만 기록
            _append(part, rec)
            errors = 0
            print(f"  Q{q['id']:>2} [{rec['route']}] 에이전트 {rec['agent_calls']}회 + Judge {rec['judge_calls']}회 | "
                  + " ".join(f"{k}={rec['scores'][k]['score']}" for k in CRITERIA), flush=True)
        except Exception as ex:           # API 오류·응답 오류. 연속 3번이면 멈추고 알린다 (끝난 문항은 이미 저장됨)
            errors += 1
            print(f"  Q{q['id']:>2} 오류 {errors}/{MAX_CONSECUTIVE_ERRORS}: {type(ex).__name__}: {str(ex)[:200]}", flush=True)
            if errors >= MAX_CONSECUTIVE_ERRORS:
                print("연속 오류 3회 → 중단합니다. 같은 명령을 다시 실행하면 끝난 문항은 건너뜁니다.")
                sys.exit(1)
    recs = [done_ for done_ in _load_partial(part).values() if "scores" in done_]
    recs.sort(key=lambda r: r["id"])
    (OUT / f"judge_{version}.json").write_text(json.dumps(
        {"version": version, "agent_calls": sum(r["agent_calls"] for r in recs),
         "judge_calls": sum(r["judge_calls"] for r in recs), "records": recs}, ensure_ascii=False, indent=1), encoding="utf-8")
    avg = average([{k: r["scores"][k]["score"] for k in CRITERIA} for r in recs])
    print(f"\n실제 호출: 에이전트 {sum(r['agent_calls'] for r in recs)}회 + Judge {sum(r['judge_calls'] for r in recs)}회")
    print(" / ".join(f"{CRITERIA[k]} {avg[k]:.2f}" for k in CRITERIA), f"/ 전체 {avg['total']:.2f}")


# 비교에서 제외하는 문항과 이유 (원인이 프롬프트가 아니라 설정이라 V1/V2 비교가 의미 없음)
EXCLUDE = {16: "출력 잘림(max_tokens) — 비교 제외"}


def compare() -> None:
    """V1(J2로 재채점한 것)과 V2를 같은 Judge로 비교. Q16 등 EXCLUDE 문항은 평균·하락 목록에서 빼고 따로 표시한다."""
    load = lambda f: {r["id"]: r for r in json.loads((OUT / f).read_text(encoding="utf-8"))["records"]}
    v1, v2 = load("judge_v1_j2.json"), load("judge_v2.json")
    sc = lambda recs: {i: {k: r["scores"][k]["score"] for k in CRITERIA} for i, r in recs.items()}
    s1, s2 = sc(v1), sc(v2)
    keep = [i for i in sorted(v1) if i not in EXCLUDE]
    a1, a2 = average([s1[i] for i in keep]), average([s2[i] for i in keep])
    f1, f2 = average(list(s1.values())), average(list(s2.values()))
    wb = openpyxl.Workbook()
    ws = wb.active; ws.title = "기준별 평균"
    ws.append([f"V1(Judge J2로 재채점) vs V2, 같은 Judge. 평균은 {len(keep)}문항 (제외: " + ", ".join(f"Q{i} {w}" for i, w in EXCLUDE.items()) + ")"])
    ws.append(["기준", "V1", "V2", "변화", "참고: 20문항 전체 V1", "참고: 20문항 전체 V2"])
    for k in [*CRITERIA, "total"]:
        ws.append([CRITERIA.get(k, "전체 평균"), round(a1[k], 3), round(a2[k], 3), round(a2[k] - a1[k], 3), round(f1[k], 3), round(f2[k], 3)])
    ws.append(["※ Judge 자체 변동이 ±1점(칸 기준) 정도 있으므로 평균 차이가 작으면 결론을 내리지 않는다 (DECISIONS.md)"])
    ws.append([])
    ws.append(["경로(문항 수, 20문항 전체)", "V1", "V2"])
    for route in sorted({r["route"] for r in [*v1.values(), *v2.values()]}):
        ws.append([route, sum(r["route"] == route for r in v1.values()), sum(r["route"] == route for r in v2.values())])
    ws.append(["평균 답변 길이(글자)", round(sum(r["answer_chars"] for r in v1.values()) / len(v1)),
               round(sum(r["answer_chars"] for r in v2.values()) / len(v2))])
    ws.append(["코드 검사 통과(틀·[근거n]·근거목록 모두)", sum(all(r["code_format"].values()) for r in v1.values()),
               sum(all(r["code_format"].values()) for r in v2.values())])
    ws2 = wb.create_sheet("점수 하락 문항")
    ws2.append(["id", "유형", "질문", "하락한 기준 (V1→V2)", "전체 V1", "전체 V2", "V2 Judge 근거(하락 기준)"])
    for d in find_drops({i: s1[i] for i in keep}, {i: s2[i] for i in keep}):
        ws2.append([d["id"], v2[d["id"]]["type"], v2[d["id"]]["question"],
                    ", ".join(f"{CRITERIA[k]} {a}→{b}" for k, (a, b) in d["drops"].items()),
                    round(d["total_v1"], 2), round(d["total_v2"], 2),
                    " / ".join(v2[d["id"]]["scores"][k]["reason"] for k in d["drops"])])
    ws3 = wb.create_sheet("문항별")
    ws3.append(["id", "유형", "질문", "비고", *[f"V1 {CRITERIA[k]}" for k in CRITERIA], "V1 전체", *[f"V2 {CRITERIA[k]}" for k in CRITERIA], "V2 전체",
                "V1 경로", "V2 경로", "V1 답변", "V2 답변", "V1 Judge 근거", "V2 Judge 근거"])
    for i in sorted(v1):
        j = lambda r: "\n".join(f"{CRITERIA[k]}: {r['scores'][k]['reason']}" for k in CRITERIA)
        ws3.append([i, v1[i]["type"], v1[i]["question"], EXCLUDE.get(i, ""), *[s1[i][k] for k in CRITERIA], round(total(s1[i]), 2),
                    *[s2[i][k] for k in CRITERIA], round(total(s2[i]), 2), v1[i]["route"], v2[i]["route"],
                    v1[i]["answer"], v2[i]["answer"], j(v1[i]), j(v2[i])])
    ws4 = wb.create_sheet("±1점 초과 변화")
    ws4.append(["Judge 자체 변동이 ±1점이므로, 한 칸(문항×기준)의 점수가 2점 이상 달라진 것만 모았다 (제외 문항 빼고)"])
    ws4.append(["id", "기준", "V1", "V2", "변화", "V2 Judge 근거"])
    for i in keep:
        for k in CRITERIA:
            if abs(s2[i][k] - s1[i][k]) >= 2:
                ws4.append([i, CRITERIA[k], s1[i][k], s2[i][k], s2[i][k] - s1[i][k], v2[i]["scores"][k]["reason"]])
    wb.save(OUT / "judge_v1_v2.xlsx")
    print("저장:", OUT / "judge_v1_v2.xlsx", "| 하락 문항", len(find_drops({i: s1[i] for i in keep}, {i: s2[i] for i in keep})), "개")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--version")
    ap.add_argument("--yes", action="store_true", help="없으면 예상 호출 수만 출력하고 실행하지 않음")
    ap.add_argument("--compare", action="store_true")
    a = ap.parse_args()
    compare() if a.compare else run(a.version, a.yes)
