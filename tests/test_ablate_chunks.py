import numpy as np
import pytest

from RAGAS_folder import ablate_chunks as ab

from filing_store import chunks
from RAGAS_folder.ablate_chunks import split_page, visible, rerank, first_hit


def test_reference_chunking():
    text = ("a" * 510 + "\n") * 6
    assert list(split_page(text, 680, 120)) == list(chunks(text))


def test_overlap():
    assert list(split_page("abcdefgh", 4, 1)) == ["abcd", "defg", "gh"]
    assert list(split_page("abcdefgh", 4, 0)) == ["abcd", "efgh"]
    with pytest.raises(ValueError):
        list(split_page("text", 4, 4))


def test_scope_and_cutoff():
    query = "台積電 2025Q2 法說會"
    doc = dict(ticker="2330", period="2025Q2", kind="transcript", published="2025-07-01")
    assert visible(query, doc, "2025-07-01")
    assert not visible(query, doc, "2025-06-30")
    for change in (dict(published=None), dict(ticker="2454"), dict(period="2024Q2"), dict(kind="earnings")):
        assert not visible(query, doc | change, "2025-07-01")
    assert visible(query, doc | dict(published=None), None)


def test_rerank_only_dense_candidates_stable_ties():
    def predict(pairs):
        assert pairs == [("q", "c"), ("q", "a"), ("q", "b")]
        return [0, 1, 1]
    assert rerank("q", list("abcd"), [2, 0, 1], predict) == [0, 1, 2]


def test_full_quote_same_page_and_source():
    docs = [("one", dict(source="s", page=2)), ("two", dict(source="s", page=2)),
            ("one two", dict(source="s", page=1)), ("one two", dict(source="other", page=2)),
            ("one   two", dict(source="s", page=2))]
    ev = dict(quote="one two", page=2)
    assert first_hit(docs, range(4), ev, "s") is None
    assert first_hit(docs, range(5), ev, "s") == 5


def test_paired_scoring_keeps_gold_out_of_ranking(monkeypatch):
    question = "台積電 2025Q1 新聞稿"
    doc = dict(ticker="2330", period="2025Q1", kind="earnings", published="2025-04-01")
    docs = [(s, dict(source="s", page=1)) for s in ("wrong", "right", "other")]
    monkeypatch.setattr(ab, "pieces", lambda *_: docs)
    monkeypatch.setattr(ab, "CANDIDATES", 2)

    def predict(pairs):
        assert pairs == [(question, "wrong"), (question, "right")]
        return [0.1, 0.9]

    results = ab.experiment([(question, None)], [doc], [np.array([1, 0])],
                            lambda _: np.array([[1, 0], [0, 1], [-1, 0]]), predict, 680, 120)
    for quote, ranks in [("right", (2, 1)), ("other", (3, None)), ("missing", (None, None))]:
        rows = [dict(id="q", evidence=[dict(url="path", quote=quote)])]
        report = ab.evaluate(rows, {"path": "s"}, results)
        detail, = report["details"]
        assert (detail["dense"], detail["cross"]) == ranks
        assert report["counts"]["candidate_hits"] == int(quote == "right")
