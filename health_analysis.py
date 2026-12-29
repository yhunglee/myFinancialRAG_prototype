"""從已核對的季度事實編製財務健檢；不查資料庫、不呼叫模型。"""
from dataclasses import asdict
from decimal import Decimal, localcontext
import re

from financial_calculator import growth_period, normalize_financial_value_to_million
from financial_facts import FinancialFact, Source, extract_fact


_NAMES = {
    "revenue": "營收", "gross": "毛利", "operating": "營業利益", "net_income": "本期淨利",
    "parent_income": "歸母淨利", "assets": "總資產", "equity": "權益總額", "liabilities": "總負債",
    "current_assets": "流動資產", "current_liabilities": "流動負債",
    "ocf": "營業現金流", "capex": "資本支出", "fcf": "自由現金流",
    "gross_margin": "毛利率", "operating_margin": "營業利益率",
    "receivable_days": "應收帳款週轉天數", "inventory_days": "存貨週轉天數",
}
_UNITS = {"gross_margin": "%", "operating_margin": "%", "inventory_days": "天", "receivable_days": "天"}


def _checked(facts, ticker, period):
    valid = {}
    for key, fact in facts.items():
        if key not in _NAMES or not fact:
            continue
        source = fact.get("source") or {}
        if (fact.get("ticker") != ticker or fact.get("metric") != key or fact.get("period") != period
                or source.get("document_period") != period or not source.get("original_text")
                or not isinstance(source.get("chunk_index"), int)
                or not re.fullmatch(r"-?\d+(?:\.\d+)?", str(fact.get("value")))):
            continue
        if key in _UNITS:
            if fact.get("unit") != _UNITS[key] or fact.get("currency") is not None:
                continue
        elif fact.get("unit") not in ("million", "billion") or fact.get("currency") not in ("TWD", "USD"):
            continue
        valid[key] = fact
    return valid


def _operand(fact):
    source = fact["source"]
    chunks = source.get("chunks", source.get("chunk_indices", [source["chunk_index"]]))
    cites = "".join(f'〔{fact["ticker"]} {source["document_period"]}，chunk {i}〕' for i in chunks)
    unit = fact["unit"]
    suffix = {"天": " 天", "%": "%"}.get(unit, f' {fact["currency"]} {unit}')
    return f'{_NAMES[fact["metric"]]} {fact["value"]}{suffix}{cites}'


def _amount(fact):
    return normalize_financial_value_to_million(Decimal(fact["value"]), fact["unit"])


def health(ticker, period, facts, previous) -> tuple[list[str], list[str]]:
    """流量採單季、存量採季末；報酬率及週轉率用相鄰兩季末平均，不年化。"""
    target = growth_period(period)
    if not target or not target[1] or not ticker:
        return [], ["公司及季度"]
    year, q = target
    prior = f"{year}Q{q-1}" if q > 1 else f"{year-1}Q4"
    now = _checked(facts, ticker, period)
    opening = _checked(previous, ticker, prior)
    lines, missing = [], []

    def ratio(group, label, num, den, *, average=False, multiple=False):
        a, b = now.get(num), now.get(den)
        start = opening.get(den) if average else None
        operands = [a, b, start] if average else [a, b]
        if (not all(operands) or len({f["currency"] for f in operands}) != 1
                or _amount(b) <= 0 or (average and _amount(start) <= 0)):
            needed = [_NAMES[k] for k in (num, den) if k not in now]
            if average and not start:
                needed.append(f"期初{_NAMES[den]}（{prior}）")
            missing.append(f'{label}：' + ("、".join(needed) or "幣別不一致或分母非正"))
            return
        base, formula = _amount(b), _operand(b)
        if average:
            base = (_amount(start) + base) / 2
            formula = f"平均{_NAMES[den]}［（期初{_operand(start)}＋期末{formula}）÷ 2］"
        value = _amount(a) / base
        result = f"{value:.2f} 倍" if multiple else f"{value:.2%}"
        note = "（單季，未年化）" if average else ""
        lines.append(f"- **{group}｜{label}** {result}{note}：{_operand(a)} ÷ {formula}")

    with localcontext() as ctx:
        ctx.prec = 50
        for key, numerator in (("gross_margin", "gross"), ("operating_margin", "operating")):
            if key in now:
                lines.append(f"- **獲利能力**｜{_operand(now[key])}")
            else:
                ratio("獲利能力", _NAMES[key], numerator, "revenue")
        # 歸母淨利並非合併淨利，不能搭配含非控制權益的總權益計算 ROE。
        if "net_income" not in now and "parent_income" in now:
            ratio("獲利能力", "歸母淨利率", "parent_income", "revenue")
        else:
            ratio("獲利能力", "淨利率", "net_income", "revenue")
        ratio("財務槓桿", "負債比率", "liabilities", "assets")
        ratio("償債能力", "流動比率", "current_assets", "current_liabilities", multiple=True)
        if "ocf" in now:
            lines.append(f'- **現金流量**｜{_operand(now["ocf"])}')
        else:
            missing.append("營業現金流")
        cash, capex = now.get("ocf"), now.get("capex")
        if "fcf" in now:
            lines.append(f'- **現金流量**｜{_operand(now["fcf"])}')
        elif cash and capex and cash["currency"] == capex["currency"] and _amount(capex) >= 0:
            value = _amount(cash) - _amount(capex)
            lines.append(f'- **現金流量｜自由現金流** {value:,.2f} {cash["currency"]} million：'
                         f'{_operand(cash)} − {_operand(capex)}')
        else:
            missing.append("自由現金流（或同幣別營業現金流及資本支出金額）")
        for key in ("receivable_days", "inventory_days"):
            if key in now:
                lines.append(f"- **營運效率**｜{_operand(now[key])}")
        ratio("營運效率", "總資產週轉率", "revenue", "assets", average=True, multiple=True)
        ratio("報酬率", "股東權益報酬率（ROE）", "net_income", "equity", average=True)
        ratio("報酬率", "資產報酬率（ROA）", "net_income", "assets", average=True)
    return lines, missing


