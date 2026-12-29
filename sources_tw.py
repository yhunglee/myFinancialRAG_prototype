"""在專案根目錄執行 python sources_tw.py；預設只讀快取中的台積電逐字稿。

可將合法取得的官方原檔放到 .financial_data/raw/2330_2025Q4_transcript.pdf 等位置，
或在官網允許下載時加 --tsmc-transcripts。SEC 6-K Ex.99.1 留存原始 .htm，
另存正文 .txt 供索引使用。逐字稿的會議日並非可驗證的上架日期。
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import pypdfium2 as pdf
import requests


ROOT = Path(".financial_data")
# SEC EDGAR CIK 1046179：以各季 6-K 的 Exhibit 99.1 連結為準，不推算檔名。
SEC = "https://www.sec.gov/Archives/edgar/data/1046179/"
IR = "https://investor.tsmc.com/english/encrypt/files/encrypt_file/reports/"
# https://www.mediatek.com/investor-relations/financial-information
MTK = "https://www.mediatek.com/hubfs/MediaTek%20Assets/Pdfs/Quarterly%20Earnings%20Release/"
# 財報季度: (SEC 申報路徑, 台積電投資人關係網站逐字稿目錄)
TSMC = {
    "2023Q1": ("000162828023012121/a1q23e_withguidancexfinal.htm",
               "2023-04/882aa7c981570fe00c0bba76648983b02b54cbf4"),
    "2023Q2": ("000162828023025146/a2q23e_withguidancexfinalx.htm",
               "2023-07/7ec677062ca442e429b632ccd6d4f31ad53b1ce7"),
    "2023Q3": ("000104617923000014/a3q23e_withguidancexfinal.htm",
               "2023-10/b2fc08165bbaf6fc1a2db26500e6f78f1db85ebd"),
    "2023Q4": ("000104617924000005/a4q24e_withguidancexfinal.htm",
               "2024-03/1979f7d585d258f1026b753e4b8a98a046bc81d3"),
    "2024Q1": ("000104617924000046/a1q24e_withguidancexfinal.htm",
               "2024-04/34ff75e23e53246302ce3a8d90d0423c57c6b120"),
    "2024Q2": ("000104617924000083/a2q24e_withguidancexfinal.htm",
               "2024-08/5122725a56670882d777a8e8bfe0ed247cc55330"),
    "2024Q3": ("000104617924000116/a3q24e_withguidancexfinal.htm",
               "2024-10/b474da862d1c24b1aa0c635a9f771261d93d3154"),
    "2024Q4": ("000104617925000004/a4q24e_withguidancexfinal.htm",
               "2025-01/84aeb15bbe33894365d33f52e027c5268ba95dcf"),
    "2025Q1": ("000104617925000035/a1q25e_withguidancexfinal.htm",
               "2025-04/7630274eecc1197a4e3ea6a415f44a47204fe10a"),
    "2025Q2": ("000104617925000082/a2q25e_withguidancexfinal.htm",
               "2025-07/1f4f86c935f1de837672a6973154e64b26bdae57"),
    "2025Q3": ("000104617925000116/a3q25e_withguidancexfinal.htm",
               "2025-10/6860312f04fd291d0f26b46c1234f84e6332717e"),
    "2025Q4": ("000104617926000008/a4q25e_withguidancexfinal.htm",
               "2026-01/51d09df96cd89ac19d65af39032b038dc2896a24"),
}


def catalog():
    for period, (release, folder) in TSMC.items():
        short = f"{period[-1]}Q{period[2:4]}"
        yield "2330", period, "earnings", SEC + release
        yield "2330", period, "transcript", f"{IR}{folder}/TSMC%20{short}%20Transcript.pdf"
        base = f"{MTK}{period[:4]}/Quarterly%20Earnings%20Release-{period}/"
        name = "Press%20Release.pdf" if period >= "2025Q2" else "Press-Release.pdf"
        yield "2454", period, "earnings", base + name
        # 2023Q3 官網曾誤連至 3Q24；每次以內文核對，待官方更正才收錄。
        yield "2454", period, "transcript", base + "Transcript.pdf"


def verify(ticker, period, kind, text):
    """Check the headline/period-end, not a year-on-year comparison in the body."""
    title = " ".join(text.split())[:1200].lower()
    year, q = int(period[:4]), int(period[-1])
    short = f"{q}q{year % 100}"
    if kind == "transcript":
        if ticker == "2330":
            valid = ("transcript" in title and "earnings call" in title and
                     f"q{q} {year} taiwan semiconductor" in title)
        else:
            valid = f"mediatek {short} earnings call" in title[:120] and "prepared remarks" in title
        if not valid:
            raise ValueError("逐字稿公司、季度或種類不符")
        return None

    if ticker == "2330":
        end = ("march 31", "june 30", "september 30", "december 31")[q - 1]
        valid = ("tsmc reports" in title and "consolidated revenue" in title and
                 f"quarter ended {end}, {year}" in title)
    else:
        code = re.search(r"\b[1-4]q\d{2}\b", title[:120])
        valid = (code and code[0] == short and "mediatek inc. reports" in title
                 and "revenue" in title)
    if not valid:
        raise ValueError("財報公司、季度或種類不符")
    # 只讀新聞稿日期，不用季末、HTTP 時戳或下載日推估。
    stamp = re.search(r"\b(jan(?:uary)?|feb(?:ruary)?|apr(?:il)?|may|jul(?:y)?|aug(?:ust)?|"
                      r"oct(?:ober)?|nov(?:ember)?)\.? (\d{1,2}), (20\d\d)\b", title[:210])
    if not stamp:
        return None
    month = "jan feb mar apr may jun jul aug sep oct nov dec".split().index(stamp[1][:3]) + 1
    published = date(int(stamp[3]), month, int(stamp[2]))
    if published.year != year + (q == 4) or month not in (q * 3 % 12 + 1, q * 3 % 12 + 2):
        raise ValueError("公布日期與季度不符")
    return published.isoformat()


def extract(raw, is_sec):
    if is_sec:
        soup = BeautifulSoup(raw, "html.parser")
        if not soup.body:
            raise ValueError("缺少 SEC 申報正文")
        return "\n".join(" ".join(block.stripped_strings) for block in
                         soup.body.find_all(["div", "p"], recursive=False))
    if not raw.startswith(b"%PDF-"):
        raise ValueError("非 PDF")
    with pdf.PdfDocument(raw) as doc:
        return "\n".join(page.get_textpage().get_text_bounded() for page in doc)


def collect(tsmc_transcripts=False):
    folder = ROOT / "raw"
    folder.mkdir(parents=True, exist_ok=True)
    skipped = set() if tsmc_transcripts else {"investor.tsmc.com"}
    rows = []
    with requests.Session() as session:
        session.headers["User-Agent"] = "rag-practice/1.0 financial research (local educational project)"
        for ticker, period, kind, url in catalog():
            host = urlsplit(url).hostname
            is_sec = url.startswith(SEC)
            stem = f"{ticker}_{period}_{kind}"
            path = folder / (stem + (".htm" if is_sec else ".pdf"))
            cached = path.is_file()
            if not cached and host in skipped:
                continue
            try:
                if cached:
                    raw = path.read_bytes()
                else:
                    time.sleep(1)
                    response = session.get(url, timeout=30, allow_redirects=False)
                    if response.status_code in (401, 403, 429):
                        skipped.add(host)
                    if response.status_code != 200:
                        raise ValueError(f"HTTP {response.status_code}")
                    raw = response.content
                text = extract(raw, is_sec)
                published = verify(ticker, period, kind, text)
                if not cached:
                    path.write_bytes(raw)
                if is_sec:
                    path = path.with_suffix(".txt")
                    path.write_text(text, encoding="utf-8")
                rows.append(dict(ticker=ticker, period=period, kind=kind, url=url,
                                 published=published, path=path.as_posix()))
                print(stem, published, len(text), flush=True)
            except (ValueError, OSError, requests.RequestException, pdf.PdfiumError) as error:
                print(stem, error, flush=True)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tsmc-transcripts", action="store_true")
    records = collect(parser.parse_args().tsmc_transcripts)
    manifest = ROOT / "manifest.json"
    print(f"已驗證 {len(records)}/48；未取得或未核實者不列入清單。")
    if not records:
        raise SystemExit(1)
    pending = ROOT / "raw" / "manifest.tmp"
    pending.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    pending.replace(manifest)
