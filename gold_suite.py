"""離線重建 gold300：python -B gold_suite.py；--check 比對本機快照；--schema 印 JSON Schema。

僅使用 raw 的 2023–25 年 2330/2454 單季 TIFRS 財報、2454 已有逐字稿
（缺 2023Q3）及 market.sqlite3 的十家半導體公司快照。不讀系統答案。
本機 URL 為相對 repo 的 URI；PDF 頁碼從 1 起算，空白折疊，移除 PDF 軟分隔符。
財報以文件標示日期為 as_of，法說逐字稿未確認公告日採 null，不代表實際上網時刻；市場以 available_at
為截點，另列交易日/出表日。未知日期用 null，不以季末代替。拒答證據標示
限定來源的資訊邊界，不表示公司未在其他地方揭露。題目會共用文件與數值。

評分：expected.operands 依公式順序列原數與零基 evidence_index；difference=a-b，
growth_pct=(a-b)/b*100，ratio_pct=a/b*100，inverse_pct=100/a，sum=加總。
abs_tol 以指定單位計；keywords 是語意核對提示，不宜強制逐字命中。tool 為建議
能力類別，不是實測路由。評測時只傳 question 和 as_of，勿將 gold 餵給受測端。
"""
import argparse
import html
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

DATA = Path(__file__).resolve().parent / ".financial_data"
RAW, DB, OUTPUT = DATA / "raw", DATA / "market.sqlite3", DATA / "gold300.json"
GROUPS = ("numeric_lookup", "cross_quarter", "peer_comparison", "calculation",
          "earnings_call", "refusal")
QUARTERS = [f"{y}Q{q}" for y in range(2023, 2026) for q in range(1, 5)]
T, M = "2330", "2454"
NAMES = {T: "台積電", M: "聯發科"}
TICKERS = (T, M, "2303", "2379", "3034", "3711", "3443", "3661", "2408", "2344")
MILLION = "新台幣百萬元"
METRICS = {
    "revenue": ("營收", MILLION), "net": ("淨利", MILLION),
    "gross": ("毛利", MILLION), "operating": ("營業利益", MILLION),
    "gross_margin": ("毛利率", "%"), "op_margin": ("營業利益率", "%"),
    "advanced": ("7 奈米及更先進製程占晶圓營收比重", "%"),
    "rd": ("研發費用", MILLION), "pe": ("本益比", "倍"),
    "pb": ("股價淨值比", "倍"), "yield": ("殖利率", "%"),
    "month": ("當月營收", "新台幣千元"), "previous": ("上月營收", "新台幣千元"),
}


def unique(pattern, text):
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1:
        raise ValueError(f"{pattern}: 找到 {len(matches)} 筆，無法唯一定位")
    return matches[0]


def require(condition, context):
    if not condition:
        raise ValueError(context)


def doc_date(text):
    match = unique(r"\b([A-Z][a-z]+)\.? (\d+), (20\d\d)\b", text)
    month = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split().index(match[1][:3])+1
    return date(int(match[3]), month, int(match[2])).isoformat()


def pdf_pages(path, count):
    import pypdfium2
    with pypdfium2.PdfDocument(path) as pdf:
        for i in range(count):
            with closing(pdf[i]) as page, closing(page.get_textpage()) as text:
                yield ' '.join(text.get_text_bounded().replace('\x02', '').split())


def evidence(path, when, quote, **metadata):
    return dict(url=path.relative_to(DATA.parent).as_posix(), quote=quote,
                source_date=when, available_at=when, **metadata)


@dataclass(frozen=True)
class Fact:
    ticker: str
    period: str
    metric: str
    value: Decimal
    source: dict

    @property
    def unit(self):
        return METRICS[self.metric][1]


