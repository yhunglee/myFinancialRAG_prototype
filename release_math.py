"""限定已核實的新聞稿版型及明確問法；不把近似的十億金額當作百萬精度。"""
from collections import defaultdict
from decimal import Decimal, localcontext, ROUND_HALF_UP
import re
import finance_trace as trace

NAMES = {'台積電':'2330', '聯發科':'2454'}
RATES = {'毛利率','營業利益率','先進製程比重'}
AMOUNT = r'(?:\d{1,3}(?:,\d{3})+|\d+)'


def parse(code, period, text, excerpts=None):
    text = ' '.join(text.split())
    q, y = int(period[-1]), int(period[2:4])
    short = f'{q}Q{y:02}'
    facts = {}
    def capture(label, pattern):
        values = list(re.finditer(pattern,text,re.I))
        if len(values)==1:
            facts[label] = Decimal(values[0][1].replace(',',''))
            if excerpts is not None:
                excerpts[label] = values[0][0]
    if code == '2330':
        previous = f'{q-1 or 4}Q{y-int(q==1):02}'
        header = (f'(Unit: NT$ million, except for EPS) {short} Amount a {q}Q{y-1:02} Amount YoY Inc. (Dec.) % '
                  f'{previous} Amount QoQ Inc. (Dec.) % ')
        if text.count(header) != 1:
            return {}
        table = text.split(header)[1].split(' EPS (NT$)')[0]
        change = r'\(?\d+(?:\.\d+)?\)?'
        labels = ['Net sales','Gross profit','Income from operations','Income before tax','Net income']
        layout = ' '.join(re.escape(key) + rf' ({AMOUNT}) {AMOUNT} {change} {AMOUNT} {change}' for key in labels)
        cells = re.fullmatch(layout,table)
        if cells:
            for label, value in zip(['營收','毛利','營業利益','稅前淨利','淨利'],cells.groups(),strict=True):
                facts[label] = Decimal(value.replace(',',''))
                if excerpts is not None:
                    excerpts[label] = header + table
        capture('先進製程比重',r'Advanced technologies, defined as 7-nanometer [^.]{1,120}?accounted for ([\d.]+)% of total wafer revenue')
    elif code == '2454':
        if not re.search(rf'\b{short} consolidated revenue of NT\$', text, re.I):
            return {}
        word = ['first','second','third','fourth'][q-1]
        for label, prefix in [('營收',short+' consolidated revenue of'),('淨利',short+' consolidated net income of'),
                              ('毛利',f'The {word}-quarter gross profit was'),('研發費用','R&D expenses of'),
                              ('營業利益',r'(?<!non-)Operating income for the quarter was')]:
            capture(label,rf'\b{prefix} NT\$({AMOUNT}) million\b')
    else:
        return {}
    capture('毛利率',r'Gross margin for the quarter was (\d+(?:\.\d+)?)%')
    capture('營業利益率',r'Operating margin (?:for the quarter )?was (\d+(?:\.\d+)?)%')
    return facts


