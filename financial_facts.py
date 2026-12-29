"""從同一財報片段的原文或有表頭的表格擷取可稽核數字，不從模型答案猜來源。"""
from dataclasses import asdict, dataclass
from decimal import Decimal, localcontext
import re

from financial_calculator import FINANCIAL_NUMBER_PATTERN as NUMBER, growth_period, metric


@dataclass(frozen=True)
class Source:
    document_period: str
    chunk_index: int
    context_index: int
    original_text: str
    column: int | None = None


@dataclass(frozen=True)
class FinancialFact:
    company: str
    ticker: str
    period: str
    metric: str
    value: str
    unit: str
    currency: str | None
    source: Source


LABELS = {
    "revenue": ("net revenue", "net sales", "revenue"),
    "gross": ("gross profit",),
    "operating": ("operating income", "operating profit", "income from operations"),
    "gross_margin": ("gross margin", "gross profit margin", "毛利率"),
    "operating_margin": ("operating margin", "營業利益率", "營益率"),
}
PERIOD = re.compile(r"([1-4])Q\s*((?:20)?\d{2})\b", re.I)
MONEY = rf"(?:NT|US)\$\s*{NUMBER}\s+(?:million|billion)s?\b"


def period_of(match):
    return 2000 + int(match[2][-2:]), int(match[1])


def number(text, rate):
    if rate:
        match = re.fullmatch(rf"({NUMBER})\s*%", text)
        if match:
            return match[1].replace(",", ""), "%", None
    else:
        match = re.fullmatch(rf"(NT|US)\$\s*({NUMBER})\s+(million|billion)s?", text, re.I)
        if match:
            return match[2].replace(",", ""), match[3].lower(), "TWD" if match[1].upper() == "NT" else "USD"
    return None


def narrative(doc, name, target, report):
    rate = name.endswith("margin")
    labels = "|".join(map(re.escape, LABELS[name]))
    amount = rf"{NUMBER}\s*%" if rate else MONEY
    # 句首限定指標，避免把上一年度、部門或其他利潤數字誤歸到全公司。
    pattern = re.compile(rf"^(?:[-•]\s*(?:l\s+)?)?(?:{labels})\s+was\s+({amount})(?=$|[.,;\s])", re.I)
    section = None
    for raw in doc.splitlines():
        line = raw.strip()
        if re.search(r"\b(?:Full Year|Fiscal Year)\s+20\d\d", line, re.I):
            section = "annual"
        heading = re.search(r"(First|Second|Third|Fourth) Quarter (20\d\d)", line, re.I)
        if heading:
            section = int(heading[2]), ("first", "second", "third", "fourth").index(heading[1].lower()) + 1
        if section == "annual":
            continue
        match = pattern.match(line)
        if not match:
            continue
        sentence = re.split(r"(?<=[.!?])\s+|;", line, maxsplit=1)[0]
        suffix = sentence[match.end():]
        explicit = re.match(r"\s+in\s+(.+)", suffix, re.I)
        # 同一季報可能同列全年資料；無季度標題時，至少要有季比較標記。
        period = section or (report if PERIOD.search(suffix) else None)
        if explicit:
            label = PERIOD.match(explicit[1])
            period = period_of(label) if label else None
        if target == period and not re.search(r"\b(?:full year|annual|fiscal year)\b", sentence, re.I):
            yield number(match[1], rate), sentence, None
        # 比較期必須直接出現在該金額之後，不能借用其他數字的季度。
        for other in re.finditer(rf"\bfrom\s+({amount})\s+in\s+([1-4]Q\s*(?:20)?\d{{2}})\b", suffix, re.I):
            if target < report and period_of(PERIOD.fullmatch(other[2])) == target:
                yield number(other[1], rate), sentence, None


def table(doc, name, target):
    # 保留空欄位，避免聯發科表格的 YoY/QoQ 欄造成偏移。
    lines = doc.splitlines()
    header = None
    for index, line in enumerate(lines):
        cells = [c.strip() for c in line.split("|")]
        if any(PERIOD.fullmatch(c) for c in cells):
            header = index, cells
            continue
        if not header or index - header[0] > 25 or "|" not in line:
            header = None
            continue
        first = next((i for i, c in enumerate(cells) if c), None)
        if first is None or cells[first].lower() not in LABELS[name]:
            continue
        start, columns = header
        units = "\n".join(lines[max(0, start-1):start+1])
        for col, label in enumerate(columns):
            match = PERIOD.fullmatch(label)
            if not match or period_of(match) != target or col <= first or col >= len(cells):
                continue
            raw = cells[col]
            if name.endswith("margin"):
                parsed = number(raw, True)
            else:
                scales = set(re.findall(r"\b(million|billion)s?\b", units.lower()))
                twd = re.search(r"NT\$|New Taiwan dollars?", units, re.I)
                usd = re.search(r"US\$|US dollars?", units, re.I)
                if len(scales) != 1 or bool(twd) == bool(usd) or not re.fullmatch(NUMBER, raw):
                    continue
                parsed = raw.replace(",", ""), scales.pop(), "TWD" if twd else "USD"
            yield parsed, "\n".join(lines[max(0, start-1):index+1]), col


def extract_fact(item, ticker):
    """只接受已配對的公司和季度；重複片段合併，來源互相矛盾時拒算。"""
    topic = metric(item)
    name = next((k for k, labels in LABELS.items() if topic in labels), topic)
    target = growth_period(item.get("period"))
    contexts = item.get("retrieved_contexts") or []
    metadata = item.get("metadata") or []
    if name not in LABELS or not target or not target[1] or not ticker or len(contexts) != len(metadata):
        return None
    facts = {}
    for index, (doc, meta) in enumerate(zip(contexts, metadata)):
        if str(meta.get("ticker")) != ticker.split(".")[0] or not isinstance(meta.get("chunk_index"), int):
            continue
        document_period = f"{meta.get('year')}{meta.get('quarter')}"
        report = growth_period(document_period)
        if not report or report < target or not isinstance(doc, str):
            continue
        for parsed, quote, column in (*narrative(doc, name, target, report), *table(doc, name, target)):
            if parsed is None:
                continue
            value, unit, currency = parsed
            with localcontext() as ctx:
                ctx.prec = 50
                key = currency, Decimal(value) * (1000 if unit == "billion" else 1)
            source = Source(document_period, meta["chunk_index"], index, quote, column)
            facts.setdefault(key, FinancialFact(item["company"], ticker, item["period"], name, value, unit, currency, source))
    return asdict(next(iter(facts.values()))) if len(facts) == 1 else None
