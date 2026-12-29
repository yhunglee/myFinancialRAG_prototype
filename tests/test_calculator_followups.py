"""用已驗證的固定證據測試追問路由，不依賴 LLM 或外部財報。"""
import asyncio
from decimal import Decimal
from unittest.mock import Mock

import pytest
import agent_node as nodes
from agent_graph import build_agent_graph


@pytest.mark.parametrize("question,topic_a,topic_b,base,value,op,expected", [
    ("那毛利率呢？", "營收", "毛利", "NT$200 million", "NT$80 million", "gross_margin", "40"),
    ("營益率呢？", "營收", "營業利益", "NT$200 million", "NT$20 million", "operating_margin", "10"),
    ("差幾個百分點？", "毛利率", "毛利率", "40%", "35.5%", "percentage_point_difference", "4.5"),
    ("那CAGR呢？", "營收", "營收", "NT$100 million", "NT$121 million", "cagr", "10"),
    ("那平均呢？", "營收", "營收", "NT$100 million", "NT$200 million", "average", "150"),
    ("那加總呢？", "營收", "營收", "NT$100 million", "NT$200 million", "sum", "300"),
    ("那台積電是聯發科的幾倍？", "營收", "營收", "NT$200 million", "NT$100 million", "ratio", "2"),
    ("聯發科占台積電多少？", "營收", "營收", "NT$200 million", "NT$100 million", "percentage_of_total", "50"),
])
def test_followup(monkeypatch,question,topic_a,topic_b,base,value,op,expected):
    monkeypatch.setattr(nodes.client.chat.completions, "parse", Mock(side_effect=AssertionError("不應重新檢索或推論")))
    single = op in {"gross_margin", "operating_margin", "cagr"}
    items = [dict(task_id="a", company="台積電", topic=topic_a, period="2023Q4" if op == "cagr" else "2025Q4", answer=base),
             dict(task_id="b", company="台積電" if single else "聯發科", topic=topic_b, period="2025Q4", answer=value)]
    result = asyncio.run(build_agent_graph().ainvoke({
        "question": question, "previous_validated_evidence": items[::-1],
        "chat_history": [{"role": "user", "content": "查詢兩筆財報數字"}],
    }))
    assert result["reuse_evidence"] and result["sufficient"]
    record, = result["calculation_results"]
    assert record["operation"] == op and record["result"] == Decimal(expected)
    assert "計算式" in result["final_answer"]
