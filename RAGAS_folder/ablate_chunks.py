"""CPU-only retrieval ablation. From repo root: python -m RAGAS_folder.ablate_chunks

Place config.json, tokenizer.json, tokenizer_config.json, special_tokens_map.json
and model.safetensors from CROSS_MODEL at CROSS_REV in .financial_data/ablation-model.
Uses manifest sources, not Chroma. Only question text is encoded; as_of gates visibility.
"""
from functools import lru_cache
from hashlib import sha256
from itertools import product
import json
import os
from pathlib import Path
from time import perf_counter

import numpy as np

from bench_attribution import scope, hit
from filing_store import ROOT, MODEL, pages
from filing_views import release_rows

CROSS_MODEL = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
CROSS_REV = "1427fd652930e4ba29e8149678df786c240d8825"
DENSE_REV = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
MODEL_DIR = ROOT / "ablation-model"
CANDIDATES = 30
KS = (1, 5, 10, 20)


def split_page(text, size, overlap):
    # Scale the production newline search window; 680/120 matches filing_store.chunks.
    minimum = max(1, size * 430 // 680)
    if not 0 <= overlap < minimum:
        raise ValueError("overlap must be less than minimum chunk length")
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = text.rfind("\n", start + minimum, end)
            if cut > start:
                end = cut
        yield text[start:end]
        if end == len(text):
            break
        start = end - overlap


def visible(question, doc, cutoff):
    filters = {key: value for term in scope(question)["$and"] for key, value in term.items()}
    kind = "release" if doc["kind"] == "earnings" else doc["kind"]
    return (filters["ticker"] == doc["ticker"] and filters["kind"] == kind
            and str(filters["year"]) + filters["quarter"] == doc["period"]
            and (not cutoff or bool(doc.get("published") and doc["published"] <= cutoff)))


@lru_cache(maxsize=None)
def source(path):
    file = Path(path).resolve()
    if not file.is_relative_to(ROOT.resolve()):
        raise ValueError(path)
    raw = file.read_bytes()
    texts = [raw.decode("utf-8-sig")] if file.suffix == ".txt" else pages(raw)
    return texts, sha256(raw).hexdigest()


def pieces(doc, size, overlap):
    texts, _ = source(doc["path"])
    for page, text in enumerate(texts, 1):
        for part in split_page(text, size, overlap):
            if part.strip():
                yield part, dict(source=doc["url"], page=page)
    if doc["kind"] in ("earnings", "release"):
        for row in release_rows(texts[0], doc["ticker"], doc["period"]):
            yield row, dict(source=doc["url"], page=1)


def rerank(question, texts, candidates, predict):
    scores = predict([(question, texts[i]) for i in candidates])
    if not np.isfinite(scores).all():
        raise ValueError("non-finite score")
    return [i for i, _ in sorted(zip(candidates, scores, strict=True), key=lambda p: -p[1])]


def first_hit(docs, order, ev, url):
    return next((n for n, i in enumerate(order, 1) if hit(*docs[i], ev, url)), None)


def experiment(queries, manifest, vectors, encode, predict, size, overlap):
    pools = {}
    results = []
    for (question, cutoff), vector in zip(queries, vectors, strict=True):
        key = tuple(i for i, doc in enumerate(manifest) if visible(question, doc, cutoff))
        if key not in pools:
            docs = [part for i in key for part in pieces(manifest[i], size, overlap)]
            if not docs:
                raise ValueError(f"empty scope: {question}")
            texts = [text for text, _ in docs]
            pools[key] = docs, texts, encode(texts)
        docs, texts, matrix = pools[key]
        order = np.argsort(-(matrix @ vector), kind="stable").tolist()
        start = perf_counter()
        cross = rerank(question, texts, order[:CANDIDATES], predict)
        results.append((docs, order, cross, perf_counter() - start))
    return results


def evaluate(rows, urls, results):
    details = []
    for row, (docs, order, cross, seconds) in zip(rows, results, strict=True):
        ev, = row["evidence"]
        url = urls[ev["url"]]
        details.append(dict(id=row["id"], pool=len(docs), seconds=seconds,
                            dense=first_hit(docs, order, ev, url),
                            cross=first_hit(docs, cross, ev, url),
                            candidates=order[:CANDIDATES], reranked=cross))
    counts = {mode: {k: sum(d[mode] is not None and d[mode] <= k for d in details)
                     for k in KS} for mode in ("dense", "cross")}
    counts["full_pool"] = sum(d["dense"] is not None for d in details)
    counts["candidate_hits"] = sum(d["cross"] is not None for d in details)
    return dict(counts=counts, details=details)


def main():
    os.environ.update(CUDA_VISIBLE_DEVICES="-1", HF_HUB_OFFLINE="1")
    import torch
    from sentence_transformers import SentenceTransformer, CrossEncoder

    start = perf_counter()
    torch.set_num_threads(6)
    with (MODEL_DIR / "model.safetensors").open("rb") as f:
        from hashlib import file_digest
        digest = file_digest(f, "sha256").hexdigest()
    if digest != "5daeca2481a76b5976a2bdc32f0a78532b6716da4f8cd3ff59460ef8d2f359b4":
        raise ValueError("wrong CrossEncoder weights")
    local = dict(device="cpu", local_files_only=True, trust_remote_code=False,
                 model_kwargs={"use_safetensors": True})
    dense = SentenceTransformer(MODEL, revision=DENSE_REV, **local)
    cross = CrossEncoder(str(MODEL_DIR.resolve()), max_length=512, **local)

    def encode(texts):
        return dense.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    def predict(pairs):
        return cross.predict(pairs, batch_size=12, show_progress_bar=False)

    gold = (ROOT / "gold300.json").read_bytes()
    rows = [r for r in json.loads(gold) if r["category"] == "earnings_call"]
    queries = [(r["question"], r["as_of"]) for r in rows]
    if len(rows) != 50 or len(set(queries)) != 50:
        raise ValueError("expected 50 distinct attribution queries")
    raw = (ROOT / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    urls = {d["path"]: d["url"] for d in manifest}
    report = dict(dense=MODEL, dense_rev=DENSE_REV, cross=CROSS_MODEL, cross_rev=CROSS_REV,
                  dense_max_length=dense.max_seq_length, cross_max_length=512,
                  device="cpu", candidates=CANDIDATES, gold_sha256=sha256(gold).hexdigest(),
                  manifest_sha256=sha256(raw).hexdigest(),
                  sources={path: source(path)[1] for path in urls}, runs={})
    vectors = encode([q for q, _ in queries])
    for size, overlap in product((680, 420), (120, 0)):
        results = experiment(queries, manifest, vectors, encode, predict, size, overlap)
        run = evaluate(rows, urls, results)
        report["runs"][f"{size}/{overlap}"] = run
        report["elapsed"] = perf_counter() - start
        (ROOT / "ablation-chunks.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(size, overlap, run["counts"], round(report["elapsed"], 1), flush=True)


if __name__ == "__main__":
    main()
