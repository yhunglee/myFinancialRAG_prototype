"""使用 audit_filings.py 的本機真實資料，驗收 LangGraph，不修改現有資料。"""
import asyncio
import json
import os
from decimal import Decimal


def check(ok, message):
    if not ok:
        raise ValueError(message)


async def main():
    if os.getenv('RAG_AS_OF'):
        raise ValueError('請在未指定歷史截止日的獨立測試程序執行')
    os.environ['RAG_FILING_STORE'] = '1'
    from agent_graph import build_agent_graph
    from financial_market import DEFAULT_DB, lookup, _today
    from filing_store import ROOT
    graph = build_agent_graph()
    audit = json.loads((ROOT / 'audit.json').read_text(encoding='utf-8'))
    async def ask(question):
        result = await graph.ainvoke({'question': question, 'chat_history': []})
        answer = result['final_answer']
        print(question, answer[:200], flush=True)
        return answer
    for ticker, company in [('2330', '台積電'), ('2454', '聯發科')]:
        answer = await ask(company + ' 2023Q1 至 2025Q4 營收趨勢')
        rows = [r for r in audit if r['ticker'] == ticker and r.get('revenue_check')]
        check(len({r['period'] for r in rows}) == 12, '需有 12 季資料')
        for row in rows:
            line = next((line for line in answer.splitlines() if line.startswith(row['period'] + '：')), '')
            value = line.partition('：')[2].partition('〔')[0].replace(',', '').split()
            check(len(value) == 3 and value[0] == 'TWD' and Decimal(value[1]) == Decimal(row['value'])
                  and value[2] == row['unit'] and f"〔{ticker}.TW {row['period']}，chunk " in line, (row, line))
        print('12 periods OK', ticker)
    answer = await ask('聯發科 2023Q1 至 2025Q4 法說會逐字稿：AI')
    count = answer.count('https://www.mediatek.com/')
    check('2023Q3 無逐字稿' in answer and count and '2025Q4 p.' in answer, answer[-500:])
    print('transcript hits', count)
    answer = await ask('台積電 2025Q4 法說會逐字稿：AI')
    check('無逐字稿' in answer and 'chunk' not in answer, answer)
    rows = lookup(DEFAULT_DB, '2330', _today())
    check(len(rows) == 2, '請先匯入 TWSE 快照')
    day = max(r['available_at'] for r in rows)
    answer = await ask('台積電 TWSE 快照 ' + day)
    check(all(row['source_url'] in answer and row['period'] in answer for row in rows), answer)
    answer = await ask('台積電 TWSE 快照 2020-01-01')
    check('無可用快照' in answer and 'https:' not in answer, answer)
    print('6 graph cases passed')


if __name__ == '__main__':
    asyncio.run(main())
