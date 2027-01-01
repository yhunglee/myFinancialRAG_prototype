"""python -m RAGAS_folder.score_graph RUN_KEY [--init-only]。不以 gold 補回缺少的檢索紀錄。"""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
import statistics

ROOT=Path('.financial_data')
FIELDS={
    'faithfulness':('user_input','response','retrieved_contexts'),
    'factual_correctness':('response','reference'),
    'answer_relevancy':('user_input','response'),
    'context_recall':('user_input','reference','retrieved_contexts'),
    'context_precision':('user_input','reference','retrieved_contexts'),
}


def metrics():
    from RAGAS_folder import evaluate_ragas as factory
    from ragas.metrics import collections as m
    from ragas.embeddings.base import BaseRagasEmbedding
    from sentence_transformers import SentenceTransformer
    from filing_store import MODEL
    encoder=SentenceTransformer(MODEL,local_files_only=True,device='cpu')
    class LocalEncoder(BaseRagasEmbedding):
        def embed_text(self,text,**kwargs):
            return encoder.encode(text,normalize_embeddings=True).tolist()
        async def aembed_text(self,text,**kwargs):
            return self.embed_text(text)
        async def aembed_texts(self,texts,**kwargs):
            return encoder.encode(texts,normalize_embeddings=True).tolist()
    factory.JUDGE_MODEL='local_model'
    llm=factory.create_judge_llm()
    def build(llm):
        return dict(faithfulness=m.Faithfulness(llm=llm), factual_correctness=m.FactualCorrectness(llm=llm),
                answer_relevancy=m.AnswerRelevancy(llm=llm,embeddings=LocalEncoder()),
                context_recall=m.ContextRecall(llm=llm),context_precision=m.ContextPrecision(llm=llm))
    judges=build(llm)
    judges['extended']=build(factory.create_judge_llm(max_tokens=8192))
    return judges


def sample(row, result, *, used=False):
    if any(row[k]!=result[k] for k in ('id','question','category','as_of')):
        raise ValueError('題目、分類或截止日不符')
    if row['refuse'] or result.get('error') or not result.get('answer'):
        return None
    groups={}
    for item in result.get('contexts',[]):
        md=item['metadata']
        available=md.get('available_at') or md.get('published')
        if row['as_of'] and (not available or available>row['as_of']):
            raise ValueError('不可用日期')
        if item['text'].strip():
            key=md.get('revision') or (md.get('source'),md.get('ticker'))
            groups.setdefault(key,[]).append(item['text'])
    # 16k 視窗內採固定五段預算，各來源輪流取原始傳回順序，不依標準答案挑段。
    from itertools import zip_longest
    texts=[text for batch in zip_longest(*groups.values()) for text in batch if text][:5]
    if used:
        from RAGAS_folder.trace_check import verified_texts
        texts = verified_texts(result)
    return dict(user_input=row['question'],reference=row['reference'],response=result['answer'],retrieved_contexts=texts)


def save(path,obj):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False),encoding='utf8')
    temp.replace(path)


def score_one(record,name,judges,kwargs):
    # 僅對明確截斷增加輸出預算，不重抽低分、改寫回答或刪去證據。
    previous=record['errors'].get(name,'')
    if previous:
        record.setdefault('history',{}).setdefault(name,[]).append(previous)
    for budget in (4096,8192):
        if budget==4096 and previous.startswith('IncompleteOutputException:'):
            continue
        judge=judges[name] if budget==4096 else judges['extended'][name]
        record.setdefault('token_limits',{})[name]=budget
        try:
            value=float(judge.score(**kwargs).value)
            if not math.isfinite(value):
                raise ValueError('nonfinite')
            record['scores'][name]=value
            record['errors'].pop(name,None)
            return
        except Exception as exc:
            error=type(exc).__name__+': '+str(exc)[:200]
            record['errors'][name]=error
            if budget==8192 or not error.startswith('IncompleteOutputException:'):
                return
            record.setdefault('history',{}).setdefault(name,[]).append(error)


def evaluate(folder, judges, limit, *, used=False):
    rows=json.loads((ROOT/'gold300.json').read_bytes())
    output=folder/('ragas-used-v1' if used else 'ragas-v1')
    output.mkdir(exist_ok=True)
    totals=Counter()
    summary=[]
    for row in rows:
        path=folder/(row['id']+'.json')
        if not path.exists():
            totals['pending']+=1
            continue
        result=json.loads(path.read_bytes())
        data=sample(row,result,used=used)
        if data is None:
            totals['refusal' if row['refuse'] else 'unanswered']+=1
            continue
        dest=output/path.name
        key=sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()
        record=json.loads(dest.read_bytes()) if dest.exists() else {'key':key,'scores':{},'errors':{}}
        if record['key']!=key:
            raise ValueError(f'{path}: 輸入已改變，需分開保存評分')
        for name,fields in FIELDS.items():
            if name in record['scores']:
                continue
            if 'retrieved_contexts' in fields and not data['retrieved_contexts']:
                record['errors'][name]='missing_context'
            else:
                score_one(record,name,judges,{k:data[k] for k in fields})
            save(dest,record)
        summary.append(dict(id=row['id'],category=row['category'],contexts=len(data['retrieved_contexts']),**record['scores']))
        print(row['id'],record['scores'],record['errors'],flush=True)
        if len(summary)>=limit:
            break
    with (output/'summary.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=['id','category','contexts',*FIELDS])
        writer.writeheader()
        writer.writerows(summary)
    print('evaluated',len(summary),totals)
    for name in FIELDS:
        vals=[s[name] for s in summary if name in s]
        print(name,len(vals),statistics.mean(vals) if vals else None)
    # 主動拒答沒有採用引文，三個依賴證據的指標列缺值，不填零、不借用其他候選。
    missing = sum(1 for r in summary for n, fields in FIELDS.items() if n not in r
                  and not (used and not r['contexts'] and 'retrieved_contexts' in fields))
    if used:
        print('no selected evidence', sum(not r['contexts'] for r in summary), 'unexpected missing', missing)
    return int(not summary or missing > 0 or totals['pending']>0 or totals['unanswered']>0)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('run_key')
    parser.add_argument('--limit',type=int,default=300)
    parser.add_argument('--used',action='store_true',help='另存實際採用證據的評分，不覆蓋原五段基準')
    parser.add_argument('--init-only',action='store_true')
    args=parser.parse_args()
    folder=ROOT/'gold-runs'/args.run_key
    if not folder.is_dir() or folder.resolve().parent!=(ROOT/'gold-runs').resolve() or args.limit<1:
        parser.error('無效的執行目錄或題數')
    judges=metrics()
    if args.init_only:
        print('initialized',list(FIELDS),'extended',list(judges['extended']))
    else:
        raise SystemExit(evaluate(folder,judges,args.limit,used=args.used))
