from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from evidence_selection import respond

MD = dict(ticker='1234', year=2025, quarter='Q2', page=7, source='https://example.org', kind='release')
CALL = dict(MD, kind='transcript')
CAUSE = 'Revenue rose 3.2% because of  higher\nshipments.'
HEADER = 'A – Dr. Jane Lee, CEO\n'


def mock_client(sentence_id=1, answer='出貨量增加帶動營收成長', relation='cause', forecast=False):
    client = Mock()

    def parse(response_format, **kwargs):
        claim = response_format(sentence_id=sentence_id, answer=answer, relation=relation, forecast=forecast)
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop', message=SimpleNamespace(parsed=claim))])

    client.chat.completions.parse.side_effect = parse
    return client


def test_exact_sentence_from_correct_page():
    client = mock_client(2)
    pairs = [('Expenses remained unchanged.', dict(MD, page=3)), (HEADER + CAUSE, CALL)]
    result = respond('營收為何成長？', pairs, client, 'B')
    assert result == f'出貨量增加帶動營收成長\n\n[1234 2025Q2 p.7](https://example.org)：「{CAUSE}」'
    parse = client.chat.completions.parse
    parse.assert_called_once()
    assert parse.call_args.kwargs['model'] == 'B'
    assert 'quote' not in parse.call_args.kwargs['response_format'].model_fields


@pytest.mark.parametrize('turn', ['', 'Q - Mary Lee, Citi\n', 'Analyst: ', 'Unknown Speaker\n',
                                  'A – Jane Lee\n', 'Operator\n', 'Q - Jane Lee, CEO\n'])
def test_do_not_inherit_speaker(turn):
    text = (HEADER + 'Thanks.\n' if turn else '') + turn + CAUSE
    with pytest.raises(ValueError):
        respond('管理層如何解釋？', [(text, CALL)], mock_client(), 'B')


@pytest.mark.parametrize('kwargs', [dict(sentence_id=0, relation='abstain', answer=''), dict(sentence_id=-1),
                                   dict(sentence_id=2), dict(answer='Revenue rose'), dict(answer='增長99%'),
                                   dict(answer='管理層表示營收成長'), dict(answer='原因：[2]'),
                                   dict(relation='effect'), dict(relation='fact')])
def test_reject_invalid_selection(kwargs):
    with pytest.raises(ValueError):
        respond('營收成長原因？', [(CAUSE, MD)], mock_client(**kwargs), 'A')


@pytest.mark.parametrize('answer', ['カスタムチップは顧客向け', '需要が増加', '需要ﾃｽﾄ'])
def test_kanji_is_not_proof_of_chinese(answer):
    with pytest.raises(ValueError, match='假名'):
        respond('原因？', [(CAUSE, MD)], mock_client(answer=answer), 'B')


def test_forecast_and_effect():
    pairs = [('Higher costs will reduce gross margin.', MD)]
    q = '成本上漲有何影響？'
    assert '預計' in respond(q, pairs, mock_client(1, '預計毛利率下降', 'effect', True), 'A')
    for forecast in (False, True):
        with pytest.raises(ValueError):
            respond(q, pairs, mock_client(1, '毛利率已下降', 'effect', forecast), 'A')
    with pytest.raises(ValueError):
        respond('毛利率下降原因？', [('Gross margin decreased sharply.', MD)], mock_client(), 'B')


def test_budget_and_refusal():
    client = mock_client()
    pairs = [(CAUSE + f' Additional information about operations in region {i}.', MD) for i in range(500)]
    respond('營收成長原因？', pairs, client, 'A')
    args = client.chat.completions.parse.call_args.kwargs
    assert sum(len(m['content'].encode()) for m in args['messages']) + args['max_tokens'] < 16384
    for choices in ([], [SimpleNamespace(finish_reason='length')],
                    [SimpleNamespace(finish_reason='stop', message=SimpleNamespace(parsed=None))]):
        client.chat.completions.parse.side_effect = None
        client.chat.completions.parse.return_value = SimpleNamespace(choices=choices)
        with pytest.raises(ValueError):
            respond('原因？', pairs[:1], client, 'A')

