"""有明確研究意圖時，從本機季報建立可追溯的時間序列。"""
import asyncio
import re
from collections import defaultdict
from decimal import Decimal, localcontext

from entity_normalizer import StockEntityNormalizer
from financial_analyst import select_sources, section_claim
from financial_facts import LABELS, extract_fact
from health_analysis import augment, health
from research_tables import table_evidence
from management_analysis import management
from valuation_analysis import valuation


MODES = {
    'multi_source': r'整合研究|跨來源研究|交叉驗證|月營收.*(?:季報|法說)|(?:季報|法說).*月營收',
    'snapshot': r'TWSE\s*快照|證交所快照',
    'transcript_search': r'法說會逐字稿\s*[:：]',
    "report": r"投資(?:研究|分析)?報告|研究報告|匯出報告|investment (?:research )?report|equity research report|export report",
    "auto": r"自主研究|深度研究|投資分析|長期投資|值得投資|反方論點|autonomous research|deep research|investment analysis",
    "valuation": r"估值|本益比|股價淨值比|合理價|現金流折現|valuation|DCF|(?<![a-z])p/?[eb](?![a-z])",
    "management": r"法說會|財測|管理層|風險分析|風險揭露|指引|earnings call|guidance|management outlook|risk analysis",
    "peer": r"同業比較|競爭力|競爭優勢比較|產業相對|比較.*(?:財務表現|營運表現)|peer comparison|competitive analysis",
    "health": r"健檢|財務健康|償債能力|營運效率|獲利能力|負債比率|流動比率|RO[AE](?![a-z])|financial health",
    "trend": r"趨勢|轉折|跨季|trend|(?:最近|過去|近)\s*[一二三四五六七八九十兩\d]+\s*季.*(?:走勢|分析)",
}
METRICS = {"revenue": "營收", "gross_margin": "毛利率"}
NORMALIZER = StockEntityNormalizer()


def route(state):
    if state.get("reuse_evidence"):
        return "calculator"
    return "quarterly_research" if modes(state["question"]) else "intent_router"


def modes(question):
    return [key for key, pattern in MODES.items() if re.search(pattern, question, re.I)]


def shift(period, offset):
    year, quarter = divmod(int(period[:4]) * 4 + int(period[-1]) - 1 + offset, 4)
    return f"{year}Q{quarter + 1}"


def window(question, latest, default=4):
    text = question.upper().translate(str.maketrans("一二三四五六七八九兩", "1234567892"))
    text = re.sub(r"(20\d\d)\s*年?\s*(?:第|Q)\s*(\d)季?", r"\1Q\2", text)
    text = re.sub(r"(20\d\d)(Q[1-4])\s*[-~至到～]\s*Q([1-4])", r"\1\2-\1Q\3", text)
    if re.search(r"Q(?:[05-9]|\d{2})|十季|(?<!\d)20\d\d年(?!Q)", text):
        return []
    anchors = sorted(set(re.findall(r"20\d\dQ[1-4]", text)))
    count = re.search(r"(?:最近|過去|近|LAST|PAST)\s*(\d+)\s*(?:季|QUARTERS?)", text)
    end = anchors[-1] if anchors else latest
    if not end or (not anchors and re.search(r"(?<!\d)20\d\d(?!\d)|Q[1-4]", text)):
        return []
    size = int(count[1]) if count else default
    if len(anchors) > 1:
        size = (int(end[:4]) - int(anchors[0][:4])) * 4 + int(end[-1]) - int(anchors[0][-1]) + 1
    return [shift(end, 1 - size + i) for i in range(size)] if 1 <= size <= 12 else []


def read_book(collection, ticker, inventory=False):
    # 先以公司精確過濾，再分季檢查 chunk 唯一性。不可用本機日期推測最新財報。
    rows = collection.get(where={"ticker": ticker.split('.')[0]}, include=["metadatas"] if inventory else ["documents", "metadatas"])
    if inventory:
        return {f'{m["year"]}{m["quarter"]}' for m in rows["metadatas"] if m and
                str(m.get("ticker")) == ticker.split('.')[0] and re.fullmatch(r'20\d\dQ[1-4]', f'{m.get("year")}{m.get("quarter")}')}
    grouped = defaultdict(lambda: {"documents": [], "metadatas": []})
    for text, meta in zip(rows["documents"], rows["metadatas"], strict=True):
        if not meta:
            continue
        period = f'{meta.get("year")}{meta.get("quarter")}'
        if re.fullmatch(r"20\d\dQ[1-4]", period):
            grouped[period]["documents"].append(text)
            grouped[period]["metadatas"].append(meta)
    return {p: select_sources(rows, ticker, p) for p, rows in grouped.items()}


def facts_for(ticker, period, sources, keys):
    item = dict(company=ticker, period=period, retrieved_contexts=[s[0] for s in sources],
                metadata=[s[1] for s in sources])
    result = {}
    for key in keys:
        fact = extract_fact(dict(item, topic=key), ticker)
        if fact and fact["metric"] == key:
            result[key] = fact
    return result


