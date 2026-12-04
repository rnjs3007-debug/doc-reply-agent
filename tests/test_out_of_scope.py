from eval.run_out_of_scope import classify, normal_pass_rate


def test_classify_score_first():
    assert classify(0.45, "통과해 버림", 0.5) == "점수로 걸러짐"
    assert classify(0.55, "통과해 버림", 0.5) == "통과해 버림"
    assert classify(0.55, "모델 판단으로 걸러짐", 0.5) == "모델 판단으로 걸러짐"


def test_normal_pass_rate_drops_as_threshold_rises():
    s = [0.4, 0.5, 0.6, 0.7]
    assert normal_pass_rate(s, 0.5) == 0.75
    assert normal_pass_rate(s, 0.6) == 0.5
