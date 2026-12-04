# HUMAN_TODO — 사람이 확인해야 하는 것 (자동 진행 중 모음)

1. **human_check.xlsx 채점 → 사람-Judge 비교** (4단계)
   - `eval/outputs/human_check.xlsx`의 점수 칸을 채운 뒤 저장
   - 실행: `python -m eval.compare_human` → `eval/outputs/human_vs_judge.md`
     (일치 / 1점 차이 / 2점 이상 차이 칸 수, 2점 이상 차이는 사람 이유와 Judge 이유를 나란히)
   - 점수 칸이 비어 있으면 스크립트가 비교하지 않고 알려 준다 (LLM 호출 없음)
   - 비교 대상 Judge 점수는 `judge_v1_j2.json`(옛 한도 V1 재채점)의 5개 문항이다

2. **시연 GIF 1개** (6단계 완료 기준): `streamlit run app.py` 실행 → 질의 → 초안 → 검토 승인까지 화면 녹화(ScreenToGif 등). 자동으로는 만들지 못함. 화면 흐름 자체는 `tests/test_app.py`(AppTest)로 확인함.