def cite(fact):
    if "operands" in fact:
        a, b = fact["operands"]
        refs = list(dict.fromkeys(re.findall(r"〔[^〕]+〕", cite(a) + cite(b))))
        return "（" + fact["formula"] + "）" + "".join(refs)
    src = fact["source"]
    indices = src.get("chunks", src.get("chunk_indices", [src["chunk_index"]]))
    return "".join(f'〔{fact["ticker"]} {src["document_period"]}，chunk {i}〕' for i in indices)


def amount(fact):
    return Decimal(fact["value"]) * (1000 if fact["unit"] == "billion" else 1)


def change(now, prior):
    if not now or not prior or any(now[k] != prior[k] for k in ("ticker", "metric", "currency")):
        return None
    with localcontext() as ctx:
        ctx.prec = 50
        if now["unit"] == prior["unit"] == "%":
            return amount(now) - amount(prior)
        if (not now["currency"] or not {now["unit"], prior["unit"]} <= {"million", "billion"}
                or amount(prior) <= 0):
            return None
        return (amount(now) - amount(prior)) * 100 / amount(prior)


def display(fact):
    if "operands" in fact:
        return f'{Decimal(fact["value"]):.2f}%' + cite(fact)
    return f'{fact["currency"] or ""} {fact["value"]} {fact["unit"]}'.strip() + cite(fact)


def derive_margins(book):
    # 僅用同公司、同季、同幣別金額推算；不冒充財報原列百分率。
    with localcontext() as ctx:
        ctx.prec = 50
        for period, row in book.items():
            b = row.get("revenue")
            if not b or not b["currency"] or amount(b) <= 0:
                continue
            for key, title in (("gross", "毛利"), ("operating", "營業利益")):
                a = row.get(key)
                metric = key + "_margin"
                if (metric in row or not a or a["period"] != period or b["period"] != period
                        or a["ticker"] != b["ticker"] or a["currency"] != b["currency"]
                        or not {a["unit"], b["unit"]} <= {"million", "billion"}):
                    continue
                row[metric] = dict(ticker=a["ticker"], period=period, metric=metric,
                                   value=str(amount(a) * 100 / amount(b)), unit="%", currency=None,
                                   formula=title + " ÷ 營收", operands=[a, b])


def trend(ticker, periods, facts, sources, question):
    lines, missing = [f"### {ticker}｜季度趨勢（季增及年增）"], []
    keys = [k for k, pat in [("revenue", "營收|收入|revenue|sales"), ("gross_margin", "毛利率|gross margin")]
            if re.search(pat, question, re.I)] or list(METRICS)
    for key in keys:
        lines.append("**" + METRICS[key] + "**")
        last = None
        for period in periods:
            current = facts[period].get(key)
            label = period + " " + METRICS[key]
            if not current:
                missing.append(label)
                last = None
                continue
            parts = [period + "：" + display(current)]
            for offset, title in ((-1, "QoQ"), (-4, "YoY")):
                base = shift(period, offset)
                prior = facts.get(base, {}).get(key)
                delta = change(current, prior)
                if delta is None:
                    missing.append(f"{label} {title}（{base} 缺值或不可比）")
                else:
                    unit = " 個百分點" if current["unit"] == "%" else "%"
                    parts.append(f"{title} {delta:+.2f}{unit}（基期 {base}）" + cite(prior))
                if offset == -1:
                    if last is not None and delta is not None and last * delta < 0:
                        parts.append("由升轉降" if delta < 0 else "由降轉升")
                    last = delta
            lines.append("；".join(parts))
            if re.search("動能|原因|驅動|driver", question, re.I):
                section = "revenue_drivers" if key == "revenue" else "margin_drivers"
                claim = section_claim(section, ticker, period, sources.get(period, []))
                if claim:
                    q = claim["quotes"][0]
                    lines.append(f'> {q["original_text"]}〔{ticker} {period}，chunk {q["chunk_index"]}〕')
                else:
                    missing.append(label + "動因")
    return lines, missing


def finish(lines, missing):
    if missing:
        lines.append("**證據不足或不可比**：" + "、".join(dict.fromkeys(missing)))
    return dict(final_answer="\n\n".join(lines), missing_information=missing, sufficient=not missing,
                failure_type="missing_evidence" if missing else "none")


def collect(ticker, periods, sources, plan):
    # 只用截至分析終點已發布的季報，缺文件可取後續季報明列的比較期欄位。
    needed = {shift(p, n) for p in periods for n in (0, -1, -4)}
    if "valuation" in plan:
        needed.update(shift(periods[-1], -i) for i in range(4))
    facts = {}
    for period in sorted(needed):
        contexts = sources.get(period) or [s for p in sorted(sources) if period < p <= periods[-1] for s in sources[p]]
        keys = LABELS if "health" in plan and sources.get(period) else {"revenue", "gross_margin", "operating_margin", "gross", "operating"}
        if "valuation" in plan:
            keys = set(keys) | {"eps", "basic_eps", "diluted_eps", "fcf", "equity"}
        facts[period] = facts_for(ticker, period, contexts, keys)
        if "health" in plan and sources.get(period):
            facts[period].update(augment(ticker, period, sources[period], facts[period]))
        # 交叉比對完整表格和單段原文，衝突不可任選一方。
        for key, extra in table_evidence(ticker, period, contexts, ("gross", "operating", "gross_margin", "operating_margin", "revenue")).items():
            existing = facts[period].get(key)
            if not existing:
                facts[period][key] = extra
            elif existing["currency"] != extra["currency"] or amount(existing) != amount(extra):
                del facts[period][key]
    return facts


