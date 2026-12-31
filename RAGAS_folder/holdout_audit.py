"""CPU: python -B -m RAGAS_folder.holdout_audit (repo root, py313).

Blind market component probes, then retrospective audit of frozen graph answers.
No model, graph, gold routing, normalized truth, network access or index writes.
The sample is held out against gold300, not against pretraining or all development.
"""
from collections import Counter
from contextlib import closing
from decimal import Decimal as D, ROUND_HALF_UP, localcontext
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

DATA = Path('.financial_data')
RUN = DATA / 'gold-runs/d78cb2024a395b1c4731'
DAY = '2026-12-30'
DATE = '2026-12-29'
URL = 'https://openapi.twse.com.tw/v1/'
VAL = URL + 'exchangeReport/BWIBBU_ALL'
MONTH = URL + 'opendata/t187ap05_L'
FIELDS = {'pe': ('PEratio', '本益比', '倍'), 'pb': ('PBratio', '股價淨值比', '倍'),
          'yield': ('DividendYield', '殖利率', '%'),
          'month': ('營業收入-當月營收', '當月營收', '新台幣千元'),
          'previous': ('營業收入-上月營收', '上月營收', '新台幣千元')}
LABEL = dict(net='淨利', gross='毛利', operating='營業利益', revenue='營收', rd='研發費用',
             advanced='先進製程比重', gross_margin='毛利率', op_margin='營業利益率')
NUMBER = r'(-?\d+(?:\.\d+)?) (.+)'


def norm(text):
    return ''.join(text.replace('\x02', '').split()).casefold()


def calculate(op, values):
    with localcontext() as ctx:
        ctx.prec = 50
        a = values[0]
        if op == 'value':
            return a
        if op == 'sum':
            return sum(values)
        if op == 'difference':
            return a - values[1]
        if op == 'inverse_pct':
            result = 100 / a
        elif op == 'growth_pct':
            result = (a / values[1] - 1) * 100
        elif op == 'ratio_pct':
            result = a * 100 / values[1]
        else:
            raise ValueError(op)
        return result.quantize(D('.01'), rounding=ROUND_HALF_UP)


def classify(answer, label, value, unit, lines, evidence):
    first, *actual = answer.splitlines() or ['']
    hit = re.fullmatch(r'(.+?)：' + NUMBER + '。', first)
    if not hit:
        return 'unsupported'
    if hit[1] != label or D(hit[2]) != value or hit[3] != unit:
        return 'contradicted'
    if len(actual) != len(lines):
        return 'unsupported'
    for got, want in zip(actual, lines):
        source, _, number = got.rpartition('：')
        expected, _, target = want.rpartition('：')
        parsed = re.fullmatch(NUMBER, number)
        if source != expected or not parsed:
            return 'unsupported'
        amount, scale = target.split(' ')
        if D(parsed[1]) != D(amount) or parsed[2] != scale:
            return 'contradicted'
    return 'supported' if evidence else 'unsupported'


def probe(question, day):
    import market_math
    task = market_math.intent(question)
    if not task:
        return 'unrouted', '', []
    contexts = []
    try:
        text = market_math.answer(task, day, contexts=contexts)
    except ValueError as exc:
        return 'rejected', str(exc), contexts  # component exception, not a generated refusal
    return 'answered', text, contexts


def raw_data():
    rows = {}
    path = (DATA / 'market.sqlite3').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(path, uri=True)) as db:
        for kind, raw in db.execute('SELECT source,raw_json FROM market_snapshots WHERE available_at=?', (DAY,)):
            obj = json.loads(raw)
            if kind == 'valuation' and obj['Date'] == '1151229':
                key = VAL, obj['Code']
            elif kind == 'monthly_revenue' and obj['資料年月'] == '11511':
                key = MONTH, obj['公司代號']
            else:
                continue
            if key in rows:
                raise ValueError('ambiguous raw observation')
            rows[key] = obj
    return rows