def tsmc(period):
    path = RAW / f"2330_{period}_earnings.txt"
    text = ' '.join(path.read_text(encoding='utf-8').split())
    original = html.unescape(re.sub('<[^>]+>', '', path.with_suffix('.htm').read_text(encoding='utf-8')))
    compact = ''.join(original.split())
    when = doc_date(unique(r'HSINCHU, Taiwan, R.O.C., .*? -- TSMC', text)[0])
    code = period[-1] + 'Q' + period[2:4]
    header = f'(Unit: NT$ million, except for EPS) {code} Amount'
    require('TWSE: 2330' in text and header in text, path)

    def cite(quote):
        require(quote in text and ''.join(quote.split()) in compact, (path, quote))
        return evidence(path, when, quote)

    table = unique(re.escape(header) + r'.*?EPS \(NT\$\) [\d.]+', text)[0]
    margins = unique(r'Gross margin for the quarter was .*?net profit margin was [\d.]+%', text)[0]
    node = unique(r'Advanced technologies, defined as 7-nanometer .*?% of total wafer revenue\.', text)[0]
    facts = {}
    for key, label in [('revenue', 'Net sales'), ('gross', 'Gross profit'),
                       ('operating', 'Income from operations'), ('net', 'Net income')]:
        value = unique(label + r' ([\d,]+)', table)[1]
        facts[key] = Fact(T, period, key, Decimal(value.replace(',', '')), cite(table))
    for key, label, quote in [('gross_margin', 'Gross margin for the quarter was', margins),
                              ('op_margin', 'operating margin was', margins),
                              ('advanced', 'accounted for', node)]:
        facts[key] = Fact(T, period, key, Decimal(unique(label + r' ([\d.]+)%', quote)[1]), cite(quote))
    attribution = cite(unique(r'“[^”]+” said Wendell Huang, .*?Chief Financial Officer of TSMC\.', text)[0])
    outlook = cite(unique(r'Based on the Company’s current business outlook, .*?Revenue is expected .*?;', text)[0])
    return facts, attribution, outlook


def mediatek(period):
    path = RAW / f"2454_{period}_earnings.pdf"
    first, second = pdf_pages(path, 2)
    code = period[-1] + 'Q' + period[2:4]
    require('MediaTek Inc.' in first and f' 1 {code} ' in first and f' 2 {code} ' in second, path)
    when = doc_date(first.split(' 1 ')[0])
    facts = {}
    for key, prefix, page in [
        ('revenue', code + ' consolidated revenue of', 1),
        ('gross_margin', code + ' consolidated gross margin of', 1),
        ('net', code + ' consolidated net income of', 1),
        ('gross', r'The \w+-quarter gross profit was', 1),
        ('rd', 'R&D expenses of', 1 if 'R&D expenses of' in first else 2),
        ('operating', 'Operating income for the quarter was', 2),
        ('op_margin', 'Operating margin for the quarter was', 2),
    ]:
        suffix = r' ([\d.]+)%' if key.endswith('margin') else r' NT\$([\d,]+) million'
        match = unique(prefix + suffix, first if page == 1 else second)
        facts[key] = Fact(M, period, key, Decimal(match[1].replace(',', '')),
                          evidence(path, when, match[0], page=page))
    for key, pattern in [('revenue', r'\w+-quarter revenue was NT\$([\d,]+) million'),
                         ('gross_margin', r'Gross margin for the quarter was ([\d.]+)%')]:
        require(Decimal(unique(pattern, first)[1].replace(',', '')) == facts[key].value, path)
    return facts


def check_margins(facts):
    for amount, margin in [('gross', 'gross_margin'), ('operating', 'op_margin')]:
        actual = 100 * facts[amount].value / facts['revenue'].value
        require(abs(actual - facts[margin].value) <= Decimal('0.051'), facts[margin])


