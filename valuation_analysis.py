"""以同口徑季報及問題末尾的 key=value 假設計算估值；不查行情、不推測資金成本。

估值 股價=TWD120 股數=1億股 近四季EPS=TWD10 每股淨值=TWD20
DCF fcfe=USD100million shares=10million growth=4% discount=9% terminal=2% years=5 bear=1% bull=7% step=1%
"""
from dataclasses import dataclass
from decimal import Decimal, localcontext
import re


_FIELDS = {
    "price": "股價 市價 現價 price market_price", "shares": "股數 流通股數 流通在外股數 shares",
    "ttm_eps": "近四季EPS TTMEPS ttm_eps", "bvps": "每股淨值 bvps",
    "fcfe": "股東自由現金流 年度股東自由現金流 fcfe", "fcf": "自由現金流 年度自由現金流 fcf",
    "growth": "成長率 基準成長率 growth base", "discount": "折現率 股權成本 discount discount_rate",
    "terminal": "永續成長率 終值成長率 terminal terminal_growth", "years": "年數 預測年數 years",
    "bear": "悲觀成長率 悲觀 bear bear_growth", "bull": "樂觀成長率 樂觀 bull bull_growth",
    "step": "折現變動 敏感度步長 step",
}
_ALIASES = {alias.lower(): key for key, names in _FIELDS.items() for alias in names.split()}
_LABEL = {key: names.split()[0] for key, names in _FIELDS.items()}
_ASSIGN = re.compile(r"(?:^|[\s,;，；、。:：])(" + "|".join(_ALIASES) + r")\s*[=:：＝]\s*", re.I)
_SCALE = {"": 1, "萬": 10**4, "百萬": 10**6, "千萬": 10**7, "億": 10**8, "十億": 10**9,
          "million": 10**6, "billion": 10**9}
_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3}){1,7}|[0-9]{1,24})(?:\.[0-9]{1,10})?"
_CURRENCY = r"(twd|ntd|nt\$|新[台臺]幣|[台臺]幣|usd|us\$|美元)"
_UNIT = "(" + "|".join(_SCALE) + ")"


@dataclass(frozen=True)
class _Money:
    value: Decimal
    currency: str
    source: str


def _parse(key, raw):
    raw = raw.lower()
    if key == "fcfe" and raw in ("ttm_fcf", "近四季fcf"):
        return "ttm_fcf"
    if key == "years":
        if re.fullmatch(r"[0-9]{1,2}年?", raw) and 1 <= int(raw.rstrip("年")) <= 30:
            return int(raw.rstrip("年"))
    elif key == "shares":
        match = re.fullmatch(rf"({_NUMBER})\s*{_UNIT}\s*股?", raw)
        if match:
            shares = Decimal(match[1].replace(",", "")) * _SCALE[match[2]]
            if shares > 0 and shares == int(shares):
                return shares
    elif key in ("price", "ttm_eps", "bvps", "fcfe", "fcf"):
        suffix = _UNIT if key in ("fcfe", "fcf") else r"(?:元|/股)?"
        match = re.fullmatch(rf"{_CURRENCY}\s*({_NUMBER})\s*{suffix}", raw)
        if match:
            currency = "USD" if match[1] in ("usd", "us$", "美元") else "TWD"
            value = Decimal(match[2].replace(",", "")) * _SCALE[match[3] if match.lastindex == 3 else ""]
            if value > 0:
                return _Money(value, currency, f"{_LABEL[key]} {currency} {value:f}〔使用者假設〕")
    elif re.fullmatch(r"[+-]?[0-9]{1,3}(?:\.[0-9]{1,8})?[%％]", raw):
        rate = Decimal(raw[:-1]) / 100
        if rate > (0 if key in ("discount", "step") else -1):
            return rate
    return None


def _inputs(question):
    # 取完整欄位，避免只吃到 1e9、1,00、10 億美元等字串的數字前綴。
    matches = list(_ASSIGN.finditer(question))
    values = {}
    for i, match in enumerate(matches):
        key = _ALIASES[match[1].lower()]
        end = matches[i + 1].start() if i + 1 < len(matches) else len(question)
        raw = question[match.end():end].strip().removesuffix(",").removesuffix(".").rstrip("，；;。?？!")
        values[key] = None if key in values else _parse(key, raw)
    if "fcfe" in values and "fcf" in values:
        values["fcfe"] = None
    return values


