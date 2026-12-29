from pathlib import Path
import pytest
from filing_store import Store, bootstrap


class Index:
    def __init__(self):
        self.ids = set()

    def upsert(self, ids, **kwargs):
        self.ids.update(ids)

    def get(self, ids, **kwargs):
        return {"ids": list(self.ids.intersection(ids))}


def test_versions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    doc = bootstrap()[0] | dict(path="sample.pdf", published="2026-01-15")
    path = Path(doc["path"])
    path.write_bytes(b"first")
    index = Index()
    store = Store(tmp_path, index, lambda texts: [[1.] for _ in texts])
    parse = lambda raw: [raw.decode()]
    assert store.ingest(doc, parse) == 1
    assert store.ingest(doc, parse) == 0
    assert not store.visible("2026-01-14")
    first = store.visible("2026-01-15")
    assert len(first) == 1
    index.ids.clear()
    assert store.ingest(doc, parse) == 1
    path.write_bytes(b"revision")
    with pytest.raises(ValueError):
        store.ingest(doc, lambda raw: [])
    assert store.visible() == first
    assert store.ingest(doc | dict(published="2026-02-20"), parse) == 1
    assert store.visible() != first and store.visible("2026-02-19") == first
    assert store.ingest(doc | dict(published="2026-02-20"), parse) == 0


def test_unknown_date_and_invalid_period(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    doc = bootstrap()[0] | dict(path="sample.pdf")
    Path(doc["path"]).write_bytes(b"demo")
    store = Store(tmp_path, Index(), lambda texts: [[1.]])
    store.ingest(doc, lambda raw: ["test"])
    assert store.visible() and not store.visible("2030-01-01")
    with pytest.raises(ValueError):
        store.ingest(doc | dict(period="2025Q9"))
