import json

import pytest

from eval.judge import CRITERIA, JUDGE_PROMPT, average, find_drops, parse_scores, total
from eval.run_judge import expected_calls


def reply(**scores):
    return json.dumps({k: {"reason": "r", "score": scores.get(k, 5)} for k in CRITERIA})


def test_parse_ok_with_wrapping():
    out = parse_scores("설명\n```json\n" + reply(accuracy=3) + "\n```")
    assert out["accuracy"]["score"] == 3 and set(out) == set(CRITERIA)


@pytest.mark.parametrize("bad", [0, 6, 3.5, "4", True, None])
def test_parse_rejects_bad_score(bad):
    data = json.loads(reply()); data["format"]["score"] = bad
    with pytest.raises(ValueError):
        parse_scores(json.dumps(data))


def test_parse_rejects_missing_criterion_and_non_json():
    data = json.loads(reply()); del data["no_promise"]
    with pytest.raises(ValueError):
        parse_scores(json.dumps(data))
    with pytest.raises(ValueError):
        parse_scores("점수는 5점입니다")


def test_average():
    avg = average([{k: 5 for k in CRITERIA}, {k: 3 for k in CRITERIA}])
    assert avg["accuracy"] == 4 and avg["total"] == 4
    assert average([])["total"] is None


def test_find_drops_flags_individual_drop_even_if_total_rises():
    base = {k: 3 for k in CRITERIA}
    v1 = {1: base, 2: base}
    v2 = {1: {**base, "accuracy": 2, "format": 5, "relevance": 5}, 2: {**base, "accuracy": 4}}
    drops = find_drops(v1, v2)
    assert [d["id"] for d in drops] == [1]
    assert drops[0]["drops"] == {"accuracy": (3, 2)} and drops[0]["total_v2"] > drops[0]["total_v1"]


def test_find_drops_only_common_ids():
    assert find_drops({1: {k: 3 for k in CRITERIA}}, {2: {k: 1 for k in CRITERIA}}) == []


def test_total():
    assert total({"accuracy": 4, "relevance": 4, "format": 2, "no_promise": 2}) == 3


def test_expected_calls():
    e = expected_calls(20)
    assert e["total_typical"] == 60 and e["total_max"] == 120 and e["agent_max"] == 80 and e["judge_max"] == 40


def test_prompt_has_examples_for_every_score_of_every_criterion():
    for crit in CRITERIA:
        block = JUDGE_PROMPT.split(f"[{crit} ")[1].split("\n\n")[0]
        for score in "54321":
            assert f"\n{score}: " in block, (crit, score)


def test_prompt_formats():
    JUDGE_PROMPT.format(question="q", gold_points="g", evidence="e", answer="a")