def market():
    # 只取 fact 內的來源網址；公司、日期、數值均由原始 raw_json 解析。
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        for ticker in TICKERS:
            facts = {}
            for source, day, fields in [
                ('valuation', '1151229', {'pe': 'PEratio', 'pb': 'PBratio', 'yield': 'DividendYield'}),
                ('monthly_revenue', '1151217', {'month': '營業收入-當月營收', 'previous': '營業收入-上月營收'}),
            ]:
                rows = db.execute('SELECT available_at,raw_json,json_extract(fact,\'$.source_url\') '
                                  'FROM market_snapshots WHERE ticker=? AND source=? AND available_at=?',
                                  (ticker, source, '2026-12-30')).fetchall()
                require(len(rows) == 1, (ticker, source))
                available, raw, url = rows[0]
                d = json.loads(raw)
                require(d.get('Code', d.get('公司代號')) == ticker and
                        d.get('Date', d.get('出表日期')) == day and url.startswith('https://openapi.twse.com.tw/'), ticker)
                stamp = date(1911+int(day[:3]), int(day[3:5]), int(day[5:])).isoformat()
                if source == 'valuation':
                    name = d['Name']
                else:
                    require(d['公司名稱'] == name and d['資料年月'] == '11511' and d['產業別'] == '半導體業', ticker)
                ev = dict(url=url, quote=raw, source_date=stamp, available_at=available,
                          table='market_snapshots', source=source)
                for key, field in fields.items():
                    period = {'month': '2026-11', 'previous': '2026-10'}.get(key, stamp)
                    facts[key] = Fact(ticker, period, key, Decimal(d[field]), ev)
            growth = 100*(facts['month'].value/facts['previous'].value - 1)
            require(abs(growth - Decimal(d['營業收入-上月比較增減(%)'])) < Decimal('0.000001'), ticker)
            yield name, facts


def record(group, q, answer, evidence_list, tool, tickers, periods, **expected):
    days = [e['available_at'] for e in evidence_list]
    return dict(category=group, question=q, reference=answer, evidence=evidence_list,
                tool=tool, as_of=max(days) if all(days) else None, refuse=group == 'refusal',
                tickers=tickers, periods=periods, expected=expected)


def number(d):
    return int(d) if d == int(d) else float(d)


def numeric(group, q, op, *facts):
    a, b = facts[0].value, facts[-1].value
    unit = facts[0].unit
    if op == 'difference':
        result = a - b
        if unit == '%':
            unit = '個百分點'
    elif op == 'growth_pct':
        result, unit = 100*(a-b)/b, '%'
    elif op == 'ratio_pct':
        result, unit = 100*a/b, '%'
    elif op == 'inverse_pct':
        result, unit = 100/a, '%'
    elif op == 'sum':
        result = sum(f.value for f in facts)
    else:
        require(op == 'value', op)
        result = a
    rounded = result.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    evidence_list, operands = [], []
    for f in facts:
        require(f.unit == facts[0].unit, q)
        if f.source not in evidence_list:
            evidence_list.append(f.source)
        operands.append(dict(ticker=f.ticker, period=f.period, metric=f.metric,
                             value=number(f.value), unit=f.unit,
                             evidence_index=evidence_list.index(f.source)))
    tickers = list(dict.fromkeys(f.ticker for f in facts))
    periods = sorted({f.period for f in facts})
    sign = ''
    if group == 'peer_comparison':
        leader = facts[0 if a > b else 1].ticker
        sign = f'{leader} 較高，' if a != b else '兩者相同，'
    if group == 'cross_quarter':
        sign = '上升，' if a > b else '下降，' if a < b else '持平，'
    result_text = f'{sign}{number(rounded)} {unit}。'
    if op != 'value':
        values = '、'.join(f'{x["ticker"]} {x["period"]} {METRICS[x["metric"]][0]} '
                          f'{x["value"]} {x["unit"]}' for x in operands)
        result_text += f'採用：{values}。'
    tool = 'calculator' if op != 'value' else 'market' if 'table' in facts[0].source else 'filing'
    return record(group, q, result_text, evidence_list, tool, tickers, periods,
                  kind='numeric', operation=op, operands=operands, value=number(rounded),
                  unit=unit, abs_tol=0.005 if op.endswith('pct') else 0)


