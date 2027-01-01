"""固定額外八家公司，對照 TWSE 原始快照；不使用生成模型。"""
import json
from collections import Counter
from hashlib import sha256
from finance_trace import capture
from RAGAS_folder.trace_check import verified_texts
from RAGAS_folder.temporal_holdout import (CODES, DATA, DATE, DAY, grade, norm,
    offline_graph, questions, raw_data, sample, dataset)


def main():
    dataset()  # 同樣要求資料庫只有單一觀測日
    rows = raw_data()
    gold = json.loads((DATA / 'gold300.json').read_bytes())
    excluded = {t for r in gold for t in r['tickers']}
    prior = list(sample(rows, excluded))
    excluded.update(t for _, _, _, specs in prior for t, _ in specs)
    excluded.update(CODES)
    pool = {t for _,_,_,specs in sample(rows, excluded) for t,_ in specs}
    codes = sorted(pool, key=lambda t: sha256(('trace-v1:'+t).encode()).digest())[:8]
    if len(codes) != 8:
        raise ValueError('新公司不足')
    cases = list(questions(rows, excluded, {norm(r['question']) for r in gold}, codes))
    results = []
    with offline_graph() as invoke:
        for case in cases:
            for day in (DAY, DATE):
                with capture() as trace:
                    state = invoke(case['question'], day)
                verdict = grade(case, day, state)
                texts = verified_texts(dict(trace=trace, as_of=day, sufficient=state['sufficient'],
                                            contexts=state.get('market_contexts', [])))
                if bool(texts) != (day == DAY):
                    verdict = 'trace_error'
                results.append(dict(case=case, day=day, state=state, trace=trace, verdict=verdict))
    blob = json.dumps(results, ensure_ascii=False, default=str).encode()
    path = DATA / ('holdout-trace-'+sha256(blob).hexdigest()[:16]+'.json')
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(blob)
    assert path.read_bytes() == blob
    counts = Counter((r['day'],r['verdict']) for r in results)
    print(codes, counts, path)
    return int(counts != {(DAY,'supported'):24,(DATE,'refused'):24})


if __name__ == '__main__':
    raise SystemExit(main())