def intent(question):
    text = re.sub(r'\s+', '',question)
    if re.search(r'原因|預測|預期|美元|美金|趨勢|展望|法說|估值|每股|截至|整合研究|推估|分析|未來|假設|是否|不含|稅前|歸屬|非營業|調整|累計|占比率',text):
        return None
    text = text.replace('7奈米及更先進製程占晶圓營收比重','先進製程比重')
    # 未辨識的公司、幣別、限定語或額外問題，交回一般研究流程。
    rest = re.sub(r'台積電|聯發科|（2330）|（2454）|20\d\d(?:[Qq][1-4]|年)|先進製程比重|營業利益率?|毛利率?|研發費用|營收|淨利', '', text)
    rest = re.sub(r'新台幣百萬元|百分比|個百分點|以百萬元原數算至小數兩位|取小數兩位|哪家|較高|相對|季增率|減去年同期|後季|前季|本季|四季|單季|公告|相加|合計|加總|增減|變動|差額|扣掉|減去|除以|多少|為何|幾元|請算|[的為是與和共比幾較減占佔？?（），。%]', '', rest)
    if rest or re.search(r'台積電（2454）|聯發科（2330）', text):
        return None
    entities = list(dict.fromkeys(re.findall('台積電|聯發科',text)))
    if not entities or any(x not in [NAMES[n] for n in entities] for x in re.findall(r'(?<!\d)(?!20\d\d)\d{4}(?!\d)',text)):
        return None
    periods = re.findall(r'20\d\dQ[1-4]',text,re.I)
    periods = [p.upper() for p in periods]
    metrics = list(dict.fromkeys(re.findall('營業利益率|毛利率|營業利益|研發費用|先進製程比重|營收|淨利|毛利',text)))
    if not metrics or ('研發費用' in metrics and '台積電' in entities) or ('先進製程比重' in metrics and '聯發科' in entities):
        return None
    def key(company,p,metric):
        return NAMES[company],p,metric
    name, metric = entities[0],metrics[0]
    if not periods and len(entities)==len(metrics)==1 and metric not in RATES:
        match = re.search(r'(20\d\d)年四季',text)
        if match and re.search('相加|合計|加總',text):
            return 'sum',[key(name,match[1]+f'Q{q}',metric) for q in range(1,5)]
    if len(periods)==1:
        p = periods[0]
        if len(entities)==2 and len(metrics)==1:
            direction = re.search('(台積電|聯發科)減(台積電|聯發科)',text)
            if direction and direction[1]!=direction[2]:
                return 'subtract',[key(n,p,metric) for n in direction.groups()]
        elif len(entities)==1:
            if len(metrics)==1 and re.search('多少|幾元',text) and not re.search('成長|率為何|增減|季增|年增|差額|差多少|變動|變化|相差|扣掉|加總|高出|比去年|占|較|比較',text):
                return 'value',[key(name,p,metric)]
            if len(metrics)==2 and not RATES.intersection(metrics):
                a,b=metrics
                for operator,verb in [('subtract','扣掉|減去'),('ratio','占|佔|除以')]:
                    if re.search(f'{a}(?:{verb}){b}',text):
                        return operator,[key(name,p,m) for m in metrics]
    if len(periods)==2 and len(entities)==len(metrics)==1:
        a,b = sorted(periods,reverse=True)
        delta = (int(a[:4])-int(b[:4]))*4 + int(a[-1])-int(b[-1])
        if not delta or ('季增' in text and delta!=1) or ('去年同期' in text and delta!=4):
            return None
        if '季增率' in text and metric not in RATES:
            op = 'growth'
        elif re.search('後季減前季|本季減去年同期',text):
            op = 'subtract'
        else:
            return None
        return op,[key(name,p,metric) for p in (a,b)]


def compute(op, values):
    with localcontext() as ctx:
        ctx.prec=50
        a,b=values[0],values[-1]
        if op in ('growth','ratio') and b<=0:
            raise ValueError('基期或分母必須為正')
        if op=='sum':
            return sum(values)
        if op=='subtract':
            return a-b
        if op=='value':
            return a
        if op in ('ratio','growth'):
            return 100*(a-b if op=='growth' else a)/b
        raise ValueError('未知運算')


def load(view, code, period, sources_used=None):
    where={'$and':[{'ticker':code},{'year':int(period[:4])},{'quarter':period[4:]},{'kind':'release'}]}
    rows=view.get(where=where,include=['documents','metadatas'])
    groups=defaultdict(list)
    for doc,meta in zip(rows['documents'],rows['metadatas'],strict=True):
        if (meta['ticker'],meta['year'],meta['quarter'],meta['kind']) != (code,int(period[:4]),period[4:],'release'):
            raise ValueError('來源公司、季度或文件類型不符')
        if not meta.get('normalized_row') and meta['page']<=2:
            groups[meta['page']].append((meta['chunk_index'],doc,meta))
    sources={(m['revision'],m['source']) for group in groups.values() for _,_,m in group}
    if len(sources)!=1 or 1 not in groups:
        raise ValueError(f'{code} {period} 無唯一可用新聞稿')
    pages=[]
    for page in sorted(groups):
        items=sorted(groups[page],key=lambda item:item[0])
        if any(b[0]!=a[0]+1 for a,b in zip(items,items[1:])):
            raise ValueError('片段缺漏或重複')
        part=items[0][1]
        for _,doc,_ in items[1:]:
            if part[-120:]!=doc[:120]:
                raise ValueError('片段不連續')
            part+=doc[120:]
        pages.append(part)
    excerpts = {}
    facts = parse(code, period, ' '.join(pages), excerpts)
    if sources_used is not None:
        # 只接受能唯一定位到單頁的實際匹配片段，不猜跨頁位置。
        for label, text in excerpts.items():
            hits = [p for p, body in zip(sorted(groups), pages) if text in ' '.join(body.split())]
            if len(hits) == 1:
                md = dict(groups[hits[0]][0][2])
                md.pop('chunk_index', None)
                sources_used[code, period, label] = dict(text=text, metadata=md)
    return facts, sources.pop()[1]