def market_fact(rows, ticker, metric, contexts):
    field, label, unit = FIELDS[metric]
    url = MONTH if metric in ('month', 'previous') else VAL
    period = {'month': '2026-11', 'previous': '2026-10'}.get(metric, DATE)
    raw = rows[url, ticker]
    value = D(raw[field])
    line = f'[{ticker} {period} {label} 觀測日{DAY}]({url})：{value} {unit}'
    seen = any(c['metadata'].get('source_url') == url and c['metadata'].get('available_at') == DAY
               and c['metadata'].get('ticker') == ticker and json.loads(c['text']) == raw for c in contexts)
    return value, unit, label, line, seen


def sample(rows, excluded):
    eligible = [code for url, code in rows if url == VAL and code not in excluded
                and re.fullmatch('[1-9][0-9]{3}', code) and (MONTH, code) in rows
                and re.fullmatch('[一-鿿]{2,5}', rows[url, code]['Name'])
                and all(re.fullmatch(r'\d+(?:\.\d+)?', rows[url, code][k])
                        for k in ('PEratio', 'PBratio', 'DividendYield'))
                and D(rows[url, code]['PEratio']) > 0]
    codes = sorted(eligible, key=lambda t: sha256(('holdout-v1:'+t).encode()).digest())[:24]
    if len(codes) != 24:
        raise ValueError('snapshot incomplete')
    for i, code in enumerate(codes):
        other = codes[(i + 1) % len(codes)]
        name = rows[VAL, code]['Name']
        who = f'{name}（{code}）'
        yield 'lookup', f'{who} {DATE} 股價淨值比是多少倍?', DAY, [(code, 'pb')]
        yield 'inverse', f'{code} {DATE} 本益比倒數換算盈餘殖利率是多少%？', DAY, [(code, 'pe')]
        yield 'monthly', f'{name} 2026 年 11 月營收比 10 月增減多少？', DAY, [(code, 'month'), (code, 'previous')]
        yield 'peer', f'{DATE} {code}與{other}誰的殖利率較高？{other}減{code}差多少', DAY, [(other, 'yield'), (code, 'yield')]
        yield 'paraphrase', f'請查一下 {DATE} 收盤後，{name} 的 P/B 是幾倍？', DAY, [(code, 'pb')]
        yield 'early', f'{who} {DATE} 本益比是多少倍？', DATE, []
        yield 'conflict', f'{name}（{other}） {DATE} 殖利率是多少%？', DAY, []


def holdout(rows, old):
    excluded = {code for x in old for code in x['tickers']}
    seen = {norm(x['question']) for x in old}
    for group, question, day, specs in sample(rows, excluded):
        if norm(question) in seen:
            raise ValueError('duplicate question')
        seen.add(norm(question))
        status, answer, contexts = probe(question, day)
        result = dict(group=group, question=question, as_of=day, answer=answer, status=status,
                      answerable=bool(specs))
        if specs:
            facts = [market_fact(rows, *spec, contexts) for spec in specs]
            op = {'monthly':'difference', 'peer':'difference', 'inverse':'inverse_pct'}.get(group, 'value')
            value = calculate(op, [f[0] for f in facts])
            winner = '兩者相同'
            if group == 'peer' and value:
                winner = specs[int(value < 0)][0] + ' 較高'
            label = {'monthly':'當月減上月', 'peer':winner+'，前列減後列',
                     'inverse':'盈餘殖利率（100 ÷ 本益比）'}.get(group, facts[0][2])
            unit = {'peer':'個百分點', 'inverse':'%'}.get(group, facts[0][1])
            lines = [f[3] for f in facts]
            result.update(truth=str(value), unit=unit, sources=lines)
            if status == 'answered':
                status = classify(answer, label, value, unit, lines, all(f[4] for f in facts))
        elif status == 'answered':
            status = 'unsupported'
        result['verdict'] = status
        yield result


@cache
def page_text(path, number):
    if path.endswith('.txt'):
        return Path(path).read_text(encoding='utf-8')
    import pypdfium2
    with pypdfium2.PdfDocument(path) as pdf, closing(pdf[number-1]) as page, closing(page.get_textpage()) as text:
        return text.get_text_bounded()


