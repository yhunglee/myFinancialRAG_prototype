"""逐字稿邊界、歷史可見性及本機官方文件回歸。"""
import json
from pathlib import Path

import pytest

import call_research as calls


@pytest.fixture(autouse=True)
def no_cutoff(monkeypatch):
    monkeypatch.delenv('RAG_AS_OF', raising=False)


def test_turns_do_not_assume_answer_is_management():
    turns = calls.parse_transcript([
        'PREPARED REMARKS\nJessie Wang, IR Deputy Director\nIntro.\n'
        'David Ku, Chief Financial Officer\nAI is',
        '2\ngrowing.\n[Q&A]\nQ -Brett Simpson, Arete\nWhat about AI?\n'
        'A – Dr. Rick Tsai, CEO\nWe see demand.\nA – Felix Pan, KGI\nMy forecast.'])
    assert [t.role for t in turns] == ['host', 'management', 'analyst', 'management', 'analyst']
    assert turns[1].text == 'AI is growing.'
    assert turns[1].section == 'prepared' and turns[3].section == 'qa'


def test_streetevents_roster_host_footer_and_operator():
    turns = calls.parse_transcript([
        'CORPORATE PARTICIPANTS\nC.C. Wei - Taiwan Semiconductor Manufacturing Co Ltd - CEO\n'
        'PRESENTATION\nWendell Huang - Taiwan Semiconductor Manufacturing Co Ltd - VP & CFO\n'
        'Results.\n2\nREFINITIV STREETEVENTS | www.refinitiv.com\nFooter.',
        'QUESTIONS AND ANSWERS\nSunny Lin - UBS - Analyst\nMy estimate.\n'
        'Jeff Su - Taiwan Semiconductor Manufacturing Co Ltd - Director of IR\nShe asks.\n'
        'C.C. Wei - Taiwan Semiconductor Manufacturing Co Ltd - Chairman & Chief Executive Officer\n'
        'My answer.\nOperator\nNext.\nDISCLAIMER\nLegal.'])
    assert [t.text for t in turns if t.role == 'management'] == ['Results.', 'My answer.']
    assert turns[1].role == 'analyst'


@pytest.fixture
def sample(monkeypatch):
    rows = [dict(ticker='2454', period='2024Q4', kind='transcript', published='2025-02-07',
                 url='https://www.mediatek.com/call.pdf', path='call.pdf'),
            dict(ticker='2454', period='2025Q1', kind='earnings', published='2025-04-30',
                 url='https://www.mediatek.com/release.pdf', path='release.pdf')]
    docs = {'call.pdf': ['MediaTek 4Q24 Earnings Call\nPREPARED REMARKS\nDr. Rick Tsai, Chief Executive Officer\n'
                         'Paid demand. We expect our first quarter revenue to be in the range of '
                         'NT$140.8 billion dollars to NT$151.8 billion dollars.\n[Q&A]\n'
                         'Q – Sunny Lin, UBS\nAI estimate?\nA - David Ku, CFO\nAI orders.'],
            'release.pdf': ['MediaTek Inc. Reports 1Q25 April 30, 2025 1Q25 consolidated revenue of NT$153,312 million']}
    monkeypatch.setattr(calls, '_catalog', lambda: rows)
    monkeypatch.setattr(calls, '_pages', lambda row: docs[row['path']])
    return rows, docs


def test_literal_search_and_cross_year(sample):
    lines, gaps = calls.search_calls('2454.TW', ['2025Q1', '2024Q4', '2024Q4'], 'ai')
    assert len(lines) == len(gaps) == 1 and '2025Q1' in gaps[0]
    assert 'David Ku' in lines[0] and 'Q&A' in lines[0] and 'AI orders' in lines[0]
    assert 'estimate' not in lines[0] and 'p.1' in lines[0] and 'call.pdf' in lines[0]
    for keyword in ('estimate', '.*', '', 'x' * 81):
        assert not calls.search_calls('2454', ['2024Q4'], keyword)[0]


@pytest.mark.parametrize('stamp', [None, '', '2025-02-08', 'bad'])
def test_historical_visibility_fail_closed(monkeypatch, sample, stamp):
    sample[0][0]['published'] = stamp
    monkeypatch.setenv('RAG_AS_OF', '2025-02-07')
    assert not calls.search_calls('2454', ['2024Q4'], 'AI', '2026-01-01')[0]


def test_future_actual_not_visible(sample):
    lines, gaps = calls.compare_guidance('2454', ['2024Q4'], '2025-02-07')
    assert lines and gaps and '153.312' not in str(lines) and 'release.pdf' not in str(lines)
    lines, _ = calls.search_calls('2454', ['2024Q4'], '財測', '2025-04-30')
    assert '153.312' in str(lines) and '高於' in str(lines) and 'release.pdf' in str(lines)


@pytest.mark.parametrize('bad', ['2Q25', 'US$153,312', 'NT$153,312 billion',
                                 'NT$153,312 million 1Q25 consolidated revenue of NT$150,000'])
def test_wrong_or_ambiguous_actual(sample, bad):
    doc = sample[1]['release.pdf']
    doc[0] = doc[0].replace('1Q25', bad) if bad == '2Q25' else doc[0].replace('NT$153,312', bad)
    lines, gaps = calls.compare_guidance('2454', ['2024Q4'])
    assert gaps and '高於' not in str(lines) and '區間內' not in str(lines)


def test_wrong_target_and_analyst_forecast(sample):
    doc = sample[1]['call.pdf']
    doc[0] = doc[0].replace('first quarter', 'second quarter') + '\nQ - Analyst\n' + doc[0].split('Paid demand. ')[1]
    assert not calls.compare_guidance('2454', ['2024Q4'])[0]
