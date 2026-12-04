from eval.run_verifier_eval import load_pairs, tabulate, verify_pair


def test_load_pairs_is_20_with_10_each():
    p = load_pairs()
    assert len(p) == 20 and sum(x["label"] == "뒷받침함" for x in p) == 10


def test_tabulate_counts_miss_and_over_reject():
    rows = [{"label": "뒷받침함", "verdict": "통과"}, {"label": "뒷받침함", "verdict": "거름"},
            {"label": "뒷받침 안 함", "verdict": "통과"}, {"label": "뒷받침 안 함", "verdict": "거름"}]
    t = tabulate(rows)
    assert t["accuracy"] == 0.5 and len(t["miss"]) == 1 and len(t["over_reject"]) == 1


def test_number_change_is_rejected_by_code_without_llm():
    r = verify_pair(None, "예산은 86조 2,917억 원으로 확정됐다.", "예산은 86조 2,971억 원으로 확정됐다.")
    assert r["verdict"] == "거름" and r["llm_calls"] == 0
