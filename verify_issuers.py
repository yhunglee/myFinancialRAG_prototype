"""實機整合測試，先執行 issuer_filings、issuer_index 及 filing_store 匯入。"""
import asyncio
from decimal import Decimal, localcontext
import os
import re
from issuer_filings import TICKERS, targets
from issuer_index import lookup
from filing_store import open_store
from filing_views import Snapshot


async def main():
    if os.getenv('RAG_AS_OF'):
        raise ValueError('此測試需本機完整版本')
    os.environ['RAG_FILING_STORE']='1'
    from agent_graph import build_agent_graph
    graph = build_agent_graph()
    store = open_store()
    view = Snapshot(store)
    rows = view.get(where={'kind':'filing'}, include=['metadatas'])['metadatas']
    grid = {(m['ticker'],str(m['year'])+m['quarter']) for m in rows}
    print('versions',len(view.revisions),'filing chunks',len(rows),'periods',len(grid))
    if grid != set(targets()):
        raise ValueError('incomplete filing grid')
    if Snapshot(store,'2026-12-30').get(where={'kind':'filing'},include=[])['ids']:
        raise ValueError('unknown date leak')
    errors=[]
    for ticker in TICKERS:
        question = f'{ticker} 2023Q1 至 2025Q4 整合研究 營收'
        result = await graph.ainvoke({'question':question,'chat_history':[]})
        lines = result['final_answer'].splitlines()
        for t,p in targets():
            if t!=ticker:
                continue
            ix = lookup(t,p)
            with localcontext() as context:
                context.prec=50
                value = Decimal(ix[0])/1000
            if not any(line.startswith(p) and ix[1] in line and (not ix[2] or ix[2] in line)
                       and re.search(r'(?<![\d.])'+re.escape(format(value,'f'))+r'(?![\d.])',line) for line in lines):
                errors.append((ticker,p,result['missing_information'][:2]))
        print(ticker, len(errors),'cumulative errors')
    print('errors', errors[:5])
    for q, expected in [('聯發科 2025Q4 整合研究 法說會：AI','AI'),('台積電 2025Q4 整合研究 外部資料 總經 估值','美國十年期公債殖利率'),('台積電 2025Q4 整合研究 營收 截至 2025-12-31','無唯一台幣營收')]:
        result = await graph.ainvoke({'question':q,'chat_history':[]})
        print(q,result['final_answer'][:240])
        if expected not in result['final_answer']:
            errors.append(q)
    return int(bool(errors))


if __name__=='__main__':
    raise SystemExit(asyncio.run(main()))
