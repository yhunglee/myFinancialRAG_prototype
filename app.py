from __future__ import annotations

"""
Chainlit 的主要檔案
"""
import asyncio
import os

import chainlit as cl
from chainlit.utils import utc_now
from chat_history import History, restore_turns

history = History()
os.environ["CHAINLIT_AUTH_SECRET"] = history.profile()["secret"]


@cl.data_layer
def data_layer():
  return history


@cl.password_auth_callback
async def login(username: str, password: str):
  if await asyncio.to_thread(history.authenticate, username, password):
    return cl.User(identifier="local")
  return None


@cl.on_chat_resume
async def resume(thread):
  cl.user_session.set("chat_history", restore_turns(thread))
  # 證據只從伺服器端讀取，避免把整份檢索文件暴露在 UI 的 metadata。
  last = next((s for s in reversed(thread["steps"])
               if s["type"] in ("user_message", "assistant_message")), None)
  evidence = []
  if last and last["type"] == "assistant_message":
    evidence = await history.evidence(thread["id"], last["id"])
  cl.user_session.set("previous_validated_evidence", evidence)


from agent_graph import build_agent_graph
from investment_report import attachment

agent_graph = build_agent_graph()

def create_initial_state(
    question: str,
    chat_history: list[dict],
    previous_validated_evidence: list,
  ) -> dict:
  return {
    "question": question,

    "standalone_question": "",

    "chat_history": chat_history,

    # intent_router
    "intent": "",
    "companies": [],
    "periods": [],
    "router_confidence": 0.0,

    # research_planner
    "research_plan": [],

    # 存放是否要重複使用先前的 evidence
    "reuse_evidence": False,
    "previous_validated_evidence": previous_validated_evidence,

    # rag_executor
    "current_task": 0,
    "evidence": [],

    "task_results": [],

    # evidence_checker
    "sufficient": False,
    "missing_information": [],
    "weak_evidence": [],
    "unsupported_answer": [],
    "failure_type": "none",
    "next_action": "proceed",

    # retry loop
    "regeneration_count": 0,
    "retrieval_count": 0,

    # calculator
    "calculation_required": False,
    "calculation_results": [],

    # report_writer
    "final_answer": "",
  }


from research_progress import Progress, ROUTES, describe

STEP_NAMES = {
  **ROUTES,
  "research_type_router": "辨識研究類型",
  "analyst_retrieve": "查找指定公司季報",
  "analyst_section": "分析財報項目",
  "verify_claims": "逐項核對引文與數字",
  "draft_insight": "對照營收與毛利率動因",
  "review_insight": "覆核模型解讀",
  "quarterly_research": "核對跨季研究資料",
  "analyst_report": "彙整分析報告",
  "contextualize_question": "Resolving Conversation Context",
  "intent_router": "Understanding Question",
  "research_planner": "Planning Research",
  "evidence_reuse_checker": "Checking Reusable Evidence",
  "evidence_checker": "Checking Evidence",
  "research_task_worker": "Researching Financial Evidence",
  "fan_in_gate": "Aggregating Research Results",
  "answer_regenerator": "Regenerating Answer",
  "calculator": "Calculating Result",
  "report_writer": "Writing Report",
  "failure_report_writer": "Writing Failure Report"   
}

