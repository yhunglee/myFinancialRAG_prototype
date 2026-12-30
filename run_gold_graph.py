"""獨立程序逐題執行，輸入只有問題與截止日。逐題存檔，可中斷續跑。"""
import argparse
import asyncio
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import os
import re
from time import perf_counter
from filing_store import open_store, ROOT
from filing_views import Snapshot


def signals(row, output):
    # 只記錄機器可判定的訊號；命中金額不能視同完整回答正確。
    answer = output['answer']
    gold = row['expected']
    result = {'mentioned_number':None,'unit_mentioned':None,'refusal_signal':None,'citation_signal':bool(re.search('chunk |https://',answer))}
    if gold['kind'] == 'numeric':
        values = re.findall(r'(?<![\d.])[+-]?\d+(?:\.\d+)?',answer.replace(',',''))
        result['mentioned_number'] = any(abs(Decimal(v)-Decimal(str(gold['value']))) <= Decimal(str(gold['abs_tol'])) for v in values)
        result['unit_mentioned'] = gold['unit'] in answer or (gold['unit']=='新台幣百萬元' and bool(re.search('million TWD|TWD [0-9.,]+ million|NT\\$[0-9.,]+ million|百萬新台幣',answer)))
    elif row['refuse']:
        result['refusal_signal'] = not output['sufficient'] and bool(re.search('無法|不足|不能|未提供|無可用|未揭露|無資料',answer))
    return result


async def main(limit):
    if os.getenv('RAG_AS_OF'):
        raise ValueError('請在無外部時限的獨立程序執行，各題自行套用截止日')
    os.environ['RAG_FILING_STORE']='1'
    from agent_graph import build_agent_graph
    import agent_node
    import requests
    from importlib.util import spec_from_file_location, module_from_spec
    spec = spec_from_file_location('graph_fixture','tests/test_calculator_integration.py')
    fixture = module_from_spec(spec)
    spec.loader.exec_module(fixture)
    graph = build_agent_graph()
    store = open_store()
    raw = (ROOT/'gold300.json').read_bytes()
    suite = json.loads(raw)
    folder = ROOT/'gold-runs'/sha256(raw+str(store.visible()).encode()).hexdigest()[:16]
    folder.mkdir(exist_ok=True,parents=True)
    groups = list(dict.fromkeys(r['category'] for r in suite))
    ordered = [r for block in zip(*[[row for row in suite if row['category']==group] for group in groups],strict=True) for r in block]
    total = Counter()
    for i,row in enumerate(ordered[:limit],1):
        dest = folder/(row['id']+'.json')
        if dest.exists():
            total['cached']+=1
            continue
        if not any(m['id']=='local_model' for m in requests.get('http://127.0.0.1:1234/v1/models',timeout=10).json()['data']):
            raise RuntimeError('missing local_model')
        day = row['as_of']
        if day:
            os.environ['RAG_AS_OF'] = day
        else:
            os.environ.pop('RAG_AS_OF',None)
        agent_node.rag_service.collection = Snapshot(store,day)
        start = perf_counter()
        try:
            state = await graph.ainvoke(fixture.create_initial_state(row['question']))
            answer = state.get('final_answer','')
            if not answer:
                raise ValueError('empty answer')
            out = dict(answer=answer,sufficient=state.get('sufficient',False),intent=state.get('intent'),
                       calculations=[x['operation'] for x in state.get('calculation_results',[])],
                       gaps=state.get('missing_information',[]))
            out.update(signals(row,out))
            total['answered']+=1
        except Exception as exc:
            out = {'error':type(exc).__name__+': '+str(exc)[:280]}
            total['errors']+=1
        out.update(id=row['id'],question=row['question'],category=row['category'],as_of=day,seconds=round(perf_counter()-start,3))
        temp=dest.with_suffix('.tmp')
        temp.write_text(json.dumps(out,ensure_ascii=False,default=str),encoding='utf-8')
        temp.replace(dest)
        print('GOLD',i,row['id'],total,folder,flush=True)
        if total['errors'] >= 5 and not total['answered']:
            raise RuntimeError('首批連續失敗，停止以便診斷')
    rows=[json.loads(f.read_text(encoding='utf-8')) for f in sorted(folder.glob('F*.json'))]
    print('completed',len(rows),'errors',sum('error' in r for r in rows))
    return int(any('error' in r for r in rows))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=300)
    raise SystemExit(asyncio.run(main(parser.parse_args().limit)))
