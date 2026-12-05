# Claude Code 첫 프롬프트 (복사해서 붙여넣기)

CLAUDE.md와 PLAN.md를 읽고, (로컬 전용) reference/ 폴더의 수업 실습 노트북들을 훑어서 구조와 스타일을 파악해 줘.
그다음 PLAN.md의 0단계(환경 준비)만 진행하고, 완료 기준을 실행한 결과를 보여 준 뒤 멈춰 줘.
진행하면서 내가 설명할 수 있어야 할 설계 결정이 있으면 docs/DECISIONS.md에 기록해 줘.

---

# 다음 단계부터 쓰는 프롬프트

PLAN.md의 N단계만 진행해 줘. 끝나면 완료 기준 실행 결과를 보여 주고 멈춰.

---

# 시작 전에 할 일 (직접)
1. `.env.example`을 복사해 `.env`를 만들고 ANTHROPIC_API_KEY 넣기
2. `data/docs/`에 공개 공문서 HWPX·PDF 5~10개 넣기
   - 정책브리핑(korea.kr) 보도자료 첨부파일(HWPX/PDF)처럼 한 주제로 묶인 문서가 좋음
   - 개인정보가 들어 있지 않은 공개 문서만
3. 이 폴더에서 Claude Code 실행