# 僅處理已知季度表格；連續編號不足以證明表格相連，還必須逐字吻合匯入時的重疊區。
_OVERLAP = 150
_TABLES = {
    "IV - 1. Quarterly Cash Flow Analysis (In NT$ billions)": {
        "Net Operating Sources/(Uses)": "ocf",
    },
    "III - 1. Liquidity Analysis (Balance Sheet Items) (In NT$ billions)": {
        "Total Current Assets": "current_assets", "Total Current Liabilities": "current_liabilities",
    },
}
_DAYS = {
    "receivable_days": r"Days of receivable (?:increased|decreased) \d+ days? to (\d+) days",
    "inventory_days": r"Days of inventory was flat at (\d+) days",
}


def _tables(sources, index, quarter):
    text, meta = sources[index]
    if not any(title in text for title in _TABLES):
        return
    ends = [(len(text), meta["chunk_index"])]
    for doc, other in sources[index+1:index+3]:
        overlap = text[-_OVERLAP:]
        if (other["chunk_index"] != ends[-1][1] + 1 or len(overlap) != _OVERLAP
                or "|" not in overlap or not doc.startswith(overlap)):
            break
        text += doc[_OVERLAP:]
        ends.append((len(text), other["chunk_index"]))

    rows = None
    offset = 0
    for line in text.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        cells = [c.strip() for c in line.strip().split("|")]
        if len(cells) != 6 or cells[0] or cells[-1]:
            rows = None
            continue
        title, *cols = cells[1:-1]
        if title in _TABLES:
            rows = None
            if (offset <= ends[0][0] and cols[0] == quarter and len(set(cols)) == 3
                    and all(re.fullmatch(r"[1-4]Q\d{2}", c) for c in cols)):
                rows = _TABLES[title]
                header = start
            continue
        if not rows or re.fullmatch(r"-+", title):
            continue
        if not all(re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", c.strip("()")) for c in cols):
            rows = None
            continue
        if title in rows and "(" not in cols[0] and ")" not in cols[0]:
            chunks = [chunk for end, chunk in ends if end > header]
            last = next(chunk for end, chunk in ends if end >= offset)
            yield rows[title], cols[0].replace(",", ""), text[header:offset].strip(), chunks[:chunks.index(last)+1]


def augment(ticker, period, sources, facts) -> dict:
    """補充明列季度的週轉天數與跨片段季度表；不覆寫原有事實或採信衝突值。"""
    if not ticker or not re.fullmatch(r"20\d{2}Q[1-4]", period or ""):
        return {}
    quarter = f"{period[-1]}Q{period[2:4]}"
    candidates = {}
    for doc, meta in sources:
        if (not isinstance(doc, str) or str(meta.get("ticker")) != ticker.split(".")[0]
                or f'{meta.get("year")}{meta.get("quarter")}' != period
                or not isinstance(meta.get("chunk_index"), int)):
            return {}
    for index, (doc, meta) in enumerate(sources):
        rows = list(_tables(sources, index, quarter))
        for raw in doc.splitlines():
            for name, pattern in _DAYS.items():
                match = re.fullmatch(pattern + rf" in {quarter}\.", " ".join(raw.split()))
                if match:
                    rows.append((name, match[1], raw.strip(), [meta["chunk_index"]]))
        for name, value, quote, chunks in rows:
            if facts.get(name):
                continue
            days = name in _DAYS
            source = Source(period, chunks[0], index, quote, None if days else 2)
            fact = asdict(FinancialFact(ticker, ticker, period, name, value,
                                        "天" if days else "billion", None if days else "TWD", source))
            if len(chunks) > 1:
                fact["source"]["chunk_indices"] = chunks
            candidates.setdefault(name, {}).setdefault(Decimal(value), fact)
    result = {key: next(iter(values.values())) for key, values in candidates.items() if len(values) == 1}
    if "ocf" in result:
        # 原擷取器可能因其他段落的數字矛盾而拒答；把完整表格併回所有原文再查一次。
        source = result["ocf"]["source"]
        item = dict(company=ticker, period=period, topic="operating cash flow",
                    retrieved_contexts=[d for d, _ in sources] + [source["original_text"]],
                    metadata=[m for _, m in sources] + [sources[source["context_index"]][1]])
        if not extract_fact(item, ticker):
            del result["ocf"]
    return result
