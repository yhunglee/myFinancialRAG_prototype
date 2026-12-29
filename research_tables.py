"""以匯入器已知的逐字重疊長度，還原跨 chunk 的連續 Markdown 表格。"""
from financial_facts import extract_fact


def runs(sources):
    text, spans, last = "", [], None
    for doc, meta in sources:
        overlap = 0
        if (last and meta["chunk_index"] == last["chunk_index"] + 1
                and all(meta.get(k) == last.get(k) for k in ("ticker", "year", "quarter", "source", "file_name"))):
            for n in (150, 120):
                if len(doc) > n and len(text) >= n and text[-n:] == doc[:n] and len(set(doc[:n])) >= 5:
                    overlap = n
                    break
        if not overlap:
            if len(spans) > 1:
                yield text, spans
            text, spans = "", []
        start = len(text) - overlap
        text += doc[overlap:]
        spans.append((start, len(text), meta))
        last = meta
    if len(spans) > 1:
        yield text, spans


def table_evidence(ticker, period, sources, keys):
    # 不拼接任意相鄰文字。只讓表格解析器取值，原文保留所有落在引文範圍內的編號。
    merged = [(text, spans) for text, spans in runs(sources) if "|" in text]
    result = {}
    if not merged:
        return result
    docs = ["\n".join(line if "|" in line else "" for line in text.splitlines()) for text, _ in merged]
    for key in keys:
        # 一併重查所有原始片段，避免拼表結果繞過原有的衝突拒答。
        item = dict(company=ticker, period=period, topic=key,
                    retrieved_contexts=docs + [doc for doc, _ in sources],
                    metadata=[spans[0][2] for _, spans in merged] + [m for _, m in sources])
        fact = extract_fact(item, ticker)
        if not fact or fact["metric"] != key or fact["source"]["column"] is None:
            continue
        src = fact["source"]
        if src["context_index"] >= len(merged):
            continue
        text, spans = merged[src["context_index"]]
        quote = src["original_text"].strip("\n")
        if text.count(quote) != 1:
            continue
        start = text.index(quote)
        chunks = [m["chunk_index"] for a, b, m in spans if a < start + len(quote) and b > start]
        src.update(original_text=quote, chunks=chunks, chunk_index=chunks[0])
        result[key] = fact
    return result
