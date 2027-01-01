"""維持單體部署，用匯入方向保護核心邊界，不強制大量搬檔。"""
import ast
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]


def imports(source):
    names=set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node,ast.Import):
            names.update(x.name.split('.')[0] for x in node.names)
        elif isinstance(node,ast.ImportFrom):
            names.add((node.module or '').split('.')[0])
            if node.level:
                names.update(x.name for x in node.names)
    return names


@pytest.mark.parametrize('module', ['financial_calculator','financial_facts','release_math',
                                    'filing_store','filing_views','financial_market','external_finance',
                                    'agent_graph','focused_evidence','app'])
def test_direct_imports(module):
    forbidden={'RAGAS_folder','gold_suite','run_gold_graph','finance_judge'}
    if module!='app':
        forbidden.update({'app','chainlit','chat_history'})
    if module not in ('agent_graph','app'):
        forbidden.update({'agent_graph','agent_node','analyst_nodes','langgraph'})
    if module in ('financial_calculator','financial_facts','release_math'):
        forbidden.update({'sqlite3','chromadb','openai','requests','filing_store','financial_market'})
    if module=='app':
        forbidden.update({'sqlite3','chromadb','openai','filing_store','financial_market'})
    assert not imports((ROOT/(module+'.py')).read_text(encoding='utf-8-sig')) & forbidden


def test_nested_imports():
    assert imports('def f():\n    import sqlite3 as db, openai\n    from RAGAS_folder.data import gold')=={'sqlite3','openai','RAGAS_folder'}