def analyze(ticker, periods, sources, question, plan, facts):
    lines, missing = [], []
    if "trend" in plan:
        lines, missing = trend(ticker, periods, facts, sources, question)
    if "valuation" in plan:
        ttm = [shift(periods[-1], i) for i in range(-3, 1)]
        rows, gaps = valuation(ticker, ttm, facts, question)
        lines.extend(rows)
        missing.extend(gaps)
    if "management" in plan:
        with localcontext() as ctx:
            ctx.prec = 50
            rows, gaps = management(ticker, periods, sources, facts)
        lines.extend([f"### {ticker}｜管理層與風險（未檢出不代表不存在）", *rows])
        missing.extend(gaps)
    if "health" in plan:
        for period in (periods[-1:] if "report" in plan else periods):
            rows, gaps = health(ticker, period, facts[period], facts[shift(period, -1)])
            lines.extend([f"### {ticker} {period}｜財務健檢", *rows])
            missing.extend(f"{period} {x}" for x in gaps)
    return lines, missing


async def research(state, collection):
    question = state["question"]
    # 數字假設可能和股票代號或年份相同，不可當成公司或財報期間。
    scope = re.split(r"\s+[^\s=＝]+[=＝]", question, maxsplit=1)[0]
    entities = NORMALIZER.extract_entities_from_text(scope) or NORMALIZER.extract_entities_from_text(state.get("standalone_question", "") if scope == question else "")
    tickers = [e["canonical_ticker"] for e in entities]
    plan = modes(question)
    if 'multi_source' in plan:
        from multi_research import run
        return finish(*await asyncio.to_thread(run, question, tickers, window))
    if 'snapshot' in plan or 'transcript_search' in plan:
        from research_sources import evidence_search
        return finish(*await asyncio.to_thread(evidence_search, question, tickers, collection, window))
    full = "report" in plan
    auto = "auto" in plan or full
    lines, missing = [], []
    if auto:
        from autonomous_research import design, investigate, arguments, TASKS
        if len(tickers) == 1 and ("peer" in plan or "競爭優勢" in question):
            missing.append("未指定同業樣本，不推定產業地位")
        plan = design(plan, len(tickers))
        lines.append("**研究計畫**：" + " → ".join(TASKS[k] for k in plan) + " → 正反檢驗")
        if full:
            plan.append("report")
    if len(tickers) > 1 and "valuation" in plan and scope != question:
        return finish([], ["估值假設限單一公司，不可將同一組股價及股數套用到不同公司"])
    if not tickers or ("peer" in plan and len(tickers) < 2):
        return finish([], ["同業比較需指定至少兩家可識別公司" if "peer" in plan else "需指定可識別公司"])
    rows = await asyncio.gather(*(asyncio.to_thread(read_book, collection, t, auto) for t in tickers))
    books = dict(zip(tickers, rows, strict=True))
    common = set.intersection(*(set(b) for b in rows))
    latest = max(common, default=None) or max((p for b in rows for p in b), default=None)
    many = "trend" in plan or re.search(r"歷史財測|財測.*實績|guidance.*actual", question, re.I)
    periods = window(scope, latest, 4 if many else 1)
    if not periods:
        return finish([], ["無季報或期間不明；請用 YYYYQn，最多連續十二季"])
    if auto:
        studies = await asyncio.gather(*(investigate(collection, t, periods, plan, books[t]) for t in tickers))
        facts = {}
        for t, (sources, values, trace, gaps) in zip(tickers, studies, strict=True):
            books[t], facts[t] = sources, values
            derive_margins(values)
            lines.append(trace)
            missing.extend(gaps)
            if not full:
                lines.extend(arguments(t, periods[-1], values))
    else:
        data = await asyncio.gather(*(asyncio.to_thread(collect, t, periods, books[t], plan) for t in tickers))
        facts = dict(zip(tickers, data, strict=True))
        for values in data:
            derive_margins(values)
    for ticker in tickers:
        report, gaps = analyze(ticker, periods, books[ticker], question, plan, facts[ticker])
        lines.extend(report)
        missing.extend(f"{ticker} {gap}" for gap in gaps)
    if "peer" in plan:
        from peer_analysis import peers
        report, gaps = peers(facts, periods)
        lines.extend(report)
        missing.extend(gaps)
    if full:
        from investment_report import compose
        result = finish([], missing)
        result["final_answer"] = compose(periods, facts, lines, missing)
        return result
    return finish([f"資料期間：{periods[0]} 至 {periods[-1]}（依本機財報，非即時資料）", *lines], missing)
