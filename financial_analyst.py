"""從指定季報產出可追溯的分析項目，不讓模型猜測因果或填補缺失數字。"""
import re
from financial_facts import extract_fact

TITLES = {"revenue": "營收", "margin": "毛利率", "revenue_drivers": "營收變動原因",
          "margin_drivers": "毛利率變動原因", "outlook": "管理層展望", "risk": "風險",
          "unknown_drivers": "變動原因", "unsupported": "其他分析項目"}


def select_sources(result, ticker, period):
    # 每個 chunk 必須能唯一定位，避免錯用其他公司的同編號段落。
    sources = {}
    for text, meta in zip(result["documents"], result["metadatas"], strict=True):
        if (not meta or not isinstance(text, str) or str(meta.get("ticker")) != ticker.split('.')[0]
                or f'{meta.get("year")}{meta.get("quarter")}' != period
                or not isinstance(meta.get("chunk_index"), int)):
            continue
        key = meta["chunk_index"]
        if key in sources and sources[key][0] != text:
            return []
        sources[key] = (text, meta)
    return [sources[k] for k in sorted(sources)]


def metric_claim(section, ticker, period, sources):
    item = dict(company=ticker, topic=TITLES[section], period=period,
                retrieved_contexts=[s[0] for s in sources], metadata=[s[1] for s in sources])
    fact = extract_fact(item, ticker)
    if not fact:
        return None
    prefix = {"TWD": "NT$", "USD": "US$", None: ""}[fact["currency"]]
    unit = "%" if fact["unit"] == "%" else " " + fact["unit"]
    return dict(kind="fact", text=f'{prefix}{fact["value"]}{unit}', fact=fact,
                quotes=[fact["source"]])


def matches(section, sentence, period):
    if section == "outlook":
        return re.search(r"\b(?:we|management|the company) (?:expects?|forecasts?|anticipates?|projects?)\b|公司預期|本公司預估", sentence, re.I)
    if section == "risk":
        return re.search(r"\b(?:risk of|risks? include|exposed to|may adversely affect|could adversely affect)\b|面臨.{1,35}風險|可能不利於", sentence, re.I)
    if section not in ("revenue_drivers", "margin_drivers"):
        return False
    # 僅接受目標季度、目標指標與歸因同句的記載；比較期不能當作主期。
    q = int(period[-1])
    word = ("first", "second", "third", "fourth")[q-1]
    label = rf"(?:{q}Q(?:{period[2:4]}|{period[:4]})|{period}|the {word} quarter(?: of {period[:4]})?)"
    metric = r"(?:net )?revenue" if section == "revenue_drivers" else r"gross (?:profit )?margin"
    if re.search(r"full year|annual|\b(?:not|never|possibly|may|could|might)\b", sentence, re.I):
        return False
    subject = rf"(?:in {label}, {metric}\b|{metric} [^,;]{{1,65}}? in {label}(?=[, .]))"
    if not re.match(subject, sentence, re.I):
        return False
    cause = re.search(r"\b(?:due to|driven by|attributable to|supported by|because of|mainly reflecting) (.+)", sentence, re.I)
    if not cause or re.search(r"\b(?:revenue|margin|income|expenses|cash flow)\b", sentence[:cause.start()][re.search(metric, sentence, re.I).end():], re.I):
        return False
    return True


def section_claim(section, ticker, period, sources):
    if section in ("revenue", "margin"):
        return metric_claim(section, ticker, period, sources)
    found = {}
    for index, (doc, meta) in enumerate(sources):
        if meta.get('kind') == 'transcript':
            # 一般歸因節點沒有逐句講者資訊；交由管理層節點判斷。
            continue
        for raw in re.split(r"(?<=[.!?。])\s+|\n", doc):
            raw = raw.strip()
            if not raw.endswith((".", "。")) or len(raw) > 550 or "|" in raw:
                continue
            text = " ".join(raw.split()).removeprefix("- l ")
            if matches(section, text, period):
                found.setdefault(text, dict(document_period=period, chunk_index=meta["chunk_index"],
                                             context_index=index, original_text=raw))
    # 不把兩個不一致的歸因擅自合成單一結論。
    if not found or (section.endswith("drivers") and len(found) != 1):
        return None
    return dict(kind="management_statement" if section == "outlook" else "disclosure",
                quotes=list(found.values())[:3])


def verified(section, claim, ticker, period, sources):
    # 不信任分支傳回的金額、文字或引用位置，從原始資料重新配對。
    return bool(claim and claim == section_claim(section, ticker, period, sources))


def interpretation(section, text):
    # 僅對已知且明確的原文語意提供中文解讀，其他情況保留逐字引文。
    text = text.lower()
    if section == "revenue_drivers" and "supported by strong demand for our leading-edge process technologies" in text:
        return "公司指出先進製程需求強勁，支撐本季營收。這段說明未量化個別產品的貢獻。"
    if section == "margin_drivers" and "due to cost improvement efforts, favorable foreign exchange rate, and a higher capacity utilization rate" in text:
        return "公司將毛利率變動歸因於成本改善、有利匯率及產能利用率提高。不能把全部改善都歸於營運效率。"
    return ""


def report(plan, claims, ticker, period):
    lines = [f"### {ticker}｜{period} 財報分析"]
    missing = []
    for section in plan:
        claim = claims.get(section)
        if not claim:
            missing.append(TITLES[section])
            continue
        lines.append(f"**{TITLES[section]}**" + ("（公司預期，非實績）" if section == "outlook" else ""))
        for source in claim["quotes"]:
            cite = f'〔{ticker} {period}，chunk {source["chunk_index"]}〕'
            text = " ".join(source["original_text"].split())
            summary = interpretation(section, text)
            if summary:
                lines.append("解讀：" + summary)
            lines.append((claim.get("text") or "> " + text) + cite)
    if missing:
        lines.append("**證據不足**：" + "、".join(missing) + "。本次未找到可核對的直接依據，不代表沒有相關風險或變動。")
    return {"final_answer": "\n\n".join(lines), "missing_information": missing,
            "sufficient": not missing, "failure_type": "missing_evidence" if missing else "none"}
