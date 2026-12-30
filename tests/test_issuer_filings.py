import pytest

import issuer_filings as filings


def test_source_grid():
    assert len(set(filings.targets())) == 120
    assert filings.source("2330", "2025Q3") == (
        "https://mopsov.twse.com.tw/server-java/t164sb01?step=1&CO_ID=2330"
        "&SYEAR=2025&SSEASON=3&REPORT_ID=C"
    )


def test_no_error_page():
    with pytest.raises(ValueError):
        filings.parse(b"<html>not available</html>", "2330", "2025Q3")


def fixture():
    # Deliberately put prior year and cumulative columns first.
    columns = [(2024, 1, "3,000"), (2025, 1, "5,000"),
               (2024, 4, "1,400"), (2025, 4, "2,100")]
    meta = {"CompanyID": "2330", "Year": "2025", "Quarter": "2",
            "ReportCategory": "Consolidated report", "CompanyChineseName": "測試"}
    tags = "".join(f'<ix:nonnumeric name="tifrs-notes:{key}">{value}</ix:nonnumeric>'
                   for key, value in meta.items())
    contexts, dates, cells = [], [], []
    for y, m, value in columns:
        contexts.append(f'<xbrli:context id="c{y}{m}"><xbrli:entity>'
                        '<xbrli:identifier>2330</xbrli:identifier></xbrli:entity>'
                        f'<xbrli:period><xbrli:startDate>{y}-0{m}-01</xbrli:startDate>'
                        f'<xbrli:endDate>{y}-06-30</xbrli:endDate></xbrli:period></xbrli:context>')
        dates.append(f'<th><span class="zh">{y}年{m}月1日至6月30日</span></th>')
        cells.append(f'<td><ix:nonfraction contextRef="c{y}{m}" scale="3" unitRef="TWD" '
                     f'name="ifrs-full:Revenue" format="ixt:numdotdecimal">{value}</ix:nonfraction></td>')
    income = (f'<tr><th>代號</th><th>會計項目</th>{"".join(dates)}</tr>'
              f'<tr><td>4000</td><td>營業收入合計</td>{"".join(cells)}</tr>')
    tables = []
    for label in ("資產負債表", "綜合損益表", "現金流量表", "當期權益變動表", "去年同期權益變動表"):
        rows = income if label == "綜合損益表" else '<tr><td></td><td><ix:nonfraction>1</ix:nonfraction></td></tr>'
        tables.append(f'<div>單位：新臺幣仟元</div><table><tr><th>{label}</th></tr>{rows}</table>')
    return (f'<html><body>{tags}<xbrli:unit id="TWD"><xbrli:measure>iso4217:TWD</xbrli:measure>'
            f'</xbrli:unit>{"".join(contexts)}{"".join(tables)}</body></html>')


def extract(text):
    doc, tables = filings.parse(text.encode("cp950"), "2330", "2025Q2")
    return filings.revenue(doc, tables[1], "2330", "2025Q2")


def test_extract_by_period_not_position():
    ytd, quarter = extract(fixture())
    assert ytd["twd_thousands"] == 5000
    assert quarter == {"context": "c20254", "start": "2025-04-01", "end": "2025-06-30",
                       "twd_thousands": 2100}
    assert filings.quarterly(ytd, quarter, {"twd_thousands": 2900}, "2025Q2")["method"] == "reported"
    with pytest.raises(ValueError, match="disagree"):
        filings.quarterly(ytd, quarter, {"twd_thousands": 2901}, "2025Q2")


@pytest.mark.parametrize("original, replacement", [
    ("Consolidated report", "Individual report"), ("2330", "2454"), ("2025", "2023"),
    ("2025年4月", "2025年1月"), ("2025-04-01", "2025-01-01"), ("2025-06-30", "2025-09-30"),
    ("iso4217:TWD", "iso4217:USD"), ('scale="3"', 'scale="6"'),
    ("ifrs-full:Revenue", "ifrs-full:GrossProfit"), ("2,100", "2,10"),
    ('contextRef="c20254"', 'contextRef="c20251"'), ("營業收入合計", "營業成本合計"),
    ("</xbrli:entity>", "<xbrli:segment></xbrli:segment></xbrli:entity>"),
    ('scale="3"', 'scale="3" sign="-"'), ("單位：新臺幣仟元", "單位：美元"),
    ("<xbrli:identifier>2330", "<xbrli:identifier>2454"),
])
def test_reject_mismatches(original, replacement):
    with pytest.raises(ValueError):
        extract(fixture().replace(original, replacement, 1))


def test_fourth_quarter_is_not_annual():
    annual = {"twd_thousands": 9200, "end": "2025-12-31"}
    nine_months = {"twd_thousands": 6800, "end": "2025-09-30"}
    result = filings.quarterly(annual, None, nine_months, "2025Q4")
    assert result["method"] == "annual_minus_9m"
    assert result["prior_ytd"] == nine_months
    assert result["twd_thousands"] == 2400
    assert result["start"] == "2025-10-01"


def test_stop_on_rate_limit(monkeypatch):
    calls = []

    def limited(self, url, **kwargs):
        calls.append(url)
        response = filings.requests.Response()
        response.status_code = 429
        return response

    monkeypatch.setattr(filings.requests.Session, "get", limited)
    monkeypatch.setattr(filings.Path, "mkdir", lambda *a, **kw: None)
    monkeypatch.setattr(filings.Path, "exists", lambda *a: False)
    monkeypatch.setattr(filings.time, "sleep", lambda delay: None)
    with pytest.raises(RuntimeError, match="429"):
        filings.download()
    assert calls == [filings.source("2330", "2023Q1")]
