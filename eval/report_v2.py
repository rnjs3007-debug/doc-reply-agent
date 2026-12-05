"""B단계 결과를 한 표로 모은다 (LLM 호출 0회, 저장된 결과 파일만 읽음).

  python -m eval.report_v2 → eval/outputs/report_v2.md

읽는 파일: retrieval_recall_v2.json, judge_v2_limit8k.json(13개 문서·20문항 V2), judge_v2_31docs.json(31개 문서·40문항 V2),
          out_of_scope.json(13개 문서·4문항), out_of_scope_v2.json(31개 문서·8문항),
          judge_v2_31docs_k8.json·judge_v2_31docs_research.json(복합 16문항, 있을 때만)
"""
import json
import sys
from pathlib import Path

from .judge import CRITERIA, average
from .run_eval import load_questions, parse_gold, recall_at_k

OUT = Path("eval/outputs")


def _load(name: str) -> dict:
    p = OUT / name
    return {r["id"]: r for r in json.loads(p.read_text(encoding="utf-8"))["records"]} if p.exists() else {}


def _avg(recs: dict, ids) -> dict | None:
    ids = [i for i in ids if i in recs]
    return average([{k: recs[i]["scores"][k]["score"] for k in CRITERIA} for i in ids]) if ids else None


def _row(label: str, recs: dict, ids) -> str:
    ids = [i for i in ids if i in recs]
    if not ids:
        return ""
    a = _avg(recs, ids)
    n = len(ids)
    human = sum(recs[i]["route"].startswith("사람") for i in ids)
    fmt = sum(not all(recs[i]["code_format"].values()) for i in ids)
    sf = sum(recs[i].get("struct_fails", 0) for i in ids)
    calls = sum(recs[i]["agent_calls"] for i in ids)
    return (f"| {label} | {n} | " + " | ".join(f"{a[k]:.2f}" for k in [*CRITERIA, "total"]) +
            f" | {sf} | {fmt} | {human} | {calls} |")


def judge_table(old: dict, new: dict) -> list[str]:
    head = "| 구분 | 문항 | " + " | ".join(CRITERIA.values()) + " | 전체 평균 | 구조화 출력 실패 | 코드 양식검사 미통과 | 사람 검토 | 에이전트 호출 |"
    lines = [head, "|" + "---|" * (len(CRITERIA) + 7)]
    ids_old = [i for i in new if i <= 20]
    ids_new = [i for i in new if i > 20]
    for label, recs, ids in [("1차: 13개 문서·기존 20문항(V2)", old, list(old)), ("2차: 31개 문서·기존 20문항", new, ids_old),
                              ("2차: 31개 문서·새 20문항", new, ids_new), ("2차: 31개 문서·전체 40문항", new, list(new))]:
        r = _row(label, recs, ids)
        if r:
            lines.append(r)
    return lines


def oos_table(path: str, title: str) -> list[str]:
    p = OUT / path
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    lines = [f"**{title}** (질문 {len(d['results'])}개, 호출 {d['llm_calls']}회)", "",
             "| 기준값 | 점수로 걸러짐 | 모델 판단으로 걸러짐 | 통과해 버림 | 정상 질문 통과율 |", "|---|---|---|---|---|"]
    lines += [f"| {t['threshold']:.2f} | {t['score']} | {t['model']} | {t['passed']} | {t['normal_pass']:.0%} |" for t in d["table"]]
    lines += ["", "| 질문 | 최고 점수 | 문턱 없이 돌린 결과 |", "|---|---|---|"]
    lines += [f"| {r['question']} | {r['max_score']:.3f} | {r['outcome']} |" for r in d["results"]]
    return lines


def three_way(qs: dict) -> list[str]:
    runs = {"단순 검색 k=5": _load("judge_v2_31docs.json"), "단순 검색 k=8": _load("judge_v2_31docs_k8.json"),
            "조사 에이전트(≤8)": _load("judge_v2_31docs_research.json")}
    comp = [i for i in qs if qs[i]["type"] == "복합"]
    lines = ["| 설정 | 복합 문항 | Recall(넘긴 근거 전체) | 정확성 | 관련성 | 양식 | 약속 | 전체 평균 | 에이전트 호출 | Judge 호출 | 사람 검토 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, recs in runs.items():
        ids = [i for i in comp if i in recs]
        if not ids:
            continue
        rc = sum(recall_at_k([h["chunk_id"] for h in recs[i]["hits"]], parse_gold(qs[i]["gold_chunk_ids"]), 8) for i in ids) / len(ids)
        a = _avg(recs, ids)
        lines.append(f"| {name} | {len(ids)} | {rc:.3f} | " + " | ".join(f"{a[k]:.2f}" for k in [*CRITERIA, "total"]) +
                     f" | {sum(recs[i]['agent_calls'] for i in ids)} | {sum(recs[i]['judge_calls'] for i in ids)} | {sum(recs[i]['route'].startswith('사람') for i in ids)} |")
    return lines


def per_question(old: dict, new: dict, qs: dict, rec2: dict) -> list[str]:
    """문항별: 검색 Recall(2차)·Judge 전체 점수. 기존 20문항은 1차(13개 문서) 점수도 옆에."""
    from .judge import total
    lines = ["| Q | 유형 | Recall@5 (2차) | 정답 순위 | Judge 전체 (2차) | Judge 전체 (1차) | 경로(2차) |", "|---|---|---|---|---|---|---|"]
    for i in sorted(new):
        t2 = total({k: new[i]["scores"][k]["score"] for k in CRITERIA})
        t1 = total({k: old[i]["scores"][k]["score"] for k in CRITERIA}) if i in old else None
        r = rec2[i]
        lines.append(f"| {i} | {qs[i]['type']} | {r['recall']:.2f} | {r['gold_ranks']} | {t2:.2f} | {'-' if t1 is None else f'{t1:.2f}'} | {new[i]['route']} |")
    return lines


def main() -> None:
    qs = {q["id"]: q for q in load_questions()}
    rec = json.loads((OUT / "retrieval_recall_v2.json").read_text(encoding="utf-8"))
    r1, r2 = rec["1차 (13개 문서·기존 20문항)"], rec["2차 (31개 문서·40문항)"]
    rec2 = {r["id"]: r for r in r2["rows"]}
    old, new = _load("judge_v2_limit8k.json"), _load("judge_v2_31docs.json")
    L = ["# B단계 결과: 1차(13개 문서) vs 2차(31개 문서)", "", "## 검색 Recall@5", "",
         "| 묶음 | 1차 13개 문서·기존 20 | 2차 31개 문서·40문항 |", "|---|---|---|"]
    for g in ["전체", "단일", "복합", "기존 20", "새 20", "기존 20 단일", "기존 20 복합", "새 20 단일", "새 20 복합"]:
        a, b = r1["summary"].get(g), r2["summary"].get(g)
        f = lambda s: f"{s['recall']:.3f} (n={s['n']})" if s and s["n"] else "-"
        L.append(f"| {g} | {f(a)} | {f(b)} |")
    if new:
        L += ["", "## Judge (프롬프트 V2, 5점 만점)", ""] + judge_table(old, new)
        L += ["", "## 문항별", ""] + per_question(old, new, qs, rec2)
    L += ["", "## 범위 밖 질문", ""] + oos_table("out_of_scope.json", "1차: 13개 문서·4문항") + [""] + oos_table("out_of_scope_v2.json", "2차: 31개 문서·8문항")
    tw = three_way(qs)
    if len(tw) > 2:
        L += ["", "## 조사 에이전트 vs 단순 검색 (31개 문서·복합 질문)", ""] + tw
    (OUT / "report_v2.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
