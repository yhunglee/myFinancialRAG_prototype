import json
from unittest.mock import Mock

import pytest
from openai import APITimeoutError
from analyst_reasoning import propose, review


A = {"original_text": "Revenue was supported by demand.", "chunk_index": 3}
B = {"original_text": "Gross margin improved due to cost savings.", "chunk_index": 7}
CLAIMS = {"revenue_drivers": {"quotes": [A]}, "margin_drivers": {"quotes": [B]}}
TEXT = "需求支撐營收，成本節省則有助於毛利率改善。"
YES = '{"revenue":true,"margin":true,"no_extra_claims":true}'


def test_review_uses_original_sources_not_generation_history():
    ask = Mock(side_effect=[json.dumps({"text": TEXT}), YES])
    draft = propose(CLAIMS, ask)
    assert review(CLAIMS, draft, ask) == TEXT
    assert ask.call_count == 2
    assert ask.call_args_list[0].args[0] != ask.call_args.args[0]
    assert json.loads(ask.call_args.args[1]) == {"text": TEXT, "revenue": A["original_text"], "margin": B["original_text"]}


@pytest.mark.parametrize("response", ["invalid", "null", '{"text": 1}', '{}', '{"text":"營收增加20%"}',
                                      '{"text":"建議買進"}', '{"text":"[連結](url)"}'])
def test_bad_draft(response):
    assert not propose(CLAIMS, Mock(return_value=response))


@pytest.mark.parametrize("response", ["invalid", "null", "{}", YES.replace("true", "false", 1),
                                      YES.replace("true", '"true"'), YES.replace("true", "1")])
def test_reject_uncertain_verdict(response):
    assert not review(CLAIMS, TEXT, Mock(return_value=response))


def test_missing_or_duplicate_evidence():
    ask = Mock()
    for claims in [{}, {**CLAIMS, "margin_drivers": {"quotes": [A]}}]:
        assert not propose(claims, ask)
        assert not review(claims, TEXT, ask)
    assert not review(CLAIMS, "", ask)
    ask.assert_not_called()


def test_timeout_preserves_extract_only_path():
    ask = Mock(side_effect=APITimeoutError(request=Mock()))
    assert not propose(CLAIMS, ask)
    assert not review(CLAIMS, TEXT, ask)


def test_crossed_drivers_never_reach_self_review():
    ask = Mock(return_value=YES)
    assert not review(CLAIMS, "營收受成本節省支撐；毛利率受需求影響。", ask)
    assert not review(CLAIMS, "營收受需求與匯率支撐；毛利率受成本影響。", ask)
    ask.assert_not_called()


def test_pdf_spacing_preserves_valid_factors():
    quote = {**B, "original_text": "Gross margin improved due to favorable foreign  exchange  rate."}
    text = "營收受需求支撐；毛利率受有利匯率影響。"
    assert review({**CLAIMS, "margin_drivers": {"quotes": [quote]}}, text, Mock(return_value=YES)) == text
