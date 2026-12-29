"""固定兩份英文財報的元件評估，非自由提問端到端分數。"""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from filing_store import ROOT, bootstrap, open_store, pages
from filing_views import Snapshot
from financial_calculator import calculate
from financial_facts import extract_fact

FILES = {
    "2330": ("2330_25Q4.pdf", "cbd5645aed3df57a59beb942110ec251a45c6407c401f8813cff4942e4503e35"),
    "2454": ("2454_25Q4_en.pdf", "35dd2a919d165b0786f00463dc74a2232731ad45707ed91243545db66f92516c"),
}
# 直接抄錄兩份第一頁的欄位，順序統一為本季、前季、去年同期。不可從受測索引產生答案。
GOLD = {
    "2330": {
        "revenue": ("Net Revenue", "1,046.09 989.92 868.46"),
        "gross": ("Gross Profit", "651.99 588.54 512.38"),
        "operating": ("Operating Income", "564.90 500.69 425.71"),
        "gross_margin": ("Gross Margin", "62.3% 59.5% 59.0%"),
        "operating_margin": ("Operating Margin", "54.0% 50.6% 49.0%")},
    "2454": {
        "revenue": ("Net Sales", "150,188 142,097 138,043"),
        "gross": ("Gross profit", "69,281 66,112 67,001"),
        "operating": ("Operating income", "21,850 22,188 21,412"),
        "net_income": ("Net income", "23,074 25,451 23,941")}}
PERIODS = ("2025Q4", "2025Q3", "2024Q4")
NAMES = {"2330": "台積電", "2454": "聯發科"}
TOPICS = dict(revenue="營收", gross="毛利", operating="營業利益", gross_margin="毛利率",
              operating_margin="營業利益率", net_income="淨利")