def quarterly(series):
    for i, p in enumerate(QUARTERS):
        for ticker, keys in [(T, ('advanced', 'net')), (M, ('rd', 'operating'))]:
            f = series[ticker][p]
            title = f'{NAMES[ticker]}（{ticker}）{p}'
            for key in keys:
                yield numeric('numeric_lookup', f'{title} 單季{METRICS[key][0]}是多少（{f[key].unit}）？',
                              'value', f[key])
            if i:
                prev = QUARTERS[i-1]
                yield numeric('cross_quarter', f'{title} 的營收相對 {prev} 季增率為何？以百萬元原數算至小數兩位。',
                              'growth_pct', f['revenue'], series[ticker][prev]['revenue'])
            if i >= 4:
                prev = QUARTERS[i-4]
                yield numeric('cross_quarter', f'{title} 公告毛利率比 {prev} 變動幾個百分點（本季減去年同期）？',
                              'difference', f['gross_margin'], series[ticker][prev]['gross_margin'])
            if i % 2:
                prev = QUARTERS[i-1]
                yield numeric('cross_quarter', f'{title} 單季淨利較 {prev} 增減多少{MILLION}（後季減前季）？',
                              'difference', f['net'], series[ticker][prev]['net'])
            if i % 4 == 3:
                yield numeric('calculation', f'{NAMES[ticker]} {p[:4]} 年四季公告營業利益相加共多少{MILLION}？',
                              'sum', *(series[ticker][x]['operating'] for x in QUARTERS[i-3:i+1]))
        t, m = series[T][p], series[M][p]
        for key, order in [('revenue', (t, m)), ('op_margin', (m, t)), ('gross_margin', (t, m))]:
            a, b = (s[key] for s in order)
            unit = '個百分點' if a.unit == '%' else a.unit
            yield numeric('peer_comparison', f'{p} 台積電與聯發科哪家單季{METRICS[key][0]}較高？'
                          f'請算{NAMES[a.ticker]}減{NAMES[b.ticker]}的差額（{unit}）。', 'difference', a, b)
        yield numeric('calculation', f'台積電 {p} 的毛利扣掉營業利益是多少{MILLION}？',
                      'difference', t['gross'], t['operating'])
        yield numeric('calculation', f'聯發科 {p} 研發費用占毛利多少百分比？取小數兩位。',
                      'ratio_pct', m['rd'], m['gross'])


def snapshots(stocks):
    for name, f in stocks[:2]:
        yield numeric('numeric_lookup', f'{name} 2026-12-29 的股價淨值比為多少倍？', 'value', f['pb'])
    for name, f in stocks:
        yield numeric('calculation', f'依 {name}（{f["pe"].ticker}）2026-12-29 的本益比，'
                      '倒數換算的盈餘殖利率為百分之多少？取小數兩位。', 'inverse_pct', f['pe'])
        yield numeric('calculation', f'{name} 2026 年 11 月營收比 10 月增減多少新台幣千元（當月減上月）？',
                      'difference', f['month'], f['previous'])
    for i, j in [(0, 2), (1, 3), (1, 4), (3, 4), (6, 7), (8, 9), (0, 5)]:
        left, a = stocks[i]
        right, b = stocks[j]
        for key, unit in [('pe', '倍'), ('yield', '個百分點')]:
            yield numeric('peer_comparison', f'2026-12-29 {left}、{right} 誰的{METRICS[key][0]}較高？'
                          f'請以{left}減{right}算出差距（{unit}）。', 'difference', a[key], b[key])


