"""사람이 확정한 결과(2026-12-05)를 시험지에 반영한다. 기존 1~20번 문항과 범위 밖 1~4번은 그대로 두고 아래만 바꾼다.
  - questions.xlsx: Q2·Q14에 대체 근거 추가, 새 질문 21~40 추가(questions_v2_draft.xlsx에서 가져옴)
  - questions_out_of_scope.xlsx: 5~8번 추가 (6번은 질문을 바꿔 16번 문서에 정말 없는지 다시 확인한 것)
LLM 호출 0회. 두 번 실행해도 같은 결과가 되도록, 21번 이후 행은 지우고 다시 쓴다."""
import re
import sys
from pathlib import Path

import openpyxl

CONFIRM = "확정(권아름, 2026-12-05, 원문 대조)"
# 대체 근거: '|'는 그중 하나만 찾으면 되는 같은 칸 (run_eval.parse_gold 참고)
ALT = {
    2: "04_0003|17_0002|21_0001",
    14: "08_0002|20_0001|20_0007;08_0004|08_0006|20_0001|20_0007;06_0004|08_0006",
}
NEW_NOTE = {
    23: CONFIRM + " / 10번 문서의 '26년 비교값(1조 688억)과 숫자가 다름 — 근거 인용 정확성 시험",
    36: CONFIRM + " / 21_0001 한 청크로 두 묶음이 모두 충족됨",
}
OOS6 = ("AI정부24의 2027년 목표 이용자 수는 몇 명인가요?", "주제 가까움",
        "16번은 시범 운영 약 3개월 시점의 누적 이용자(2,848만 명)만 있음. 16번 문서에서 '목표'·'2027' 검색 0건 (AI정부24는 16번에만 나옴)")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    # 16번 문서에 목표 이용자 수가 정말 없는지 확인 (있으면 멈추고 알린다)
    text16 = Path("data/processed/16.md").read_text(encoding="utf-8")
    hits = re.findall(r".{0,15}(?:목표|2027).{0,15}", text16)
    assert not hits, f"16번 문서에 '목표/2027'이 있음 → 범위 밖 질문을 바꿔야 함: {hits}"

    # --- questions.xlsx ---
    path = "eval/questions.xlsx"
    wb = openpyxl.load_workbook(path)
    ws = wb["questions"]
    for r in range(ws.max_row, 21, -1):                 # 21행(=id 20) 이후는 지우고 다시 쓴다
        ws.delete_rows(r)
    for r in range(2, 22):
        qid = int(ws.cell(r, 1).value)
        if qid in ALT:
            ws.cell(r, 4).value = ALT[qid]
            ws.cell(r, 6).value = CONFIRM
    draft = openpyxl.load_workbook("eval/questions_v2_draft.xlsx")["questions"]
    n_new = 0
    for row in draft.iter_rows(min_row=2, values_only=True):
        qid, q, typ, gold, points = row[:5]
        if not q:
            continue
        ws.append([int(qid), q, typ, gold, points, NEW_NOTE.get(int(qid), CONFIRM)])
        n_new += 1
    ws.parent["guide"]["B2"].value = "문항 번호 (1~20: 1차 시험지, 21~40: 2차에서 추가)"
    wb.save(path)
    print(f"questions.xlsx: 총 {ws.max_row - 1}문항 (새로 추가 {n_new})")

    # --- questions_out_of_scope.xlsx ---
    path = "eval/questions_out_of_scope.xlsx"
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    for r in range(ws.max_row, 5, -1):
        ws.delete_rows(r)
    d = openpyxl.load_workbook("eval/questions_out_of_scope_v2_draft.xlsx").active
    for row in d.iter_rows(min_row=2, values_only=True):
        qid, q, group, why = row[:4]
        if not q:
            continue
        if int(qid) == 6:
            q, group, why = OOS6
        ws.append([int(qid), q, group, why, "O", CONFIRM])
    wb.save(path)
    print(f"questions_out_of_scope.xlsx: 총 {ws.max_row - 1}문항")


if __name__ == "__main__":
    main()
