"""把實際取值與原始候選分開評估，不能用參考答案補證。"""
import json
from finance_trace import used_contexts, digest
from focused_evidence import clean


def _page(contexts, md):
    parts = sorted((c['metadata']['chunk_index'], c['text']) for c in contexts
                   if not c['metadata'].get('normalized_row') and all(
                       c['metadata'].get(k) == md.get(k) for k in
                       ('ticker','year','quarter','source','revision','page','published','kind')))
    if not parts:
        raise ValueError('無原始頁面')
    index, body = parts[0]
    for n, text in parts[1:]:
        if n != index + 1 or body[-120:] != text[:120]:
            raise ValueError('原始頁面不連續')
        body += text[120:]
        index = n
    return ' '.join(body.split())


def verified_texts(result):
    trace = result['trace']
    texts = used_contexts(trace, result['as_of'])
    if not texts and result['sufficient']:
        raise ValueError('未記錄實際採用的證據')
    if texts and not result['sufficient']:
        raise ValueError('拒答不可帶入已採用證據')
    contexts = result['contexts']
    for item in trace.get('operands', []):
        text, md = item['text'], item['metadata']
        if trace['operation'] == 'quote':
            rank = item['passage']
            if not 1 <= rank <= len(contexts):
                raise ValueError('無效引文位置')
            selected = contexts[rank-1]
            ok = (md == selected['metadata'] and text in clean(selected['text'])
                  and result['answer'].endswith('：「' + text + '」'))
        elif md['page'] is None:
            meta = dict(md)
            revision = meta.pop('revision')
            meta.pop('page')  # 市場快照沒有頁碼，僅追蹤格式使用 null
            ok = (digest(json.loads(text)) == revision and
                  dict(text=text, metadata=meta) in contexts)
        else:
            ok = text in _page(contexts, md)
        if not ok:
            raise ValueError('證據與原始候選不符')
    return texts