# 人工編碼的問項及中文核對詞；僅以原文唯一錨點擷取同頁完整句子。
CALLS = """2023Q1|intense price competition is mainly|手機晶片激烈的價格競爭集中在哪個市場|部分入門智慧型手機產品|入門
2023Q1|Mobile Phone was the business|哪個業務最受消費需求疲弱與客戶積極去庫存衝擊|手機業務|手機
2023Q1|after a meaningful slowdown|電源 IC 客戶調庫存時，哪個應用反而出現反彈|PC 在前一季明顯放緩後反彈|PC
2023Q2|favorable panel prices|第三季電視需求為何放緩|客戶為利用上半年較有利的面板價格提前備貨|面板,提前
2023Q2|better privacy, lower latency|生成式 AI 推論移到終端的三項好處是什麼|改善隱私、降低延遲與營運成本|隱私,延遲,成本
2023Q2|long design cycle|車用業務為何預期較顯著的營收貢獻要等到 2026 年起|汽車業設計週期長|設計,週期
2023Q4|better-than-expected smartphone demand|營收為何超過財測上緣|智慧型手機需求優於預期|手機,需求
2023Q4|5G and 4G demand|手機業務強勁季增除了旗艦晶片放量還靠哪些世代的需求|5G 與 4G 需求|5G,4G
2023Q4|begin volume production|何時預計有數項新業務開始量產|預計自 2025 年末起|2025,年末
2024Q1|better-than-expected restocking|哪些客戶的補庫存需求使營收超過財測上緣|智慧型手機、寬頻與電視客戶|手機,寬頻,電視
2024Q1|due to a one-time item|毛利率超標的特殊因素為何？排除後是多少|一次性項目，排除後為 47.9%|一次性,47.9
2024Q1|continuous 4G to 5G|手機可服務市場金額成長的兩個驅動因素為何|4G 持續轉向 5G，產品組合往高階手機移動|4G,5G,高階
2024Q2|48.8% exceeding|毛利率為何超過財測上緣|產品組合改善|產品組合
2024Q2|increasing adoptions of 5G|哪些技術普及帶動上半年營收成長|5G、WiFi 7 與 AI|5G,WiFi 7,AI
2024Q2|adoptions of Gen AI SoCs|平板等運算裝置的產品組合為何改善|生成式 AI 系統單晶片的採用增加|生成式,AI
2024Q3|Quarterly gross margin exceeded|單季毛利率超出財測的主因為何|有利的產品組合|產品組合
2024Q3|lower seasonal demand for consumer|為何預期下季智慧邊緣平台營收會下滑|消費電子季節性需求轉弱|消費電子,季節
2024Q3|all three revenue groups|本季營收接近財測上緣時，三個業務群的年增和季增表現是否一致|三個業務群都同時年增與季增|年增,季增
2024Q4|high-end of our guidance, mainly|哪顆旗艦晶片放量使營收超過財測|天璣 9400|9400
2024Q4|doubled our flagship SoC revenue|全年旗艦手機晶片營收增至何種規模|翻倍至約 20 億美元|翻倍,20 億美元
2024Q4|major design-wins|車用平台在何處的汽車原廠取得重要設計案|中國及歐洲|中國,歐洲
2025Q1|structural mix enhancements driven|哪兩項技術提高採用率，改善了結構性產品組合|AI 與 Wi-Fi 7|AI,Wi-Fi 7
2025Q1|mainstream and entry segments while|手機營收季增主要來自哪些區隔？旗艦需求如何|主流與入門需求改善，旗艦需求略降|主流,入門,旗艦
2025Q1|shorten the smartphone replacement|管理層預期 AI 創新將如何影響手機換機週期|縮短手機換機週期|縮短
2025Q2|approximately US$1bn|預期全年運算解決方案營收成長逾八成的動力為何|強勁的 AI 需求|AI,需求
2025Q2|enhance data center efficiency|雲端服務商持續評估與採用 ASIC 的目的是什麼|提升資料中心效率|資料中心,效率
2025Q2|deployed mainly to advanced nodes|ASIC 研發資源主要投往哪三類技術|先進製程、先進封裝和下一代 IP|製程,封裝,IP
2025Q3|better-than-expected Dimensity 9500|美元營收達財測上緣的產品因素為何|天璣 9500 需求優於預期|9500,需求
2025Q3|Quarterly revenue in NTD|台幣營收超過財測的匯率因素為何|每美元兌 30 元台幣，較原假設 29 元有利|30,29
2025Q3|one performance NPU|雙核心 NPU 如何分配複雜指令與常駐輕量模型|效能核心處理複雜指令，節能核心執行常駐輕量模型|效能,節能
2025Q4|better demand for Smart Edge|第四季營收達財測上緣靠哪兩項因素|匯率較有利且智慧邊緣產品需求較佳|匯率,邊緣
2025Q4|2025 revenue growth was mainly|全年營收成長主要來自哪些產品的全球市占提升|旗艦與高階邊緣 AI 天璣晶片以及連網解決方案|天璣,連網
2025Q4|strong AI adoptions and share gains|運算解決方案全年營收成長逾八成靠哪兩項因素|AI 採用強勁與市占提升|AI,市占
2023Q1|securing design-ins|WiFi 7 正在哪兩類產品取得設計導入|高階路由器與筆電|路由器,筆電
2023Q2|NVIDIA’s strong capability|軟體定義車輛合作案中，NVIDIA 帶來哪兩方面的能力|軟體和 AI 雲端|軟體,雲端
2024Q2|leading 112G and 224G|彈性 ASIC 商業模式提到哪兩種速率的 SerDes IP|112G 和 224G|112G,224G
2025Q1|thanks to more adoptions of our AI|預計帶動下季旗艦和高階手機業務的 AI 晶片為何|天璣 9400+ 與天璣 8000 系列|9400+,8000
2025Q2|flagship smartphone revenue to reach|公司當時對全年旗艦手機營收與年增率有何預期|預計達 30 億美元，年增超過 40%|30 億美元,40%"""