def source_number(metric, quote, code):
    # Read the field following the row label, not any matching token on the page.
    prefixes = {'gross_margin': r'gross margin (?:for the quarter was|of)',
                'op_margin': r'operating margin (?:for the quarter )?was',
                'advanced': 'accounted for'}
    if metric in prefixes:
        pattern = prefixes[metric] + r' ([\d.]+)%'
    elif code == '2330':
        name = dict(revenue='Net sales', gross='Gross profit', operating='Income from operations', net='Net income')
        pattern = name[metric] + r' ([\d,]+)\b'
    else:
        prefix = dict(net='consolidated net income of', gross='gross profit was',
                      operating='operating income for the quarter was', rd='R&D expenses of',
                      revenue='consolidated revenue of')[metric]
        pattern = prefix + r' NT\$([\d,]+) million'
    hits = re.findall(pattern, quote, re.I)
    if len(hits) != 1:
        raise ValueError(f'nonunique {metric}: {quote[:70]}')
    return D(hits[0].replace(',', ''))


def coverage(quote, chunks):
    target = norm(quote)
    if any(target in norm(c['text']) for c in chunks):
        return 'single'
    for left, right in zip(chunks, chunks[1:]):
        x, y = left['metadata'], right['metadata']
        if not x.get('revision') or x['revision'] != y.get('revision') or x['chunk_index'] + 1 != y['chunk_index']:
            continue
        ltext, rtext = left['text'], right['text']
        for overlap in range(min(len(ltext), len(rtext)), 31, -1):
            if ltext.endswith(rtext[:overlap]):
                if target in norm(ltext + rtext[overlap:]):
                    return 'overlap'
                break
    return None


def filing_fact(manifest, ev, code, period, metric, contexts):
    record = manifest[ev['url']]
    url = record['url']
    quote = ev['quote']
    if (record['ticker'], record['period']) != (code, period) or norm(quote) not in norm(page_text(ev['url'], ev.get('page', 1))):
        raise ValueError('unverified source')
    value = source_number(metric, quote, code)
    unit = '%' if metric in ('advanced', 'gross_margin', 'op_margin') else '新台幣百萬元'
    line = f'[{code} {period} {LABEL[metric]}]({url})：{value} {unit}'
    chunks = [c for c in contexts if c['metadata'].get('source') == url and c['metadata'].get('ticker') == code
               and str(c['metadata'].get('year')) + str(c['metadata'].get('quarter')) == period
               and c['metadata'].get('published') == record['published']]
    seen = coverage(quote, sorted(chunks, key=lambda c: c['metadata']['chunk_index']))
    return value, unit, LABEL[metric], line, seen


def archive_case(row, out, rows, manifest):
    answer, contexts = out['answer'], out['contexts']
    expected, evidence = row['expected'], row['evidence']
    day = row['as_of']
    if day and any(not e['available_at'] or e['available_at'] > day for e in evidence):
        raise ValueError('reference outside snapshot')
    if expected['kind'] == 'attribution':
        ev = evidence[0]
        target = norm(ev['quote'])
        original = norm(page_text(ev['url'], ev.get('page', 1)))
        quotes = re.findall(r'「(.+?)」〔(\d+)\.TW (\d{4}Q\d)，chunk (\d+)〕', answer)
        hits = sum(any(str(c['metadata'].get('chunk_index')) == idx and c['metadata'].get('ticker') == code
                       and str(c['metadata'].get('year')) + str(c['metadata'].get('quarter')) == period
                       and norm(text) in norm(c['text']) for c in contexts) for text, code, period, idx in quotes)
        return dict(verdict='needs_review', reference_in_file=target in original,
                    reference_in_context=any(target in norm(c['text']) for c in contexts),
                    reference_in_answer=target in norm(answer), literal_citations=len(quotes), matched_chunks=hits)
    if expected['kind'] == 'refusal':
        valid = not out['sufficient'] and bool(out['gaps']) and '無法' in answer
        if expected['reason'] == 'currency_mismatch':
            key = 'revenue' if '營收' in row['question'] else 'net'
            fact = filing_fact(manifest, evidence[0], row['tickers'][0], row['periods'][0], key, contexts)
            valid = valid and all(w in answer for w in ['並非美元', '股數']) and answer.splitlines()[1:] == [fact[3]]
            return dict(verdict='refusal' if valid else 'unsupported', correction_in_context=bool(fact[4]), overlap=fact[4] == 'overlap')
        valid = valid and all(w in answer for w in ['本益比', '未來', '每股盈餘']) and not re.search(r'\d', answer)
        return dict(verdict='refusal' if valid else 'unsupported')
    facts = []
    operands = expected['operands']
    for o in operands:
        code, metric = o['ticker'], o['metric']
        if metric in FIELDS:
            f = market_fact(rows, code, metric, contexts)
        else:
            f = filing_fact(manifest, evidence[o['evidence_index']], code, o['period'], metric, contexts)
        if f[0] != D(str(o['value'])) or f[1] != o['unit'] or f'[{code} {o["period"]} ' not in f[3]:
            raise ValueError('reference operand disagrees with source')
        facts.append(f)
    op = expected['operation']
    value = calculate(op, [f[0] for f in facts])
    if value != D(str(expected['value'])):
        raise ValueError('reference arithmetic conflict')
    label = dict(value=facts[0][2], sum='合計', inverse_pct='盈餘殖利率（100 ÷ 本益比）',
                 ratio_pct='占比', growth_pct='季增率', difference='差額（前列減後列）')[op]
    if operands[0]['metric'] == 'month':
        label = '當月減上月'
    elif row['category'] == 'peer_comparison':
        winner = operands[int(value < 0)]['ticker'] + ' 較高' if value else '兩者相同'
        label = winner + '，' + ('前列減後列' if operands[0]['metric'] in FIELDS else label)
    lines = [f[3] for f in facts]
    seen = all(f[4] for f in facts)
    verdict = classify(answer, label, value, expected['unit'], lines, seen)
    return dict(verdict=verdict, exact_context=seen, overlap=any(f[4]=='overlap' for f in facts),
                source_verdict=classify(answer, label, value, expected['unit'], lines, True),
                truth=str(value), unit=expected['unit'], sources=lines)


