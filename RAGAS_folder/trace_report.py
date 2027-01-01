"""比較兩次 Graph 的固定題庫，不把事後找到的數字當成取值紀錄。"""
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
import re
import sys

from finance_trace import FORMULAS
from RAGAS_folder.finance_check import evaluate, METRIC
from RAGAS_folder.score_graph import ROOT, sample


def literal(texts, needles):
    # 只量測字面覆蓋；不是同公司同欄位或因果語意的判定。
    return bool(needles) and all(any(re.search(r'(?<![\d.])' + re.escape(n) + r'(?!\d|\.\d)',
                                               text.replace(',', '')) for text in texts) for n in needles)


def decimal_coverage(texts, needles):
    # 另列等值十進位覆蓋，不改歷史字面命中定義，也不代表已核對單位或欄位。
    tokens = re.compile(r'(?<![\d.+-])[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?!\d|\.\d)')
    found = {Decimal(token.replace(',', '')) for text in texts for token in tokens.findall(text)}
    return bool(needles) and all(Decimal(n) in found for n in needles)


def check_operation(expected, trace):
    # 不只看結果；不同公式或不同指標也可能剛好算出同一數字。
    names = {'difference': 'subtract', 'growth_pct': 'growth', 'ratio_pct': 'ratio',
             'inverse_pct': 'inverse', 'value': 'value', 'sum': 'sum'}
    op = names[expected['operation']]
    if trace['operation'] != op or trace['formula'] != FORMULAS[op]:
        raise ValueError('運算或公式不符')
    if [METRIC[x['metric']] for x in expected['operands']] != [x['metric'] for x in trace['operands']]:
        raise ValueError('運算元指標或順序不符')


def compare(row, old, new):
    before = evaluate(row, old)
    after = evaluate(row, new)
    original = sample(row, new)
    used = sample(row, new, used=True)
    if original is None or used is None or not sample(row, old):
        raise ValueError(row['id'])
    trace = new['trace']
    result = dict(id=row['id'], category=row['category'], before=before['reason'], after=after['reason'],
                  unchanged=old['answer'] == new['answer'], used=len(used['retrieved_contexts']),
                  operation=trace.get('operation'), evidence_ids='|'.join(
                      x['evidence_id'] for x in trace.get('operands', [])))
    if row['expected']['kind'] == 'numeric':
        facts = row['expected']['operands']
        if trace:
            check_operation(row['expected'], trace)
            for a,b in zip(facts, trace['operands'], strict=True):
                if (any(a[k] != b[k] for k in ('ticker','period','unit')) or
                        Decimal(str(a['value'])) != Decimal(b['value'])):
                    raise ValueError(f"{row['id']} 運算元不符")
            if after['passed'] and (Decimal(trace['result']) != Decimal(after['actual']) or trace['unit'] != after['unit']):
                raise ValueError(f"{row['id']} 計算結果與答案不符")
        values = [str(Decimal(str(x['value'])).normalize()) for x in facts]
        needles = [format(Decimal(v),'f') for v in values]
        result.update(five_literal=literal(original['retrieved_contexts'],needles),
                      used_literal=literal(used['retrieved_contexts'],needles),
                      five_decimal=decimal_coverage(original['retrieved_contexts'],needles),
                      used_decimal=decimal_coverage(used['retrieved_contexts'],needles))
    else:
        def includes(texts):
            return any(' '.join(e['quote'].split()) in ' '.join(t.split()) for e in row['evidence'] for t in texts)
        result.update(five_literal=includes(original['retrieved_contexts']),
                      used_literal=includes(used['retrieved_contexts']), five_decimal=None, used_decimal=None)
    return result


def main(before, after):
    raw = (ROOT/'gold300.json').read_bytes()
    rows = json.loads(raw)
    folders = [ROOT/'gold-runs'/name for name in (before,after)]
    if folders[0].resolve() == folders[1].resolve():
        raise ValueError('需兩次獨立執行')
    for folder in folders:
        if folder.resolve().parent != (ROOT/'gold-runs').resolve():
            raise ValueError('目錄不符')
        manifest = json.loads((folder/'manifest.json').read_bytes())
        if manifest['suite'] != sha256(raw).hexdigest() or manifest['strategy'] != 'financial':
            raise ValueError('題庫或策略不符')
    reports, controls = [], Counter()
    for row in rows:
        old,new = [json.loads((folder/(row['id']+'.json')).read_bytes()) for folder in folders]
        if row['refuse']:
            for label,data in [('before',old),('after',new)]:
                if any(data[k]!=row[k] for k in ('id','question','as_of','category')) or data.get('error'):
                    raise ValueError(row['id'])
                controls[label] += int(data.get('sufficient') is False and bool(data.get('answer')))
        else:
            reports.append(compare(row,old,new))
    if len(reports)!=250 or len({r['id'] for r in rows})!=300:
        raise ValueError('題組不完整')
    path = folders[1]/'trace-coverage-v2.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as out:
        writer=csv.DictWriter(out,fieldnames=list(reports[0]))
        writer.writeheader()
        writer.writerows(reports)
    print('refusal controls',controls)
    for kind in ('numeric','attribution'):
        part=[r for r in reports if (r['category']=='earnings_call') == (kind=='attribution')]
        print(kind,len(part),Counter(r['before'] for r in part),Counter(r['after'] for r in part))
        if kind == 'numeric':
            print('decimal coverage', sum(r['five_decimal'] for r in part), sum(r['used_decimal'] for r in part))
        print({key:sum(bool(r[key]) for r in part) for key in ('unchanged','used','five_literal','used_literal')})
    print(path)


if __name__ == '__main__':
    main(*sys.argv[1:])