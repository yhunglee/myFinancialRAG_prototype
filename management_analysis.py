"""依揭露季摘錄管理層原文；僅對可唯一配對的季度財測比較實績。"""
import re
from collections import defaultdict
from decimal import Decimal

from financial_calculator import FINANCIAL_NUMBER_PATTERN as NUMBER
from financial_facts import extract_fact


_TITLES = {"revenue": "營收", "gross_margin": "毛利率", "operating_margin": "營業利益率"}
_METRICS = {"revenue": r"(?:net )?revenue|營收|營業收入",
            "gross_margin": r"gross (?:profit )?margin|毛利率",
            "operating_margin": r"operating margin|營業利益率|營益率"}
_OUTLOOK = re.compile(
    r"\b(?:we|management|the company|i) (?:expects?|forecasts?|anticipates?|projects?|believes?)\b"
    r"|\b(?:guidance|outlook|is expected to)\b|(?:公司|我們|管理層)?(?:預期|預估|預計|展望|財測)", re.I)
_WITHDRAWN = re.compile(r"\b(?:withdraw\w*|suspend\w*|no|not (?:provid\w*|giv\w*))\b.{0,35}\bguidance\b"
                        r"|(?:撤回|暫停|未提供|不提供).{0,12}財測", re.I)
_RISK = re.compile(r"\b(?:risks?|exposed to|headwinds?|uncertaint(?:y|ies)|(?:may|could) adversely affect)\b"
                   r"|風險|逆風|不確定性|可能不利於", re.I)
_COMMENT = re.compile(r"\b(?:our business|we (?:saw|observed|experienced)|management (?:said|noted|commentary))\b"
                      r"|(?:公司|管理層|董事長|執行長|總經理)(?:表示|指出|說明)", re.I)
_CALL = re.compile(r"earnings[ _-]?call|conference[ _-]?call|transcript|法說會|逐字稿", re.I)
_EXEC = re.compile(r"\b(?:CEO|CFO|COO|president|chairman|management|chief (?:financial|executive) officer)\b"
                   r"|執行長|財務長|董事長|總經理|管理層", re.I)
_OTHER = re.compile(r"\b(?:analyst|operator|question|moderator)\b|分析師|主持人|提問", re.I)


def _lines(doc):
    # 僅合併同一片段緊鄰的財測標題及指標，不跨空行、講者或表格借用季度。
    header = ""
    for raw in doc.splitlines():
        line = " ".join(raw.split()).removeprefix("- l ").lstrip("• ")
        if header and any(re.match(rf"(?:{names})\s*[:：]", line, re.I) for names in _METRICS.values()):
            line = header + " " + line
        header = ""
        if line.endswith((":", "：")) and _TARGET.search(line) and _OUTLOOK.search(line):
            header = line
        elif line and "|" not in line:
            yield line


def _statements(doc, meta):
    """角色只在同一片段內延續；不把分析師提問當公司說法。"""
    call = bool(_CALL.search(doc[:120]) or any(_CALL.search(str(v)) for v in meta.values()))
    speaker = str(meta.get("speaker_role") or meta.get("speaker") or "")
    for line in _lines(doc):
        label = re.match(r"([^:：]{1,75})[:：]\s*(.*)", line)
        if not label and len(line) < 80 and not re.search(r"[.!?。！？]$", line) and (
                _EXEC.search(line) or _OTHER.search(line)) and not _OUTLOOK.search(line):
            speaker, call = line, True
            continue
        if label and (_OUTLOOK.search(label[1]) or _RISK.search(label[1]) or _COMMENT.search(label[1])):
            label = None
        if label and (_EXEC.search(label[1]) or _OTHER.search(label[1]) or label[1] in ("Q", "A")):
            speaker, line = label.groups()
            call = True
        elif label and call:
            speaker, line = label.groups()
        # 切塊可能切掉講者標題；不能把分析師第一人稱假設當成公司財測。
        if meta.get('kind') == 'transcript' and not _EXEC.search(speaker):
            continue
        if _OTHER.search(speaker) or speaker == "Q" or (call and speaker and not _EXEC.search(speaker) and speaker != "A"):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|(?<=[。！？])", line):
            if not sentence or len(sentence) > 550 or sentence.endswith(("?", "？")):
                continue
            if re.search(r"\banalysts?\b|分析師|forward-looking statements?", sentence, re.I):
                continue
            forecast = _OUTLOOK.search(sentence)
            risk = _RISK.search(sentence)
            if not sentence.endswith((".", "。", "！", "!")) and not (forecast and re.search(r"\d", sentence)):
                continue
            if _WITHDRAWN.search(sentence):
                kind = "財測提供狀態"
            elif forecast:
                kind = "管理層展望（非實績）"
            elif risk:
                kind = "風險揭露"
            elif _COMMENT.search(sentence) or (_EXEC.search(speaker) and len(sentence) >= 8):
                kind = "管理層說明"
            else:
                continue
            if risk and forecast and "展望" in kind:
                kind += "／風險揭露"
            label = ("法說會" + (f" {speaker}" if speaker else "") + "｜") if call else ""
            yield label + kind, sentence


