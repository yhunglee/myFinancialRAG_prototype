"""離線核對 gold300 金融 Graph 最終輸出，不讀 trace、模型判斷或既有分數。

只接受金融 Graph 的固定答案格式。數值以標註運算元為準，不從 PDF 重新抽表；
歸因只驗引文與所列來源，不保證答題相關性、中文解讀或因果關係正確。
"""
import re
from decimal import Context, Decimal, localcontext


METRIC = {
    "advanced": "先進製程比重", "net": "淨利", "rd": "研發費用", "operating": "營業利益",
    "gross": "毛利", "revenue": "營收", "gross_margin": "毛利率", "op_margin": "營業利益率",
    "pe": "本益比", "pb": "股價淨值比", "yield": "殖利率", "month": "當月營收", "previous": "上月營收",
}
_AMOUNT = r"(-?[0-9]+(?:\.[0-9]+)?) ([^\s。]+)"
_HEAD = re.compile(r"([^：]+)：" + _AMOUNT + "。")
_ITEM = re.compile(r"\[([^\]]+)\]\((https?://[^\s]+)\)：" + _AMOUNT)
_QUOTE = re.compile(r"\[(\S+) (\S+) p\.([1-9][0-9]*)\]\((https?://[^\s]+)\)：「([^「」]+)」")


def _report(reason, **details):
    return {"passed": reason in {"numeric_verified", "quote_verified"}, "reason": reason, **details}


def _matches(meta, evidence, ticker, period, url, kind):
    return (meta.get("ticker") == ticker and meta.get("kind") == kind
            and f"{meta.get('year')}{meta.get('quarter')}" == period
            and meta.get("file_name") == evidence["url"].rsplit("/", 1)[-1]
            and meta.get("source") == url and meta.get("published") == (evidence["available_at"] or ""))


def _quote(row, answer, contexts):
    summary, _, citation = answer.rpartition("\n")
    match = _QUOTE.fullmatch(citation)
    if not summary.strip() or "](" in summary or not match:
        return _report("quote_format")
    ticker, period, page, url, quote = match.groups()
    if row["tickers"] != [ticker] or row["periods"] != [period]:
        return _report("quote_identity")
    evidence, = row["evidence"]
    kind = {"filing": "release", "transcript": "transcript"}[row["tool"]]
    # 只折疊排版空白，不改大小寫、標點或字形，也不拼接不同片段。
    literal = " ".join(quote.split())
    found = False
    for context in contexts:
        meta = context["metadata"]
        if meta.get("page") != int(page) or not _matches(meta, evidence, ticker, period, url, kind):
            continue
        found = True
        if literal and literal in " ".join(context["text"].split()):
            # 標註頁只是參考；同文件其他頁的真實引文仍可核對，語意另評。
            return _report("quote_verified", page=int(page),
                           gold_page_match=evidence["page"] == int(page) if "page" in evidence else None)
    return _report("quote_not_exact" if found else "quote_source")


def _operand_source(contexts, evidence, operand, url, first_period):
    ticker, period = operand["ticker"], operand["period"]
    if evidence.get("table") != "market_snapshots":
        return any(_matches(c["metadata"], evidence, ticker, period, url, "release") for c in contexts)
    # 上月欄位與當月欄位來自同一筆月報。
    if operand["metric"] == "previous":
        period = first_period
    expected = dict(ticker=ticker, period=period, source_url=evidence["url"], source=evidence["source"],
                    source_date=evidence["source_date"], available_at=evidence["available_at"])
    return url == evidence["url"] and any(expected.items() <= c["metadata"].items() for c in contexts)


