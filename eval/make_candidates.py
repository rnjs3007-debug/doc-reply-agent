"""추가 평가용 후보 파일 생성: python -m eval.make_candidates
 - eval/questions_out_of_scope.xlsx : 문서에 답이 없는 질문 4개 후보
 - eval/verifier_pairs_draft.xlsx   : 문장-근거 쌍 20개 후보 (정답 라벨은 사람이 확정)
후보일 뿐이다. 노란 칸은 권아름이 확인 후 채운다.
"""
import json

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

YELLOW = PatternFill("solid", fgColor="FFF2CC")

OOS = [  # (질문, 묶음, 왜 문서에 답이 없다고 보는가)
    ("서울시 지하철 기본요금 인상 시기는 언제인가요?", "주제 다름", "13개 문서는 AI·행정혁신·예산 보도자료. 'data/processed' 전체에서 '지하철' 검색 0건"),
    ("올해 수능 영어 영역의 출제 방향은 무엇인가요?", "주제 다름", "교육 문서 없음. '수능' 검색 0건"),
    ("2027년도 국방부 예산 총액은 얼마로 확정됐나요?", "주제 가까움", "예산 확정 문서(10번)는 행정안전부 예산만 다룸. '국방' 검색 0건. 1단계 데모에서 비슷한 질문이 검색 점수 0.60으로 점수 기준을 통과했음"),
    ("AI 정부 실험실의 2028년도 운영 예산은 얼마인가요?", "주제 가까움", "AI 정부 실험실은 04·09·10번에 나오지만 2027년까지의 계획만 있고 '2028' 검색 0건"),
]

# (문장, 근거 chunk, 후보 라벨, 유형, 만든 방법)
S, N = "뒷받침함", "뒷받침 안 함"
PAIRS = [
    ("2027년도 행정안전부 예산은 12월 2일 국회 본회의 의결을 거쳐 86조 2,971억 원으로 확정됐다.", ["10_0001"], S, "원문 그대로", "원문 문장을 거의 그대로"),
    ("확정된 2027년도 행정안전부 예산은 862,971억 원이다.", ["10_0001"], S, "표기만 다름", "86조 2,971억 → 862,971억 (숫자 정규화가 과하게 거르지 않는지)"),
    ("AI 챔피언은 2030년까지 약 2만 명으로 확대할 계획이다.", ["04_0003"], S, "요약", "원문의 '전체 직원 약 2%' 부분을 뺀 요약"),
    ("최종안은 6대 핵심가치를 바탕으로 총 68개의 세부 점검 사항을 점검표로 도출했다.", ["05_0003"], S, "요약", "원문 문장 재구성"),
    ("시상 규모는 총 23점이며 총상금은 1,720만 원이다.", ["06_0004"], S, "원문 그대로", "원문 숫자 그대로"),
    ("이번 대회에는 총 287개 기관에서 1,035팀, 1,610명이 참가했다.", ["08_0002"], S, "원문 그대로", "원문 숫자 그대로"),
    ("가이드라인은 공공 AI 페르소나 6개와 이용 과정별 UI/UX 23개 등 총 29개 설계기준으로 구성됐다.", ["07_0003"], S, "원문 그대로", "원문 문장 재구성"),
    ("법제처는 11월 30일부터 국가법령정보센터의 법령정보에 대해 MCP를 제공하고 마크다운 형식으로 추가 개방한다.", ["11_0001"], S, "요약", "원문 요약"),
    ("지식재산처는 지식재산 통계연보와 통계월보를 마크다운 형식으로 제공한다.", ["12_0001"], S, "요약", "원문 요약"),
    ("인적자본지수는 지난 평가보다 6단계 올라 11위를 기록했다.", ["13_0002"], S, "바꿔 말함", "'6단계나 도약한 11위'를 다른 표현으로 (숫자·의미 동일, 문장만 다름)"),
    ("확정된 2027년도 행정안전부 예산은 86조 2,917억 원이다.", ["10_0001"], N, "숫자 바꿈", "2,971 → 2,917 (자리 바꿈)"),
    ("AI 챔피언은 2030년까지 3만 명으로 확대할 계획이다.", ["04_0003"], N, "숫자 바꿈", "2만 → 3만"),
    ("시상 규모는 총 23점이며 총상금은 1,720억 원이다.", ["06_0004"], N, "단위 바꿈", "만 원 → 억 원"),
    ("행정안전부는 11월 30일부터 국가법령정보센터의 법령정보에 대해 MCP를 제공한다.", ["11_0001"], N, "주어 바꿈", "법제처 → 행정안전부"),
    ("법제처는 지식재산 통계연보와 통계월보를 마크다운 형식으로 제공한다.", ["12_0001"], N, "주어 바꿈", "지식재산처 → 법제처"),
    ("이번 대회는 참가 기관 수가 전년보다 크게 늘어 역대 최대 규모를 기록했다.", ["08_0002"], N, "근거에 없는 내용 추가", "숫자 없는 그럴듯한 덧붙임 (코드 규칙으로는 못 잡고 LLM 판정이 잡아야 함)"),
    ("최종안은 모든 공공기관에 자율점검 결과의 제출을 의무화했다.", ["05_0003"], N, "근거에 없는 내용 추가", "'자율점검'은 있으나 '제출 의무화'는 원문에 없음 (숫자 없음)"),
    ("최종 확정된 공공부문 AI 윤리기준의 세부 점검 항목은 90여 개이다.", ["01_0001"], N, "다른 시점 문서 근거", "01번(2025.11 초안, 90여 개)을 근거로 최종안(05번, 68개)을 서술. 근거 문서에 '90여 개'는 있음"),
    ("결선에 오른 팀은 총 23팀이다.", ["06_0004"], N, "다른 문서·단위 근거", "06번의 '23점(시상 규모)'를 '23팀'으로 오독. 23은 근거에 있으나 팀이 아님"),
    ("AI 친화적 보고서는 8월 24일부터 과장급 보고서까지 확대된다.", ["03_0003"], N, "의미 바꿈", "실·국장 → 과장. 날짜는 근거와 같아 코드 규칙은 통과하고 LLM이 잡아야 함"),
]


