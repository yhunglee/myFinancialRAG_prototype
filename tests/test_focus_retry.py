from types import SimpleNamespace as NS
from unittest.mock import Mock
import pytest
from finance_trace import capture
from focused_evidence import Claim, respond
from evidence_selection import Selection


def reply(obj):
    return NS(choices=[NS(finish_reason='stop', message=NS(parsed=obj))])


@pytest.mark.parametrize('q,text,answer', [
    ('美元營收達財測上緣的產品因素為何？', 'We expect fourth quarter revenue to grow.', '預期下季成長'),
    ('運算解決方案營收成長原因？', 'Total revenue rose thanks to smartphone demand.', '手機需求'),
    ('手機可服務市場如何成長？', 'Our phone business benefited from AI.', '人工智慧'),
    ('產品組合為何改善？', 'We improved our business model.', '商業模式'),
    ('預計下季營收如何？', 'Our portfolio has performed well.', '營收將成長'),
    ('哪些客戶補庫存？', 'Smartphone customers replenished inventory.', '1'),
])
def test_wrong_scope_never_committed(q, text, answer):
    client = Mock()
    client.chat.completions.parse.side_effect = [reply(Claim(answer=answer, passage=1, quote=text)),
        reply(Selection(sentence_id=0, relation='abstain', forecast=False, answer=''))]
    with capture() as trace, pytest.raises(ValueError):
        respond(q, [(text, META)], client, 'local')
    assert not trace


META = dict(ticker='2330', year=2025, quarter='Q1', page=1, source='url', kind='release')


def test_copy_error_reselects_once_with_original_rank():
    text = 'Revenue rose thanks to strong demand.'
    client = Mock()
    client.chat.completions.parse.side_effect = [reply(Claim(answer='需求強勁', passage=2, quote=text.replace('rose','grew'))),
        reply(Selection(sentence_id=1, relation='cause', forecast=False, answer='需求強勁'))]
    with capture() as trace:
        assert text in respond('營收成長原因？', [('short', META), (text, META)], client, 'local')
    assert trace['operands'][0]['passage'] == 2
    assert client.chat.completions.parse.call_count == 2


def test_abstention_not_overridden():
    client = Mock()
    client.chat.completions.parse.return_value = reply(Claim(answer='', passage=0, quote=''))
    with pytest.raises(ValueError):
        respond('營收成長原因？', [('Revenue increased substantially.', META)], client, 'local')
    assert client.chat.completions.parse.call_count == 1
