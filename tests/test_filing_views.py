from filing_views import snapshot_filter, verified_rows


def test_tsmc_no_annual_or_usd():
    page = "NT$ billions unless otherwise noted) 4Q25 3Q25 4Q24 QoQ YoY 2025 2024\nNet Revenue (US$ billions) 1 2 3 4% 5% 6 7\nNet Revenue 10 20 30 4% 5% 60 70"
    assert list(verified_rows(page, "2330", "2025Q4")) == ["NT$ billions\n| Metric | 4Q25 | 3Q25 | 4Q24 |\n| Net Revenue | 10 | 20 | 30 |"]
    assert not list(verified_rows(page, "2330", "2025Q3"))
    assert not list(verified_rows(page.replace("10 20", "10"), "2330", "2025Q4"))


def test_mediatek_repeated_column():
    page = "Unit: Millions of New Taiwan dollars\n4Q 2025 4Q 2024 YoY% 4Q 2025 3Q 2025 QoQ%\nNet Sales 10 8 25% 10 5 100%"
    assert "10 | 8 | 5" in next(verified_rows(page, "2454", "2025Q4"))
    assert not list(verified_rows(page.replace("10 5", "11 5"), "2454", "2025Q4"))
    assert not list(verified_rows(page.replace("Taiwan", "US"), "2454", "2025Q4"))


def test_no_visible_versions_never_means_all():
    assert snapshot_filter([], None) == {"revision": {"$eq": "NO_VISIBLE_REVISION"}}
    assert snapshot_filter(["v"], {"ticker": "2330"})["$and"][1] == {"ticker": "2330"}


def test_release_rejects_wrong_period_and_annual_value():
    from filing_views import release_rows
    text = '4Q25 consolidated revenue of NT$150,188 million, 2025 consolidated revenue of NT$595,966 million'
    assert not list(release_rows(text, '2454', '2025Q3'))
    row, = release_rows(text, '2454', '2025Q4')
    assert '150,188' in row and '595,966' not in row
    text = 'consolidated revenue of NT$1,046.09 billion, net income of NT$505.74 billion for the fourth quarter ended December 31, 2025.'
    assert not list(release_rows(text, '2330', '2025Q1'))
    assert '1,046.09' in next(release_rows(text, '2330', '2025Q4'))
