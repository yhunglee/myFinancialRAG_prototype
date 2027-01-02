"""固定 P0-4 原始候選；預設用 LM Studio，不重新查向量庫。"""
import argparse
import json
from pathlib import Path
from openai import OpenAI
from finance_trace import capture
from native_release import run
from RAGAS_folder.trace_check import verified_texts

ROOT = Path('.financial_data/gold-runs/matrix-p02trace1-financial')


class Archived:
    def __init__(self, contexts):
        self.contexts = contexts

    def get(self, *, where, include):
        rows = [r for r in self.contexts if all(r['metadata'][k] == val
                for condition in where['$and'] for k, val in condition.items())]
        return {'documents': [r['text'] for r in rows], 'metadatas': [r['metadata'] for r in rows]}


def check(row, client):
    with capture() as trace:
        answer = run(row['question'], Archived(row['contexts']), client, 'local_model')
    if answer != row['answer'] or trace != row['trace']:
        raise ValueError('答案或採用證據與基準不符')
    verified_texts(dict(row, answer=answer, trace=trace))
    return answer.splitlines()[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--offline', action='store_true', help='只模擬工具協定，財報仍取自原始封存')
    args = parser.parse_args()
    if args.offline:
        from unittest.mock import Mock
        from runpy import run_path
        fixtures = run_path('tests/test_native_release.py')
        client = Mock()
        client.chat.completions.create.side_effect = [fixtures['stop']]
    else:
        client = OpenAI(base_url='http://127.0.0.1:1234/v1', api_key='lm-studio', timeout=120, max_retries=0)
    if run('你好', None, client, 'local_model') is not None:
        raise ValueError('非計算題不應使用工具')
    count = 0
    for path in sorted(ROOT.glob('F*.json')):
        row = json.loads(path.read_bytes())
        trace = row.get('trace') or {}
        # 市場月營收也用 subtract，但走 market_math，不是本實驗的新聞稿。
        if trace.get('operation') != 'subtract' or trace['operands'][0]['metadata'].get('kind') != 'release':
            continue
        if args.offline:
            client.chat.completions.create.side_effect = [fixtures[k] for k in ('lookup', 'calc', 'stop')]
        print(row['id'], check(row, client), flush=True)
        count += 1
        if not args.offline:
            break
    if args.offline and count != 76:
        raise ValueError(f'P0-4 新聞稿差額題應有 76 題，實際 {count} 題')
    if not count:
        raise ValueError('缺少封存差額題')
    print('offline' if args.offline else 'LM Studio', count, '差額題及一題不呼叫工具通過')


if __name__ == '__main__':
    main()
