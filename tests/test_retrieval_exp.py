from eval.run_retrieval_exp import BM25, bigrams, rrf


def test_bigrams_split_korean_words():
    assert bigrams("예산은 86조") == ["예산", "산은", "86", "6조"]
    assert bigrams("가") == ["가"]


def test_bm25_prefers_matching_doc():
    docs = [bigrams("국방부 예산 총액"), bigrams("AI 챔피언 양성 계획")]
    s = BM25(docs).scores(bigrams("챔피언 양성"))
    assert s[1] > s[0]


def test_rrf_rewards_agreement():
    assert rrf([[1, 2, 3], [3, 1, 2]])[0] == 1