def format_step_output(
  node_name: str,
  update: dict,
) -> str:
  """
  將 LangGraph raw state 轉換成一般使用者看的內容
  """

  # 步驟面板只顯示進度，不把整份季報存入歷史對話。
  if node_name in ROUTES:
    return describe(node_name, update)
  if node_name == "research_type_router":
    return update["research_type"] + "：" + "、".join(update["analysis_plan"])
  if node_name == "analyst_retrieve":
    return update["analysis_error"] or f"讀取 {len(update['analysis_sources'])} 個財報片段"
  if node_name == "analyst_section":
    key, claim = update["analysis_candidates"][0]
    return key + ("：找到候選證據" if claim else "：證據不足")
  if node_name == "verify_claims":
    return f"通過 {len(update['analysis_claims'])} 項核對"
  if node_name == "draft_insight":
    return "已產生待審解讀" if update["analysis_draft"] else "未取得合格解讀"
  if node_name == "review_insight":
    return "解讀通過覆核" if update["analysis_insight"] else "僅保留原報告"
  if node_name in ("quarterly_research", "analyst_report"):
    return update["final_answer"]

  if node_name == "research_task_worker":

    task_results = update.get(
      "task_results",
      [],
    )

    lines = []

    for task in task_results:

      lines.append(
        "\n".join(
          [
            f"Task: {task.get('task_id')}",
            f"Company: {task.get('company')}",
            f"Period: {task.get('period')}",
            f"Sufficient: {task.get('sufficient')}",
            f"Failure: {task.get('failure_type')}",
            f"Retry count: {task.get('retrieval_count')}",
          ]
        )
      )

    return "\n\n".join(lines)

  if node_name == "contextualize_question":
    return (
      f"Standalone question:\n"
      f"{update.get('standalone_question', '')}"
    )

  if node_name == "intent_router":
    return (
      f"Intent: {update.get('intent')}\n\n"
      f"Companies: {update.get('companies')}\n\n"
      f"Periods: {update.get('periods')}\n\n"
      f"Confidence: {update.get('router_confidence')}"
    )

  if node_name == "research_planner":
    research_plan = update.get(
      "research_plan",
      []
    )

    if not research_plan:
      return "No research tasks generated."

    lines = []

    for task in research_plan:
      lines.append(
        "\n".join([
          f"Task: {task.get('task_id')}",
          f"Company: {task.get('company')}",
          f"Period: {task.get('period')}",
          f"Topic: {task.get('topic')}",
          f"Query: {task.get('query')}"
        ])
      )

    return "\n\n".join(lines)

  if node_name == "evidence_reuse_checker":

    reuse_evidence = update.get(
      "reuse_evidence",
      False,
    )

    evidence = update.get(
      "evidence",
      []
    )

    return (
      f"Reuse evidence: {reuse_evidence}\n\n"
      f"Reusable evidence items: {len(evidence)}"
    )

  if node_name in {
    "rag_executor",
    "retrieve_again",
  }:
    evidence = update.get(
      "evidence",
      [],
    )

    lines = [
      f"Evidence items: {len(evidence)}"
    ]

    if node_name == "retrieve_again":
      lines.append(
        f"Retrieve count: "
        f"{update.get('retrieval_count', 0)}"
      )

    for item in evidence:
      sources = item.get(
        "sources",
        [],
      )

      lines.append(
        "\n".join([
          "",
          f"Task: {item.get('task_id')}",
          f"Company: {item.get('company')}",
          f"Period: {item.get('period')}",
          f"Query: {item.get('query')}",
          f"Retrieved sources: {len(sources)}",
          f"Answer: {item.get('answer')}",
        ])
      )

    return "\n".join(lines)

  if node_name == "fan_in_gate":

    return (
      f"All tasks sufficient: "
      f"{update.get('sufficient')}\n\n"
      f"Failure type: "
      f"{update.get('failure_type')}"
    )
  
  if node_name == "evidence_checker":
    return (
      f"Sufficient: {update.get('sufficient')}\n\n"
      f"Failure type: {update.get('failure_type')}\n\n"
      f"Next action: {update.get('next_action')}\n\n"
      f"Missing information: "
      f"{update.get('missing_information', [])}\n\n"
      f"Weak evidence: "
      f"{update.get('weak_evidence', [])}\n\n"
      f"Unsupported answer: "
      f"{update.get('unsupported_answer', [])}"
    )

  if node_name == "answer_regenerator":
    evidence = update.get(
      "evidence",
      []
    )

    return (
      f"Regeneration count: "
      f"{update.get('regeneration_count', 0)}\n\n"
      f"Updated evidence items: {len(evidence)}"
    )

  if node_name == 'calculator':
    calculation_required = update.get(
      "calculation_required",
      False,
    )

    calculation_results = update.get(
      "calculation_results",
      []
    )

    if not calculation_required:
      return "No calculation required."

    if not calculation_results:
      return "Calculation required, but no result was produced."

    lines = []

    for result in calculation_results:
      lines.append(
        "\n".join([
          f"Operation: {result.get('operation')}",
          f"Result: {result.get('result')}",
          f"Unit: {result.get('unit')}",
        ])
      )

    return "\n\n".join(lines)

  if node_name in {
    "report_writer",
    "failure_report_writer",
  }:
    return update.get(
      "final_answer",
      ""
    )

  return str(update)

@cl.on_chat_start
async def on_chat_start():
  cl.user_session.set("previous_validated_evidence", [])

  cl.user_session.set(
     "chat_history",
     [],
  )

  await cl.Message(
    content=(
      "Financial Agentic RAG 已啟動。\n\n"
      "你可以詢問財報資訊，例如:\n"
      "`比較台積電和聯發科 2025 年第四季營收`\n\n"
      "`分析台積電 2025Q4 的營運表現、成長原因及風險`"
    )
  ).send()

@cl.on_message
async def main(message: cl.Message):
  # 避免背景寫入尚未完成就開始長時間推論。
  await history.save_step(message.to_dict())

  chat_history = cl.user_session.get(
    "chat_history"
  ) or []

  previous_validated_evidence = cl.user_session.get(
    "previous_validated_evidence",
  ) or []


  initial_state = create_initial_state(
    question=message.content,
    chat_history=chat_history,
    previous_validated_evidence=previous_validated_evidence
  )

  final_state = dict(initial_state)

  parent_step = cl.Step(
    name="Agent Research Process",
    type="tool",
    default_open=False,
  )

  parent_step.output = "Running..."
  await parent_step.send()

  progress = Progress()
  async for mode, chunk in agent_graph.astream(
    initial_state,
    stream_mode=["updates", "values"]
  ):
    
    # 取得 reducer 合併後的 State
    if mode == "values":
      final_state = chunk
      continue

    if mode != "updates":
      continue

    # 每次 updates 可包含一個或多個 Node
    for node_name, update in chunk.items():

      if node_name not in STEP_NAMES:
        continue

      if not isinstance(update, dict):
        continue

      step = cl.Step(
        name=STEP_NAMES[node_name],
        type="tool",
        parent_id=parent_step.id,
        default_open=False,
      )

      progress.record()
      step.input = node_name

      step.output = format_step_output(
        node_name=node_name,
        update=update,
      )

      await step.send()

  parent_step.output = progress.finish(final_state)
  await parent_step.update()

  final_answer = final_state["final_answer"]

  verified = final_state.get("evidence", []) if final_state.get("sufficient") is True and final_answer else []
  export = attachment(final_state)
  elements = []
  if export:
    name, body = export
    elements.append(cl.File(name=name, content=body, mime="text/markdown", display="inline"))
  reply = cl.Message(content=final_answer, created_at=utc_now(), elements=elements)
  # 同一交易寫入答案與本輪證據，重新整理後即可續問。
  await history.save_step(reply.to_dict(), verified)
  reply.persisted = True
  await reply.send()

  chat_history.append({
    "role": "user",
    "content": message.content,
  })

  chat_history.append({
    "role": "assistant",
    "content": final_answer,
  })

  cl.user_session.set(
    "chat_history",
    chat_history
  )

  cl.user_session.set("previous_validated_evidence", verified)


@cl.on_stop
def on_stop():
    print("The user wants to stop the task!")