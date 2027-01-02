from __future__ import annotations

from langgraph.graph import StateGraph, START, END

from agent_state import FinancialResearchState
from research_router import research_type_router
from quarterly_research import research, route, finish
from filing_views import Snapshot
import release_math
import market_math
import focused_evidence
import analyst_nodes
from agent_node import (
  contextualize_question,
  intent_router,
  research_planner,
  evidence_reuse_checker,
  rag_executor,
  evidence_checker,
  answer_regenerator,
  retrieve_again,
  calculator,
  report_writer,
  failure_report_writer,
)

from analyst_nodes import (
  analyst_retrieve, dispatch_sections, analyst_section, verify_claims, analyst_report,
  route_reasoning, draft_insight, review_insight,
)
from fanout_nodes import (
  dispatch_research_tasks,
  research_task_worker,
  fan_in_gate,
  route_after_fan_in,
)


MAX_REGENERATION_ATTEMPTS = 2
MAX_RETRIEVAL_ATTEMPTS = 2


def route_after_evidence_check(
    state: FinancialResearchState,
) -> str:
  """
  根據 evidence_checker 決定的 next_action，
  選擇下一個執行方向。

  answer regeneration 設定最大執行次數，
  防止 Graph 無限循環。
  """

  next_action = state["next_action"]

  if next_action == 'regenerate_answer':
    regeneration_count = state.get(
      "regeneration_count",
      0,
    )

    if regeneration_count >= MAX_REGENERATION_ATTEMPTS:
      return "stop"

  if next_action == 'retrieve_again':
    retrieval_count = state.get(
      "retrieval_count",
      0,
    )

    if retrieval_count >= MAX_RETRIEVAL_ATTEMPTS:
      return "stop"

  return next_action

def route_after_global_evidence_check(
  state: FinancialResearchState,
) -> str:
  """
  全域 Evidence Checker 完成後的路由。

  proceed:
    證據驗證通過。

  regenerate_answer:
    財務數值與證據不一致，
    使用現有 Evidence 重新產生答案。

  stop:
    無法修正，或達到重試上限。
  """

  next_action = state.get(
    "next_action",
    "stop",
  )

  if (
    state.get("sufficient", False)
    and next_action == "proceed"
  ):
    return "proceed"

  if next_action == "regenerate_answer":
    regeneration_count = state.get(
      "regeneration_count",
      0,
    )

    if regeneration_count >= MAX_REGENERATION_ATTEMPTS:
      return "stop"

    return "regenerate_answer"
  
  return "stop"

