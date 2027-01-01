"""只在評測作用域記錄實際用到的證據，避免把原文寫入對話狀態。"""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json

_active = ContextVar('finance_trace', default=None)
FORMULAS = {'value':'a', 'sum':'sum(inputs)', 'subtract':'a-b', 'growth':'100*(a-b)/b',
            'ratio':'100*a/b', 'inverse':'100/a', 'quote':'quote'}


@contextmanager
def capture():
    trace = {}
    token = _active.set(trace)
    try:
        yield trace
    finally:
        _active.reset(token)


def active():
    return _active.get() is not None


def digest(item):
    return sha256(json.dumps(item, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def record(op, operands, result, unit):
    trace = _active.get()
    if trace is None:
        return
    if trace:
        raise ValueError('同一題有多個最終運算')
    trace.update(operation=op, formula=FORMULAS[op], result=str(result), unit=unit,
                 operands=[dict(item, evidence_id=digest(item)) for item in operands])


def used_contexts(trace, day):
    texts = []
    for item in trace.get('operands', []):
        data = item.copy()
        if data.pop('evidence_id') != digest(data):
            raise ValueError('證據內容異動')
        md = data['metadata']
        available = md.get('available_at') or md.get('published')
        if day and (not available or available > day):
            raise ValueError('超出可見日期')
        if not md.get('revision') or not data['text'].strip():
            raise ValueError('缺少版本或原文')
        if data['text'] not in texts:
            texts.append(data['text'])
    return texts