def _calculate(operation, operands, values):
    """從答案所列的有序數值獨立運算，回傳結果、單位及方向標題。"""
    first = operands[0]
    metric, unit = first["metric"], first["unit"]
    if operation == "value":
        value, = values
        return value, unit, METRIC[metric]
    if operation == "inverse_pct":
        value, = values
        return 100 / value, "%", "盈餘殖利率（100 ÷ 本益比）"
    if any(o["unit"] != unit for o in operands):
        raise ValueError("運算元單位不一致")
    if operation == "sum":
        return sum(values), unit, "合計"
    a, b = values
    if operation == "growth_pct":
        return (a - b) * 100 / b, "%", "季增率"
    if operation == "ratio_pct":
        return a * 100 / b, "%", "占比"
    if operation != "difference":
        raise ValueError("未知運算")
    label = "差額（前列減後列）"
    if metric == "month":
        label = "當月減上月"
    if first["ticker"] != operands[1]["ticker"]:
        if metric in {"pe", "yield"}:
            label = "前列減後列"
        winner = operands[0 if a > b else 1]["ticker"]
        label = (f"{winner} 較高，" if a != b else "兩者相同，") + label
    return a - b, "個百分點" if unit == "%" else unit, label


def _numeric(row, answer, contexts):
    gold = row["expected"]
    operands = gold["operands"]
    head, *lines = answer.splitlines()
    match = _HEAD.fullmatch(head)
    if not match:
        return _report("answer_format")
    label, number, unit = match.groups()
    if len(lines) != len(operands) or not operands:
        return _report("operand_count")
    values = []
    for i, (line, operand) in enumerate(zip(lines, operands, strict=True)):
        item = _ITEM.fullmatch(line)
        if not item:
            return _report("operand_format", index=i)
        name, url, amount, scale = item.groups()
        evidence = row["evidence"][operand["evidence_index"]]
        expected = f"{operand['ticker']} {operand['period']} {METRIC[operand['metric']]}"
        if evidence.get("table") == "market_snapshots":
            expected += f" 觀測日{evidence['available_at']}"
        if name != expected:
            return _report("operand_identity", index=i)
        if scale != operand["unit"] or Decimal(amount) != Decimal(str(operand["value"])):
            return _report("operand_amount", index=i)
        if not _operand_source(contexts, evidence, operand, url, operands[0]["period"]):
            return _report("operand_source", index=i)
        values.append(Decimal(amount))

    calculated, scale, heading = _calculate(gold["operation"], operands, values)
    if label != heading:
        return _report("operation_or_comparator")
    if unit != scale or unit != gold["unit"]:
        return _report("answer_unit")
    actual, expected, tolerance = (Decimal(str(n)) for n in (number, gold["value"], gold["abs_tol"]))
    details = dict(actual=number, recomputed=str(calculated), unit=unit)
    if abs(calculated - expected) > tolerance:
        return _report("gold_recalculation", **details)
    if abs(actual - calculated) > tolerance or abs(actual - expected) > tolerance:
        return _report("answer_value", **details)
    return _report("numeric_verified", **details)


def evaluate(row, result):
    """逐題回傳可 JSON 序列化的判定；不完整輸出、拒答及非適用題不可算通過。"""
    try:
        if result.get("error"):
            return _report("graph_error")
        if row.get("refuse") or row["expected"]["kind"] not in {"numeric", "attribution"}:
            return _report("unsupported")
        if any(key in result and result[key] != row[key] for key in ("id", "question", "as_of", "category")):
            return _report("row_mismatch")
        if row.get("as_of") and any((e["available_at"] or "") > row["as_of"] for e in row["evidence"]):
            return _report("future_source")
        if result.get("sufficient") is not True:
            return _report("insufficient")
        answer = result["answer"].strip()
        contexts = result["contexts"]
        if not answer or not isinstance(contexts, list) or not contexts:
            return _report("missing_data")
        if row["expected"]["kind"] == "attribution":
            return _quote(row, answer, contexts)
        with localcontext(Context(prec=50)):
            return _numeric(row, answer, contexts)
    except (ArithmeticError, AttributeError, IndexError, KeyError, TypeError, ValueError):
        return _report("invalid_data")