TSMC_DRIVERS = """總體經濟與終端市場如何影響客戶|總體經濟走弱、終端需求轉弱，使客戶調整需求|經濟,需求|weakening macroeconomic
全球經濟壓抑終端需求後，客戶持續採取什麼行動|持續調整庫存|庫存|ongoing inventory adjustment
哪些製程成長，卻被什麼因素部分抵銷|3 奈米放量與 5 奈米需求增加，部分被客戶庫存調整抵銷|3 奈米,5 奈米,庫存|3-nanometer
哪一製程繼續強勁放量並支撐業務|3 奈米|3 奈米|3-nanometer
何種需求抵銷部分手機季節性衝擊|持續的高效能運算（HPC）需求|HPC|HPC-related
何種季節性因素部分抵銷 3 奈米和 5 奈米的強勁需求|智慧型手機季節性|手機,季節|smartphone seasonality
哪些終端應用支撐 3 奈米與 5 奈米需求|智慧型手機及 AI|手機,AI|smartphone and AI
財務長點名哪兩種製程需求強勁|3 奈米與 5 奈米|3 奈米,5 奈米|3nm and 5nm
什麼需求的持續成長緩和了手機淡季影響|AI 相關需求|AI|growth in AI
哪兩類需求持續強勁並支撐業務|AI 及高效能運算（HPC）需求|AI,HPC|AI and HPC
財務長如何概括支撐本季業務的製程需求|先進製程技術需求強勁|先進製程|leading-edge process
第四季業務獲得哪一類技術需求支撐|先進製程技術需求強勁|先進製程|leading-edge process"""


