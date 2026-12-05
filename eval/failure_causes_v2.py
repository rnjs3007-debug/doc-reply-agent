"""B단계에서 '안 좋았던' 문항의 원인 분류 (LLM 호출 0회). 분류는 로그(검색 상위 5개·검증 문제·Judge 근거)를 읽고 사람이 붙인 것이고,
이 스크립트는 그 분류에 저장된 수치(Recall, 정답 순위, 점수, 경로)를 붙여 표로 만든다.

  python -m eval.failure_causes_v2 → eval/outputs/failure_causes_v2.md

대상: 2차(31개 문서·40문항)에서 ① 검색이 정답을 놓쳤거나 ② 사람 검토로 갔거나 ③ Judge 전체 점수 4.0 미만이거나
      ④ 기존 20문항 중 1차보다 0.75점 이상 떨어진 문항.
분류 (한 문항에 하나, 가장 큰 원인):
  연도 혼동   = 연도만 다른 문서(10번 2027년 vs 14번 2026년 예산)가 상위 5개에 섞여 정답 청크를 밀어냄
  기관 혼동   = 같은 행사를 다룬 다른 기관 보도자료(19·20번 등)가 정답 청크를 밀어내거나, 다른 기관 수치를 답에 씀
  검색 실패   = 위 혼동이 아닌데 정답 청크가 상위 5개 밖 (같은 문서 안 청크끼리의 순위 경쟁 포함)
  작성 실패   = 검색은 맞았는데 답변이 숫자·연도를 인용 청크에 없는 곳에서 가져와 검증이 문장을 '확인 필요'로 내림
"""
import json
import sys

from .judge import CRITERIA, total
from .run_eval import load_questions
from .run_judge import OUT

CAUSES = {
    5: ("기관 혼동", "상위 5개가 20번(화학물질안전원)·19번(소방청) 등 같은 챌린지의 다른 기관 보도자료. 총 23점·1,720만 원 청크(06_0004·08_0006)는 10위"),
    9: ("기관 혼동", "상위 5개에 20_0006·20_0007·06_0001 등 같은 행사 문서가 먼저 옴. 정답 청크(08_0006)는 11위 → 답은 '킨텍스'까지만, 제1전시장 204호 누락"),
    14: ("기관 혼동", "'시상 규모' 칸 정답(06_0004·08_0006)이 12위. 답변이 소방청 입상 5개 팀을 대회 전체 시상 규모처럼 씀(Judge 근거). 구조화 출력 실패 1건 있었음"),
    15: ("연도 혼동", "2026년 예산 문서(14_0001·14_0002)가 상위 5개에 2개 끼어 10_0004(AI 직접개발 331억)가 7위로 밀림. 답변 점수는 4.5로 영향 작음"),
    34: ("연도 혼동", "2027년 예산 문서(10_0001·10_0002·10_0005)가 상위 5개 중 3개. 2026년 재해위험지역(14_0003)이 6위"),
    16: ("검색 실패", "13_0012(역대 순위표)가 6위. 1차(13개 문서)에서도 Recall 0.67로 같은 문항 — 새 문서 때문이 아님. 검증이 '2024년'·'3단'을 인용 청크에서 못 찾아 사람 검토"),
    17: ("검색 실패", "11_0002가 6위. 1차에서도 같은 문항 Recall 0.67 — 새 문서 때문이 아님"),
    24: ("검색 실패", "상별 개수(대상 2·최우수 2·장려 1)가 있는 19_0002가 상위 5개 밖(대체 근거 19_0001은 들어와 Recall은 1.0). 상별 개수 문장이 검증에서 걸림"),
    40: ("검색 실패", "25_0005(LLM 서버·저장·학습 기준)가 7위 — 같은 25번 문서 안 청크끼리 경쟁. 답변에서 저위험을 신속심의로 잘못 묶음(Judge 근거)"),
    10: ("작성 실패", "검색은 1위. 답변의 '2026년'이 인용한 본문 청크에 없음(연도는 03_0001 보도시점 줄에만). 검증이 문장을 내려 Judge가 '근거에 연도 없다'는 확인 필요 문구를 오류로 봄"),
    22: ("작성 실패", "질문의 '2026년'을 답변에 되풀이했으나 인용한 14_0002 본문에는 연도 표기가 없어(14_0001에만 있음) 검증이 거름. 금액(1조 1,500억)은 맞았지만 확인 필요 사항으로 이동"),
    23: ("작성 실패", "같은 유형: '2026년'을 인용 청크(14_0003)에서 못 찾아 검증이 거름. 답변 칸이 비고 금액(1조 630억)이 확인 필요로만 남아 관련성 2점"),
    30: ("작성 실패", "같은 유형: '2026년'. 금액(1조 2,661억)이 확인 필요 사항에만 남아 관련성 2점"),
    35: ("작성 실패", "검색은 1·2위. 상별 개수 문장이 다른 근거 번호를 달아 '2개'·'1개'가 인용 청크에 없다고 검증이 거름(근거에 숫자 자체는 19_0002에 있음)"),
    39: ("작성 실패", "'제14회'의 14가 인용한 청크에 없음(회차는 보도자료 제목에만 있고 청크에서 제목은 빠짐). 7,440개 팀이 확인 필요로 이동"),
}


