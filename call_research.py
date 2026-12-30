"""從官方逐字稿逐輪搜尋管理層原話；只用下一季新聞稿核對財測。"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from threading import Lock

from filing_store import pages
from sources_tw import verify


ROOT = Path(__file__).resolve().parent
_QUARTER = ('first', 'second', 'third', 'fourth')
_EXEC = re.compile(r'\b(?:CEO|CFO|Chairman|Chief (?:Executive|Financial) Officer)\b', re.I)
_NAME = r"[A-Z][a-zA-Z.'-]*(?: [A-Z][a-zA-Z.'-]*){0,5}"
_MTK = re.compile(rf'(?:(Q|A)\s*[-–—]\s*)?({_NAME}), (.+)')
_TSMC = re.compile(rf'({_NAME}) - (.+)')
_PDF_LOCK = Lock()  # PDFium 不可同時由數個查詢執行緒呼叫。


@dataclass(frozen=True)
class Turn:
    speaker: str
    role: str
    section: str
    text: str
    offsets: tuple[tuple[int, int], ...]  # (字元位置, PDF 頁碼)

    def cite(self, row, start, end):
        def page_at(pos):
            return next(p for i, p in reversed(self.offsets) if i <= pos)
        first, last = page_at(start), page_at(end - 1)
        span = str(first) if first == last else f'{first}–{last}'
        section = '預備發言' if self.section == 'prepared' else 'Q&A'
        return (f"[{row['ticker']} {row['period']} 法說會 p.{span}]({row['url']}#page={first})"
                f'｜管理層 {self.speaker}｜{section}')


def _speaker(line):
    if line in ('Operator', 'Moderator'):
        return line, 'host'
    if line.startswith('Unidentified '):
        return line, 'unknown'
    if (match := _TSMC.fullmatch(line)) and match[1] not in ('A', 'Q'):
        name, company = match.groups()
        if company.startswith('Taiwan Semiconductor Manufacturing '):
            return name, 'management' if _EXEC.search(company) else 'host'
        return name, 'analyst'
    if match := _MTK.fullmatch(line):
        marker, name, title = match.groups()
        # 聯發科有 A – Felix Pan, KGI；不能只靠 A 或第一人稱。
        if marker == 'Q' or (marker == 'A' and not _EXEC.fullmatch(title)):
            return name, 'analyst'
        if _EXEC.fullmatch(title):
            return name, 'management'
        if title.startswith('IR '):
            return name, 'host'
        if len(title) <= 45 and not title.endswith(('.', '?', '!')):
            return name, 'unknown'
    if re.match(r'^[AQ]\s*[-–—:]|^(?:Analyst|Question|Answer)\b', line):
        return line, 'unknown'


def parse_transcript(document):
    """限 MediaTek / StreetEvents 版型。保留跨頁發言，排除名冊、頁尾與免責聲明。"""
    turns, parts, offsets = [], [], []
    section = speaker = role = ''
    length = 0
    for page, text in enumerate(document, 1):
        for raw in text.splitlines():
            line = ' '.join(raw.split())
            if not line or line.isdigit():
                continue
            if re.match(r'(?:REFINITIV|LSEG) STREETEVENTS\s*\|', line):
                break
            if line in ('PREPARED REMARKS', 'PRESENTATION'):
                section, speaker = 'prepared', ''
                continue
            if line in ('[Q&A]', 'Q&A', 'QUESTIONS AND ANSWERS'):
                section, speaker = 'qa', ''
                continue
            if line == 'DISCLAIMER':
                section = ''
            if not section:
                continue
            label = _speaker(line)
            if label:
                speaker, role = label
                continue
            if speaker:
                turns.append((speaker, role, section, parts := [], offsets := []))
                length, speaker = 0, ''
            if turns and turns[-1][2] == section:
                if not offsets or offsets[-1][1] != page:
                    offsets.append((length, page))
                parts.append(line)
                length += len(line) + 1
    return [Turn(name, role, section, ' '.join(parts), tuple(offsets))
            for name, role, section, parts, offsets in turns]


def _catalog():
    rows = []
    for path in (ROOT / '.financial_data/manifest.json', ROOT / '.financial_data/calls/manifest.json'):
        if path.is_file():
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
                raise ValueError('清單格式錯誤')
            rows.extend(data)
    return rows


@lru_cache(maxsize=48)
def _decode(raw):
    if raw.startswith(b'%PDF-'):
        with _PDF_LOCK:
            return tuple(pages(raw))
    return (raw.decode('utf-8'),)


def _pages(row):
    raw = (ROOT / row['path']).read_bytes()
    if row.get('sha256') and sha256(raw).hexdigest() != row['sha256']:
        raise ValueError('檔案摘要不符')
    return _decode(raw)


def _load(rows, ticker, period, kind, cutoff):
    candidates = []
    for row in rows:
        if (row.get('ticker'), row.get('period'), row.get('kind')) != (ticker, period, kind):
            continue
        if cutoff:
            try:
                if date.fromisoformat(row.get('published') or '') > cutoff:
                    continue
            except (TypeError, ValueError):
                continue
        candidates.append(row)
    if not candidates:
        raise ValueError('截止日以前無已知發布日的文件' if cutoff else '缺少文件')
    if len(candidates) != 1:
        raise ValueError('來源版本不唯一')
    row = candidates[0]
    document = _pages(row)
    if not document or not row.get('url'):
        raise ValueError('缺少內文或出處')
    stamp = verify(ticker, period, kind, document[0])
    if cutoff and kind == 'earnings' and stamp != row['published']:
        raise ValueError('新聞稿日期無法核對')
    return row, document


def _search(turns, row, pattern):
    # 每季各列一筆預備發言與回答，不用提問補足缺漏。
    found = {}
    for turn in turns:
        if turn.role != 'management' or turn.section in found:
            continue
        hit = pattern.search(turn.text)
        if hit:
            start, end = max(0, hit.start() - 115), min(len(turn.text), hit.end() + 155)
            quote = ('…' if start else '') + turn.text[start:end] + ('…' if end < len(turn.text) else '')
            found[turn.section] = f'{turn.cite(row, start, end)}\n> {quote}'
    return list(found.values())


# 僅辨識具名下一季、明確幣別及上下限的正式財測，不匹配年度目標或分析師推估。
_N = r'(\d+(?:\.\d+)?)'
_RANGE = {
    '2454': rf'in the range of NT\$\s*{_N} billion dollars to NT\$\s*{_N} billion dollars',
    '2330': rf'between (?:to )?USD\s*{_N} billion and USD\s*{_N} billion',
}


def _guidance(turns, ticker, target):
    quarter = _QUARTER[int(target[-1]) - 1]
    pattern = re.compile(rf'\bwe (?:now |further )?expect our {quarter}[ -]quarter revenue to be {_RANGE[ticker]}\b', re.I)
    hits = [(t, m) for t in turns if t.role == 'management' and t.section == 'prepared'
            for m in pattern.finditer(t.text)]
    if len(hits) != 1:
        return
    turn, match = hits[0]
    low, high = map(Decimal, match.groups())
    if low > high:
        return
    yield '營收', low, high, turn, match.start(), match.end()
    # 同一輪緊接的毛利率指引；2025Q2 聯發科另先說明美元財測，再重述目標季。
    tail = turn.text[match.end():match.end() + 950]
    if ticker == '2454':
        margin = re.search(rf'Gross margin(?: for the ({quarter}) quarter)? is forecasted at {_N}%, plus or minus {_N} percentage points', tail, re.I)
        if margin and (margin[1] or len(re.findall(r'\.(?: |$)', tail[:margin.start()])) == 1):
            mid, width = Decimal(margin[2]), Decimal(margin[3])
            yield '毛利率', mid - width, mid + width, turn, match.start(), match.end() + margin.end()
    else:
        margin = re.search(rf'gross margin is expected to be between {_N}% and {_N}%[.,;]? operating margin (?:to be )?between {_N}% and {_N}%', tail, re.I)
        if margin and margin.start() < 280 and not re.search(r'\b(?:year|quarter)\b(?!-)', tail[:margin.start()], re.I):
            yield '毛利率', Decimal(margin[1]), Decimal(margin[2]), turn, match.start(), match.end() + margin.end()
            yield '營業利益率', Decimal(margin[3]), Decimal(margin[4]), turn, match.start(), match.end() + margin.end()


def _actuals(ticker, period, page):
    text = ' '.join(page.split())[:1600]
    q = int(period[-1])
    if ticker == '2454':
        label = rf'\b{q}Q{period[2:4]} consolidated '
        patterns = {'營收': label + r'revenue of NT\$\s*(\d{1,3}(?:,\d{3})+) million\b',
                    '毛利率': label + rf'gross margin of {_N}%'}
    else:
        patterns = {'營收': rf'In US dollars, {_QUARTER[q-1]} quarter revenue was \${_N} billion\b',
                    '毛利率': rf'Gross margin for the quarter was {_N}%',
                    '營業利益率': rf'Gross margin for the quarter was [\d.]+%, operating margin was {_N}%'}
    for metric, pattern in patterns.items():
        matches = re.findall(pattern, text, re.I)
        if len(matches) == 1:
            value = Decimal(matches[0].replace(',', ''))
            if ticker == '2454' and metric == '營收':
                value /= 1000  # 新台幣百萬 → 十億
            yield metric, value


_ERRORS = (ValueError, OSError, KeyError, TypeError, RuntimeError)


def _compare(rows, row, turns, cutoff):
    ticker, period = row['ticker'], row['period']
    q = int(period[-1])
    target = f'{int(period[:4]) + (q == 4)}Q{q % 4 + 1}'
    prefix = f'{ticker} {period} → {target}'
    ranges = list(_guidance(turns, ticker, target))
    if not ranges:
        return [], [f'{prefix} 無可唯一核對的下季財測']
    try:
        release, document = _load(rows, ticker, target, 'earnings', cutoff)
        actuals = dict(_actuals(ticker, target, document[0]))
    except _ERRORS:
        actuals = {}
    lines, missing = [], []
    for metric, low, high, turn, start, end in ranges:
        if low > high:
            missing.append(f'{prefix} {metric} 財測上下限不符')
            continue
        unit = ('十億新台幣' if ticker == '2454' else '十億美元') if metric == '營收' else '%'
        line = f'{turn.cite(row, start, end)} → {target} {metric}財測 {low}–{high}{unit}'
        if metric not in actuals:
            missing.append(f'{prefix} {metric} 無可核對的同口徑實績')
        else:
            value = actuals[metric]
            verdict = '低於下限' if value < low else '高於上限' if value > high else '區間內'
            location = 'p.1' if ticker == '2454' else 'SEC 6-K EX-99.1'
            line += f"；[實績 {value}{unit}（{location}）]({release['url']})，{verdict}"
        lines.append(line)
    return lines, missing


def compare_guidance(ticker, periods, as_of=None):
    """periods 為揭露季度；只配對下一季已核對的實績，包含跨年。"""
    return search_calls(ticker, periods, '財測', as_of)


def search_calls(ticker, periods, keyword, as_of=None):
    """依季找管理層原文。保留詞「財測」、「財測與實績」及「guidance vs actuals」改列對照。"""
    code = str(ticker).removesuffix('.TW')
    word = ' '.join((keyword or '').split())
    if code not in _RANGE or not periods or not 1 <= len(word) <= 80:
        return [], ['請指定公司、季度及 1 至 80 字的原文關鍵字']
    if isinstance(periods, str):
        periods = [periods]
    compare = word.casefold() in ('財測', '財測與實績', '財測對照', 'guidance vs actuals')
    pattern = re.compile(r'(?<![a-z0-9])' + re.escape(word) + r'(?![a-z0-9])', re.I)
    try:
        cutoff = min((date.fromisoformat(str(d)) for d in (as_of, os.getenv('RAG_AS_OF'))
                      if d is not None and d != ''), default=None)
        rows = _catalog()
    except _ERRORS:
        return [], ['截止日或文件清單無效']
    lines, missing = [], []
    for period in sorted(set(periods)):
        if not re.fullmatch(r'20\d\dQ[1-4]', period):
            missing.append(f'{code} {period} 季度無效')
            continue
        try:
            row, document = _load(rows, code, period, 'transcript', cutoff)
            turns = parse_transcript(document)
        except _ERRORS as exc:
            reason = str(exc) if isinstance(exc, ValueError) else '檔案無法讀取'
            missing.append(f'{code} {period} 無可用逐字稿：{reason}')
            continue
        if compare:
            with localcontext() as ctx:
                ctx.prec = 50
                results, gaps = _compare(rows, row, turns, cutoff)
            lines.extend(results)
            missing.extend(gaps)
        else:
            hits = _search(turns, row, pattern)
            lines.extend(hits)
            if not hits:
                missing.append(f'{code} {period} 管理層發言未命中關鍵字')
    return lines, missing