_QUARTERS = ("first", "second", "third", "fourth")
_TARGET = re.compile(
    r"(?<![a-z0-9])(?:(?:for|in) )?(?:the )?(?:"
    r"(?P<next>next quarter|下(?:一)?季(?:度)?)|"
    r"(?P<year>20\d\d)\s*年?\s*(?:Q\s*|第)(?P<q>[1-4一二三四])季?|"
    r"(?P<short>[1-4])Q\s*(?P<yy>(?:20)?\d\d)|"
    r"(?:Q(?P<num>[1-4])|(?P<word>first|second|third|fourth) quarter) (?:of )?(?P<yyyy>20\d\d)"
    r")(?![a-z0-9])", re.I)


def _target(match, issued):
    if match['next']:
        q = int(issued[-1])
        return f"{int(issued[:4]) + q // 4}Q{q % 4 + 1}"
    if match['year']:
        return match['year'] + 'Q' + match['q'].translate(str.maketrans('一二三四', '1234'))
    if match['short']:
        return '20' + match['yy'][-2:] + 'Q' + match['short']
    q = match['num'] or _QUARTERS.index(match['word'].lower()) + 1
    return f"{match['yyyy']}Q{q}"


_SCALE = {"million": 1, "billion": 1000, "百萬": 1, "億": 100, "十億": 1000, "%": 1}
_CURRENCY = {"nt$": "TWD", "twd": "TWD", "新台幣": "TWD", "新臺幣": "TWD",
             "us$": "USD", "usd": "USD", "美元": "USD"}
_VALUE = re.compile(rf"(NT\$|US\$|TWD|USD|新台幣|新臺幣|美元)?\s*({NUMBER})\s*(million|billion|百萬元?|十億元?|億元?|%)?", re.I)


def _bounds(text, metric, range_word):
    # 只允許共用前置幣別和尾端倍率；拒絕缺少單位、反向區間和混幣。
    separator = r"\s+and\s+" if range_word.strip().lower() == "between" else r"\s+to\s+|\s*[-–—~～至到]\s*"
    values = re.split(separator, text.lower())
    if len(values) not in (1, 2) or (range_word and len(values) != 2):
        return None
    left, right = _VALUE.fullmatch(values[0]), _VALUE.fullmatch(values[-1])
    if not left or not right or not right[3] or (right[1] and right[1] != left[1]):
        return None
    currency = _CURRENCY.get(left[1])
    units = (left[3] or right[3], right[3])
    if metric == "revenue":
        if not currency or "%" in units:
            return None
    elif currency or units != ("%", "%"):
        return None
    low, high = [Decimal(m[2].replace(",", "")) * _SCALE[u.removesuffix("元")]
                 for m, u in zip((left, right), units)]
    return (currency, low, high) if low <= high else None


_PREFIX = (r"(?:(?:we|management|the company) (?:expects?|forecasts?|anticipates?|projects?) (?:our )?"
           r"|(?:本公司|公司|我們|管理層)?(?:預估|預期|預計)|(?:our )?(?:guidance|outlook)(?: for)?\s*[:：]?)?")
_LINK = (r"(?:guidance|outlook|財測|預估|預期)?\s*(?:is expected to be|to be|of|will be|is|為|將達)?"
         r"\s*[:：]?\s*(in the range of |between |介於|)")


