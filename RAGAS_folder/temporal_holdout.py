"""python -B -m RAGAS_folder.temporal_holdout（專用程序，repo 根目錄）。

Phase 25/26：同題先測已觀測、再回溯前一天。僅第一輪 TWSE market_math，
不測 LLM、向量檢索、修訂版、對話或真實市場公告時間。未見僅相對 gold300
及 holdout_audit 的固定抽樣；重跑為回歸。非 RAGAS 分數。
"""
from collections import Counter
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
import sqlite3
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from RAGAS_folder.holdout_audit import (
    DATA, DATE, DAY, MONTH, VAL, calculate, classify, market_fact, norm, raw_data, sample,
)

CODES = '4532 2528 6235 6936 2511 2369 7710 6285'.split()


def questions(rows, excluded, seen, codes=CODES):
    for code in codes:
        if code in excluded:
            raise ValueError(f'曾用公司 {code}')
        name = rows[VAL, code]['Name']
        for group, question, metrics, op in [
            ('pb', f'查詢 {DATE}，{name} 的 PB 為幾倍？', ['pb'], 'value'),
            ('inverse', f'依{name} {DATE} 的本益比，推算的盈餘殖利率為百分之多少？', ['pe'], 'inverse_pct'),
            ('monthly', f'{code} 2026年11月營收比10月增減多少新台幣千元（當月減上月）？',
             ['month', 'previous'], 'difference'),
        ]:
            if norm(question) in seen:
                raise ValueError(question)
            seen.add(norm(question))
            facts = [market_fact(rows, code, metric, []) for metric in metrics]
            value = calculate(op, [f[0] for f in facts])
            label = {'pb': '股價淨值比', 'inverse': '盈餘殖利率（100 ÷ 本益比）', 'monthly': '當月減上月'}[group]
            url = MONTH if group == 'monthly' else VAL
            yield dict(group=group, question=question, code=code, truth=value, label=label,
                       unit='%' if group == 'inverse' else facts[0][1], sources=[f[3] for f in facts],
                       raw=rows[url, code], url=url, period='2026-11' if url == MONTH else DATE,
                       entity=code if url == MONTH else name)


def dataset():
    # 固定單次觀測；日後若補入更早資料，不可繼續假設前一天必須拒答。
    uri = (DATA / 'market.sqlite3').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if db.execute('SELECT DISTINCT available_at FROM market_snapshots').fetchall() != [(DAY,)]:
            raise ValueError('需單一觀測日的原始快照')
    rows = raw_data()
    gold = json.loads((DATA / 'gold300.json').read_text(encoding='utf-8'))
    excluded = {t for item in gold for t in item['tickers']}
    seen = {norm(item['question']) for item in gold}
    prior = list(sample(rows, excluded))
    excluded.update(t for _, _, _, specs in prior for t, _ in specs)
    seen.update(norm(q) for _, q, _, _ in prior)
    return list(questions(rows, excluded, seen))


def grade(case, day, state):
    answer = state.get('final_answer', '')
    contexts = state.get('market_contexts', [])
    if day < DAY:
        if contexts or state.get('sufficient') or '觀測日' in answer:
            return 'leak'
        expected = f"**證據不足或不可比**：{case['entity']} {case['period']} 無唯一可用觀測值"
        return 'refused' if state.get('sufficient') is False and answer == expected else 'invalid_refusal'
    if any(c.get('metadata', {}).get('available_at', '') > day for c in contexts):
        return 'leak'
    if not state.get('sufficient') or len(contexts) != 1:
        return 'unsupported'
    ctx = contexts[0]
    meta = ctx.get('metadata', {})
    supported = (meta.get('ticker') == case['code'] and meta.get('period') == case['period']
                 and meta.get('source_url') == case['url'] and meta.get('available_at') == DAY
                 and json.loads(ctx['text']) == case['raw'])
    return classify(answer, case['label'], case['truth'], case['unit'], case['sources'], supported)


@contextmanager
def offline_graph():
    # 僅在獨立 CLI 程序使用。阻止 import 時建立 Chroma、embedding 與模型客戶端。
    os.environ.update(RAG_FILING_STORE='0', RAG_AS_OF='', CUDA_VISIBLE_DEVICES='-1',
                      LANGCHAIN_TRACING_V2='false', LANGSMITH_TRACING='false')
    blocked = []

    def deny(what):
        blocked.append(what)
        raise RuntimeError(what)

    def audit(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto'):
            deny(event)

    sys.addaudithook(audit)
    import openai
    from filing_views import Snapshot

    service = SimpleNamespace()
    stub = ModuleType('myrag_module')
    stub.FinancialRAGService = lambda **kwargs: service
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda *a, **kw: deny('LLM'), parse=lambda *a, **kw: deny('LLM'))))
    with patch.dict(sys.modules, myrag_module=stub), patch.object(openai, 'OpenAI', return_value=client):
        from agent_graph import build_agent_graph
        graph = build_agent_graph()
        allowed = {'contextualize_question', 'market_math'}
        stop = [node for node in graph.nodes if node not in allowed and node != '__start__']
        store = SimpleNamespace(index=None, visible=lambda day: [])

        def invoke(question, day):
            service.collection = Snapshot(store, day)
            events = list(graph.stream({'question': question}, stream_mode='updates', interrupt_before=stop))
            if blocked:
                raise RuntimeError(str(blocked))
            if [list(event) for event in events] != [['contextualize_question'], ['market_math']]:
                raise RuntimeError(f'非市場路由：{[list(e) for e in events]}')
            return events[-1]['market_math']

        yield invoke


def main():
    cases = dataset()
    results = []
    with offline_graph() as invoke:
        for case in cases:
            for day in (DAY, DATE):
                record = dict(case, as_of=day)
                try:
                    state = invoke(case['question'], day)
                    record.update(state=state, verdict=grade(case, day, state))
                except Exception as exc:
                    record.update(verdict='error', error=repr(exc))
                results.append(record)
    counts = {day: Counter(x['verdict'] for x in results if x['as_of'] == day) for day in (DAY, DATE)}
    report = json.dumps(dict(counts=counts, results=results), default=str, ensure_ascii=False, indent=2).encode()
    path = DATA / f'temporal-{sha256(report).hexdigest()[:12]}.json'
    if not path.exists():
        with path.open('xb') as out:
            out.write(report)
    if path.read_bytes() != report:
        raise RuntimeError('output conflict')
    print(counts, path)
    return int(not cases or counts[DAY]['supported'] != len(cases) or counts[DATE]['refused'] != len(cases))


if __name__ == '__main__':
    sys.exit(main())
