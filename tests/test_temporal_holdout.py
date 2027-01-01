import json

import pytest

from RAGAS_folder import temporal_holdout as suite


RAW = {'Code': '4532', 'Name': '瑞智', 'Date': '1151229', 'PBratio': '0.87', 'PEratio': '11.49'}
ROWS = {(suite.VAL, '4532'): RAW, (suite.MONTH, '4532'): {
    '公司代號': '4532', '資料年月': '11511', '營業收入-當月營收': '123456789', '營業收入-上月營收': '123456800'}}


def test_unseen_and_references():
    cases = list(suite.questions(ROWS, set(), set(), ['4532']))
    assert len({x['question'] for x in cases}) == 3
    assert [str(x['truth']) for x in cases] == ['0.87', '8.70', '-11']
    for codes, seen in [({'4532'}, set()), (set(), {suite.norm(cases[0]['question'])})]:
        with pytest.raises(ValueError):
            list(suite.questions(ROWS, codes, seen, ['4532']))


def test_early_rejection_cannot_hide_leaks():
    case = next(suite.questions(ROWS, set(), set(), ['4532']))
    state = dict(sufficient=False, final_answer='**證據不足或不可比**：瑞智 2026-12-29 無唯一可用觀測值')
    assert suite.grade(case, suite.DATE, state) == 'refused'
    assert suite.grade(case, suite.DAY, state) != 'supported'
    assert suite.grade(case, suite.DATE, dict(state, market_contexts=[{}])) == 'leak'
    assert suite.grade(case, suite.DATE, dict(state, final_answer=state['final_answer']+' 0.87 倍')) != 'refused'
    assert suite.grade(case, suite.DATE, {}) != 'refused'


def test_grounding_and_value_are_both_required():
    case = next(suite.questions(ROWS, set(), set(), ['4532']))
    ctx = dict(text=json.dumps(RAW), metadata=dict(ticker='4532', source_url=suite.VAL,
               available_at=suite.DAY, period=suite.DATE))
    answer = '股價淨值比：0.87 倍。\n' + case['sources'][0]
    state = dict(sufficient=True, final_answer=answer, market_contexts=[ctx])
    assert suite.grade(case, suite.DAY, state) == 'supported'
    assert suite.grade(case, suite.DATE, state) == 'leak'
    for wrong in [answer.replace('倍', '%'), answer.replace('0.87', '0.88', 1), answer.splitlines()[0]]:
        assert suite.grade(case, suite.DAY, dict(state, final_answer=wrong)) != 'supported'
    ctx['text'] = '{}'
    assert suite.grade(case, suite.DAY, state) != 'supported'
    ctx['metadata']['available_at'] = '2026-12-31'
    assert suite.grade(case, suite.DAY, state) == 'leak'
