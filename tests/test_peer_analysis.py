from peer_analysis import peers


def fact(ticker, key, value, unit="million", currency="TWD", period="2025Q4"):
    return dict(ticker=ticker, metric=key, period=period, value=value, unit=unit, currency=currency,
                source=dict(document_period=period, chunk_index=3))


def data():
    pairs = [("2330.TW", "2", "billion", "55"), ("2454.TW", "1900", "million", "55"),
             ("2317.TW", "1600", "million", "30")]
    return {t: {"2025Q4": {"revenue": fact(t, "revenue", v, u),
                           "gross_margin": fact(t, "gross_margin", m, "%", None)},
                "2024Q4": {"revenue": fact(t, "revenue", "1500", period="2024Q4")}} for t, v, u, m in pairs}


def test_three_peers_and_ties():
    lines, missing = peers(data(), ["2025Q4"])
    text = "\n".join(lines)
    assert "2330.TW、2454.TW 並列" in text
    assert "25.00 個百分點" in text and "400.00 TWD million" in text
    assert "+33.33%" in text and "2330.TW 2024Q4，chunk 3" in text
    assert "樣本中位數" in text and "非全產業" in text


def test_reject_currency_mismatch_and_wrong_source():
    table = data()
    table["2330.TW"]["2025Q4"]["revenue"]["currency"] = "USD"
    table["2317.TW"]["2025Q4"]["gross_margin"]["ticker"] = "NVDA"
    lines, missing = peers(table, ["2025Q4"])
    assert any("幣別" in x for x in missing)
    assert any("2317.TW" in x and "毛利率" in x for x in missing)
    assert "TWD million" not in "".join(lines)


def test_partial_peer_cannot_imply_leadership():
    table = data()
    table["2330.TW"] = {}
    lines, missing = peers(table, ["2025Q4"])
    assert missing and "最高" not in "".join(lines) and "2454.TW" in "".join(lines)
