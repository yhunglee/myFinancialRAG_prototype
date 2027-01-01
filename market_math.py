"""從指定日期的 TWSE 觀測值計算；不以最近交易日冒充指定日期。"""
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, localcontext, ROUND_HALF_UP
import json
import re
import sqlite3
import financial_market as market
import finance_trace as trace

NAME = r'[\w*-]+(?:（\d{4}）)?'
DAY = r'\d{4}-\d{2}-\d{2}'
FIELDS = {'本益比':('pe_ratio','倍'), '股價淨值比':('pb_ratio','倍'), '殖利率':('dividend_yield_pct','%')}


def intent(question):
    text = re.sub(r'\s+', '', question).rstrip('？?。')
    # 交易日在前時僅接受單一估值查詢；不將截止日誤認為交易日。
    pb = re.fullmatch(rf'(?:請)?(?:查詢|查一下|查)?({DAY})(?:收盤後)?[，,]?({NAME})的(?:P/B|PB|股價淨值比)(?:是|為)?(?:幾|多少)倍', text, re.I)
    if pb:
        return 'value',pb[1],'股價淨值比',[pb[2]]
    m = re.fullmatch(rf'({NAME})({DAY})的?(本益比|股價淨值比|殖利率)(?:為|是)?多少(倍|%)?', text)
    if m and (not m[4] or m[4]==FIELDS[m[3]][1]):
        return 'value',m[2],m[3],[m[1]]
    m = re.fullmatch(rf'依?({NAME})({DAY})的?本益比，?(?:倒數換算|換算|推算)的?盈餘殖利率(?:為|是)?(?:百分之)?多少%?(?:？取小數兩位)?',text)
    if m:
        return 'inverse',m[2],'本益比',[m[1]]
    m = re.fullmatch(rf'({DAY})({NAME})[、與和]({NAME})誰的(本益比|股價淨值比|殖利率)較高？(?:請以)?(\2|\3)減(\2|\3)(?:算出差距|差多少)?(?:（(倍|個百分點)）)?',text)
    if m and m[5]!=m[6] and (not m[7] or m[7]==('個百分點' if m[4]=='殖利率' else '倍')):
        return 'difference',m[1],m[4],[m[5],m[6]]
    m = re.fullmatch(rf'({NAME})(\d{{4}})年(\d{{1,2}})月營收比(\d{{1,2}})月增減多少(?:新台幣千元)?(?:（當月減上月）)?',text)
    if m and 1<=int(m[3])<=12 and int(m[4])==(int(m[3])-1 or 12):
        return 'monthly',f'{m[2]}-{int(m[3]):02}','營收',[m[1]]


def find(db, name, period, source, day):
    company, _, code = name.rstrip('）').partition('（')
    rows = db.execute("""SELECT ticker,available_at,raw_json FROM market_snapshots
        WHERE source=? AND available_at<=? AND json_extract(fact,'$.period')=?
        AND (json_extract(fact,'$.company')=? OR ticker=?)
        ORDER BY available_at DESC""",(source,day,period,company,company)).fetchall()
    if len({r[0] for r in rows})!=1:
        raise ValueError(f'{name} {period} 無唯一可用觀測值')
    ticker,seen,raw=rows[0]
    raw=json.loads(raw)
    fact=market._normalize(source,raw,seen)
    if (fact['period']!=period or fact['ticker']!=ticker or (code and code!=ticker)
            or company not in (ticker,fact['company'])):
        raise ValueError('公司或資料期間不符')
    return fact,raw


def answer(task, as_of=None, path=market.DEFAULT_DB, contexts=None):
    op,period,label,names=task
    day = as_of or market._today()
    if date.fromisoformat(day).isoformat()!=day or not path.is_file():
        raise ValueError('缺少有效截止日或市場資料庫')
    source='monthly_revenue' if op=='monthly' else 'valuation'
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('BEGIN')
        rows=[find(db,name,period,source,day) for name in names]
    codes=[f['ticker'] for f,_ in rows]
    if len(set(codes))!=len(codes):
        raise ValueError('需比較不同公司')
    values=[]
    operands=[]
    lines=[]
    def cite(f,p,key,v,u):
        if v is None or not re.fullmatch(r'-?\d+(?:\.\d+)?',str(v)):
            raise ValueError(f'{key} 無有效數值')
        values.append(Decimal(str(v)))
        if trace.active():
            # 行情沒有 PDF 頁碼，以原始快照內容及觀測日定位。
            md = dict(f, revision=trace.digest(raw), page=None)
            operands.append(dict(text=json.dumps(raw,ensure_ascii=False), metadata=md,
                                 ticker=f['ticker'], period=p, metric=key, value=str(v), unit=u))
        lines.append(f"[{f['ticker']} {p} {key} 觀測日{f['available_at']}]({f['source_url']})：{v} {u}")
    for fact,raw in rows:
        if contexts is not None:
            contexts.append(dict(text=json.dumps(raw,ensure_ascii=False),metadata=fact))
        if op=='monthly':
            unit='新台幣千元'
            prev=(date.fromisoformat(period+'-01')-timedelta(days=1)).isoformat()[:7]
            cite(fact,period,'當月營收',fact['monthly_revenue_twd_thousands'],unit)
            cite(fact,prev,'上月營收',raw.get('營業收入-上月營收'),unit)
        else:
            key,unit=FIELDS[label]
            cite(fact,period,label,fact[key],unit)
    with localcontext() as ctx:
        ctx.prec=50
        result=values[0]
        if op=='inverse':
            if result<=0:
                raise ValueError('本益比需為正')
            label,unit='盈餘殖利率（100 ÷ 本益比）','%'
            result=(100/result).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
        elif len(values)==2:
            result-=values[1]
            if unit=='%':
                unit='個百分點'
            label='當月減上月' if op=='monthly' else ('兩者相同' if not result else codes[int(result<0)]+' 較高')+'，前列減後列'
    trace.record('subtract' if op in ('difference','monthly') else op, operands, result, unit)
    return f'{label}：{result:f} {unit}。\n'+'\n'.join(lines)
