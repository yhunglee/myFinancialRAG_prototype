from research_tables import table_evidence


def parts(body):
    return [(body[:240], dict(ticker="2330", year=2025, quarter="Q4", chunk_index=1)),
            (body[90:], dict(ticker="2330", year=2025, quarter="Q4", chunk_index=2))]


HEADER = "| NT$ billions | 4Q25 | 3Q25 |\n" + "| Unrelated | 22 | 33 |\n" * 10


def test_aligned_table_and_citations():
    rows = parts(HEADER + "| Gross Margin | 62.3% | 59.5% |\n")
    fact = table_evidence("2330.TW", "2025Q3", rows, ["gross_margin"])["gross_margin"]
    assert fact["value"] == "59.5" and fact["source"]["chunks"] == [1, 2]


def test_wrong_width_ambiguous_or_unrelated_table():
    for suffix in ("| Gross Margin | 62.3% |", "\n| Gross Margin | 62.3% | 59.5% |",
                   "| Gross Margin | 62.3% | 59.5% |\n| Gross Margin | 62.3% | 58.5% |"):
        assert not table_evidence("2330.TW", "2025Q3", parts(HEADER + suffix), ["gross_margin"])
    for key, value in [("ticker", "2454"), ("chunk_index", 3), ("quarter", "Q3")]:
        rows = parts(HEADER + "| Gross Margin | 62.3% | 59.5% |")
        rows[1][1][key] = value
        assert not table_evidence("2330.TW", "2025Q3", rows, ["gross_margin"])
