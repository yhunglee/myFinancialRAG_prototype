"""固定單季營收任務，對照檢索與規劃策略。非生成模型評分。"""
import asyncio
from collections import Counter
import csv
from decimal import Decimal, localcontext
import json
from math import log, ceil
import os
import re
from statistics import median
from time import perf_counter

from entity_normalizer import StockEntityNormalizer
from filing_store import ROOT, open_store
from filing_views import Snapshot
from financial_facts import extract_fact


def tokens(s):
    return re.findall(r'[a-z]+|\d+|[\u4e00-\u9fff]', s.lower())


def bm25(query, docs):
    if not docs:
        return []
    counts = [Counter(tokens(d)) for d in docs]
    avg = sum(c.total() for c in counts)/len(counts) or 1
    scores = Counter()
    for word in set(tokens(query)):
        df = sum(word in c for c in counts)
        idf = log(1+(len(counts)-df+0.5)/(df+0.5))
        for i, c in enumerate(counts):
            if c[word]:
                scores[i] += idf*c[word]*2.2/(c[word]+1.2*(0.25+0.75*c.total()/avg))
    return sorted(scores, key=lambda i: (-scores[i], i))


def rerank(dense, lexical, k):
    scores = Counter()
    for ranking in (dense, lexical):
        for rank, idx in enumerate(ranking, 1):
            scores[idx] += 1/(60+rank)
    return sorted(scores, key=lambda i: (-scores[i], i))[:k]


def decode(question):
    entities = StockEntityNormalizer().extract_entities_from_text(question)
    periods = re.findall(r'20\d\dQ[1-4]', question)
    if len(entities) == len(periods) == 1 and '營收' in question:
        return entities[0]['canonical_ticker'].split('.')[0], periods[0]


def evaluate(gold, out):
    with localcontext() as ctx:
        ctx.prec = 50
        expected = Decimal(gold['value']) * (1000 if gold['unit'] == 'billion' else 1)
        return bool(out.get('citation') and not out['leaked'] and out['ticker'] == gold['ticker']
                    and out['period'] == gold['period'] and Decimal(out['million']) == expected)


def retrieve(view, question, vector, strategy, k):
    code, period = decode(question)
    where = {'$and': [{'ticker': code}, {'year': int(period[:4])}, {'quarter': period[4:]}]}
    task = dict(company=code, topic='營收', period=period)
    calls = 1
    result = view.query(query_embeddings=[vector], where=None if strategy == 'naive' else where,
                        n_results=k if strategy != 'advanced' else k*3)
    docs, metas = result['documents'][0], result['metadatas'][0]
    if strategy == 'advanced':
        # 同公司同季度候選集上做 BM25，再以 RRF 融合名次，不依賴參考答案。
        pool = view.get(where=where, include=['documents','metadatas'])
        calls += 1
        index = {uid:i for i,uid in enumerate(pool['ids'])}
        order = rerank([index[uid] for uid in result['ids'][0]],
                       bm25('net revenue sales consolidated 營收', pool['documents']), k)
        docs, metas = ([pool[key][idx] for idx in order] for key in ['documents','metadatas'])
    def verify():
        return extract_fact(dict(task, retrieved_contexts=docs, metadata=metas), code+'.TW')
    fact = verify()
    if strategy == 'agentic' and not fact:
        docs, metas = view.augment(task, where, docs, metas)
        calls += 1
        fact = verify()
    out = dict(steps=calls+1, retrieval_calls=calls, leaked=False, citation='', contexts=len(docs))
    if fact and fact['currency'] == 'TWD' and fact['unit'] in ('million','billion'):
        source = fact['source']
        idx = source['context_index']
        if source['original_text'] in docs[idx]:
            with localcontext() as ctx:
                ctx.prec = 50
                value = Decimal(fact['value']) * (1000 if fact['unit']=='billion' else 1)
            out.update(million=str(value), period=fact['period'], ticker=fact['ticker'].split('.')[0],
                       citation=metas[idx]['source']+'#'+str(source['chunk_index']))
    return out


async def graph_answer(graph, question):
    result = await graph.ainvoke({'question':question + ' 整合研究', 'chat_history':[]})
    answer = result['final_answer']
    match = re.search(r'(20\d\dQ[1-4]) 營收 ([\d.]+) 百萬新台幣 \[(\d+)\.TW chunk (\d+)\]\(([^)]+)\)', answer)
    out = dict(steps=None, retrieval_calls=None, leaked=False, citation='', contexts=None)
    if match:
        out.update(period=match[1],million=match[2],ticker=match[3],citation=match[5]+'#'+match[4])
    return out


async def main():
    if os.getenv('RAG_AS_OF'):
        raise ValueError('此實驗使用完整版本，請先清除 RAG_AS_OF')
    os.environ['RAG_FILING_STORE'] = '1'
    from agent_graph import build_agent_graph
    from agent_node import rag_service
    graph = build_agent_graph()
    view = Snapshot(open_store())
    data = json.loads((ROOT/'audit.json').read_text(encoding='utf-8'))
    rows = [r for r in data if r.get('revenue_check') and r['date_check']]
    if len({(r['ticker'],r['period']) for r in rows}) != 24 or len(rows)!=24:
        raise ValueError('需完整 24 季已驗證資料')
    labels = {'2330':'台積電', '2454':'聯發科'}
    results = []
    for strategy in ['naive','advanced','agentic','financial_graph']:
        for k in ([None] if strategy=='financial_graph' else [5,10,20]):
            batch = []
            for row in rows:
                question = f"{labels[row['ticker']]} {row['period']} 營收是多少？"
                start = perf_counter()
                if k:
                    vector = rag_service.embedding_model.encode([question],normalize_embeddings=True)[0].tolist()
                    out = retrieve(view, question, vector, strategy, k)
                else:
                    out = await graph_answer(graph, question)
                elapsed = (perf_counter()-start)*1000
                batch.append(dict(strategy=strategy,k=k,question=question,passed=evaluate(row,out),
                                  abstained=not bool(out['citation']),ms=round(elapsed,2),**out))
            results.extend(batch)
            times = sorted(x['ms'] for x in batch)
            print(strategy,k,sum(x['passed'] for x in batch),'/',len(batch),'abstain',sum(x['abstained'] for x in batch),
                  'P50',median(times),'P95',times[ceil(len(batch)*.95)-1],flush=True)
    with (ROOT/'architecture.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f,fieldnames=sorted((results[0].keys() | {'period','ticker','million'}) - {'leaked'}), extrasaction='ignore')
        writer.writeheader()
        writer.writerows(results)
    return int(any(not r['passed'] for r in results if r['strategy']=='financial_graph'))


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
