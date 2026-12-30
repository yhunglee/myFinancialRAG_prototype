"""MOPS consolidated iXBRL → original bytes and searchable statement extracts.

Run python issuer_filings.py from the repo root. Rebuild with --offline.
No indexing. Q4 is the annual filing, not a standalone quarter.
"""
import argparse
import json
import re
import time
from hashlib import sha256
from pathlib import Path

import requests
from lxml import html

ROOT = Path(".financial_data/issuers")
TICKERS = "2330 2454 2303 3711 2379 3034 3661 3443 6239 6415".split()


def targets():
    for ticker in TICKERS:
        for year in range(2023, 2026):
            for q in range(1, 5):
                yield ticker, f"{year}Q{q}"


def source(ticker, period):
    return (f"https://mopsov.twse.com.tw/server-java/t164sb01?step=1&CO_ID={ticker}"
            f"&SYEAR={period[:4]}&SSEASON={period[-1]}&REPORT_ID=C")


def one(nodes, label):
    found = list(nodes)
    if len(found) != 1:
        raise ValueError(f"expected one {label}, got {len(found)}")
    return found[0]


def content(node):
    return " ".join(node.text_content().split())


def parse(raw, ticker, period):
    # The outer MOPS response is Big5, regardless of the inner XML prolog.
    text = raw.decode("cp950", errors="replace")
    if "</body>" not in text.lower() or text.lower().count("</table>") < 5:
        raise ValueError("incomplete response")
    doc = html.fromstring(text)
    meta = {"CompanyID": ticker, "Year": period[:4], "Quarter": period[-1],
            "ReportCategory": "Consolidated report"}
    for name, expected in meta.items():
        values = [content(t) for t in doc.iter("ix:nonnumeric")
                  if t.get("name") == "tifrs-notes:" + name]
        if values != [expected]:
            raise ValueError(f"wrong or missing {name}")
    tables = list(doc.iter("table"))[:5]
    labels = ("資產負債表", "綜合損益表", "現金流量表", "當期權益變動表", "去年同期權益變動表")
    for tab, label in zip(tables, labels, strict=True):
        if not content(tab).startswith(label) or not list(tab.iter("ix:nonfraction")):
            raise ValueError(f"missing {label}")
        if tab.getprevious() is None or not content(tab.getprevious()).startswith("單位：新臺幣仟元"):
            raise ValueError(f"unknown unit: {label}")
    return doc, tables


def revenue(doc, table, ticker, period):
    """Verify code 4000, dates, entity, dimensions and scale; never assume column order."""
    unit = one((u for u in doc.iter("xbrli:unit") if u.get("id") == "TWD"), "TWD unit")
    if content(unit) != "iso4217:TWD" or len(unit) != 1 or unit[0].tag != "xbrli:measure":
        raise ValueError("wrong currency")
    row = one((r for r in table.iter("tr") if len(r) and content(r[0]) == "4000"), "4000")
    headers = list(table.iter("tr"))[1]
    if len(row) != len(headers) or not content(row[1]).startswith("營業收入合計"):
        raise ValueError("misaligned revenue row")
    year, q = int(period[:4]), int(period[-1])
    month, day = q * 3, (31, 30, 30, 31)[q-1]
    starts = {1, month - 2} if q < 4 else {1}
    expected = {f"{y}年{m}月1日至{month}月{day}日":
                (f"{y}-{m:02}-01", f"{y}-{month:02}-{day:02}")
                for y in (year, year-1) for m in starts}
    facts = {}
    for header, cell in zip(headers[2:], row[2:], strict=True):
        label = content(one((n for n in header.iter("span") if n.get("class") == "zh"), "date"))
        if label not in expected:
            raise ValueError(f"unexpected date {label}")
        start, end = expected.pop(label)
        tag = one(cell.iter("ix:nonfraction"), "revenue fact")
        attrs = {"name": "ifrs-full:Revenue", "unitref": "TWD", "scale": "3",
                 "format": "ixt:numdotdecimal", "sign": None}
        if any(tag.get(k) != v for k, v in attrs.items()) or not re.fullmatch(
                r"[0-9]{1,3}(?:,[0-9]{3})+", content(tag)) or content(cell) != content(tag):
            raise ValueError("unexpected revenue fact or scale")
        ref = tag.get("contextref")
        ctx = one((c for c in doc.iter("xbrli:context") if ref and c.get("id") == ref), "context")
        for name, value in (("identifier", ticker), ("startdate", start), ("enddate", end)):
            if content(one(ctx.iter("xbrli:" + name), name)) != value:
                raise ValueError(f"context mismatch: {name}")
        if any(True for _ in ctx.iter("xbrli:segment", "xbrli:scenario")):
            raise ValueError("dimensional revenue")
        if start.startswith(str(year)):
            facts[start] = {"context": ref, "start": start, "end": end,
                            "twd_thousands": int(content(tag).replace(",", ""))}
    if expected:
        raise ValueError("missing revenue columns")
    return facts[f"{year}-01-01"], facts[max(facts)] if q != 4 else None