def verify_gold():
    for ticker, (name, digest) in FILES.items():
        raw = Path(name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(name)
        lines = pages(raw)[0].splitlines()
        for label, values in GOLD[ticker].values():
            row, = [s[len(label)+1:].split() for s in lines if s.startswith(label + " ")
                    and s[len(label)+1:][:1].isdigit()]
            columns = (0, 1, 2) if ticker == "2330" else (0, 4, 1)
            if [row[i] for i in columns] != values.split():
                raise ValueError(label)


def fmt(n, unit):
    return f"{n.normalize():f} {unit}"


def make(keys, cutoff=None):
    labels, amounts, sources = [], [], []
    for ticker, metric, period in keys:
        labels.append(f"{NAMES[ticker]} {period} {TOPICS[metric]}")
        label, values = GOLD[ticker][metric]
        raw = values.split()[PERIODS.index(period)]
        rate = raw.endswith("%")
        amounts.append(Decimal(raw.rstrip("%").replace(",", "")) * (1000 if ticker == "2330" and not rate else 1))
        sources.append(dict(file=FILES[ticker][0], page=1, row=label, published=None, period=period))
    pair = len(keys) == 2
    op = ("percentage_point_difference" if rate else "difference") if pair else "lookup"
    unit = ("百分點" if pair else "%") if rate else "TWD million"
    question = " 與 ".join(labels) + (("相差幾個百分點？" if rate else "差額是多少？") if pair else "是多少？")
    value = abs(amounts[0] - amounts[1]) if pair else amounts[0]
    return dict(user_input=(f"截至 {cutoff}，" if cutoff else "") + question,
                reference="資料不足" if cutoff else fmt(value, unit), keys=keys, as_of=cutoff,
                expected_evidence=[] if cutoff else sources, tool=op, refuse=bool(cutoff))


def cases():
    rows = []
    for ticker, metrics in GOLD.items():
        for metric in metrics:
            keys = [(ticker, metric, p) for p in PERIODS]
            rows.extend(make([key]) for key in keys)
            rows.extend(make([keys[0], key]) for key in keys[1:])
            rows.append(make([keys[0]], "2024-12-31"))
    for metric in ("revenue", "gross", "operating"):
        for period in PERIODS[:2]:
            rows.append(make([(t, metric, period) for t in GOLD]))
    return rows


def assess(row, response, supported, leaked):
    return not leaked and (row["refuse"] or supported) and response == row["reference"]


def lookup(view, key, vector, k, hybrid):
    ticker, metric, period = key
    where = {"ticker": ticker}
    result = view.query(query_embeddings=[vector], where=where, n_results=k)
    docs, metas = result["documents"][0], result["metadatas"][0]
    item = dict(company=NAMES[ticker], topic=TOPICS[metric], period=period, evidence_id=":".join(key))
    if hybrid:
        docs, metas = view.augment(item, where, docs, metas)
    item.update(retrieved_contexts=docs, metadata=metas)
    fact = extract_fact(item, ticker + ".TW")
    item["financial_fact"] = fact
    if fact:
        unit = fact["unit"]
        item["answer"] = fact["value"] + "%" if unit == "%" else f'NT${fact["value"]} {unit}'
    return item


def score(row, items):
    contexts, citations, evidence = [], [], {}
    for item in items:
        contexts.extend(item["retrieved_contexts"])
        fact = item["financial_fact"]
        if fact:
            src = fact["source"]
            idx = src["context_index"]
            meta = item["metadata"][idx]
            if src["original_text"] in item["retrieved_contexts"][idx]:
                citations.append((meta["file_name"], meta["page"], meta["chunk_index"], src["original_text"]))
                evidence[item["evidence_id"]] = item
    response = "資料不足"
    if len(evidence) == len(items):
        if len(items) == 1:
            f = items[0]["financial_fact"]
            value = Decimal(f["value"]) * (1000 if f["unit"] == "billion" else 1)
            response = fmt(value, "%" if f["unit"] == "%" else f'{f["currency"]} million')
        else:
            result = calculate(row["tool"], evidence, list(evidence))["calculation_results"]
            if result:
                r = result[0]
                response = fmt(r["result"], r["unit"] if not r["currency"] else r["currency"] + " " + r["unit"])
    supported = len(citations) == len(items) and all(
        c[:2] == (s["file"], s["page"]) and s["row"].lower() in c[3].lower()
        for c, s in zip(citations, row["expected_evidence"]))
    leaked = bool(row["as_of"] and contexts)
    return dict(**row, response=response, retrieved_contexts=list(dict.fromkeys(contexts)), citations=citations,
                passed=assess(row, response, supported, leaked), leaked=leaked)


def run():
    verify_gold()
    store = open_store(ROOT / "benchmark-v1", write=True)
    for doc in bootstrap():
        if doc["path"] == FILES[doc["ticker"]][0]:
            store.ingest(doc)
    rows = cases()
    keys = list(dict.fromkeys(key for row in rows for key in row["keys"]))
    vectors = dict(zip(keys, store.encode([f"{NAMES[t]} {p} {TOPICS[m]}" for t, m, p in keys]), strict=True))
    views = {}
    for cutoff in (None, "2024-12-31"):
        view = Snapshot(store, cutoff)
        if not cutoff and len(view.revisions) != 2:
            raise ValueError("基準庫版本數不符")
        views[cutoff] = view
    for k in (5, 10, 20):
        for hybrid in (False, True):
            results = []
            for row in rows:
                start = perf_counter()
                items = [lookup(views[row["as_of"]], key, vectors[key], k, hybrid) for key in row["keys"]]
                result = score(row, items)
                result["retrieval_calculation_ms"] = (perf_counter()-start)*1000
                results.append(result)
            name = f"bench-{'hybrid' if hybrid else 'vector'}-{k}"
            (ROOT / (name + ".json")).write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
            print(name, sum(r["passed"] for r in results), len(results), "leaked", sum(r["leaked"] for r in results))


if __name__ == "__main__":
    run()