def _fact(ticker, period, row, metric, as_of):
    fact = row.get(metric) or {}
    if not fact and metric.endswith("_eps"):
        fact = row.get("eps") or {}  # extract_fact 可能已辨識出基本或稀釋口徑。
    src = fact.get("source") or {}
    unit = fact.get("unit")
    allowed = ("per_share",) if metric.endswith("eps") else ("million", "billion")
    doc = src.get("document_period") or ""
    if (fact.get("ticker") != ticker or fact.get("period") != period or fact.get("metric") != metric
            or unit not in allowed or fact.get("currency") not in ("USD", "TWD")
            or not re.fullmatch(r"[0-9]{4}Q[1-4]", doc) or not period <= doc <= as_of
            or not isinstance(src.get("chunk_index"), int) or not src.get("original_text")
            or not re.fullmatch(rf"-?{_NUMBER}", str(fact.get("value")))):
        return None
    value = Decimal(str(fact["value"]).replace(",", "")) * _SCALE.get(unit, 1)
    currency = fact["currency"]
    cite = f"〔{ticker} {doc}，chunk {src['chunk_index']}〕"
    return _Money(value, currency, f"{period} {currency} {fact['value']} {unit}{cite}")


def _ttm(ticker, periods, facts, metrics):
    window = periods[-4:]
    indices = [int(p[:4]) * 4 + int(p[-1]) for p in window]
    if len(window) != 4 or indices != list(range(indices[0], indices[0] + 4)):
        return None
    for metric in metrics:
        rows = [_fact(ticker, p, facts.get(p) or {}, metric, window[-1]) for p in window]
        if all(rows) and len({r.currency for r in rows}) == 1:
            label = {"diluted_eps": "稀釋 EPS", "basic_eps": "基本 EPS", "eps": "EPS（未細分）", "fcf": "FCF"}[metric]
            return _Money(sum(r.value for r in rows), rows[0].currency,
                          f"近四季{label} = " + " + ".join(r.source for r in rows))
    return None


def _multiples(ticker, periods, facts, args, pe, pb, lines, missing, question):
    price, shares = args.get("price"), args.get("shares")
    if not price:
        missing.append("股價（price=幣別金額）")
    else:
        lines.append("- " + price.source)
    if pe:
        requested = [key for key, pattern in (("basic_eps", r"基本\s*(?:EPS|每股盈餘|本益比)|\bbasic\b"),
                                              ("diluted_eps", r"稀釋|\bdiluted\b")) if re.search(pattern, question, re.I)]
        if len(requested) > 1:
            missing.append("請指定單一 EPS 口徑（基本或稀釋）")
            eps = None
        elif "ttm_eps" in args:
            eps = args["ttm_eps"]
        else:
            eps = _ttm(ticker, periods, facts, requested or ("diluted_eps", "basic_eps", "eps"))
        lines.append("- 本益比（P/E）= 股價 ÷ 近四季 EPS；季 EPS 加總為近似值。")
        if not eps or eps.value <= 0:
            missing.append("連續四季同口徑、同幣別且合計為正的 EPS（或 ttm_eps）")
        elif price and price.currency != eps.currency:
            missing.append("與股價同幣別的近四季 EPS")
        elif price:
            lines.append(f"- {eps.source}；P/E = {price.value:f} ÷ {eps.value:f} = {price.value / eps.value:.2f} 倍")
    if pb:
        lines.append("- 股價淨值比（P/B）= 股價 ÷ 每股淨值。")
        book = args.get("bvps")
        if "bvps" not in args:
            equity = (_fact(ticker, periods[-1], facts.get(periods[-1]) or {}, "equity", periods[-1])
                      if periods else None)
            if not shares:
                missing.append("期末流通股數（shares）")
            if not equity or equity.value <= 0:
                missing.append("期末正股東權益或每股淨值（bvps）")
            elif shares:
                book = _Money(equity.value / shares, equity.currency,
                              f"以總權益代理普通股權益（可能含非控制權益）：{equity.source} ÷ {shares:f} 股〔使用者假設〕")
        if book and price and book.currency != price.currency:
            missing.append("與股價同幣別的每股淨值")
        elif book and price:
            lines.append(f"- {book.source}；P/B = {price.value:f} ÷ {book.value:f} = {price.value / book.value:.2f} 倍")


def _fair_value(cash, shares, years, growth, discount, terminal):
    present = sum(cash * (1 + growth) ** t / (1 + discount) ** t for t in range(1, years + 1))
    residual = cash * (1 + growth) ** years * (1 + terminal) / (discount - terminal)
    return (present + residual / (1 + discount) ** years) / shares


