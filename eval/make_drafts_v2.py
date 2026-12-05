"""시험지 확장 후보 3종을 만든다 (확정은 사람이 함). LLM 호출 없음.

  python -m eval.make_drafts_v2

만드는 파일 (모두 '후보' — 확정 칸은 비워 둔다. 기존 questions.xlsx는 건드리지 않는다):
  eval/questions_alt_draft.xlsx            기존 20문항: 새 문서(14~31)에 같은 답이 있는 청크 = 대체 근거 후보
  eval/questions_v2_draft.xlsx             새 질문 20개 후보 (정답 청크 ID + 근거 원문 일부)
  eval/questions_out_of_scope_v2_draft.xlsx  범위 밖 질문 후보 4개

대체 근거 판정은 '답에 해당하는 핵심 표현이 청크에 모두 있는가'만 본다(정규식). 같은 숫자가 다른 뜻으로 쓰인 경우를 걸러 내지는 못하므로
'같은 답 후보'는 사람이 읽고 O/X를 정한다.
"""
import json
import re
import sys
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

CHUNKS = Path("data/processed/chunks.jsonl")
YELLOW = PatternFill("solid", fgColor="FFF2CC")
NEW_MIN = 14                         # 14번부터가 이번에 늘린 문서

# ── 1. 기존 20문항의 대체 근거 후보 찾기 ─────────────────────────────────────
# 질문 id → (답에 반드시 있어야 하는 표현들[모두], 일부만 있어도 보여 줄 표현들[하나라도])
ALT_RULES = {
    1: ([r"68개"], [r"자율점검"]),
    2: ([r"2030|’30|'30", r"2만 명|2%"], [r"챔피언"]),
    3: ([r"86조 2,971억"], [r"2027년도"]),
    4: ([r"194개국", r"1위"], [r"전자정부평가"]),
    5: ([r"1,720만", r"23점"], [r"총상금|시상 규모"]),
    6: ([r"MCP", r"11월 30일"], [r"법제처|국가법령"]),
    7: ([r"29개"], [r"설계기준"]),
    8: ([r"Kordoc"], [r"대상"]),
    9: ([r"11월 25일|11\. ?25", r"킨텍스", r"204호"], [r"결선"]),
    10: ([r"실·국장", r"8월 24일"], [r"AI 친화적 보고서"]),
    11: ([r"지식재산 통계연보", r"마크다운"], [r"마크다운"]),
    12: ([r"203억", r"18억"], [r"AI통합민원"]),
    13: ([r"68개", r"90여"], [r"6대 가치|윤리"]),
    14: ([r"287개 기관", r"1,035", r"1,610"], [r"결선", r"시상"]),
    15: ([r"2조 5,600억", r"331억", r"1조 2,023억"], [r"지역사랑상품권"]),
    16: ([r"0\.9794", r"11위"], [r"전자정부평가"]),
    17: ([r"마크다운", r"법령정보", r"통계"], [r"마크다운"]),
    18: ([r"AI 친화적", r"8월 24일"], [r"시범운영"]),
    19: ([r"면책", r"하반기"], [r"보상"]),
    20: ([r"99개", r"148개"], [r"UI/UX"]),
}
# 전부 있지는 않지만 일부 핵심 표현(앞쪽 1개 이상)이 맞으면 '일부 일치'로 보여 준다 (예: 참가 규모만 같은 경우)


def load_chunks() -> dict:
    out = {}
    for l in CHUNKS.read_text(encoding="utf-8").splitlines():
        if l.strip():
            c = json.loads(l)
            out[c["chunk_id"]] = c
    return out


