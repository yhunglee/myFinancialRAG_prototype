"""以每筆實際檢查點產生階段報告；不依賴尚未寫完的 summary.csv。"""
from collections import Counter, defaultdict
import csv
import json
from math import ceil
from statistics import mean, median
from RAGAS_folder.paired_report import compare, read
from RAGAS_folder.score_graph import FIELDS, ROOT


def report(rows, original, before, after):
    if len(rows)!=300 or set(Counter(row['category'] for row in rows).values())!={50}:
        raise ValueError('題庫不完整')
    lines=['# Phase 20｜金融研究實驗','', '## 四種架構：固定 24 題單季營收',
           '每列同一批題目；不同策略讀取預算不同，不能代表整套 300 題。',
           '策略 / K / 通過 / 拒答 / P50、P95 毫秒 / 平均檢索次數、步數']
    groups=defaultdict(list)
    with (ROOT/'architecture.csv').open(encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            groups[row['strategy'],row['k']].append(row)
    questions=None
    for (strategy,k),group in groups.items():
        current={r['question'] for r in group}
        if len(group)!=24 or len(current)!=24 or (questions and current!=questions):
            raise ValueError('題目未配對')
        questions=current
        times=sorted(float(r['ms']) for r in group)
        passed=sum(r['passed']=='True' for r in group)
        refused=sum(r['abstained']=='True' for r in group)
        calls,steps=[(f'{mean(int(r[field]) for r in group):.2f}' if all(r[field] for r in group) else '未記錄') for field in ('retrieval_calls','steps')]
        lines.append(f'- {strategy} / {k or "—"} / {passed} / {refused} / {median(times):.2f}、{times[ceil(.95*len(times))-1]:.2f} / {calls}、{steps}')
    lines+=['','## 原始輸出與修正版（配對；並行工作影響耗時）',
            '數字出現與拒答訊號不等同正確率。']
    for cat,key,n,left,right,delta in compare(original,after,rows):
        if cat=='all':
            lines.append(f'- {key}（n={n}）：{left:.4f} → {right:.4f}')
    lines+=['','## RAGAS：排除預期拒答，最多 250 題；只計有限有效分數',
            '以同一個本機模型評分，採實際候選按來源輪取至多五段。分數與金融驗算分開。']
    for label,folder in [('修正版',after),('舊版重跑',before)]:
        entries=[]
        errors=Counter()
        for row in rows:
            if row['refuse']:
                continue
            record=read(folder,row)
            if not record:
                continue
            entries.append((row['category'],record['scores']))
            path=folder/'ragas-v1'/(row['id']+'.json')
            if path.exists():
                errors.update(value.split(':',1)[0] for value in json.loads(path.read_bytes())['errors'].values())
        complete=sum(all(k in scores for k in FIELDS) for _,scores in entries)
        lines+=['',f'### {label}：五項齊全 {complete}/250',f'指標錯誤（非題數）：{dict(errors)}']
        for key in FIELDS:
            parts=[]
            for kind in ('全部','數值','歸因'):
                vals=[s[key] for cat,s in entries if key in s and (kind=='全部' or (cat=='earnings_call')==(kind=='歸因'))]
                if vals:
                    parts.append(f'{kind} {mean(vals):.4f}（n={len(vals)}）')
            lines.append('- '+key+'：'+('；'.join(parts) or '尚無有效分數'))
    lines+=['','## 同題有效分數：舊版重跑 → 修正版']
    paired=[f'- {key}（n={n}）：{a:.4f} → {b:.4f}' for cat,key,n,a,b,_ in compare(before,after,rows) if cat=='all' and key in FIELDS]
    lines+=paired or ['尚無可配對評分，不以原版未記錄的片段補算。']
    lines+=['','## 解讀限制','裁判事實正確性與數值驗算不同，須個別核對。未量測的 GPU 峰值、Token 用量與幻覺率不填零。']
    return '\n'.join(lines)+'\n'


if __name__=='__main__':
    import sys
    paths=[ROOT/'gold-runs'/key for key in sys.argv[1:]]
    text=report(json.loads((ROOT/'gold300.json').read_bytes()),*paths)
    (ROOT/'phase20-report.md').write_text(text,encoding='utf8')
    print(text)
