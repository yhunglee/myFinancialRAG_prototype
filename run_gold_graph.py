"""獨立程序逐題執行，輸入只有問題與截止日。逐題存檔，可中斷續跑。"""
import argparse
import asyncio
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import perf_counter
from filing_store import open_store, ROOT
from filing_views import Snapshot


class TraceSnapshot(Snapshot):
    """記錄資料層實際回傳的候選，不以參考引文填補未取回的資料。"""
    def __init__(self, store, day):
        super().__init__(store, day)
        self.contexts = {}
        self.day = day

    def record(self, docs, metas):
        for text, meta in zip(docs, metas, strict=True):
            if self.day and (not meta.get('published') or meta['published']>self.day):
                raise ValueError('out-of-snapshot evidence')
            self.contexts.setdefault((meta['revision'],meta['chunk_index']),dict(text=text,metadata=meta))

    def get(self, **kwargs):
        rows=super().get(**kwargs)
        if rows.get('documents') and rows.get('metadatas'):
            self.record(rows['documents'],rows['metadatas'])
        return rows

    def query(self, **kwargs):
        rows=super().query(**kwargs)
        for docs, metas in zip(rows.get('documents') or [],rows.get('metadatas') or [],strict=True):
            self.record(docs,metas)
        return rows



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


def run_key(raw, revisions, label, base=Path('.')):
    # 自動隔離程式與資料改版；本機模型別名不變時以 label 區分模型或參數。
    fingerprint=sha256(raw)
    fingerprint.update(json.dumps([revisions,label],sort_keys=True).encode())
    inputs=sorted(base.glob('*.py'))+[base/'tests/test_calculator_integration.py']
    inputs.extend(sorted((base/'.financial_data').glob('*.sqlite3')))
    for path in inputs:
        if path.name=='filings.sqlite3':
            continue  # 已依各題可見版本識別，避免其他非文件寫入使續跑失效。
        fingerprint.update(path.relative_to(base).as_posix().encode())
        with path.open('rb') as f:
            for block in iter(lambda:f.read(1048576),b''):
                fingerprint.update(block)
    return fingerprint.hexdigest()[:20]


async def main(limit, label='local_model', direct=False):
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
    revisions = {day or 'current':store.visible(day) for day in {r['as_of'] for r in suite}}
    folder = ROOT/'gold-runs'/run_key(raw,revisions,label)
    folder.mkdir(exist_ok=True,parents=True)
    groups = list(dict.fromkeys(r['category'] for r in suite))
    ordered = [r for block in zip(*[[row for row in suite if row['category']==group] for group in groups],strict=True) for r in block]
    total = Counter()
    print('RUN_FOLDER',folder,flush=True)
    if direct:
        import release_math, market_math
        ordered=[r for r in ordered if any(fn(r['question']) for fn in (release_math.intent,release_math.premise,market_math.intent))]
    for i,row in enumerate(ordered[:limit],1):
        dest = folder/(row['id']+'.json')
        if dest.exists():
            saved=json.loads(dest.read_bytes())
            if any(saved[k]!=row[k] for k in ('id','question','category','as_of')):
                raise ValueError(f'結果與題目不符：{dest}')
            if 'error' not in saved:
                total['cached']+=1
                continue
        if not direct and not any(m['id']=='local_model' for m in requests.get('http://127.0.0.1:1234/v1/models',timeout=10).json()['data']):
            raise RuntimeError('missing local_model')
        day = row['as_of']
        if day:
            os.environ['RAG_AS_OF'] = day
        else:
            os.environ.pop('RAG_AS_OF',None)
        view = TraceSnapshot(store,day)
        agent_node.rag_service.collection = view
        start = perf_counter()
        try:
            state = await graph.ainvoke(fixture.create_initial_state(row['question']))
            answer = state.get('final_answer','')
            if not answer:
                raise ValueError('empty answer')
            out = dict(answer=answer,sufficient=state.get('sufficient',False),intent=state.get('intent'),
                       calculations=[x['operation'] for x in state.get('calculation_results',[])],
                       gaps=state.get('missing_information',[]))
            out['contexts']=state.get('focused_contexts', list(view.contexts.values()) + state.get('market_contexts',[]))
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
    parser.add_argument('--run-label',default='local_model')
    parser.add_argument('--direct',action='store_true')
    args=parser.parse_args()
    raise SystemExit(asyncio.run(main(args.limit,args.run_label,args.direct)))