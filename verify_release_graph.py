"""只評估明確新聞稿及市場數值查詢。題目與時間以外的標註僅在回答後使用。"""
import asyncio
import csv
from collections import Counter
from decimal import Decimal
import json
import os
import re
from time import perf_counter

from filing_store import ROOT, open_store
from filing_views import Snapshot
from release_math import intent, premise
from market_math import intent as market_intent


def verify(row, answer, urls):
    first, *lines = answer.splitlines() or ['']
    expected = row['expected']
    match = re.search(r'：(-?\d+(?:\.\d+)?) (.+)。$', first)
    if not match or expected['kind'] != 'numeric':
        return False
    if Decimal(match[1]) != Decimal(str(expected['value'])) or match[2] != expected['unit']:
        return False
    if row['category']=='peer_comparison' and not first.startswith(row['reference'].split('，')[0]+'，'):
        return False
    if len(lines)!=len(expected['operands']):
        return False
    for line, operand in zip(lines,expected['operands'],strict=True):
        evidence = row['evidence'][operand['evidence_index']]
        if row['as_of'] and (not evidence['available_at'] or evidence['available_at']>row['as_of']):
            return False
        m = re.fullmatch(r'\[(\d+) (\d{4}(?:Q[1-4]|-\d\d(?:-\d\d)?)) [^\]]+\]\((https://.+)\)：(-?\d+(?:\.\d+)?) (.+)',line)
        if not m or m[3]!=urls.get(evidence['url'], evidence['url']):
            return False
        if (m[1],m[2],Decimal(m[4]),m[5]) != (operand['ticker'],operand['period'],Decimal(str(operand['value'])),operand['unit']):
            return False
    return True


async def main():
    os.environ['RAG_FILING_STORE']='1'
    os.environ.pop('RAG_AS_OF',None)
    import analyst_nodes
    from agent_graph import build_agent_graph
    graph = build_agent_graph()
    store = open_store()
    rows = json.loads((ROOT/'gold300.json').read_bytes())
    urls = {d['path']:d['url'] for d in json.loads((ROOT/'manifest.json').read_bytes())}
    stats = Counter()
    with (ROOT/'verified-graph.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['id','category','as_of','question','answer','reference','matched','seconds'])
        for row in rows:
            question = row['question']
            if not (intent(question) or market_intent(question) or premise(question)):
                continue
            analyst_nodes.rag_service.collection = Snapshot(store,row['as_of'])
            start = perf_counter()
            state = await graph.ainvoke({'question':question,'chat_history':[]})
            elapsed = perf_counter()-start
            answer = state['final_answer']
            if row['refuse']:
                ok = not state['sufficient'] and bool(state['missing_information']) and '無法' in answer
                if row['expected']['reason']=='currency_mismatch':
                    url = urls[row['evidence'][0]['url']]
                    ok = ok and all(x in answer for x in [url,'並非美元','股數','新台幣百萬元',*row['tickers'],*row['periods']])
                else:
                    ok = ok and all(x in answer for x in ['本益比','未來','每股盈餘'])
            else:
                ok = state['sufficient'] and verify(row,answer,urls)
            stats[row['category'],ok]+=1
            writer.writerow([row['id'],row['category'],row['as_of'],question,answer,row['reference'],ok,round(elapsed,5)])
            if not ok:
                print(row['id'],answer[:80],row['reference'][:60])
    print(stats, 'total',sum(stats.values()),'suite',len(rows))
    return int(not stats or any(not ok for _,ok in stats))


if __name__=='__main__':
    raise SystemExit(asyncio.run(main()))