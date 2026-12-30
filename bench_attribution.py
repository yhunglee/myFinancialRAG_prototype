"""評估完整原句在前 K 個片段中的命中率，不評估生成答案。"""
from collections import Counter
import csv
import json
import re
import unicodedata
from architecture_bench import bm25, rerank
from filing_store import ROOT, open_store
from filing_views import Snapshot


def scope(question):
    quarter = re.findall(r'20\d\dQ[1-4]',question)
    codes = [code for name,code in [('聯發科','2454'),('台積電','2330')] if name in question]
    if len(codes)!=1 or len(quarter)!=1:
        raise ValueError('需唯一公司與季度')
    period=quarter[0]
    kind='transcript' if '法說會' in question else 'release'
    return {'$and':[{'ticker':codes[0]}, {'year':int(period[:4])}, {'quarter':period[4:]}, {'kind':kind}]}


def clean(text):
    return re.sub(r'[\s\xad]+','',unicodedata.normalize('NFKC',text)).casefold()


def hit(doc,meta,ev,url):
    return (meta['source']==url and ('page' not in ev or ev['page']==meta['page'])
            and bool(clean(ev['quote'])) and clean(ev['quote']) in clean(doc))


def rank(view,question,vector):
    where=scope(question)
    unfiltered=view.query(query_embeddings=[vector],n_results=20)
    yield 'dense', list(zip(unfiltered['documents'][0],unfiltered['metadatas'][0],strict=True))
    pool=view.get(where=where,include=['documents','metadatas'])
    if not pool['ids']:
        yield 'scoped',[]
        yield 'rrf',[]
        yield 'neighbors',[]
        return
    by_id={uid:i for i,uid in enumerate(pool['ids'])}
    vector_hits=view.query(query_embeddings=[vector],where=where,n_results=min(60,len(by_id)))
    order=[by_id[uid] for uid in vector_hits['ids'][0]]
    docs=list(zip(pool['documents'],pool['metadatas'],strict=True))
    yield 'scoped',[docs[i] for i in order[:20]]
    # 保留原排名，僅補同一頁相鄰的重疊原文；這組額外讀取片段，不是等預算對照。
    index={(m['revision'],m['page'],m['chunk_index']):d for d,m in docs if not m.get('normalized_row')}
    expanded=[]
    for i in order[:20]:
        d,m=docs[i]
        key=(m['revision'],m['page'])
        left=index.get((*key,m['chunk_index']-1),'')
        right=index.get((*key,m['chunk_index']+1),'')
        if len(left)>=120 and left[-120:]==d[:120]:
            d=left[:-120]+d
        if len(right)>=120 and right[:120]==d[-120:]:
            d+=right[120:]
        expanded.append((d,m))
    yield 'neighbors',expanded
    hybrid=rerank(order,bm25(question,pool['documents']),20)
    yield 'rrf',[docs[i] for i in hybrid]


def main():
    rows=[r for r in json.loads((ROOT/'gold300.json').read_bytes()) if r['category']=='earnings_call']
    urls={d['path']:d['url'] for d in json.loads((ROOT/'manifest.json').read_bytes())}
    store=open_store(write=True)
    vectors=store.encode([row['question'] for row in rows])
    counts=Counter()
    with (ROOT/'attribution-retrieval.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['id','question','as_of','strategy','k','returned','full_quote','source'])
        for row,vec in zip(rows,vectors,strict=True):
            view=Snapshot(store,row['as_of'])
            for mode,pairs in rank(view,row['question'],vec):
                ev,=row['evidence']
                url=urls[ev['url']]
                if row['as_of'] and any(not m.get('published') or m['published']>row['as_of'] for _,m in pairs):
                    raise ValueError('含不可見文件')
                for k in (5,10,20):
                    ok=any(hit(d,m,ev,url) for d,m in pairs[:k])
                    counts[mode,k]+=int(ok)
                    writer.writerow([row['id'],row['question'],row['as_of'],mode,k,len(pairs[:k]),ok,url])
    print('questions',len(rows),'dated',sum(bool(r['as_of']) for r in rows),counts)


if __name__=='__main__':
    main()