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

@pytest.mark.parametrize('answer', ['美元營收超出指引範圍', '營收超出預期範圍', '營收超過了財測上緣', 'Revenue exceeded guidance'])
def test_guidance_ceiling_is_not_a_beat(answer):
    from focused_evidence import check_scope
    text = 'Revenue came in at the high end of our guidance, thanks to better-than-expected orders.'
    with pytest.raises(ValueError, match='上緣'):
        check_scope('營收為何達財測上緣？', answer, text)
    check_scope('營收為何達財測上緣？', '訂單超出預期，營收達財測上緣。', text)
    check_scope('營收為何超過財測？', answer, 'Revenue exceeded our guidance thanks to orders.')


def test_reselection_matches_subject_and_causal_phrase():
    from evidence_selection import _options, _validate
    text = 'Revenue grew thanks to servers. Mobile growth was attributed by strong 4G and 5G demand.'
    question = '手機業務季增靠哪些世代的需求？'
    prompt, options = _options(question, [(text, dict(META, kind='transcript'))],
                               lambda t, m: [('Amy Chen, CFO', t, t)])
    assert 'servers' not in prompt
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='來自 4G 和 5G 需求')
    assert _validate(question, claim, options[1][0]) == claim.answer
    with pytest.raises(ValueError):
        _validate(question, claim, '4G and 5G demand remained strong.')

def test_forecast_flag_requires_three_explicit_signals():
    from evidence_selection import _validate
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='預計因需求強勁而成長')
    text = 'We expect growth due to strong demand.'
    assert _validate('預期營收為何成長？', claim, text) == claim.answer
    for q, quote in [('營收為何成長？', text), ('預期營收為何成長？', 'Sales grew due to demand.')]:
        with pytest.raises(ValueError):
            _validate(q, claim, quote)
    with pytest.raises(ValueError):
        _validate('預期營收為何成長？', claim.model_copy(update={'answer': '需求強勁使營收成長'}), text)


def test_product_share_is_not_investment_income():
    from evidence_selection import _validate
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='受惠於股權收益')
    assert '市占提升' in _validate('營收為何成長？', claim, 'Growth was driven by product adoption and share gains.')
    alternate = claim.model_copy(update={'answer': '強大的AI採用和股權增長'})
    assert '市占提升' in _validate('營收為何成長？', alternate, 'Growth was driven by AI adoptions and share gains.')
    assert '股權收益' in _validate('投資收益為何成長？', claim, 'Profit was driven by share gains.')


def test_forecast_reason_fragment_is_not_a_realized_result():
    from evidence_selection import _validate
    q = '預期銷售成長的原因？'
    text = 'Sales growth is expected to accelerate, driven by demand.'
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='由於強勁的需求')
    assert '展望' in _validate(q, claim, text)
    with pytest.raises(ValueError):
        _validate(q, claim.model_copy(update={'answer': '由於訂單已實現'}), text)
    with pytest.raises(ValueError):
        _validate('營收成長原因？', claim, text)


def test_demand_comparison_does_not_mask_outlook():
    from evidence_selection import _forecast_flags
    text = 'Sales reflected better-than-expected demand'
    assert _forecast_flags(text, '需求增加') == (False, False)
    assert _forecast_flags(text + ' but we expect a decline.', '需求增加') == (True, False)


def test_division_label_requires_matching_subject():
    from evidence_selection import _validate
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='Mobile Phone')
    text = 'Mobile Phone was the business most affected by demand.'
    assert _validate('哪個業務受衝擊？', claim, text) == '手機業務'
    with pytest.raises(ValueError):
        _validate('哪個業務受衝擊？', claim, 'Power IC was the business most affected by Mobile Phone demand.')


def test_currency_bound_guidance_correction_preserves_driver():
    from evidence_selection import _validate
    text = 'Revenue in US dollars came in at the high end of our guidance thanks to better-than-expected orders.'
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='美元收入超出預期範圍，因訂單超出預期。')
    assert _validate('美元營收為何達財測上緣？', claim, text) == '美元收入達財測上緣，因訂單超出預期。'


def test_existing_capability_does_not_inherit_projection():
    from evidence_selection import _validate
    text = "Our platform, combined with Acme's capability in hardware and software, will accelerate growth."
    claim = Selection(sentence_id=1, relation='fact', forecast=False, answer='Acme的硬體與軟體能力')
    assert _validate('Acme 具備哪些能力？', claim, text) == claim.answer
    with pytest.raises(ValueError):
        _validate('Acme 具備哪些能力？', claim.model_copy(update={'answer': 'Acme的硬體與圖形能力'}), text)


def test_growth_rate_is_not_a_causal_question():
    from evidence_selection import _validate
    claim = Selection(sentence_id=1, relation='cause', forecast=False, answer='預計年增率為30%')
    text = 'We expect an annual growth rate of 30%.'
    assert _validate('年增率有何預期？', claim, text) == claim.answer
    with pytest.raises(ValueError):
        _validate('年增率有何預期？', claim.model_copy(update={'answer': '受惠於市占提升，預計年增率為30%'}), text)


def test_transcript_reserve_keeps_original_rank_and_scope():
    from focused_evidence import retrieve
    view = Mock()
    meta = dict(META, kind='transcript', revision=1, chunk_index=0)
    first, second = 'Revenue grew due to higher sales.', 'Amy Chen, CFO\nGlobal share gains drove revenue growth.'
    page = dict(meta, page=2)
    view.get.return_value = dict(ids=['a','b','c'], documents=[first,second,second],
                                 metadatas=[meta,page,dict(page, page=3, kind='release')])
    view.query.return_value = dict(documents=[[first]], metadatas=[[meta]])
    reserve = []
    pairs = retrieve(view, {'ticker': '2330'}, [1], question='全球市占提升？', reserve=reserve)
    assert pairs == [(first, meta)] and reserve == [(second, page)]
    client = Mock()
    client.chat.completions.parse.side_effect = [reply(Claim(answer='市占提升', passage=1, quote=second)),
        reply(Selection(sentence_id=1, relation='cause', forecast=False, answer='市占提升'))]
    with capture() as trace:
        assert second.splitlines()[1] in respond('全球市占提升？', pairs, client, 'local', reserve=reserve)
    assert trace['operands'][0]['passage'] == 2
    assert view.query.call_count == 1