def one_line(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()


def excerpt(text: str, pats: list[str], width: int = 110) -> str:
    t = one_line(text)
    for p in pats:
        m = re.search(p, t)
        if m:
            s = max(0, m.start() - width // 2)
            return ("…" if s else "") + t[s:m.end() + width // 2] + "…"
    return t[:width * 2] + "…"


def style(ws, widths: dict, wrap_cols: list[int], blank_cols: list[int]):
    for c in ws[1]:
        c.font = Font(bold=True)
    for letter, w in widths.items():
        ws.column_dimensions[letter].width = w
    for row in ws.iter_rows(min_row=2):
        for i, cell in enumerate(row, 1):
            if i in wrap_cols:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
            if i in blank_cols:
                cell.fill = YELLOW
    ws.freeze_panes = "B2"


def make_alt(chunks: dict):
    qs = openpyxl.load_workbook("eval/questions.xlsx")["questions"]
    rows = [r for r in qs.iter_rows(min_row=2, values_only=True) if r[1]]
    recall_old = json.load(open("eval/outputs/retrieval_recall.json", encoding="utf-8"))
    recall_new = json.load(open("eval/outputs/retrieval_recall_31docs.json", encoding="utf-8"))
    key = "수정 후(| 대체 근거 인정)"
    got_new = {r["id"]: r["got"] for r in recall_new[key]["rows"]}
    rc_old = {r["id"]: r["recall"] for r in recall_old[key]["rows"]}
    rc_new = {r["id"]: r["recall"] for r in recall_new[key]["rows"]}

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "대체 근거 후보"
    ws.append(["질문 id", "질문", "기존 정답 청크", "기존 정답(요지)", "후보 청크 ID", "판정(자동)", "후보 청크 원문 일부(핵심 표현 주변)",
               "어디가 다른가 (자동 메모)", "대체 근거로 인정? (O/X, 사람)", "메모"])
    n_full = n_part = 0
    for r in rows:
        qid = int(r[0])
        must, any_ = ALT_RULES[qid]
        for cid, c in chunks.items():
            if int(c["doc_id"]) < NEW_MIN:
                continue
            t = one_line(c["text"])
            have = [bool(re.search(p, t)) for p in must]
            if all(have):
                label, note = "같은 답 후보(핵심 표현 전부 있음)", "숫자·표현이 같으므로 같은 사실을 말하는지 사람이 확인"
                n_full += 1
            elif any(have) and len(must) > 1 and any(re.search(p, t) for p in any_):
                missing = [p for p, h in zip(must, have) if not h]
                label, note = "일부 일치(답 전체는 아님)", "없는 표현: " + " / ".join(missing)
                n_part += 1
            else:
                continue
            # 사람이 한눈에 알 수 있게: 질문의 핵심 표현이 있는 곳 주변을 보여 준다
            ws.append([qid, r[1], r[3], r[4], cid, label, excerpt(c["text"], [p for p, h in zip(must, have) if h] or any_),
                       note + f" · 후보 문서: {c['source_file'][:30]}", None, None])
    if ws.max_row == 1:
        ws.append(["(후보 없음)"])
    style(ws, {"A": 8, "B": 38, "C": 22, "D": 30, "E": 11, "F": 22, "G": 70, "H": 40, "I": 18, "J": 20}, [2, 4, 7, 8], [9, 10])

    ws2 = wb.create_sheet("새 문서가 검색에 끼어든 문항")
    ws2.append(["질문 id", "유형", "13개 문서일 때 Recall@5", "31개 문서일 때 Recall@5", "5위 안에 들어온 새 문서 청크", "해석"])
    for r in rows:
        qid = int(r[0])
        intr = [c for c in got_new[qid] if int(c[:2]) >= NEW_MIN]
        if intr or rc_old[qid] != rc_new[qid]:
            cand = {x[4] for x in ws.iter_rows(min_row=2, values_only=True) if x[0] == qid}
            tip = ("후보 시트에 같은 답 후보가 있음 → 대체 근거로 인정하면 Recall 하락이 설명될 수 있음" if cand & set(intr)
                   else "후보가 아님 → 새 문서가 질문과 비슷한 다른 내용으로 정답 청크를 밀어낸 것(혼동)")
            ws2.append([qid, r[2], round(rc_old[qid], 2), round(rc_new[qid], 2), ", ".join(intr), tip])
    style(ws2, {"A": 8, "B": 8, "C": 18, "D": 18, "E": 36, "F": 70}, [5, 6], [])
    ws3 = wb.create_sheet("guide")
    for line in ["이 파일은 '후보'입니다. 확정(O/X)은 권아름이 직접 합니다. 기존 eval/questions.xlsx는 바꾸지 않았습니다.",
                 "판정(자동)은 정규식으로 핵심 표현이 청크에 있는지만 본 것입니다. 같은 숫자가 다른 뜻일 수 있어 원문을 읽고 O/X를 적어 주세요.",
                 "예: 'AI 챔피언 4명'(국립종자원 인증자 수)은 '2030년까지 2만 명' 질문의 답이 아닙니다. 같은 청크 안에 2만 명 문장이 따로 있으면 그 문장 때문에만 후보가 됩니다.",
                 f"요약: 같은 답 후보 {n_full}건 / 일부 일치 {n_part}건"]:
        ws3.append([line])
    ws3.column_dimensions["A"].width = 140
    wb.save("eval/questions_alt_draft.xlsx")
    return n_full, n_part


# ── 2. 새 질문 20개 후보 ───────────────────────────────────────────────────────
# (id, 유형, 질문, 정답 청크 ID, 정답 요지, 혼동 유발 설명, 근거 표현(원문 일부를 뽑을 정규식; 청크 ID 순서대로))
NEW_Q = [
    (21, "단일", "2026년도 행정안전부 예산은 확정 금액이 얼마인가?", "14_0001", "76조 9,055억 원 (본예산 대비 +4조 8,216억 원, +6.7%)",
     "혼동: 10번 문서는 '2027년도' 86조 2,971억 원 (연도만 다름)", [r"76조 9,055억"]),
    (22, "단일", "2026년도 예산에서 지역사랑상품권 발행 지원 예산은 얼마로 편성됐는가?", "14_0002", "1조 1,500억 원",
     "혼동: 10번 문서의 '26년 1조 1,500억 → '27년 2조 5,600억 비교 중 '27년 값(2조 5,600억)과 헷갈릴 수 있음", [r"발행 지원 예산을 1조 1,500억"]),
    (23, "단일", "2026년도 행정안전부 예산 확정 보도자료에서 재해위험지역정비 예산은 얼마인가?", "14_0003", "1조 630억 원",
     "혼동: 10번 문서가 적은 '26년 비교값은 1조 688억 원으로 숫자가 다름(출처마다 다름) / '27년은 1조 2,023억 원", [r"재해위험지역정비 1조 630억"]),
    (24, "단일", "소방청과 시·도 소방본부에서 공공 AI 대전환 챌린지에 입상한 팀은 모두 몇 개인가?", "19_0002|19_0001", "5개 팀 (대상 2·최우수 2·장려 1)",
     "혼동: 결선 진출 23개 팀, 전체 참가 1,035개 팀과 헷갈릴 수 있음", [r"모두 5개 팀", r"5개 팀이 입상"]),
    (25, "단일", "산림청이 공공AI대전환 챌린지에서 받은 상은 무엇인가?", "18_0003", "최우수상(국무총리상) — 산림경영계획서 자동 작성 AI 활용 도구",
     "혼동: 화학물질안전원(20번)은 우수상(행안부 장관상), 소방청(19번)은 대통령상 등 — 기관마다 상이 다름", [r"최우수상\(국무총리상\)"]),
    (26, "단일", "국립종자원이 'AI챔피언' 인증을 받은 직원은 몇 명인가?", "21_0001", "4명 (블루 1명, 그린 3명)",
     "혼동: 04번 문서의 'AI 챔피언 2030년까지 2만 명'과 헷갈릴 수 있음 (인증자 수 ≠ 양성 목표). 같은 청크에 2만 명 문장도 있음", [r"인증 등급은[^.]*그린 3명"]),
    (27, "단일", "법제처의 개편된 국가법령정보센터는 언제부터 새롭게 운영되었는가?", "22_0003", "11월 14일부터",
     "혼동: 11번 문서(법제처)는 'MCP를 11월 30일부터 제공' — 같은 기관, 다른 날짜", [r"11월 14일부터 새롭게 개편"]),
    (28, "단일", "AI정부24 시범서비스의 누적 이용자는 약 3개월 동안 몇 명이었는가?", "16_0002|16_0001", "2,848만 명 (3,046만 건 질의 처리)",
     "혼동: 04번 'AI 정부 실험실 동시 이용 6천 명' 등 다른 이용 규모 수치와 헷갈릴 수 있음", [r"누적 이용자 수는 2,848만 명"]),
    (29, "단일", "개정된 보건의료데이터 활용 가이드라인에서 가명처리 단계별 행정서류 양식은 몇 종에서 몇 종으로 줄었는가?", "25_0005|25_0011", "23종 → 10종",
     "혼동: 07번 UI/UX 가이드라인('설계기준 29개' 등)처럼 '가이드라인 + 개수' 문서가 여럿", [r"23종에서 10종"]),
    (30, "단일", "2026년도 행정안전부 예산에서 'AI 민주정부' 분야 예산은 얼마인가?", "14_0002", "1조 2,661억 원",
     "혼동: 10번(2027년) 문서의 AI 관련 사업 금액(AI통합민원플랫폼 203억, AI 직접개발 331억)과 헷갈릴 수 있음", [r"AI 민주정부 분야 예산을 1조 2,661억"]),
    (31, "단일", "2026 대한민국 정부혁신 박람회에는 몇 개 기관·기업이 참여하는가?", "30_0001|30_0009", "143개 (중앙정부 22·지방정부 18·공공기관 48·민간기업 55)",
     "혼동: 같은 킨텍스 행사의 공공AI 대전환 챌린지(287개 기관 참가) 수치와 헷갈릴 수 있음", [r"총 143개 기관·기업"]),
    (32, "단일", "조달청 '인하우스 AI 개발 TF'가 개발해 현업에서 활용 중인 AI 에이전트와 업무 프로그램은 각각 몇 종인가?", "17_0001", "AI 에이전트 10종, 업무 프로그램 12종",
     "(혼동 없음 — 새 문서 단독 정보. 기준선 문항)", [r"AI 에이전트 10종과 업무 프로그램 12종"]),
    (33, "복합", "2026년도와 2027년도 행정안전부 예산의 확정 금액은 각각 얼마인가?", "14_0001;10_0001", "2026년 76조 9,055억 원 / 2027년 86조 2,971억 원",
     "혼동: 연도만 다른 두 예산 보도자료를 모두 찾아야 함", [r"76조 9,055억", r"86조 2,971억"]),
    (34, "복합", "2026년도 예산에서 지역사랑상품권 발행 지원 예산과 재해위험지역정비 예산은 각각 얼마인가?", "14_0002;14_0003", "상품권 1조 1,500억 원 / 재해위험지역정비 1조 630억 원",
     "혼동: 10번(2027년) 문서에 같은 두 사업이 있어 연도별 값이 섞이기 쉬움 (상품권 '27 2조 5,600억, 재해위험 '27 1조 2,023억)", [r"발행 지원 예산을 1조 1,500억", r"재해위험지역정비 1조 630억"]),
    (35, "복합", "소방청의 챌린지 입상 팀을 상(대상·최우수·장려)별로 알려 주고, 결선에 진출한 전체 팀 수는 몇 개인가?", "19_0002;19_0001|20_0001|08_0006", "대상 2·최우수 2·장려 1 (5개 팀) / 전체 결선 진출 23개 팀",
     "혼동: 소방청 입상 5개 팀과 전체 결선 23개 팀을 섞기 쉬움 (19·20·08번 여러 문서에 23팀이 나옴)", [r"대상 2개 팀, 최우수상 2개 팀, 장려상 1개 팀", r"예선을 통과한 23개 팀"]),
    (36, "복합", "AI 챔피언의 2030년 양성 목표와 국립종자원의 AI챔피언 인증 현황(인원·등급)은 어떠한가?", "04_0003|21_0001|17_0002;21_0001", "2030년까지 행정·공공기관 인원의 약 2%(2만 명) / 국립종자원 4명(블루 1·그린 3)",
     "혼동: 목표(2만 명)와 한 기관의 인증자 수(4명)를 섞기 쉬움. 21_0001 한 청크에 둘 다 있어 대체 근거 후보", [r"2%\(2만 명\)", r"인증 등급은[^.]*그린 3명"]),
    (37, "복합", "국가 정보시스템 등급제 개편 내용(등급 구분과 A1 등급의 재해복구 목표시간)과 국가정보자원관리원 대전센터 폐쇄 시점은 어떻게 되는가?", "26_0003;26_0006", "A1~A4 재분류(15,000여 개), A1은 1시간 이내 복구 / 대전센터 '30년까지 폐쇄",
     "(새 문서 단독 정보. 두 청크를 함께 찾아야 하는 복합 문항)", [r"A1~A4로 전면 재분류", r"’30년까지 폐쇄|'30년까지 폐쇄"]),
    (38, "복합", "법제처가 개편한 국가법령정보센터, 생활법령정보, 세계법제정보센터는 각각 언제부터 개편되었거나 개편될 예정인가?", "22_0003;22_0004", "국가법령정보센터 11월 14일 / 생활법령정보 11월 23일(18년 만에 전면 개편) / 세계법제정보센터 2027년 개편 예정",
     "혼동: 11번(법제처 MCP 11월 30일)과 같은 기관 문서 — 날짜가 여럿", [r"11월 14일부터 새롭게 개편", r"11월 23일부터 개편된"]),
    (39, "복합", "제14회 범정부 공공데이터·AI 활용 창업경진대회의 참가 팀 수와 경쟁률, 왕중왕전의 시상 규모는 어떻게 되는가?", "28_0003;28_0007", "7,440개 팀·약 744대 1 / 왕중왕전 총 10점(대통령상 2·국무총리상 2 등), 총상금 1억 원",
     "혼동: 같은 달 챌린지(1,035개 팀·45대 1, 총 23점 상금 1,720만 원)와 수치 유형이 같아 섞이기 쉬움", [r"총 7,440개 팀", r"총 10점의 상장이 수여되며, 총상금은 1억 원"]),
    (40, "복합", "개정 보건의료데이터 활용 가이드라인에서 가명정보 처리 위험도별 DRB 심의 방식과 LLM 서버·저장·학습에 관한 기준은 무엇인가?", "25_0004;25_0005", "저위험 담당자 심의 / 중위험 2명 이상 신속심의 / 고위험 정규심의 · LLM 서버는 국내에 두고 입력 의료데이터의 저장·학습 금지",
     "(새 문서 단독 정보. 서로 다른 청크를 함께 찾아야 하는 복합 문항)", [r"저위험은 담당자가", r"LLM 서버는 국내에 물리적으로"]),
]


def make_new(chunks: dict):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "questions"
    ws.append(["id", "question", "type", "gold_chunk_ids", "gold_points", "note", "혼동 유발 설명", "근거 원문 일부 (청크ID: 원문)", "확정 (O/X, 사람)"])
    problems = []
    for qid, typ, q, gold, points, conf, pats in NEW_Q:
        # 근거 원문: 정답 청크 ID(대체는 '|' 앞 첫 칸 기준이 아니라 모든 후보)에서 핵심 표현 주변을 뽑는다
        ids = [i for part in re.split(r"[;|]", gold) for i in [part.strip()]]
        ev = []
        for pat in pats:
            found = None
            for cid in ids:
                if cid in chunks and re.search(pat, one_line(chunks[cid]["text"])):
                    found = cid
                    break
            if found is None:
                problems.append((qid, pat))
                ev.append(f"(원문에서 '{pat}'를 찾지 못함 — 확인 필요)")
            else:
                ev.append(f"{found}: {excerpt(chunks[found]['text'], [pat], 140)}")
        for cid in ids:
            if cid not in chunks:
                problems.append((qid, f"없는 청크 {cid}"))
        ws.append([qid, q, typ, gold, points, "후보(미확정): Claude Code 작성, 권아름 확인 필요", conf, "\n".join(ev), None])
    style(ws, {"A": 6, "B": 48, "C": 7, "D": 24, "E": 36, "F": 24, "G": 46, "H": 80, "I": 14}, [2, 4, 5, 6, 7, 8], [9])
    g = wb.create_sheet("guide")
    for line in [
        "새 질문 20개 후보(번호 21~40). 기존 20문항(1~20)과 번호가 겹치지 않음. 확정은 권아름이 직접 합니다.",
        "gold_chunk_ids 표기: ';'는 모두 찾아야 하는 칸, '|'는 그중 하나만 찾아도 되는 대체 근거(기존 questions.xlsx와 같은 규칙).",
        f"구성: 단일 {sum(1 for x in NEW_Q if x[1] == '단일')} + 복합 {sum(1 for x in NEW_Q if x[1] == '복합')}. 새 문서와 기존 문서가 헷갈리게 만든 문항(혼동 설명이 있는 것) {sum(1 for x in NEW_Q if x[5].startswith('혼동'))}개.",
        "'근거 원문 일부'는 정답 청크 안에서 핵심 표현을 정규식으로 찾아 뽑은 것(없으면 '찾지 못함'으로 표시). 사람이 원문과 정답이 맞는지 확인하세요.",
    ]:
        g.append([line])
    g.column_dimensions["A"].width = 140
    wb.save("eval/questions_v2_draft.xlsx")
    return problems


# ── 3. 범위 밖 질문 후보 4개 ──────────────────────────────────────────────────
OOS = [
    ("2028년도 행정안전부 예산은 얼마로 확정됐나요?", "주제 가까움", [r"2028"], None, "문서는 2026년도(14번)와 2027년도(10번) 예산만 다룸"),
    ("AI정부24의 올해 전체 누적 이용자는 몇 명인가요?", "주제 가까움", [r"올해 전체|연간 이용|연말 누적"], "16", "16번은 시범 운영 약 3개월(3월 9일~) 시점의 누적 이용자(2,848만 명)만 있고 연간·연말 집계는 없음"),
    ("소방청의 2027년도 인공지능 인력 자원(AI 인력풀) 확대 예산은 얼마인가요?", "주제 가까움", [r"인력풀[^.]{0,20}예산|예산[^.]{0,20}인력풀"], "19", "19번은 인력풀을 확대할 계획만 있고 예산 금액은 없음"),
    ("산림청 AI 활용 경진대회에는 모두 몇 개 팀이 참가했나요?", "주제 가까움", [r"참가[^.]{0,20}\d+\s*개 팀|\d+\s*개 팀[^.]{0,10}참가"], "18", "18번은 자체 경진대회 대상 수상작만 언급하고 참가 팀 수는 없음"),
]


def make_oos(chunks: dict):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "out_of_scope"
    ws.append(["id", "question", "group", "문서에 답이 없다고 본 이유 (Claude Code 확인)", "자동 확인(질문이 겨냥한 문서의 정규식 검색 건수)", "확정 (O/X, 사람)", "메모"])
    for i, (q, grp, pats, doc, why) in enumerate(OOS, 5):          # 기존 4개(1~4) 다음 번호
        scope = [c for c in chunks.values() if doc is None or c["doc_id"] == doc]       # 질문이 겨냥한 문서(없으면 전체)에서 찾는다
        cnt = {p: sum(1 for c in scope if re.search(p, c["text"])) for p in pats}
        where = "31개 문서 전체" if doc is None else f"{doc}번 문서"
        ws.append([i, q, grp, why, f"[{where}] " + "; ".join(f"/{p}/ {n}건" for p, n in cnt.items()), None, "후보(미확정)"])
    style(ws, {"A": 6, "B": 56, "C": 12, "D": 60, "E": 40, "F": 14, "G": 20}, [2, 4, 5], [6])
    wb.save("eval/questions_out_of_scope_v2_draft.xlsx")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    chunks = load_chunks()
    full, part = make_alt(chunks)
    problems = make_new(chunks)
    make_oos(chunks)
    print(f"대체 근거: 같은 답 후보 {full}건, 일부 일치 {part}건 → eval/questions_alt_draft.xlsx")
    print(f"새 질문 {len(NEW_Q)}개 → eval/questions_v2_draft.xlsx, 근거 원문 못 찾은 곳: {problems or '없음'}")
    print(f"범위 밖 후보 {len(OOS)}개 → eval/questions_out_of_scope_v2_draft.xlsx")