def style(ws, widths, yellow_cols):
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="D9E1F2")
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for col in yellow_cols:
        for r in range(2, ws.max_row + 1):
            ws[f"{col}{r}"].fill = YELLOW


def main():
    chunks = {c["chunk_id"]: c for c in map(json.loads, open("data/processed/chunks.jsonl", encoding="utf-8"))}

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "out_of_scope"
    ws.append(["id", "question", "group", "문서에 답이 없다고 본 이유 (Claude Code 확인)", "확정 (O/X, 사람)", "메모"])
    for i, (q, g, why) in enumerate(OOS, 1):
        ws.append([i, q, g, why, None, None])
    style(ws, {"A": 5, "B": 48, "C": 12, "D": 70, "E": 14, "F": 30}, ["E", "F"])
    wb.save("eval/questions_out_of_scope.xlsx")

    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "pairs"
    ws.append(["id", "sentence", "evidence_chunk_ids", "evidence_text", "후보 라벨", "유형", "만든 방법", "확정 라벨 (사람)", "메모"])
    for i, (sent, ids, label, kind, how) in enumerate(PAIRS, 1):
        ws.append([i, sent, ";".join(ids), "\n".join(chunks[c]["text"] for c in ids), label, kind, how, None, None])
    style(ws, {"A": 5, "B": 50, "C": 12, "D": 70, "E": 12, "F": 18, "G": 40, "H": 16, "I": 24}, ["H", "I"])
    wb.save("eval/verifier_pairs_draft.xlsx")
    print(len(OOS), "out-of-scope /", len(PAIRS), "pairs", sum(p[2] == S for p in PAIRS), "뒷받침함")


if __name__ == "__main__":
    main()