def test_real_call_turn_preserves_pdf_line_break():
    # 2454 2023Q1 法說會，擷取自索引原文；不依賴本機資料庫。
    quote = ("I think like CEO Rick's opening remark talked about we do see some segments have a intensified price "
             "\ncompetition.")
    text = 'A – David Ku, CFO\n' + quote + '\nQ - Analyst, Broker\n' + CAUSE
    client = mock_client(1, '部分市場的價格競爭加劇', 'fact')
    result = respond('如何描述價格競爭？', [(text, dict(CALL, ticker='2454', year=2023, quarter='Q1'))], client, 'A')
    assert f'「{quote}」' in result
    assert 'higher' not in client.chat.completions.parse.call_args.kwargs['messages'][1]['content']


def test_real_release_does_not_join_noncontiguous_sentences():
    # 2454 2023Q4 新聞稿
    quote = ('The quarter-over-quarter and year-over-year increases in gross margins were mainly '
             '\ndue to favorable product mix.')
    text = 'Gross margin for the quarter was 48.3%. ' + quote
    client = mock_client(2, '毛利率受惠於有利的產品組合')
    result = respond('毛利率成長原因？', [(text, dict(MD, ticker='2454', year=2023, quarter='Q4'))], client, 'A')
    assert f'「{quote}」' in result and '48.3%' not in result


def test_release_keeps_named_attribution_only():
    from evidence_selection import _options
    quote = '“Revenue rose because of higher shipments.” said Jane Lee, Chief Financial Officer.'
    assert _options('原因？', [(quote + ' Demand remained strong.', MD)])[1][1][0] == quote


def test_verified_prepared_turn_stops_at_questions():
    from evidence_selection import prepared_pages, _options
    pages = ['PREPARED REMARKS\n' + HEADER + 'Welcome.', '2\n' + CAUSE +
             '\nQ – Analyst, Broker\nAnalyst assumes record growth.\n[Q&A]\nAnother unverified statement.']
    blocks = prepared_pages(pages)
    assert blocks[2] == [(HEADER.strip(), CAUSE)]
    assert prepared_pages(pages[:1]) == {}
    assert not _options('原因？', [(CAUSE, CALL)])[1]
    assert not _options('原因？', [(HEADER + 'Thanks.\n[Q&A]\n' + CAUSE, CALL)])[1]


def test_prepared_topic_does_not_end_turn_or_expose_new_speaker():
    from evidence_selection import prepared_pages, _options
    quote = 'For TV, demand improved because of new customers.'
    outside = 'Unretrieved revenue grew 99%.'
    blocks = prepared_pages(['PREPARED REMARKS\n' + HEADER + quote + ' ' + outside +
                             '\nMary Lee, Citi\nAnalyst expects growth.\n[Q&A]'])
    prompt, choices = _options('原因？', [(quote, CALL)], lambda text, md: [(who, block, text) for who, block in blocks[1]])
    assert choices == {1: (quote, CALL)}
    assert outside not in prompt and 'Analyst' not in str(blocks)


def test_selection_requires_verified_intersection():
    from evidence_selection import _options
    assert not _options('原因？', [(CAUSE, CALL)], lambda t, md: [('CEO', CAUSE, 'other')])[1]
    second = 'Operating income increased materially.'
    prompt, options = _options('原因？', [(HEADER + CAUSE + ' ' + second, CALL)])
    assert len(options) == 2 and prompt.count(HEADER.strip()) == 1


def test_resolver_rejects_modified_pdf_and_wrong_revision(tmp_path):
    import sqlite3
    from RAGAS_folder.replay_selection import prepared_resolver
    with sqlite3.connect(tmp_path / 'filings.sqlite3') as db:
        db.execute('CREATE TABLE filings(id, ticker, period, url, kind, digest)')
        db.execute("INSERT INTO filings VALUES ('rev', '2454', '2025Q2', 'source', 'transcript', 'mismatch')")
    db.close()
    (tmp_path / 'raw').mkdir()
    (tmp_path / 'raw/2454_2025Q2_transcript.pdf').write_bytes(b'changed')
    resolve = prepared_resolver(tmp_path)
    md = dict(CALL, revision='rev', ticker='2454', source='source')
    assert not resolve(CAUSE, md)
    assert not resolve(CAUSE, dict(md, revision='other'))