def build_agent_graph():
  graph = StateGraph(
    FinancialResearchState
  )

  graph.add_node("contextualize_question", contextualize_question)
  graph.add_node("intent_router", intent_router)
  graph.add_node("research_planner", research_planner)
  graph.add_node("evidence_reuse_checker", evidence_reuse_checker)
  graph.add_node("research_task_worker", research_task_worker)
  graph.add_node("fan_in_gate", fan_in_gate)

  graph.add_node("evidence_checker", evidence_checker)
  graph.add_node("answer_regenerator", answer_regenerator)
  graph.add_node("retrieve_again", retrieve_again)
  graph.add_node("calculator", calculator)
  graph.add_node("report_writer", report_writer)
  graph.add_node("failure_report_writer", failure_report_writer)

  # 定義執行流程
  async def quarterly_research(state):
    return await research(state, analyst_nodes.rag_service.collection)

  def select_source(state):
    if (not state.get('reuse_evidence') and not state.get('chat_history')
        and isinstance(getattr(analyst_nodes.rag_service, 'collection', None), Snapshot)):
      if focused_evidence.scope(state['question']):
        return 'focused_call'
      if release_math.premise(state['question']):
        return 'check_premise'
      if market_math.intent(state['question']):
        return 'market_math'
      if release_math.intent(state['question']):
        return 'release_math'
    return route(state)

  def calculate_release(state):
    try:
      import os
      question = state['question']
      view = analyst_nodes.rag_service.collection
      task = release_math.intent(question)
      if os.getenv('RAG_NATIVE_RELEASE') == '1' and task[0] == 'subtract':
        from agent_node import client, MODEL_NAME
        import native_release
        result = native_release.run(question, view, client, MODEL_NAME)
      else:
        result = release_math.answer(view, task)
    except ValueError as exc:
      return finish([], [str(exc)])
    return finish([result], [])

  def calculate_market(state):
    try:
      contexts = []
      result = market_math.answer(market_math.intent(state['question']), analyst_nodes.rag_service.collection.as_of, contexts=contexts)
    except ValueError as exc:
      return finish([], [str(exc)])
    return dict(finish([result], []), market_contexts=contexts)

  def check_premise(state):
    try:
      reason = release_math.explain(analyst_nodes.rag_service.collection, release_math.premise(state['question']))
    except ValueError as exc:
      reason = str(exc)
    return finish([], [reason])

  graph.add_node('check_premise', check_premise)
  graph.add_edge('check_premise', END)
  def focused_call(state):
    from agent_node import client, MODEL_NAME
    service = analyst_nodes.rag_service
    q = state['question']
    vec = service.embedding_model.encode([q], normalize_embeddings=True)[0].tolist()
    reserve = []
    pairs = focused_evidence.retrieve(service.collection, focused_evidence.scope(q), vec, question=q, reserve=reserve)
    try:
      result = finish([focused_evidence.respond(q, pairs, client, focused_evidence.analyst_model(MODEL_NAME), reserve=reserve)], [])
    except ValueError as exc:
      result = finish([], [str(exc)])
    return dict(result, focused_contexts=[dict(text=t,metadata=m) for t,m in pairs])

  graph.add_node('focused_call', focused_call)
  graph.add_edge('focused_call', END)
  graph.add_node('market_math', calculate_market)
  graph.add_edge('market_math', END)
  graph.add_node('release_math', calculate_release)
  graph.add_edge('release_math', END)
  graph.add_node("quarterly_research", quarterly_research)
  graph.add_edge("quarterly_research", END)
  graph.add_edge(START, "contextualize_question")
  # 已有完整的兩筆驗證資料時，簡短的計算追問不需要重新檢索。
  graph.add_conditional_edges(
    "contextualize_question",
    select_source,
    ["focused_call", "check_premise", "market_math", "release_math", "calculator", "intent_router", "quarterly_research"],
  )
  graph.add_node("research_type_router", research_type_router)
  graph.add_edge("intent_router", "research_type_router")
  graph.add_node("analyst_retrieve", analyst_retrieve)
  graph.add_node("analyst_section", analyst_section)
  graph.add_node("verify_claims", verify_claims)
  graph.add_node("analyst_report", analyst_report)
  graph.add_conditional_edges(
    "research_type_router",
    lambda state: "analyst_retrieve" if state["analysis_plan"] else "research_planner",
    ["analyst_retrieve", "research_planner"],
  )
  graph.add_conditional_edges("analyst_retrieve", dispatch_sections, ["analyst_section", "analyst_report"])
  graph.add_edge("analyst_section", "verify_claims")
  graph.add_node("draft_insight", draft_insight)
  graph.add_node("review_insight", review_insight)
  graph.add_conditional_edges("verify_claims", route_reasoning, ["draft_insight", "analyst_report"])
  graph.add_edge("draft_insight", "review_insight")
  graph.add_edge("review_insight", "analyst_report")
  graph.add_edge("analyst_report", END)
  graph.add_edge("research_planner", "evidence_reuse_checker")
  graph.add_edge("research_task_worker", "fan_in_gate")
  graph.add_conditional_edges(
    "fan_in_gate",
    route_after_fan_in,
    {
      "proceed": "evidence_checker",
      "stop": "failure_report_writer"
    }
  )

  # Evidence conditional routing
  graph.add_conditional_edges(
    "evidence_checker",
    route_after_global_evidence_check,
    {
      "proceed": "calculator",
      "regenerate_answer": "answer_regenerator",

      # regeneration 超過次數限制
      "stop": "failure_report_writer"
    }
  )

  graph.add_conditional_edges(
    "evidence_reuse_checker",
    dispatch_research_tasks,
  )

  """
  Answer 修正完成後，
  必須重新接受 Evidence checker 驗證
  """
  graph.add_edge("answer_regenerator", "evidence_checker")

  graph.add_edge("calculator", "report_writer")

  graph.add_edge("report_writer", END)

  graph.add_edge("failure_report_writer", END)

  return graph.compile()