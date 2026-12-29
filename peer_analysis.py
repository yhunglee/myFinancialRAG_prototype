"""同期間同口徑比較，僅描述指定公司樣本，不推估產業母體。"""
from decimal import localcontext
from statistics import median

from quarterly_research import amount, change, cite, shift


LABELS = {"revenue": "營收規模", "gross_margin": "毛利率", "operating_margin": "營益率", "growth": "營收年增率"}


def observation(ticker, book, period, key):
    metric = "revenue" if key == "growth" else key
    fact = book.get(period, {}).get(metric)
    if not fact or (fact["ticker"], fact["period"], fact["metric"]) != (ticker, period, metric):
        if fact is None and key in ("gross_margin", "operating_margin"):
            numerator = "gross" if key == "gross_margin" else "operating"
            a = observation(ticker, book, period, numerator)
            b = observation(ticker, book, period, "revenue")
            if a and b and a[1] == b[1] and b[0] > 0:
                refs = a[2] if b[2] in a[2] else a[2] + b[2]
                return a[0] * 100 / b[0], "%", "（利益 ÷ 營收）" + refs
        return None
    if metric.endswith("margin"):
        return (amount(fact), "%", cite(fact)) if fact["unit"] == "%" else None
    if fact["unit"] not in ("million", "billion") or not fact["currency"]:
        return None
    if key == "growth":
        base = shift(period, -4)
        prior = book.get(base, {}).get(metric)
        delta = change(fact, prior)
        if delta is None or prior["period"] != base:
            return None
        return delta, "%", cite(fact) + f"（基期 {base}）" + cite(prior)
    return amount(fact), fact["currency"] + " million", cite(fact)


def peers(books, periods):
    lines = ["### 同業比較｜指定樣本，非全產業", "營收反映規模，利潤率反映獲利能力，年增率反映成長動能。商業模式不同，單項領先不等於長期競爭優勢。"]
    missing = []
    with localcontext() as ctx:
        ctx.prec = 50
        for period in periods:
            for key, title in LABELS.items():
                values = {}
                label = f"{period} {title}"
                for ticker, book in books.items():
                    item = observation(ticker, book, period, key)
                    if not item:
                        missing.append(f"{ticker} {label}")
                    else:
                        values[ticker] = item
                if len({v[1] for v in values.values()}) > 1:
                    missing.append(label + "幣別不一致，未換匯")
                    continue
                if not values:
                    continue
                lines.append(f"**{label}**")
                sign = "+" if key == "growth" else ""
                for ticker, (value, unit, refs) in values.items():
                    lines.append(f"- {ticker}：{value:{sign}.2f}{unit if unit == '%' else ' ' + unit}{refs}")
                if len(values) != len(books) or len(values) < 2:
                    continue
                numbers = [v[0] for v in values.values()]
                best = [t for t, v in values.items() if v[0] == max(numbers)]
                winner = "、".join(best) + (" 並列" if len(best) > 1 else "")
                gap_unit = "個百分點" if unit == "%" else unit
                lines.append(f"樣本最高：{winner}；樣本中位數 {median(numbers):.2f} {unit}；"
                             f"最高與最低差 {max(numbers)-min(numbers):.2f} {gap_unit}。")
    return lines, missing