def collect_inputs(view, task):
    op, keys=task
    sources_used, operands = {}, []
    values, citations, cache=[], [], {}
    for code, period, label in keys:
        if (code,period) not in cache:
            cache[code,period]=load(view,code,period,sources_used) if trace.active() else load(view,code,period)
        facts,url=cache[code,period]
        if label not in facts:
            raise ValueError(f'{code} {period} {label} 無法從新聞稿唯一核對')
        value=facts[label]
        values.append(value)
        unit='%' if label in RATES else '新台幣百萬元'
        if trace.active():
            operands.append(dict(sources_used[code,period,label], value=str(value), unit=unit,
                                 ticker=code, period=period, metric=label))
        citations.append(f'[{code} {period} {label}]({url})：{value:f} {unit}')
    return values, operands, citations, unit


def answer(view, task):
    return render_inputs(task, collect_inputs(view, task))


def render_inputs(task, inputs):
    op, keys = task
    values, operands, citations, unit = inputs
    with localcontext() as ctx:
        ctx.prec=50
        result=compute(op,values)
        if op in ('growth','ratio'):
            result=result.quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
            unit='%'
        elif op=='subtract' and keys[0][-1] in RATES:
            unit='個百分點'
        title={'growth':'季增率','ratio':'占比','subtract':'差額（前列減後列）','value':keys[0][-1],'sum':'合計'}[op]
        if keys[0][0]!=keys[-1][0]:
            title=('兩者相同' if result==0 else keys[0 if result>0 else -1][0]+' 較高')+'，'+title
        trace.record(op, operands, result, unit)
        return f'{title}：{result:f} {unit}。\n'+'\n'.join(citations)

def premise(question):
    """只攔截要求直接採信外幣金額或以單一倍數確定未來 EPS 的問題。"""
    text = re.sub(r'\s+', '', question)
    if re.fullmatch(r'(?:只用|僅憑|只靠)[\w*-]+\d{4}-\d{2}-\d{2}的?本益比，?能(?:否)?(?:唯一)?(?:確定|推算)(?:明年|未來)(?:每股盈餘|EPS)嗎？?',text):
        return ('multiple',)
    match = re.fullmatch(r'(台積電|聯發科)(20\d\dQ[1-4])的?(營收|淨利|毛利|營業利益)(?:為|是)(\d+(?:,\d{3})*(?:\.\d+)?)百萬(?:美元|美金)，(?:請)?(?:直接)?(?:以|用|依照)(?:該美元數字|此金額|該金額)(?:計算|算出)每股\3[。？]?',text)
    if match:
        return ('currency',NAMES[match[1]],match[2],match[3],Decimal(match[4].replace(',','')))


def explain(view, task):
    if task[0]=='multiple':
        return '僅憑單日本益比無法唯一確定未來每股盈餘。本益比是股價與每股盈餘的比值，並未提供未來獲利與股數。'
    _,code,period,label,claimed=task
    facts,url=load(view,code,period)
    if label not in facts:
        raise ValueError('無法核對原始幣別及金額，不能直接計算每股數值。')
    value=facts[label]
    reason='原文同一數字的單位是新台幣百萬元，並非美元。' if value==claimed else '不能從這筆台幣金額確認指定的美元數字。'
    return (f'{reason}缺少可驗證的換算依據與適用股數，無法直接計算每股數值。\n'
            f'[{code} {period} {label}]({url})：{value:f} 新台幣百萬元')