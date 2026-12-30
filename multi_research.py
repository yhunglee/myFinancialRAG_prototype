"""跨來源研究：依問題選工具，逐季對齊可用日，缺證時保留已核對的部分。"""
from datetime import date
from decimal import Decimal, localcontext
from contextlib import closing
import json
import os
import re
import sqlite3

from filing_store import open_store
from filing_views import Snapshot
from financial_facts import extract_fact
import financial_market as market


def plan(question):
    tasks = ['filings']
    for name, pattern in [('monthly_revenue', '月營收|核對|交叉驗證'), ('valuation', '殖利率|估值|本益比|淨值比'),
                          ('calls', '法說|管理層|逐字稿'), ('external', '資產負債|現金流|股價歷史|外部資料|總經|報表明細')]:
        if re.search(pattern, question):
            tasks.append(name)
    if len(tasks) == 1 and not re.search('營收|收入|revenue', question, re.I):
        tasks.extend(['monthly_revenue', 'valuation'])
    return tasks


def dated(question):
    dates = re.findall(r'20\d\d-\d\d-\d\d', question)
    if len(dates) > 1 or (not dates and re.search(r'截至|截止|as of|20\d\d[-/年]\d', question, re.I)):
        raise ValueError('日期請用 YYYY-MM-DD')
    limits = [date.fromisoformat(x) for x in [*dates, os.getenv('RAG_AS_OF')] if x]
    return min(limits).isoformat() if limits else None


def reconcile(period, million, points):
    end = int(period[-1]) * 3
    months = {f'{period[:4]}-{i:02}' for i in range(end-2, end+1)}
    rows = [r for r in points if r['period'] in months and r.get('monthly_revenue_twd_thousands') is not None]
    if len(rows) != 3 or {r['period'] for r in rows} != months:
        return None
    with localcontext() as ctx:
        ctx.prec = 50
        return sum(Decimal(r['monthly_revenue_twd_thousands']) for r in rows)/1000 - Decimal(million)


