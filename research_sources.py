"""明確指定來源時走離線查詢，不交給模型重寫日期或數字。"""
from datetime import date
import os
import re

import financial_market as market


def market_lines(question, tickers):
    dates = re.findall(r'20\d\d-\d\d-\d\d', question)
    if len(dates) != 1 or re.search(r'20\d\d', question.replace(dates[0], '')):
        return [], ['請指定一個快照日期 YYYY-MM-DD']
    try:
        cutoff = min(date.fromisoformat(dates[0]), date.fromisoformat(os.getenv('RAG_AS_OF') or dates[0])).isoformat()
    except ValueError:
        return [], ['快照日期無效']
    lines, missing = [f'TWSE 截至 {cutoff} 的最近觀測（非即時報價）'], []
    for ticker in tickers:
        rows = market.lookup(market.DEFAULT_DB, ticker.split('.')[0], cutoff)
        missing.extend(f'{ticker} {key} 無可用快照' for key in market.SOURCES if not any(row['source'] == key for row in rows))
        for row in rows:
            if row['source'] == 'monthly_revenue':
                text = f"月營收 {row['monthly_revenue_twd_thousands']:,} 千元（新台幣）"
            else:
                def ratio(key, unit):
                    return f'{row[key]}{unit}' if row[key] is not None else '未提供'
                text = (f"本益比 {ratio('pe_ratio', '倍')}、股價淨值比 {ratio('pb_ratio', '倍')}、"
                        f"殖利率 {ratio('dividend_yield_pct', '%')}")
            lines.append(f"{ticker} {row['period']}｜{text} [觀測日 {row['available_at']}]({row['source_url']})")
    return lines, missing


def evidence_search(question, tickers, collection, window):
    if not tickers:
        return [], ['請指定公司']
    term = re.search(r'法說會逐字稿\s*[:：](.*)', question)
    if not term:
        return market_lines(question, tickers)
    if re.search(r'TWSE|證交所|20\d\d-\d\d-\d\d', question, re.I):
        return [], ['逐字稿搜尋請單獨指定季度區間；歷史截止日請用 RAG_AS_OF']
    word = term[1].strip().rstrip('？?')
    if not word or len(word) > 80:
        return [], ['請指定 1 至 80 字的原文關鍵字']
    pattern = re.compile(r'(?<![A-Za-z0-9])' + re.escape(word) + r'(?![A-Za-z0-9])', re.I)
    lines, missing = ['逐字稿原文摘錄（可能含分析師提問，不代表管理層立場）'], []
    for ticker in tickers:
        code = ticker.split('.')[0]
        rows = collection.get(where={'$and': [{'ticker': code}, {'kind': 'transcript'}]}, include=['documents', 'metadatas'])
        matches, available = {}, set()
        for doc, meta in zip(rows['documents'], rows['metadatas'], strict=True):
            if meta.get('kind') != 'transcript' or meta.get('ticker') != code:
                continue
            period = str(meta['year']) + meta['quarter']
            available.add(period)
            hit = pattern.search(doc)
            if hit and (period not in matches or meta['chunk_index'] < matches[period][0]):
                quote = ' '.join(doc[max(0, hit.start()-120):hit.end()+160].split())
                matches[period] = (meta['chunk_index'], quote, meta)
        periods = window(question[:term.start()], max(available, default=None), 1)
        if not periods:
            missing.append(f'{ticker} 查無逐字稿或季度區間無效')
        for period in periods:
            if period not in matches:
                missing.append(f'{ticker} {period} ' + ('未命中關鍵字' if period in available else '無逐字稿'))
                continue
            chunk, quote, meta = matches[period]
            lines.append(f"[{ticker} {period} p.{meta['page']} chunk {chunk}]({meta['source']})\n> …{quote}…")
    return lines, missing