def main() -> None:
    qs = {q["id"]: q for q in load_questions()}
    rec = json.loads((OUT / "retrieval_recall_v2.json").read_text(encoding="utf-8"))
    r1 = {r["id"]: r for r in rec["1차 (13개 문서·기존 20문항)"]["rows"]}
    r2 = {r["id"]: r for r in rec["2차 (31개 문서·40문항)"]["rows"]}
    load = lambda f: {r["id"]: r for r in json.loads((OUT / f).read_text(encoding="utf-8"))["records"]}
    j1, j2 = load("judge_v2_limit8k.json"), load("judge_v2_31docs.json")
    tot = lambda r: total({k: r["scores"][k]["score"] for k in CRITERIA})
    # 자동 선별 조건 (분류표와 같은 문항인지 확인)
    picked = {i for i in j2 if r2[i]["recall"] < 1 or j2[i]["route"].startswith("사람") or tot(j2[i]) < 4.0
              or (i in j1 and tot(j1[i]) - tot(j2[i]) >= 0.75)}
    missing, extra = picked - set(CAUSES), set(CAUSES) - picked
    assert not missing and not extra, f"분류표와 선별 문항이 다름: 분류 없음 {sorted(missing)}, 선별 아님 {sorted(extra)}"
    lines = [f"# B단계 원인 분류 (대상 {len(picked)}문항 / 40)", "",
             "| Q | 분류 | Recall 1차→2차 | 정답 순위(2차) | Judge 1차→2차 | 경로 | 근거 |", "|---|---|---|---|---|---|---|"]
    for i in sorted(CAUSES, key=lambda i: (CAUSES[i][0], i)):
        c, why = CAUSES[i]
        rr1 = f"{r1[i]['recall']:.2f}" if i in r1 else "-"
        jj1 = f"{tot(j1[i]):.2f}" if i in j1 else "-"
        lines.append(f"| {i} | {c} | {rr1}→{r2[i]['recall']:.2f} | {r2[i]['gold_ranks']} | {jj1}→{tot(j2[i]):.2f} | {j2[i]['route']} | {why} |")
    cnt = {}
    for c, _ in CAUSES.values():
        cnt[c] = cnt.get(c, 0) + 1
    lines += ["", "분류별 문항 수: " + ", ".join(f"{k} {v}" for k, v in cnt.items()),
              "※ 한 번씩만 실행한 결과이고 Judge 자체 변동이 ±1점이라, 점수 차이가 작은 문항(Q15 등)은 원인을 확정하기 어렵다."]
    (OUT / "failure_causes_v2.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
