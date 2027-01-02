from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
from finance_trace import capture
from native_release import run

Q = '聯發科 2025Q3 營收扣掉研發費用是多少？'


def response(name=None, args='{}', ident='a'):
    calls = [NS(type='function', id=ident, function=NS(name=name, arguments=args))] if name else []
    return NS(choices=[NS(finish_reason='tool_calls' if calls else 'stop',
                          message=NS(tool_calls=calls, content='不應採用的模型答案'))])


lookup = response('lookup_release')
calc = response('calculate', '{"operation":"subtract"}', 'b')
stop = response()


class View:
    def get(self, **kwargs):
        md = dict(ticker='2454',year=2025,quarter='Q3',kind='release',page=1,
                  revision='v1',source='url',chunk_index=3,published='2025-10-31')
        return dict(documents=['3Q25 consolidated revenue of NT$1,240 million. R&D expenses of NT$312 million.'],metadatas=[md])


def invoke(*responses, q=Q, view=None):
    client = Mock()
    client.chat.completions.create.side_effect = responses
    return run(q, view or View(), client, 'local'), client.chat.completions.create


def test_lookup_then_calculate():
    with capture() as trace:
        result, api = invoke(lookup, calc, stop)
    assert '928 新台幣百萬元' in result and '模型答案' not in result
    assert trace['result'] == '928'
    assert api.call_count == 3
    assert [c.kwargs['messages'][-1].get('tool_call_id') for c in api.call_args_list] == [None, 'a', 'b']
    assert '1240' in api.call_args_list[1].kwargs['messages'][-1]['content']
    assert '928' in api.call_args_list[2].kwargs['messages'][-1]['content']


def test_no_tool():
    assert invoke(stop, q='你好')[0] is None


@pytest.mark.parametrize('steps', [(stop,), (calc,), (lookup, stop), (lookup, lookup),
    (lookup, calc, lookup), (response('unknown'),), (response('lookup_release', '[]'),),
    (response('lookup_release', '{'),), (response('lookup_release', '{"value":10}'),),
    (lookup, response('calculate','{"operation":"growth"}','b')),
    (lookup, response('calculate','{"operation":"subtract"}','a'))])
def test_fail_closed(steps):
    with capture() as trace, pytest.raises(ValueError):
        invoke(*steps)
    assert not trace


def test_missing_source():
    with pytest.raises(ValueError):
        invoke(lookup, q='台積電 2025Q3 營收扣掉毛利是多少？')
