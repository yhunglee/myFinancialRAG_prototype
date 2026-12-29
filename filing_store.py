"""SQLite 管版本與可見性；Chroma 只提供候選片段，未完成的版本不可查。"""
import argparse
from datetime import date
from filing_views import release_rows, verified_rows
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import time

ROOT = Path(".financial_data")
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def bootstrap():
    return [dict(ticker=f[:4], period="2025Q4", kind="earnings", published=None,
                 url="repo:" + f, path=f, language="zh" if f == "2454_25Q4.pdf" else "en")
            for f in ("2330_25Q4.pdf", "2454_25Q4.pdf", "2454_25Q4_en.pdf")]


def pages(raw):
    import pypdfium2 as pdf
    with pdf.PdfDocument(raw) as doc:
        result = []
        for page in doc:
            text = page.get_textpage().get_text_bounded().replace("\r", "").strip()
            result.append(text)
            page.close()
        return result


def chunks(text):
    start = 0
    while start < len(text):
        end = min(start + 680, len(text))
        if end < len(text):
            cut = text.rfind("\n", start + 430, end)
            if cut > 0:
                end = cut
        yield text[start:end]
        if end == len(text):
            break
        start = end - 120


def open_store(root=ROOT, write=False):
    import chromadb
    root.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(root / "chroma"))
    collection = client.get_or_create_collection("filings_v1", embedding_function=None)
    encode = None
    if write:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(MODEL, local_files_only=True)
        encode = lambda texts: model.encode(texts, normalize_embeddings=True).tolist()
    return Store(root, collection, encode)


class Store:
    def __init__(self, root, index, encode):
        self.index, self.encode = index, encode
        self.db = sqlite3.connect(root / "filings.sqlite3", timeout=30)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS filings(
                id TEXT PRIMARY KEY, slot TEXT, ticker TEXT, period TEXT, kind TEXT,
                published TEXT, url TEXT, digest TEXT, parts INTEGER, path TEXT);
            CREATE INDEX IF NOT EXISTS by_slot ON filings(slot,published);
            CREATE TABLE IF NOT EXISTS failures(path TEXT, error TEXT, created DEFAULT CURRENT_TIMESTAMP);
        """)

    def visible(self, as_of=None):
        cutoff = date.fromisoformat(as_of).isoformat() if as_of else None
        # 歷史查詢排除未知日期；修訂不可覆蓋早期觀察者當時能看到的數值。
        return [r[0] for r in self.db.execute("""
            SELECT id FROM (SELECT id, row_number() OVER (
                PARTITION BY slot ORDER BY published DESC, rowid DESC) AS rank
                FROM filings WHERE ? IS NULL OR published <= ?) WHERE rank=1 ORDER BY id
        """, (cutoff, cutoff))]

    def ingest(self, doc, parse=pages):
        ticker, period, kind = (doc[k] for k in ("ticker", "period", "kind"))
        if not re.fullmatch(r"[0-9]{4,6}", ticker) or not re.fullmatch(r"20\d\dQ[1-4]", period):
            raise ValueError("公司或季度格式錯誤")
        published = date.fromisoformat(doc["published"]).isoformat() if doc.get("published") else None
        path = Path(doc["path"])
        if not path.resolve().is_relative_to(Path.cwd()):
            raise ValueError("禁止讀取專案外檔案")
        raw = path.read_bytes()
        # 新聞稿與同季的完整財務報告不是彼此的修訂版，兩者都應可查。
        if kind == 'earnings' and doc['url'].startswith(('https://www.sec.gov/', 'https://www.mediatek.com/')):
            kind = 'release'
        digest = sha256(raw).hexdigest()
        slot = ":".join([ticker, period, kind, doc.get("language", "en")])
        key = sha256(json.dumps([slot, digest, published, MODEL, 2]).encode()).hexdigest()
        old = self.db.execute("SELECT parts FROM filings WHERE id=?", (key,)).fetchone()
        def complete(n):
            ids = [f"{key}:{i}" for i in range(n)]
            return len(self.index.get(ids=ids, include=[])["ids"]) == n
        if old and complete(old[0]):
            return 0
        texts = [raw.decode('utf-8-sig')] if path.suffix.lower() == '.txt' else list(parse(raw))
        if kind in ('release', 'transcript') and doc['url'].startswith(('https://www.sec.gov/', 'https://www.mediatek.com/')):
            from sources_tw import verify
            if verify(ticker, period, kind, '\n'.join(texts)) != published:
                raise ValueError('文件公告日與清單不符')
        pieces = [(n, part) for n, text in enumerate(texts, 1) for part in chunks(text) if part.strip()]
        raw_count = len(pieces)
        if texts and kind == "earnings":
            pieces.extend((1, row) for row in verified_rows(texts[0], ticker, period))
        if texts and kind == 'release':
            pieces.extend((1, row) for row in release_rows(texts[0], ticker, period))
        if not pieces:
            raise ValueError("PDF 沒有可檢索文字")
        offset = {"earnings": 0, "transcript": 100000, "slides": 200000, "filing": 300000, "release": 400000}[kind]
        if doc.get("language", "en") == "zh":
            offset += 50000
        for start in range(0, len(pieces), 64):
            batch = pieces[start:start+64]
            texts = [text for _, text in batch]
            meta = [dict(ticker=ticker, year=int(period[:4]), quarter=period[4:], page=n,
                         source=doc["url"], file_name=path.name, kind=kind, revision=key,
                         published=published or "", chunk_index=offset+i, normalized_row=i >= raw_count)
                    for i, (n, _) in enumerate(batch, start)]
            self.index.upsert(ids=[f"{key}:{start+i}" for i in range(len(batch))],
                              documents=texts, metadatas=meta, embeddings=self.encode(texts))
        if not complete(len(pieces)):
            raise RuntimeError("向量索引不完整")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO filings VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (key, slot, ticker, period, kind, published, doc["url"], digest, len(pieces), str(path)))
        return len(pieces)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path, nargs="?")
    args = parser.parse_args()
    docs = json.loads(args.manifest.read_text(encoding="utf-8")) if args.manifest else bootstrap()
    store = open_store(write=True)
    failed = 0
    for doc in docs:
        for attempt in range(3):
            try:
                print(doc["path"], store.ingest(doc), flush=True)
                break
            except Exception as exc:
                if isinstance(exc, (OSError, sqlite3.OperationalError)) and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                with store.db:
                    store.db.execute("INSERT INTO failures(path,error) VALUES(?,?)", (doc.get("path"), str(exc)))
                print(doc.get("path"), exc)
                failed += 1
                break
    print("visible", len(store.visible()), "failed", failed)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