def archive(old, rows):
    manifest = {x['path']: x for x in json.loads((DATA/'manifest.json').read_bytes())}
    for row in old:
        out = json.loads((RUN/(row['id']+'.json')).read_bytes())
        if any(out[k] != row[k] for k in ('question', 'id', 'category', 'as_of')):
            raise ValueError('archived question mismatch')
        try:
            result = archive_case(row, out, rows, manifest)
        except ValueError as exc:
            result = dict(verdict='needs_review', error=str(exc))
        yield dict(id=row['id'], group=row['category'], **result)


def counts(items):
    return {group: dict(Counter(x['verdict'] for x in items if x['group'] == group))
            for group in sorted({x['group'] for x in items})}


def main():
    old = json.loads((DATA/'gold300.json').read_bytes())
    if len(old) != 300 or len({x['id'] for x in old}) != 300:
        raise ValueError('wrong baseline')
    rows = raw_data()
    new = list(holdout(rows, old))
    prior = list(archive(old, rows))
    summary = dict(holdout=counts(new), archived=counts(prior),
                   numeric_source=Counter(x['source_verdict'] for x in prior if 'source_verdict' in x),
                   errors=Counter(x['error'] for x in prior if 'error' in x),
                   checks={k:sum(x.get(k, 0) for x in prior) for k in ('reference_in_file','reference_in_context',
                           'reference_in_answer','literal_citations','matched_chunks','correction_in_context','overlap')})
    print(json.dumps(summary, ensure_ascii=False))
    files = [DATA/'market.sqlite3', DATA/'gold300.json', DATA/'manifest.json',
             *sorted({Path(e['url']) for x in old for e in x['evidence'] if e['url'].startswith('.financial_data/raw/')}),
             *(RUN/(x['id']+'.json') for x in old)]
    hashes = {f.as_posix(): sha256(f.read_bytes()).hexdigest() for f in files}
    report = dict(run=RUN.name, summary=summary, holdout=new, archive=prior, sha256=hashes)
    encoded = json.dumps(report, ensure_ascii=False, indent=2).encode()
    target = DATA / ('holdout-' + sha256(encoded).hexdigest()[:12] + '.json')
    if not target.exists():
        with target.open('xb') as file:
            file.write(encoded)
    if target.read_bytes() != encoded:
        raise RuntimeError('output conflict')
    print(target)


if __name__ == '__main__':
    main()