def _forecast(sentence, issued):
    targets = list(_TARGET.finditer(sentence))
    if len(targets) != 1:
        return None
    target = _target(targets[0], issued)
    if target <= issued:
        return None
    body = ' '.join(_TARGET.sub(' ', sentence).strip(' ,，。.:：').split())
    for metric, names in _METRICS.items():
        match = re.fullmatch(rf"{_PREFIX}\s*(?:{names})\s*{_LINK}(.+)", body, re.I)
        if match:
            bounds = _bounds(match[2], metric, match[1])
            if bounds:
                return target, metric, bounds
    return None


def _actual(ticker, target, metric, currency, facts, sources):
    fact = facts.get(target, {}).get(metric)
    if not fact or fact.get("currency") != currency or not fact.get("source"):
        return None
    # 重讀實績原文，避免同季的財測或錯接的欄位被當成已實現數字。
    rows = sources.get(target, [])
    item = dict(company=ticker, period=target, topic=metric,
                retrieved_contexts=[doc for doc, _ in rows], metadata=[meta for _, meta in rows])
    checked = extract_fact(item, ticker)
    keys = ("ticker", "metric", "period", "value", "unit", "currency", "source")
    if not checked or any(checked[k] != fact.get(k) for k in keys):
        return None
    quote = checked["source"]
    if quote["document_period"] != target or _OUTLOOK.search(quote["original_text"]):
        return None
    unit = checked["unit"]
    if unit not in (("million", "billion") if currency else ("%",)):
        return None
    return Decimal(checked["value"]) * _SCALE[unit], quote["chunk_index"]


def _cite(ticker, period, chunk):
    return f"〔{ticker} {period}，chunk {chunk}〕"


def management(ticker, periods, sources, facts) -> tuple[list[str], list[str]]:
    """揭露和實績分列；未找到某項證據不代表該季沒有風險或公司未提供指引。"""
    lines, missing = [], []
    forecasts = defaultdict(dict)
    withdrawals = set()
    for period in periods:
        seen, kinds = set(), set()
        for doc, meta in sources.get(period, []):
            if (str(meta.get("ticker")) != ticker.split('.')[0]
                    or f'{meta.get("year")}{meta.get("quarter")}' != period
                    or not isinstance(meta.get("chunk_index"), int)):
                continue
            cite = _cite(ticker, period, meta["chunk_index"])
            for kind, sentence in _statements(doc, meta):
                if sentence in seen:
                    continue
                seen.add(sentence)
                kinds.add(kind)
                lines.append(f"- **{period}｜{kind}**：「{sentence}」{cite}")
                if "財測提供狀態" in kind:
                    withdrawals.add(period)
                if "展望" in kind:
                    result = _forecast(sentence, period)
                    if result:
                        target, metric, bounds = result
                        forecasts[period, target, metric].setdefault(bounds, cite)
        for title in ("管理層展望", "風險揭露"):
            if not any(title in kind for kind in kinds):
                missing.append(f"{period} {title}")

    if not forecasts:
        missing.append("歷史財測與實績比較（缺可核對目標季、指標與單位的量化財測）")
    for (issued, target, metric), estimates in sorted(forecasts.items()):
        title = f"{issued} → {target} {_TITLES[metric]}"
        if issued in withdrawals:
            missing.append(f"{title} 財測與實績比較（需核對財測是否仍有效）")
            continue
        if len(estimates) != 1:
            missing.append(f"{title} 財測與實績比較（同季財測不唯一）")
            continue
        (currency, low, high), cite = next(iter(estimates.items()))
        actual = _actual(ticker, target, metric, currency, facts, sources) if target in periods else None
        if not actual:
            missing.append(f"{title} 可核對的同口徑實績")
            continue
        value, chunk = actual
        verdict = "低於" if value < low else "高於" if value > high else "符合"
        unit = {"TWD": " 百萬新台幣", "USD": " 百萬美元", None: "%"}[currency]
        estimate = f"{low:f}" if low == high else f"{low:f}–{high:f}"
        lines.append(f"- **{title}**：財測 {estimate}{unit}{cite}；實績 {value:f}{unit}"
                     f"{_cite(ticker, target, chunk)}，**{verdict}財測**。")
    return lines, missing