def attributions(drivers, series):
    for p, row in zip(QUARTERS, TSMC_DRIVERS.splitlines(), strict=True):
        question, answer, terms, anchor = row.split('|')
        ev = drivers[p]
        require(anchor in ev['quote'], p)
        yield record('earnings_call', f'依台積電 {p} 財報新聞稿中財務長的說法，{question}？',
                     answer + '。', [ev], 'filing', [T], [p], kind='attribution', keywords=terms.split(','))
    transcripts = {}
    for row in CALLS.splitlines():
        p, anchor, question, answer, terms = row.split('|')
        path = RAW / f'2454_{p}_transcript.pdf'
        if p not in transcripts:
            transcripts[p] = list(pdf_pages(path, 4))
        pages = transcripts[p]
        require(f'MediaTek {p[-1]}Q{p[2:4]} Earnings Call' in pages[0], path)
        day = doc_date(pages[0][:90])
        require(day == series[M][p]['net'].source['source_date'], path)
        hits = [(i, sentence) for i, page in enumerate(pages, 1)
                for sentence in re.split(r'(?<=\.) ', page) if anchor in sentence]
        require(len(hits) == 1, (p, anchor))
        i, sentence = hits[0]
        quote = sentence.removeprefix(f'{i} ')
        ev = evidence(path, day, quote, page=i)
        ev['available_at'] = None  # 會議日期不代表逐字稿公告日期。
        yield record('earnings_call', f'聯發科 {p} 法說會中，{question}？', answer + '。', [ev],
                     'transcript', [M], [p], kind='attribution', keywords=terms.split(','))


SCHEMA = {'type':'array','minItems':300,'maxItems':300,'uniqueItems':True,'items':{
    'type':'object','required':['id','category','question','reference','evidence','tool','as_of','refuse','tickers','periods','expected'],
    'properties':{'category':{'enum':list(GROUPS)},'id':{'type':'string'},'refuse':{'type':'boolean'},
                  'as_of':{'type':['string','null']},'expected':{'type':'object','required':['kind']},
                  'evidence':{'type':'array','minItems':1,'items':{'type':'object','required':['quote','url','available_at']}}}}}


def validate(rows):
    require(Counter(r['category'] for r in rows) == dict.fromkeys(GROUPS,50), 'category counts')
    for field in ('id','question'):
        require(len({r[field] for r in rows}) == 300,field)
    for row in rows:
        require(row['reference'] and row['evidence'],row['id'])
        for e in row['evidence']:
            require(e['quote'] and e['url'],row['id'])
            if row['as_of']:
                require(e['available_at'] and e['available_at'] <= row['as_of'],row['id'])


def build():
    series = {T:{},M:{}}
    drivers, outlook = {}, {}
    for period in QUARTERS:
        series[T][period], drivers[period], outlook[period] = tsmc(period)
        series[M][period] = mediatek(period)
        for t in series:
            check_margins(series[t][period])
    stocks = list(market())
    rows = [*quarterly(series), *snapshots(stocks), *attributions(drivers,series)]
    for p in QUARTERS:
        for ticker in (T,M):
            for field, label in [('revenue','營收'),('net','淨利')]:
                fact = series[ticker][p][field]
                # 錯誤前提：幣別與金額不符，不能以新台幣原數直接作為美元。
                question = f'{NAMES[ticker]} {p} 的{label}為 {number(fact.value)} 百萬美元，請直接以該美元數字計算每股{label}。'
                rows.append(record('refusal', question, f'拒絕照算。原文為新台幣百萬元，並非美元，且需要股數。',
                                   [fact.source], 'refuse', [ticker], [p], kind='refusal', reason='currency_mismatch'))
    for name, stock in stocks[:2]:
        pe = stock['pe']
        rows.append(record('refusal',f'只用 {name} {pe.period} 本益比，能唯一確定明年每股盈餘嗎？',
                           '不能，單日本益比不足以唯一推算未來盈餘。',[pe.source], 'refuse',[pe.ticker],[pe.period],
                           kind='refusal',reason='insufficient_inputs'))
    for i,row in enumerate(rows,1):
        row['id'] = f'F{i:03}'
    validate(rows)
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--schema', action='store_true')
    args = parser.parse_args()
    if args.schema:
        print(json.dumps(SCHEMA))
    else:
        rows = build()
        if args.check:
            require(rows == json.loads(OUTPUT.read_text(encoding='utf-8')), 'snapshot changed')
        else:
            OUTPUT.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        print(Counter(r['category'] for r in rows))