def observations(code, day):
    if not market.DEFAULT_DB.is_file():
        return []
    with closing(sqlite3.connect(market.DEFAULT_DB.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        data = db.execute('''SELECT fact FROM market_snapshots WHERE ticker=? AND available_at<=?
                             ORDER BY available_at DESC''', (code, day))
        result = {}
        for raw, in data:
            row = json.loads(raw)
            key = row['source'], row['period'] if row['source'] == 'monthly_revenue' else ''
            result.setdefault(key, row)
        return list(result.values())


def synthesize(period, million, rows, tasks):
    lines, gaps = [], []
    for task in ('monthly_revenue', 'valuation'):
        if task not in tasks:
            continue
        candidates = [r for r in rows if r['source'] == task]
        if not candidates:
            gaps.append('無可用快照：' + task)
            continue
        row = max(candidates, key=lambda r: r['period'])
        if task == 'valuation':
            labels = [('pe_ratio','本益比','倍'), ('pb_ratio','股價淨值比','倍'), ('dividend_yield_pct','殖利率','%')]
            value = '、'.join(f'{label} {row[k]}{unit}' for k,label,unit in labels if row.get(k) is not None)
            if not value:
                gaps.append('估值欄位缺失')
                continue
        else:
            value = f"月營收 {row['monthly_revenue_twd_thousands']:,} 千元（新台幣）"
            diff = reconcile(period, million, candidates) if million is not None else None
            if diff is None:
                gaps.append(f'{period} 無完整同季三個月或季報，不能核對合計')
            else:
                lines.append(f'{period} 三個月合計減季報 = {diff:f} 百萬新台幣（須另核對四捨五入及合併口徑）')
                for point in candidates:
                    if point['period'][:4] == period[:4] and (int(point['period'][-2:])-1)//3+1 == int(period[-1]):
                        lines.append(f"[{point['period']} 月營收 {point['monthly_revenue_twd_thousands']} 千元，觀測 {point['available_at']}]({point['source_url']})")
        lines.append(f"另列最近快照（非季末值）：{row['period']} {value} [TWSE {row['available_at']}]({row['source_url']})")
    return lines, gaps


def run(question, tickers, window):
    try:
        cutoff = dated(question)
    except ValueError:
        return [], ['日期無效，請用單一 YYYY-MM-DD']
    if not tickers:
        return [], ['請指定公司']
    tasks = plan(question)
    scope = re.sub(r'20\d\d-\d\d-\d\d', '', question)
    day = cutoff or market._today()
    lines, missing = ['來源：' + ' → '.join(tasks) + ('；截至 ' + cutoff if cutoff else '；依本機現有版本')], []
    # SQLite 連線及版本快照在同一工作執行緒建立，避免改寫共用的 Agent 狀態。
    store = open_store()
    try:
        view = Snapshot(store, cutoff)
        for ticker in tickers:
            code = ticker.split('.')[0]
            lines.append('### ' + ticker)
            available = view.get(where={'$and':[{'ticker':code},{'kind':{'$in':['release','filing','earnings']}}]}, include=['metadatas'])
            latest = max((str(m['year'])+m['quarter'] for m in available['metadatas']), default=None)
            periods = window(scope, latest, 1)
            if not periods and re.search(r'20\d\d|Q[1-4]', scope):
                missing.append(ticker + ' 季度區間無效或超過十二季')
                continue
            if not periods:
                missing.append(ticker + ' 查無季報')
            amount = None
            for period in periods:
                amount = None
                where = {'$and':[{'ticker':code},{'year':int(period[:4])},{'quarter':period[4:]},
                                 {'kind':{'$in':['release','filing','earnings']}}]}
                rows = view.get(where=where, include=['documents','metadatas'])
                item = dict(company=ticker, period=period, topic='營收', metadata=rows['metadatas'], retrieved_contexts=rows['documents'])
                fact = extract_fact(item, ticker)
                from issuer_index import lookup as issuer_lookup
                ix = issuer_lookup(code, period, cutoff)
                if ix:
                    with localcontext() as ctx:
                        ctx.prec = 50
                        exact = Decimal(ix[0]) / 1000
                        if fact and fact['currency'] == 'TWD':
                            scale = 1000 if fact['unit'] == 'billion' else 1
                            reported = Decimal(fact['value'])
                            tolerance = Decimal(1).scaleb(reported.as_tuple().exponent)*scale/2
                            if abs(exact-reported*scale) > tolerance:
                                missing.append(f'{ticker} {period} 新聞稿與財報超出捨入差異，停止採值')
                                continue
                    if not fact:
                        amount = exact
                        note = f'（全年減[前三季]({ix[2]})）' if ix[2] else ''
                        lines.append(f'{period} 營收 {amount:f} 百萬新台幣 [{ticker} MOPS]({ix[1]}){note}')
                        continue
                    lines.append(f'{period} [MOPS]({ix[1]}) 核對：{exact:f} 百萬元' + (f'（全年減[前三季]({ix[2]})）' if ix[2] else ''))
                if not fact or fact['currency'] != 'TWD' or fact['unit'] not in ('million','billion'):
                    missing.append(f'{ticker} {period} 無唯一台幣營收')
                    continue
                with localcontext() as ctx:
                    ctx.prec = 50
                    amount = Decimal(fact['value']) * (1000 if fact['unit']=='billion' else 1)
                meta = rows['metadatas'][fact['source']['context_index']]
                lines.append(f"{period} 營收 {amount:f} 百萬新台幣 [{ticker} chunk {meta['chunk_index']}]({meta['source']})")
            if 'valuation' in tasks or 'monthly_revenue' in tasks:
                extra, gaps = synthesize(periods[-1] if periods else '未指定季度', amount, observations(code,day),tasks)
                lines.extend(extra)
                missing.extend(ticker+' '+gap for gap in gaps)
            if 'calls' in tasks and periods:
                from call_research import search_calls
                term = re.search(r'(?:法說會|逐字稿|管理層)[:：]([^，。；\s]+)', question)
                quotes, gaps = search_calls(code, periods, term[1] if term else 'guidance', as_of=cutoff)
                lines.extend(quotes)
                missing.extend(gaps)
            if 'external' in tasks:
                from external_finance import lookup
                facts = lookup(code, day)
                if not facts:
                    missing.append(ticker + ' 無可用外部資料')
                if '總經' in question:
                    for symbol in ('DGS10','DEXTAUS'):
                        macro = lookup(symbol,day)
                        if not macro:
                            missing.append(symbol + ' 查無可用觀測')
                        facts.extend(macro)
                labels = {'assets_twd_thousands':'資產總計（千元）','revenue_twd_thousands':'營收（千元，按原表期間）',
                          'operating_cash_flow_twd_thousands':'營業現金流（千元）','close_twd':'收盤價（新台幣）',
                          'us_10y_yield_pct':'美國十年期公債殖利率（%）','twd_per_usd':'美元兌新台幣'}
                for row in facts:
                    fields = row['fields']
                    selected = [f'{label} {fields[key]}' for key,label in labels.items() if fields.get(key) is not None]
                    value = '、'.join(selected) or json.dumps(fields,ensure_ascii=False,default=str)
                    lines.append(f"另列外部資料 {row['period']}：{value} [{row['source']}，可用日 {row['available_at']}]({row['source_url']})")
    finally:
        store.db.close()
    return lines, missing
