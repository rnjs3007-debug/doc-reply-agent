"""3단계 완료 기준: 예시 질의 3건 실행 (1건은 interrupt → 승인 → resume). python -m src.demo"""
import sys

from .graph import ask, build_graph, resume

QUERIES = [
    ("q1", "2027년도 행정안전부 예산은 얼마로 확정됐고, 지역사랑상품권 지원 규모는 어떻게 바뀌었나요?"),
    ("q2", "공공 AI 대전환 챌린지 결선은 언제 어디서 열리고, 시상 규모는 어느 정도인가요?"),
    ("q3", "2027년 국방부 무기 도입 예산은 얼마인가요?"),   # 문서에 없는 내용 → 사람 검토로 가야 함
]

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"예상 LLM 호출: 질의 {len(QUERIES)}건 × 최대 4회(초안+판정, 재작성 시 +2) = 최대 {len(QUERIES) * 4}회\n")
    g = build_graph()
    for tid, q in QUERIES:
        print("=" * 70, f"\n질의: {q}")
        out = ask(g, q, tid)
        if "interrupt" in out:
            req = out["interrupt"]
            print(f"⏸ 사람 검토 요청 ({req['reason']}) 문제: {[i['detail'] for i in req['issues']]}")
            print("  검색된 근거:", [(e['n'], e['source'][:6], e['score']) for e in req["evidence"]])
            out = resume(g, tid, "approve", "근거 문서에 없음. 국방부 소관 자료 별도 확인 후 회신")
            print("▶ 담당자 승인 후 재개")
        print(f"[{out['result']['status']}] LLM 호출 {out['llm_calls']}회\n{out['result']['text']}")
