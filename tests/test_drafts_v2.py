"""시험지 확장 후보(eval/make_drafts_v2.py)가 약속한 구성과 근거를 지키는지 확인. 변환 결과(data/processed/chunks.jsonl)가 없으면 건너뜀."""
import json
import re
from pathlib import Path

import openpyxl
import pytest

from eval.make_drafts_v2 import NEW_Q, OOS, load_chunks, one_line

pytestmark = pytest.mark.skipif(not Path("data/processed/chunks.jsonl").exists(), reason="python -m src.ingest 먼저")


def test_new_questions_shape():
    assert len(NEW_Q) == 20 and len({q[0] for q in NEW_Q}) == 20
    assert min(q[0] for q in NEW_Q) == 21                                  # 기존 1~20과 번호가 겹치지 않음
    assert sum(1 for q in NEW_Q if q[1] == "복합") >= 6
    assert sum(1 for q in NEW_Q if q[5].startswith("혼동")) >= 10          # 새·기존 문서가 헷갈리게 만든 문항
    assert len(OOS) == 4


def test_gold_chunks_exist_and_contain_the_evidence():
    chunks = load_chunks()
    for qid, typ, q, gold, points, conf, pats in NEW_Q:
        ids = [i.strip() for part in re.split(r"[;|]", gold) for i in [part]]
        assert all(i in chunks for i in ids), (qid, gold)
        for pat in pats:       # 근거 표현이 정답 청크 중 하나에 실제로 있어야 한다
            assert any(re.search(pat, one_line(chunks[i]["text"])) for i in ids), (qid, pat)


def test_existing_chunk_ids_unchanged_after_adding_docs():
    """01~13번 청크 ID는 문서를 늘려도 바뀌지 않아야 기존 시험지 정답이 그대로 유효하다."""
    chunks = load_chunks()
    wb = openpyxl.load_workbook("eval/questions.xlsx")["questions"]
    for r in wb.iter_rows(min_row=2, values_only=True):
        if r[1] and r[3]:
            for cid in re.split(r"[;|]", r[3]):
                assert cid.strip() in chunks, cid
