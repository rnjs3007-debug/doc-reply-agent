"""확정된 2차 시험지(40문항)·범위 밖 8문항이 형식에 맞고, 정답 청크가 실제로 있는지 확인 (LLM 호출 없음)."""
import json
from pathlib import Path

import openpyxl
import pytest

from eval.run_eval import load_questions, parse_gold, recall_at_k

CHUNKS = Path("data/processed/chunks.jsonl")


def test_questions_40_with_confirmed_alternatives():
    qs = {q["id"]: q for q in load_questions()}
    assert sorted(qs) == list(range(1, 41))
    assert sum(q["type"] == "단일" for q in qs.values()) == 24 and sum(q["type"] == "복합" for q in qs.values()) == 16
    assert qs[2]["gold_chunk_ids"] == "04_0003|17_0002|21_0001"            # 15_0001은 제외 확정
    assert parse_gold(qs[14]["gold_chunk_ids"]) == [["08_0002", "20_0001", "20_0007"], ["08_0004", "08_0006", "20_0001", "20_0007"], ["06_0004", "08_0006"]]
    assert "19_0001" not in qs[14]["gold_chunk_ids"] and "20_0001" not in qs[9]["gold_chunk_ids"]   # 1,610명·204호 없는 청크는 대체 근거 아님
    assert "21_0001 한 청크로 두 묶음이 모두 충족됨" in qs[36]["note"]
    assert "근거 인용 정확성 시험" in qs[23]["note"]
    assert all("확정(권아름, 2026-12-05" in qs[i]["note"] for i in range(21, 41))


def test_one_chunk_can_satisfy_both_groups_of_q36():
    gold = parse_gold("04_0003|21_0001|17_0002;21_0001")
    assert recall_at_k(["21_0001"], gold, 5) == 1.0            # 한 청크로 두 칸이 모두 충족
    assert recall_at_k(["04_0003"], gold, 5) == 0.5


def test_gold_chunks_exist():
    if not CHUNKS.exists():
        pytest.skip("python -m src.ingest 를 먼저 실행")
    ids = {json.loads(l)["chunk_id"] for l in CHUNKS.read_text(encoding="utf-8").splitlines()}
    for q in load_questions():
        for grp in parse_gold(q["gold_chunk_ids"]):
            assert set(grp) <= ids, q["id"]


def test_out_of_scope_8_questions_confirmed():
    ws = openpyxl.load_workbook("eval/questions_out_of_scope.xlsx").active
    rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if r[1]]
    assert [r[0] for r in rows] == list(range(1, 9)) and all(r[4] == "O" for r in rows)
    assert rows[5][1] == "AI정부24의 2027년 목표 이용자 수는 몇 명인가요?"
    text16 = Path("data/processed/16.md").read_text(encoding="utf-8") if Path("data/processed/16.md").exists() else ""
    assert "목표" not in text16 and "2027" not in text16          # 16번 문서에 정말 없는 정보여야 범위 밖 질문