def _dcf(ticker, periods, facts, args, question, lines, missing):
    lines.append("- DCF（股東現金流法）：第 t 年 FCFE = 基期年度 FCFE × (1 + 成長率)^t；"
                 "終值 = 第 N 年 FCFE × (1 + 永續成長率) ÷ (股權折現率 r − 永續成長率)；"
                 "每股合理價 = [Σ 第 t 年 FCFE ÷ (1+r)^t + 終值 ÷ (1+r)^N] ÷ 股數。")
    cash = args.get("fcfe", args.get("fcf"))
    if cash == "ttm_fcf":
        cash = _ttm(ticker, periods, facts, ("fcf",))
        lines.append("- 使用者假設：以財報近四季 FCF 代理 FCFE，未調整淨借款，兩者未必相等。")
    elif "fcf" in args and "fcfe" not in args:
        lines.append("- 使用者假設：輸入的年度 FCF 作為 FCFE 代理，非企業自由現金流（FCFF）。")
    if not cash or cash.value <= 0:
        missing.append("正的基期年度股東自由現金流（fcfe=幣別金額，或明示 fcfe=ttm_fcf 且有連續四季同幣別 FCF）")
    required = ("shares", "growth", "discount", "terminal", "years")
    absent = [key for key in required if args.get(key) is None]
    missing.extend(f"{_LABEL[key]}（{key}）" for key in absent)
    if absent or not cash or cash.value <= 0:
        return
    shares, growth, rate, terminal, years = (args[k] for k in required)
    if rate <= terminal:
        missing.append("折現率必須高於永續成長率")
        return

    def estimate(g, r):
        return _fair_value(cash.value, shares, years, g, r, terminal)

    base = estimate(growth, rate)
    lines.append(f"- 基期年度 FCFE：{cash.source}；使用者假設：流通股數 {shares:f} 股，預測 {years} 年，"
                 f"基準成長率 {growth:%}，股權折現率 {rate:%}，永續成長率 {terminal:%}。")
    lines.append(f"- 基準每股合理價：{cash.currency} {base:.2f}/股")
    bear, bull, step = (args.get(k) for k in ("bear", "bull", "step"))
    scenarios = (bool({"bear", "bull"} & args.keys()) or re.search(r"情境|scenario|bull|bear", question, re.I)
                 or ("step" not in args and re.search(r"區間|range", question, re.I)))
    sensitivity = "step" in args or re.search(r"敏感|sensitivity", question, re.I)
    if scenarios:
        if bear is None or bull is None or not bear < growth < bull:
            missing.append("情境成長率須符合悲觀（bear）＜基準（growth）＜樂觀（bull）")
        else:
            low, high = estimate(bear, rate), estimate(bull, rate)
            lines.append(f"- 成長率敏感度（使用者假設，其餘不變，{cash.currency}/股）：悲觀 {bear:%} → {low:.2f}；"
                         f"基準 {growth:%} → {base:.2f}；樂觀 {bull:%} → {high:.2f}。")
            lines.append(f"- 情境合理價區間：{cash.currency} {low:.2f}～{high:.2f}/股")
    if sensitivity:
        if step is None or rate - step <= max(terminal, 0):
            missing.append("折現變動（step，正百分比；下調後折現率須為正且高於永續成長率）")
        else:
            grid = "；".join(f"{r:%} → {estimate(growth, r):.2f}" for r in (rate - step, rate, rate + step))
            lines.append(f"- 折現率敏感度（使用者假設 ±{step * 100:f} 個百分點，基準成長率，{cash.currency}/股）：{grid}。")
            if not scenarios:
                lines.append(f"- 折現率合理價區間：{cash.currency} {estimate(growth, rate + step):.2f}～"
                             f"{estimate(growth, rate - step):.2f}/股")
    if not scenarios and not sensitivity:
        lines.append("- 僅有基準值。另給 bear、bull 成長率可算三情境區間；step 可算折現率敏感度。")


def valuation(ticker, periods, facts, question) -> tuple[list[str], list[str]]:
    """特定方法僅檢查該方法；未指定時並列 P/E、P/B 及 FCFE DCF。"""
    with localcontext() as ctx:
        ctx.prec = 50
        args = _inputs(question)
        pe = re.search(r"本益比|市盈率|(?<![a-z])p/?e(?![a-z])", question, re.I)
        pb = re.search(r"股價淨值比|市淨率|(?<![a-z])p/?b(?![a-z])", question, re.I)
        dcf = re.search(r"dcf|現金流折現|情境|敏感度|scenario|sensitivity", question, re.I)
        if not (pe or pb or dcf):
            pe = pb = dcf = True
        anchor = periods[-1] if periods else "未指定基期"
        lines = [f"**{ticker} 估值｜{anchor}**：輸入參數為使用者假設，不代表即時行情或財報事實；不跨幣別換算。"]
        missing = [f"{_LABEL[k]}（格式、範圍或重複設定有誤）" for k, v in args.items() if v is None]
        if pe or pb:
            _multiples(ticker, periods, facts, args, pe, pb, lines, missing, question)
        if dcf:
            _dcf(ticker, periods, facts, args, question, lines, missing)
        if missing:
            lines.append("- 缺少或無法採用：" + "、".join(missing) + "。")
            lines.append("- 問題末尾以空格分隔 key=value；金額以 TWD 或 USD 開頭，股數及總額可用 million、billion 或億。"
                         "股數須為正整數，年數為 1–30，利率須附 %，成長率大於 −100%，折現率為正。")
        return lines, missing