def save(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def download():
    ROOT.mkdir(exist_ok=True, parents=True)
    with requests.Session() as session:
        previous = 0
        for ticker, period in targets():
            path = ROOT / f"{ticker}_{period}.html"
            if path.exists():
                continue
            time.sleep(max(0, previous + 3 - time.monotonic()))
            previous = time.monotonic()
            response = session.get(source(ticker, period), timeout=(10, 45), allow_redirects=False)
            if response.status_code != 200:
                raise RuntimeError(f"{path.name}: HTTP {response.status_code}")
            parse(response.content, ticker, period)
            save(path, response.content)
            print(path.name, len(response.content), flush=True)


def statement_text(doc, tables, ticker, period):
    """Render only the five main tables. Keep empty cells and all comparison columns."""
    name = one((n for n in doc.iter("ix:nonnumeric")
                if n.get("name") == "tifrs-notes:CompanyChineseName"), "company")
    heading = f"{ticker} {content(name)} {period} 合併財務報告"
    if period.endswith("Q4"):
        heading += "（年度財報，損益表為全年數）"
    lines = [heading]
    for tab in tables:
        unit = tab.getprevious()
        for scope in (unit, tab):
            for span in list(scope.iter("span")):
                if span.get("class") == "en":
                    span.drop_tree()
        lines.extend(["", content(unit)])
        for row in tab.iter("tr"):
            fields = []
            for cell in row:
                if cell.tag in ("td", "th"):
                    fields.append(content(cell))
            lines.append(" | ".join(fields))
    text = "\n".join(lines) + "\n"
    if "�" in text:
        raise ValueError("invalid character in statement")
    return text


def quarterly(ytd, direct, prior, period):
    """Check YTD continuity. Only Q4 uses subtraction as the reported value is annual."""
    q = int(period[-1])
    previous = 0 if q == 1 else prior["twd_thousands"]
    delta = ytd["twd_thousands"] - previous
    if q < 4:
        if direct is None or direct["twd_thousands"] != delta:
            raise ValueError(f"{period} quarter and YTD disagree")
        return {**direct, "method": "reported"}
    return {"start": period[:4] + "-10-01", "end": ytd["end"], "twd_thousands": delta,
            "method": "annual_minus_9m", "prior_period": period[:4] + "Q3",
            "prior_ytd": prior}


def build():
    records = []
    totals = {}
    for ticker, period in targets():
        path = ROOT / f"{ticker}_{period}.html"
        raw = path.read_bytes()
        doc, tables = parse(raw, ticker, period)
        ytd, direct = revenue(doc, tables[1], ticker, period)
        prior = totals.get((ticker, period[:4], int(period[-1])-1))
        amount = quarterly(ytd, direct, prior, period)
        totals[ticker, period[:4], int(period[-1])] = ytd
        text = statement_text(doc, tables, ticker, period).encode("utf-8")
        out = path.with_suffix(".txt")
        save(out, text)
        records.append(dict(ticker=ticker, period=period, kind="filing", language="zh",
                            published=None, url=source(ticker, period), path=out.as_posix(),
                            sha256=sha256(text).hexdigest(), raw_path=path.as_posix(),
                            raw_sha256=sha256(raw).hexdigest(), revenue_ytd=ytd,
                            revenue_quarter=amount))
    if len({r["raw_sha256"] for r in records}) != len(records):
        raise ValueError("duplicate filing")
    save(ROOT.parent / "issuers.json", json.dumps(records, indent=2).encode("utf-8"))
    print(f"Verified {len(records)} filings and quarterly revenues")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", action="store_true", help="only reparse cached files")
    if not cli.parse_args().offline:
        download()
    build()
