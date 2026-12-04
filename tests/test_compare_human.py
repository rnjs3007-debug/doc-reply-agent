from eval.compare_human import classify, compare


def row(c, h, j):
    return {"id": 1, "criterion": c, "human": h, "judge": j, "human_reason": "", "judge_reason": ""}


def test_classify():
    assert classify(4, 4) == "일치"
    assert classify(4, 5) == "1점 차이" and classify(5, 4) == "1점 차이"
    assert classify(1, 3) == "2점 이상 차이"


def test_compare_counts_and_big():
    res = compare([row("accuracy", 5, 5), row("relevance", 3, 4), row("format", 2, 5), row("format", 4, 4)])
    assert res["count"] == {"일치": 2, "1점 차이": 1, "2점 이상 차이": 1}
    assert [r["criterion"] for r in res["big"]] == ["format"]
    assert res["by_criterion"]["format"]["2점 이상 차이"] == 1 and res["n"] == 4
