"""從已辨識的表頭還原單列；原始頁面另存，供反查。"""
import re


def verified_rows(page, ticker, period):
    year, q = int(period[:4]), int(period[-1])
    previous = (q - 1 or 4, year - int(q == 1))
    current = (q, year)
    last_year = (q, year - 1)
    if ticker == "2330":
        labels = [f"{n}Q{y%100:02}" for n, y in (current, previous, last_year)]
        unit = "NT$ billions"
        header = unit + " unless otherwise noted) " + " ".join(labels) + " QoQ YoY"
    elif ticker == "2454":
        labels = [f"{n}Q {y}" for n, y in (current, last_year, previous)]
        unit = "Millions of New Taiwan dollars"
        header = f"Unit: {unit} {labels[0]} {labels[1]} YoY% {labels[0]} {labels[2]} QoQ%"
    else:
        return
    lines = [" ".join(line.split()) for line in page.splitlines()]
    normalized = " ".join(lines)
    if header not in normalized:
        return
    # 不可將全年、美元、百分比變化欄當成台幣單季金額。
    start = next(i for i, line in enumerate(lines) if " ".join(lines[:i+1]).find(header) >= 0)
    tail = " ".join(lines[:start+1]).split(header, 1)[1].strip()
    if tail not in ("", f"{year} {year-1}"):
        return
    for line in lines[start+1:start+22]:
        m = re.fullmatch(r"(Net Revenue|Net Sales|Gross Profit|Operating Income|Gross Margin|Operating Margin|Net Income) (.+)", line, re.I)
        if not m:
            continue
        name, values = m[1], m[2].split()
        margin = name.lower().endswith("margin")
        if ticker == "2454":
            if len(values) != 6 or values[0] != values[3] or margin:
                continue
            selected = [values[i] for i in (0, 1, 4)]
        else:
            if len(values) != (3 if margin else 5) + (2 if tail else 0):
                continue
            selected = values[:3]
        pattern = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?" + ("%" if margin else "")
        if all(re.fullmatch(pattern, v) for v in selected):
            yield unit + "\n| Metric | " + " | ".join(labels) + " |\n| " + name + " | " + " | ".join(selected) + " |"


def release_rows(page, ticker, period):
    """依公司新聞稿固定句型驗證當季，不能借用全年或前期金額。"""
    text = ' '.join(page.split())[:1600]
    q, year = int(period[-1]), period[:4]
    label = f'{q}Q{year[2:]}'
    money = r'([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)'
    if ticker == '2330':
        end = ('March 31', 'June 30', 'September 30', 'December 31')[q-1]
        pattern = rf'consolidated revenue of NT\$\s*{money} billion,.{{0,260}}?quarter ended {end}, {year}\b'
        unit = 'billions'
    elif ticker == '2454':
        pattern = rf'\b{label} consolidated revenue of NT\$\s*{money} million\b'
        unit = 'millions'
    else:
        return
    for match in re.finditer(pattern, text, re.I):
        yield f'NT$ {unit}\n| Metric | {label} |\n| Net Revenue | {match[1]} |'


def snapshot_filter(revisions, where):
    guard = {"revision": {"$in": revisions} if revisions else {"$eq": "NO_VISIBLE_REVISION"}}
    return {"$and": [guard, where]} if where else guard


class Snapshot:
    """同一研究程序固定一組版本；向量查詢與精確讀取使用相同限制。"""
    def __init__(self, store, as_of=None):
        self.as_of = as_of
        self.index = store.index
        self.revisions = store.visible(as_of)

    def augment(self, task, where, docs, metadata):
        from financial_facts import LABELS, fact_name
        labels = LABELS.get(fact_name(task))
        if not labels:
            return docs, metadata
        rows = self.get(where={"$and": [where, {"normalized_row": True}]},
                        include=["documents", "metadatas"])
        # 不丟棄向量命中的其他證據，以免忽略矛盾值。額外列另計，不稱為純 top-k。
        pairs = list(zip(docs, metadata, strict=True))
        seen = {(m["revision"], m["chunk_index"]) for m in metadata}
        for text, meta in zip(rows["documents"], rows["metadatas"], strict=True):
            label = text.splitlines()[-1].split("|")[1].strip().lower()
            if label in labels and (meta["revision"], meta["chunk_index"]) not in seen:
                pairs.append((text, meta))
        return [t for t, _ in pairs], [m for _, m in pairs]

    def get(self, *, where=None, **kwargs):
        return self.index.get(where=snapshot_filter(self.revisions, where), **kwargs)

    def query(self, *, where=None, **kwargs):
        return self.index.query(where=snapshot_filter(self.revisions, where), **kwargs)