@pytest.mark.parametrize('sentence', [
    'Sales exceeded our guidance due to stronger orders.',
    'Sales came in at the high end of guidance thanks to better-than-expected orders.',
    'Sales were at the high-end of our guidance range, driven by higher orders.',
    'Sales were supported by strong orders.',
])
def test_historical_sales_drivers(sentence):
    answer = '訂單強勁帶動銷售'
    assert respond('銷售成長原因？', [(sentence, MD)], mock_client(answer=answer), 'B').startswith(answer)


@pytest.mark.parametrize('sentence', [
    'Sales will exceed guidance due to stronger orders.',
    'Sales exceeded guidance but we expect weaker orders due to inflation.',
    'Sales exceeded guidance, and guidance was raised due to orders.',
    'Sales exceeded guidance due to expected orders.',
    'Sales were not supported by orders.',
    'Orders and sales grew in the same period.',
])
def test_no_unqualified_inference(sentence):
    with pytest.raises(ValueError):
        respond('銷售成長原因？', [(sentence, MD)], mock_client(answer='訂單強勁帶動銷售'), 'B')


@pytest.mark.parametrize('sentence, answer', [
    ('Sales exceeded guidance due to orders.', '預期訂單將帶動營收'),
    ('Sales exceeded guidance, but demand will slow.', '銷售超標'),
    ('Sales exceeded guidance due to better-than-expected orders.', '預期銷售超出預期'),
    ('Sales exceeded guidance due to orders.', '明年銷售超出預期'),
    ('If sales exceeded guidance, we would add staff.', '銷售超過財測'),
])
def test_comparison_does_not_erase_other_forecasts(sentence, answer):
    with pytest.raises(ValueError, match='預測'):
        respond('銷售表現？', [(sentence, MD)], mock_client(answer=answer, relation='fact'), 'B')


def test_forecast_with_explicit_reason_stays_forecast():
    sentence = 'Given the long certification cycle, we anticipate delayed shipments.'
    answer = '因認證期長，預期出貨延後'
    assert respond('為何延後？', [(sentence, MD)], mock_client(answer=answer, forecast=True), 'B').startswith(answer)
    with pytest.raises(ValueError):
        respond('為何延後？', [(sentence, MD)], mock_client(answer='認證期長導致出貨延後'), 'B')


def test_comparative_expectation_is_not_a_projection():
    sentence = 'Sales exceeded guidance thanks to better-than-expected orders.'
    answer = '訂單超出預期帶動銷售'
    assert respond('銷售成長原因？', [(sentence, MD)], mock_client(answer=answer), 'B').startswith(answer)


def test_rejected_claim_is_available_for_local_audit():
    audit = {}
    with pytest.raises(ValueError, match='預測'):
        respond('銷售成長原因？', [('Sales will grow due to orders.', MD)], mock_client(), 'B', audit=audit)
    assert audit['selection']['sentence_id'] == 1
    assert audit['selection']['forecast'] is False
    assert audit['quote'] == 'Sales will grow due to orders.'

@pytest.mark.parametrize('answer, valid', [
    ('營收約為20億美元', True), ('營收約為2億美元', False), ('營收約為20億台幣', False),
    ('營收約為20億美元，年增20%', False), ('營收約為負20億美元', False),
])
def test_billion_conversion_needs_currency_and_scale(answer, valid):
    pairs = [('Revenue rose to approximately US$2bn.', MD)]
    client = mock_client(answer=answer, relation='fact')
    if valid:
        assert respond('營收多少？', pairs, client, 'B').startswith(answer)
    else:
        with pytest.raises(ValueError, match='數字'):
            respond('營收多少？', pairs, client, 'B')

@pytest.mark.parametrize('rate, valid', [('超過12%', True), ('超過13%', False), ('12%', False)])
def test_amount_and_growth_are_separate(rate, valid):
    pairs = [('We expect US$5bn in revenue, up more than 12%.', MD)]
    answer = '預期營收50億美元，年增' + rate
    client = mock_client(answer=answer, relation='fact', forecast=True)
    if valid:
        assert respond('營收展望？', pairs, client, 'B').startswith(answer)
    else:
        with pytest.raises(ValueError, match='數字'):
            respond('營收展望？', pairs, client, 'B')
