from __future__ import annotations
from typing import Literal
from pydantic import BaseModel
from openai import OpenAI
from decimal import Decimal, getcontext, localcontext

from agent_state import (
  FinancialResearchState,
  ResearchTaskState,
)

from myrag_module import FinancialRAGService
from entity_normalizer import StockEntityNormalizer
import re
import asyncio

FINANCIAL_NUMBER_PATTERN = r"\d+(?:,\d{3})*(?:\.\d+)?"

client = OpenAI(
  base_url="http://localhost:1234/v1",
  api_key="lm-studio"
)

MODEL_NAME = 'local_model'

rag_service = FinancialRAGService(
  db_path="./chroma_db",
  collection_name="financial_reports",
)

entity_normalizer = StockEntityNormalizer()

getcontext().prec = 6

MAX_CONCURRENT_RESEARCH_TASKS = 2
research_semaphore = asyncio.Semaphore(
  MAX_CONCURRENT_RESEARCH_TASKS,
)

"""
第一次 retry 使用 top_k = 8
第二次 retry 使用 top_k = 10
"""
INITIAL_TOP_K = 5
RETRY_TOP_K_STEP = 3
MAX_TOP_K = 12


class RouterResult(BaseModel):
  """
  自然語言問題, 轉成程式可以理解的決策
  """
  intent: Literal[
    "single_company",
    "peer_comparison",
    "industry_research",
    "general_financial_question"
  ]

  companies: list[str]
  periods: list[str]
  confidence: float

# 只有不帶新公司、期間或指標的短追問才可直接沿用前一輪證據。
SHORT_CALC = re.compile(
  r"(?:那|那麼|請問)?(?:這兩期|兩者|兩期)?(?:的)?(?:成長率|增長率|差額|相差|差)"
  r"(?:是|為)?(?:多少|呢)?[？?。]?"
)


def contextualize_question(
  state: FinancialResearchState,
) -> dict:
  question = state["question"]
  chat_history = state.get(
    "chat_history",
    []
  )

  """
  第一輪沒有對話歷史，
  不需要浪費一次 LLM
  """
  prior = state.get("previous_validated_evidence") or []
  if chat_history and len(prior) == 2 and SHORT_CALC.fullmatch(question.strip()):
    labels = [" ".join(str(e.get(k) or "") for k in ("company", "period", "topic")) for e in prior]
    return {"standalone_question": "、".join(labels) + "：" + question,
            "reuse_evidence": True, "evidence": prior, "sufficient": True}
  if not chat_history:
    return {
      "standalone_question": question
    }

  system_prompt = """
  You are a conversation contextualization component for 
  a financial research assistant.

  Your task is to rewrite the user's current question
  into a standalone question that can be understood without
  seeing the previous conversation.

  When the current question changes only part of the previous
  research request, preserve all unchanged constraints from
  the conversation history.

  Important research constraints include:
  - company
  - reporting period
  - financial metric or topic
  - comparison or calculation intent

  Only change a constraint when the current question explicitly
  change it.

  Example:
  Previous question:
  Compare TSMC and MediaTek revenue in 2025Q4.

  Current question:
  那只看聯發科呢?

  Standalone question:
  What was MediaTek's revenue in 2025Q4?

  Rules:

  1. Use the conversation history only to resolve context.
  2. Preserve the user's current intent.
  3. Resolve references such as:
     - 他們
     - 那家公司
     - 上一季
     - 前面提到的公司
     - the two companies
     - that company
     - previous quarter
  4. Do not answer the question.
  5. Do not add financial facts that are not present 
     in the conversation.
  6. Do not invent companies, periods, metrics or values.
  7. If the current question is already standalone,
     preserve its meaning without unnecessary changes.
  8. Return only the rewritten standalone question.
  """
  # TODO: 以後再移除 prompts 的 workaround 例子

  user_prompt = f"""
  Conversation history:
  {chat_history}

  Current question:
  {question}

  Rewrite the current question into a standalone question.  
  """

  completion = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt,
      },
      {
        "role": "user",
        "content": user_prompt,
      },
    ],
    response_format=ContextualizedQuestion,
    temperature=0,
  )

  result = completion.choices[0].message.parsed

  print(
    "[對話上下文] Standalone question:",
    result.standalone_question,
  ) # debug

  if result is None:
    raise ValueError(
      "contextualize_question failed to generate "
      "ContextualizedQuestion"
    )

  return {
    "standalone_question": result.standalone_question,
  }

def intent_router(state: FinancialResearchState) -> dict:
  """
  判斷使用者問題屬於哪一種金融研究意圖。
  
  Node Input:
    FinancialResearchState
    
  Node output:
    更新 intent / companies / periods / router_confidence
  """

  question = state["standalone_question"]

  

  system_prompt = """
  你是一個金融研究問題路由器。
  請判斷使用者問題屬於以下哪一種 intent:
  
  1. single_company
  單一公司財報、營收、獲利、展望等問題。
  
  2. peer_comparison
  比較兩家或多家公司。
  
  3. industry_research
  產業研究、上下游研究、供應鏈研究、產業公司群研究
  
  4. general_financial_question
  不針對特定公司的通用金融問題。
  
  companies:
  找出問題中涉及的公司股票代號。
  如果無法判斷股票代號，可以先保留使用者使用的公司名稱
  
  periods:
  找出問題中的年度或季度，例如:
  2025Q4
  2025
  2026Q1
  
  如果沒有期間則回傳空陣列。
  
  confidence:
  0 到 1 之間，表示你對 intent 判斷的信心。
  """
  response = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt,
      },
      {
        "role": "user",
        "content": question
      }
    ],
    response_format=RouterResult,
    temperature=0,
  )

  router_result = response.choices[0].message.parsed

  if router_result is None:
    raise ValueError("intent_router 無法取得 structured output")

  return {
    "intent": router_result.intent,
    "companies": router_result.companies,
    "periods": router_result.periods,
    "router_confidence": router_result.confidence,
  }

class ResearchTask(BaseModel):
  """
  小問題(工作項目)
  """
  company: str | None
  period: str | None
  topic: str
  query: str

class ResearchPlan(BaseModel):
  """
  複雜問題,拆成多個可以交給 RAG 執行的小問題
  """
  research_goal: str
  tasks: list[ResearchTask]

class Evidence(BaseModel):
  """
  單一 ResearchTask 執行後取得的研究證據。
  """
  task_id: str
  company: str | None
  period: str | None
  topic: str
  query: str
  answer: str

  retrieved_contexts: list[str] # 實際送進 LLM 的文字內容，後續做 RAGAS、faithfulness 或 evidence checking 很有用

  """
  向量資料庫檢索結果的原始 metadata，例如 ticker、year、quarter 等,
  backend / debug / evaluation 用
  """
  metadata: list[dict] 

  """
  # 從 metadata 整理後要給 UI 或最終回答顯示的引用來源，例如檔名、公司、季度、文件標題
  Chainlit / report_writer / citation UI 用
  """
  sources: list[dict] 

class EvidenceCheckResult(BaseModel):
  """
  LLM 對 Evidence 的語意檢查結果。

  注意:
  failure_type 與 next_action 不由 LLM 決定，
  而是由 evidence_checker() 使用 Python 規則決定。

  """
  sufficient: bool
  missing_topics: list[str]
  weak_evidence: list[str]

class RegeneratedAnswer(BaseModel):
  """
  根據既有 retrieved_contexts 重新產生的回答
  """
  answer: str

class ReportResult(BaseModel):
  """
  report_writer 產生的最終研究回答
  """
  final_answer: str

class CalculationPlan(BaseModel):
  calculation_required: bool
  operation: Literal["none", "difference"]
  evidence_ids: list[str]


def normalize_financial_value_to_million(
  value: float | Decimal,
  unit: str,
) -> Decimal:

  value_decimal = Decimal(str(value))
  normalized_unit = unit.strip().lower()

  if normalized_unit in {"million", "百萬"}:
    return value_decimal

  if normalized_unit == 'billion':
    return value_decimal * Decimal('1000')

  if normalized_unit == "億":
    return value_decimal * Decimal('100')

  raise ValueError(
    f"Unsupported financial unit: {unit}"
  )

AMOUNT = re.compile(
  rf"(?<![\d.,])({FINANCIAL_NUMBER_PATTERN})\s*(billions?|millions?|十億|億|百萬)(?![a-z])",
  re.I,
)
TWD = re.compile(r"NT\$|(?<![A-Za-z])(?:TWD|NTD)(?![A-Za-z])|[台臺]幣|New Taiwan dollars?", re.I)
USD = re.compile(r"US\$|(?<![A-Za-z])USD(?![A-Za-z])|美元|美金|U\.?S\.? dollars?", re.I)


def ground_operand(item: dict) -> dict | None:
  """每筆已驗證答案須有唯一金額與明確幣別；不猜測多值、負號或會計括號。"""
  text = item.get("answer") or ""
  matches = list(AMOUNT.finditer(text))
  currencies = [code for code, pattern in (("TWD", TWD), ("USD", USD)) if pattern.search(text)]
  if len(matches) != 1 or len(currencies) != 1:
    return None
  match = matches[0]
  prefix = USD.sub("", TWD.sub("", text[:match.start()])).rstrip()
  if prefix.endswith(("-", "−", "(", "（", "負", "~", "至", "–", "～")):
    return None
  number, raw_unit = match.groups()
  unit = raw_unit.lower().rstrip("s")
  if unit == "十億":
    unit = "billion"
  value = Decimal(number.replace(",", ""))
  return {
    "evidence_id": item["evidence_id"], "task_id": item.get("task_id"),
    "label": " ".join(str(item[k]) for k in ("company", "period", "topic") if item.get(k)) or item["evidence_id"],
    "source_text": match.group(), "currency": currencies[0],
    "value": value, "unit": unit,
    "normalized_value": normalize_financial_value_to_million(value, unit),
    "normalized_unit": "million",
  }


def growth_period(value: str) -> tuple[int, int] | None:
  match = re.fullmatch(r"(\d{4})年?(?:(?:Q|第)([1-4一二三四])季?)?", re.sub(r"\s", "", value or ""), re.I)
  if not match:
    return None
  quarter = (match[2] or "0").translate(str.maketrans("一二三四", "1234"))
  return int(match[1]), int(quarter)


def calculate_growth(evidence: dict, question: str) -> dict:
  """比較同一指標的兩期金額；基期由時間決定，不能依賴 fan-in 順序。"""
  def reject(reason):
    return {"calculation_required": True, "calculation_results": [],
            "calculation_error": f"無法計算成長率：{reason}。"}

  if len(evidence) != 2:
    return reject("請指定同一家公司、同一指標的兩期金額")
  items = list(evidence.values())
  for key, normalize in (("company", normalize_company_for_reuse), ("topic", normalize_topic_for_reuse)):
    values = [normalize(item.get(key)) for item in items]
    if not values[0] or values[0] != values[1]:
      return reject("需要相同公司及相同財務指標")
  periods = [growth_period(item.get("period")) for item in items]
  if not all(periods) or periods[0] == periods[1] or bool(periods[0][1]) != bool(periods[1][1]):
    return reject("請指定兩個不同季度或兩個不同年度")
  (start, base), (end, current) = sorted(zip(periods, items))
  if re.search(r"年增|同比|YoY", question, re.I) and (end[0]-start[0], end[1]-start[1]) != (1, 0):
    return reject("年增率需要前一年同期資料")
  if re.search(r"季增|環比|QoQ", question, re.I) and (not start[1] or (end[0]-start[0])*4+end[1]-start[1] != 1):
    return reject("季增率需要相鄰兩季資料")
  with localcontext() as ctx:
    ctx.prec = 50
    a, b = ground_operand(base), ground_operand(current)
    if not a or not b or a["currency"] != b["currency"]:
      return reject("兩期都需要明確、同幣別的單一金額")
    original = a["normalized_value"]
    if original <= 0:
      return reject("基期金額必須大於零")
    rate = (b["normalized_value"] - original) * 100 / original
    result = {"operation": "growth_rate", "operand_a": a, "operand_b": b,
              "result": rate, "unit": "%", "base_period": base["period"],
              "current_period": current["period"], "company": current["company"], "topic": current["topic"]}
    return {"calculation_required": True, "calculation_results": [result], "calculation_error": ""}


def calculator(
  state: FinancialResearchState,
) -> dict:
  """模型只選證據；金額與幣別一律由 Python 從答案取得。"""
  question = state["standalone_question"]
  evidence = {
    f"E{i}": {"evidence_id": f"E{i}", **{key: item.get(key) for key in
               ("task_id", "company", "period", "topic", "answer")}}
    for i, item in enumerate(state["evidence"], 1)
  }

  # 成長率是衍生數值，文件只需提供兩期原始金額。
  if re.search(r"成長率|增長率|年增率|季增率|growth rate", state.get("question") or question, re.I):
    return calculate_growth(evidence, question)

  system_prompt = """
  You are a calculation planner for a financial research system.

  Decide calculation_required from the user's question alone.
  If the user asks for a numerical gap (including "what is the
  difference in revenue"), set calculation_required=true and
  operation="difference". The gap need not appear in the evidence:
  the calculator will compute it. Select two distinct evidence_ids
  (e.g. ["E1", "E2"]) for the requested companies, periods and metric.
  If evidence is missing, select only available IDs. Never output values.

  Currently supported operation:
  - difference

  Use operation="difference" ONLY when the user explicitly asks
  for the numerical difference between two values.

  Requires difference:
  - 差多少
  - 相差多少
  - 差額是多少
  - difference between
  - how much higher
  - how much lower

  Does NOT require calculation:
  - 比較台積電和聯發科營收
  - 哪家營收比較高
  - 誰比較高
  - compare TSMC and MediaTek revenue
  - which company has higher revenue

  Rules:

  1. A comparison does not automatically require arithmetic.
  2. Use only the supplied validated evidence.
  3. Do not use outside knowledge or invent financial values.
  4. Only copy evidence_ids from the supplied keys, never task_id.
  5. Do not perform arithmetic.
  6. When no calculation is required, return calculation_required=false,
     operation="none", evidence_ids=[].
  """

  user_prompt = f"""
  User question:
  {question}

  Validated evidence:
  {evidence}

  Determine whether a supported calculation is required.
  """

  completion = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt,
      },
      {
        "role": "user",
        "content": user_prompt,
      }
    ],
    response_format=CalculationPlan,
    temperature=0,
  )

  plan = completion.choices[0].message.parsed

  if plan is None:
    raise ValueError(
      "calculator failed to generate CalculationPlan"
    )

  print(
    "[Calculator Plan]",
    plan.model_dump(),
  ) # debug

  output = {"calculation_required": plan.calculation_required,
            "calculation_results": [], "calculation_error": ""}
  if not plan.calculation_required:
    return output

  ids = plan.evidence_ids
  if (plan.operation != "difference" or len(ids) != 2 or ids[0] == ids[1]
      or any(key not in evidence for key in ids)):
    return output

  # 隔離專案全域的六位精度，避免換算後相減遺失小數。
  with localcontext() as ctx:
    ctx.prec = 50
    left, right = (ground_operand(evidence[key]) for key in ids)
    if not left or not right:
      output["calculation_error"] = "無法確認差額，請確認兩筆資料各有單一金額、單位與明確幣別。"
    elif left["currency"] != right["currency"]:
      output["calculation_error"] = "資料同時包含新台幣與美元，無法直接計算差額。請先統一幣別。"
    else:
      output["calculation_results"] = [{
        "operation": "difference", "operand_a": left, "operand_b": right,
        "result": abs(left["normalized_value"] - right["normalized_value"]),
        "currency": left["currency"], "unit": "million",
      }]
  return output

class ContextualizedQuestion(BaseModel):
  standalone_question: str

def research_planner(state):
  """
  根據 intent_router 的結果，
  將研究問題拆成可以交給 RAG executor 執行的 ResearchTask。
  """

  question = state["standalone_question"]
  intent = state["intent"]
  companies = state["companies"]
  periods = state["periods"]

  system_prompt = """
  You are a research planner for a financial-report RAG system.

  Your job is to convert a user's financial research question
  into small, independent retrieval tasks that can be
  executed by a RAG system.
  
  The "topic" field must be a short financial topic or metric,
  not an instruction or sentence.
  Examples:
  "營收"
  "毛利率"
  "營業利益"
  "EPS"
  "資本支出"

  Rules:

  1. Each task must represent ONE retrieval objective.
  2. Each task should normally contain only ONE company.
  3. Each task should normally contain only ONE reporting period.
  4. The query must be standalone and understandable without conversation history.
  5. Only create tasks that can be answered from company financial reports.
  6. Do not answer the user's question.
  7. Do not invent companies, reporting periods, or financial facts.
  8. Use only companies and periods supplied by the router when they are available.
  9. For company comparisons, retrieve evidence for each company separately.
  10. Do not create a separate comparison task. Comparison will be performed later by the report writer.
  11. Keep the plan as small as possible while still answering the research goal.
  12. For growth rates, retrieve the underlying monetary metric separately
      for the base and current periods. Do not look up the computed rate.
  """

  user_prompt = f"""
  Original question:
  {question}

  Router result:

  intent:
  {intent}

  companies:
  {companies}

  periods:
  {periods}

  Create the research plan.
  """

  completion = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt,
      },
      {
        "role": "user",
        "content": user_prompt,
      }
    ],
    response_format=ResearchPlan,
    temperature=0,
  )

  plan = completion.choices[0].message.parsed

  if plan is None:
    raise ValueError("research_planner failed to generate ResearchPlan")

  research_plan = []

  for index, task in enumerate(plan.tasks, start=1):

    """
    Notice: Structured Output 階段，暫時驗證 LLM 輸出
    等進到 LangGraph State 後再改成 Python dict
    """
    task_dict = task.model_dump()
    task_dict["task_id"] = f"task_{index}"
    research_plan.append(task_dict)

  return {
    "research_plan": research_plan,
    "current_task": 0,
  }

def evidence_reuse_checker(
  state: FinancialResearchState,
) -> dict:
  """
  判斷上一輪已驗證的 evidence
  是否組已支援目前這一輪的 research_plan。

  第一版策略:
  - 不使用 LLM
  - 比對 company / period
  - topic 暫時使用 query 關鍵字做簡單比對
  - 只有全部 research tasks 都找到對應 evidence 時才 reuse

  """

  research_plan = state.get(
    "research_plan",
    []
  )

  previous_evidence = state.get(
    "previous_validated_evidence",
    []
  )

  # 沒有上一輪 evidence ，直接走 retrieval
  if not previous_evidence:
    print(
      "[Evidence Reuse] MISS: "
      "no previous validated evidence"
    )

    return {
      "reuse_evidence": False,
    }

  # 沒有 research plan ，也不應直接 reuse
  if not research_plan:
    print(
      "[Evidence Reuse] MISS: "
      "no research plan"
    )
    return {
      "reuse_evidence": False,
    }

  reusable_evidence: list[dict] = []

  """
  每一個 task 都必須找到
  對應的 validated evidence
  """
  for task in research_plan:

    task_company = normalize_company_for_reuse(
      task.get("company")
    )

    task_period = (
      task.get("period") or ""
    ).strip().upper()

    task_topic = normalize_topic_for_reuse(
      task.get("topic")
    )

    matched_item = None

    print(
      "[Evidence Reuse] Task:",
      {
        "company": task_company,
        "period": task_period,
        "topic": task_topic,
      }
    ) # debug


    for item in previous_evidence:

      evidence_company = normalize_company_for_reuse(
        item.get("company")
      )
      evidence_period = (
        item.get("period") or ""
      ).strip().upper()

      evidence_topic = normalize_topic_for_reuse(
        item.get("topic")
      )

      print(
        "[Evidence Reuse] Candidate:",
        {
          "company": evidence_company,
          "period": evidence_period,
          "topic": evidence_topic,
        }
      ) # debug

      # company 必須一致
      if task_company != evidence_company:
        continue

      # period 必須一致
      if task_period != evidence_period:
        continue

      """
      MVP版:
      topic 必須能在上一輪 query 中找到
      """
      if task_topic != evidence_topic:
        continue

      matched_item = item
      break

    """
    只要有一個 task 找不到，
    就不能 reuse 整批 evidence
    """
    if matched_item is None:
      print(
        "[Evidence Reuse] MISS: ",
        {
          "company": task_company,
          "period": task_period,
          "topic": task_topic
        }
      )
      return {
        "reuse_evidence": False,
      }

    reusable_evidence.append(
      matched_item
    )

  """
  全部 ResearchTask 都命中
  """
  print(
    "[Evidence Reuse] HIT: ",
    len(reusable_evidence),
    " evidence items reused."
  )
  
  return {
    "reuse_evidence": True,
    "evidence": reusable_evidence
  }


def normalize_company_for_reuse(
  company: str | None,
) -> str | None:
  """
  將公司名稱、股票帶號、別名統一成 canonical ticker，
  供 evidence reuse matching 使用。
  
  例如: 
  台積電 / TSMC / 2330 -> 2330.TW
  聯發科 / MediaTek / 2454 -> 2454.TW
  """

  if not company:
    return None

  normalized = entity_normalizer.normalize(
    company
  )

  if normalized:
    return normalized["canonical_ticker"]

  """
  normalizer 找不到時，
  MVP 階段先退回簡單字串標準化
  """

  return company.strip().lower()

def normalize_topic_for_reuse(
  topic: str | None,
) -> str:
  """
  MVP 階段先做簡單字串標準化。
  後續可以再升級做金融術語 canonicalization
  """

  if not topic:
    return ""

  return topic.strip().lower()




def build_sources(metadata_list: list[dict]) -> list[dict]:
  return [
    {
      "ticker": metadata.get("ticker"),
      "market": metadata.get("market"),
      "year": metadata.get("year"),
      "quarter": metadata.get("quarter"),
      "chunk_index": metadata.get("chunk_index"),
    }
    for metadata in metadata_list
  ]

def get_retrieval_top_k(
  retrieval_count: int,
) -> int:
  return min(
    INITIAL_TOP_K + retrieval_count * RETRY_TOP_K_STEP,
    MAX_TOP_K,
  )

def comparative_revenue(task: dict):
  """當期文件未建索引時，只採用同公司後續報告明列的比較期營收。"""
  period = growth_period(task.get("period"))
  ticker = normalize_company_for_reuse(task.get("company"))
  if not period or not period[1] or not ticker or task.get("topic", "").lower() not in {"營收", "淨營收", "revenue", "net revenue"}:
    return None
  year, quarter = period
  label = f"{quarter}Q{year % 100:02d}"
  rows = rag_service.collection.get(
    where={"$and": [{"ticker": ticker.split(".")[0]}, {"year": {"$in": [year, year+1]}}]},
    where_document={"$contains": label}, include=["documents", "metadatas"],
  )
  # 僅接受同一句 Net revenue 的 from 金額及緊鄰的季度，不能拿主期金額代替。
  pattern = re.compile(
    rf"\bNet revenue was NT\$[\d,.]+ (?:billion|million)\b[^\n;]{{0,200}}?"
    rf"\bfrom (NT\${FINANCIAL_NUMBER_PATTERN} (?:billion|million)) in {label}\b", re.I,
  )
  found = {}
  for doc, meta in zip(rows["documents"], rows["metadatas"]):
    report = growth_period(f"{meta['year']}{meta['quarter']}")
    if not report or report <= period:
      continue
    for match in pattern.finditer(doc):
      if not re.search(r"[.!?]\s", match.group()):
        found[match[1]] = (match.group(), meta)
  if len(found) != 1:
    return None
  amount, (quote, meta) = found.popitem()
  return f"{task['company']} {task['period']} 營收為 {amount}。", quote, meta


async def execute_research_task(
  task: dict,
  top_k: int,
) -> dict: 
  """
  執行單一 ResearchTask，
  將同步 rag_task() 放到 worker therad，
  避免 block async event loop。
  """

  async with research_semaphore:

    print(
      "[Parallel Research] START:",
      task["task_id"],
    )

    (
      answer,
      retrieved_contexts,
      retrieved_metadata,
    ) = await asyncio.to_thread(
      rag_service.rag_task,
      task,
      top_k
    )

    context_list = [
      context
      for contexts in retrieved_contexts.values()
      for context in contexts
    ]

    metadata_list = [
      metadata
      for metadatas in retrieved_metadata.values()
      for metadata in metadatas
    ]

    if not context_list:
      comparison = await asyncio.to_thread(comparative_revenue, task)
      if comparison:
        answer, quote, meta = comparison
        context_list, metadata_list = [quote], [meta]

    sources = build_sources(
      metadata_list
    )

    task_evidence = Evidence(
      task_id=task["task_id"],
      company=task.get("company"),
      period=task.get("period"),
      topic=task.get("topic", ""),
      query=task.get("query"),
      answer=answer,
      retrieved_contexts=context_list,
      metadata=metadata_list,
      sources=sources,
    )

    print(
      "[Parallel Research] DONE:",
      task["task_id"],
    )

    return task_evidence.model_dump()

async def retrieve_task(
  state: ResearchTaskState,
) -> dict:
  """
  執行單一 ResearchTask 的 Retrieval
  
  這個 node 專門給 fan-out 後的單一 research branch 使用。

  retrieval_count 是這個 branch 自己的 retry count。
  """

  task = state['task']

  retrieval_count = state.get(
    "retrieval_count",
    0
  )

  top_k = get_retrieval_top_k(
    retrieval_count
  )

  print(
    "[Task Retrieval]",
    task['task_id'],
    f"attempt={retrieval_count + 1}",
    f"top_k={top_k}",
  )

  task_evidence = await execute_research_task(
    task=task,
    top_k=top_k,
  )

  return {
    "task_evidence": task_evidence,
  }


def has_financial_numeric_answer(
    answer: str,
) -> bool:
  """
  初步檢查答案是否包含財務數值。

  移除常見的年度、季度標記，避免把 2025Q4
  誤認為實際的財務數值。

  此函式只檢查數值是否存在，
  不負責判斷數值正確性。
  """

  cleaned = re.sub(
      r"\b(?:19|20)\d{2}\s*Q[1-4]\b",
      " ",
      answer,
      flags=re.IGNORECASE,
  )

  cleaned = re.sub(
      r"\b(?:19|20)\d{2}\b",
      " ",
      cleaned,
  )

  cleaned = re.sub(
      r"(?:19|20)\d{2}\s*年\s*第?[一二三四1234]\s*季",
      " ",
      cleaned,
  )

  numbers = re.findall(
      r"(?<!\w)(?:\d{1,3}(?:,\d{3})+|\d+\.\d+|\d+)(?!\w)",
      cleaned,
  )

  return bool(numbers)

def task_evidence_checker(
  state: ResearchTaskState,    
) -> dict:
  """
  檢查單一 ResearchTask 的 retrieval 結果。

  注意:
  這裡只判斷[這個 ResearchTask 自己]，
  不檢查整份 research_plan。
  """
  task = state['task']

  task_evidence = state.get(
    "task_evidence"
  )

  # 完全沒有 evidence
  if not task_evidence:
    return {
      "sufficient": False,
      "failure_type": "missing_evidence",
      "next_action": "retrieve_again",
    }

  retrieved_contexts = task_evidence.get(
    "retrieved_contexts",
    []
  )

  # 有 Evidence object, 但沒有實際 retrieved contexts
  if not retrieved_contexts:
    return {
      "sufficient": False,
      "failure_type": "missing_evidence",
      "next_action": "retrieve_again"
    }

  # ---------------------------------------
  # Deterministic Answer Completeness Check
  # ---------------------------------------
  numeric_topics = {
    "營收",
    "淨營收",
    "毛利率",
    "營業利益",
    "EPS",
    "每股盈餘",
    "資本支出",
  }

  topic = str(task.get("topic", "")).strip()

  answer = str(
    task_evidence.get("answer", "")
  ).strip()

  if topic in numeric_topics:

    if not has_financial_numeric_answer(answer):

      print(
        "[Task Evidence Check] REJECT:",
        f"task={task.get('task_id')}",
        "Numeric answer is missing.",
      )

      return {
        "sufficient": False,
        "failure_type": "weak_evidence",
        "next_action": "retrieve_again",
      }

  system_prompt = """
  You are an evidence checker for ONE research task
  in a financial-report RAG system.

  Your job is NOT to answer the user's question.

  Determine whether the supplied evidence is sufficient
  to support this single research task.

  Use ONLY the supplied task and evidence.

  Rules:

  1. Check only this research task.
  2. Do not evaluate other companies or tasks.
  3. Do not use outside knowledge.
  4. Do not invent financial facts.
  5. The evidence must contain retrieved contexts
     relevant to the requested:
     - company
     - period
     - financial topic
  6. The generated answer must be supported by
     the retrieved contexts.
  7. If the requried information is absent,
     report it as missing_topics.
  8. If information exists but is ambiguous,
     irrelevant, incomplete, or poorly supported,
     report it as weak_evidence.
  9. Set sufficient=true only when this single task
     has adequate evidence.
  10. Distinguish between retrieved source evidence
      and the generated answer.
  11. If the retrieved contexts contain the requested
      financial information, but the generated answer
      incorrectly states that the information is
      unavailable or undisclosed, set sufficient=false.
  12. In that case, classify the issue as weak_evidence,
      not missing_topics, because the requested
      information exists in the retrieved contexts.
  13. Do not set sufficient=true merely because
      the retrieved contexts contain relevant data.
      The generated answer must also correctly
      represent the requested financial information.
"""

  user_prompt = f"""
  Research task:
  {task}

  Retrieved evidence:
  {task_evidence}

  Determine whether the evidence is sufficient
  for this single research task.
  """

  completion = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt,
      },
      {
        "role": "user",
        "content": user_prompt,
      }
    ],
    response_format=EvidenceCheckResult,
    temperature=0,
  )

  check_result = completion.choices[0].message.parsed

  if check_result is None:
    raise ValueError(
      "task_evidence_checker failed"
      "to generate EvidenceCheckResult"
    )

  if check_result.sufficient:
    return {
      "sufficient": True,
      "failure_type": "none",
      "next_action": "proceed",
    }

  if check_result.missing_topics:
    failure_type = "missing_evidence"

  else:
    failure_type = "weak_evidence"

  return {
    "sufficient": False,
    "failure_type": failure_type,
    "next_action": "retrieve_again"
  }


def finalize_task_evidence(
  state: ResearchTaskState,
) -> dict:
  """
  單一 ResearchTask 已通過驗證後，
  將最終 evidence 輸出給 parent graph fan-in。
  
  """

  task_evidence = state["task_evidence"]

  return {
    "evidence": [
      task_evidence
    ]
  }

def prepare_task_retry(
  state: ResearchTaskState,
) -> dict:
  """
  增加目前 ResearchTask 自己的 retry counter。
  """

  retrieval_count = state.get(
    "retrieval_count",
    0,
  )

  next_count = retrieval_count + 1

  print(
    "[Task Retry]",
    f"{retrieval_count} -> {next_count}"
  ) # debug

  

  return {
    "retrieval_count": next_count,
  }
  

async def rag_executor(state: FinancialResearchState):
  """
  平行執行 research_planner 產生的 ResearchTask，
  並將每個任務的 RAG 結果整理成 Evidence。
  """

  top_k = get_retrieval_top_k(0)

  coroutines = [
    execute_research_task(
      task=task,
      top_k=top_k,
    )
    for task in state["research_plan"]
  ]

  evidence = await asyncio.gather(
    *coroutines
  )

  return {
    "evidence": evidence,
    "current_task": len(state["research_plan"])
  }

async def retrieve_again(state: FinancialResearchState) -> dict:
  """
  當 evidence_checker 判斷目前 Evidence
  缺失或品質不足時，重新執行 retrieval。

  第一版策略:
  - 不修改 research_plan
  - 不修改 query
  - 增加 top_k
  - 使用新的 retrieval 結果取代原 evidence
  """

  retrieval_count = state.get(
    "retrieval_count",
    0,
  )

  top_k = get_retrieval_top_k(retrieval_count)

  coroutines = [
    execute_research_task(
      task=task,
      top_k=top_k,
    )
    for task in state["research_plan"]
  ]

  evidence = await asyncio.gather(
    *coroutines
  )

  return {
    "evidence": evidence,
    "retrieval_count": retrieval_count + 1,
  }

def check_financial_unit_consistency(
  answer: str,
  retrieved_contexts: list[str],
) -> list[str]:
  """
  檢查 answer 與 retrieved contexts 中的財務數值單位是否明顯不一致

  第一版只處理:
  - billion
  - million
  - 億
  - 百萬

  統一轉換成 million 後比較。
  """
  issues = []

  context_text = "\n".join(retrieved_contexts)

  # -------------
  # 解析 answer
  # -------------

  answer_patterns = [
    # 例如: 1,046.09 億
    (
      rf"({FINANCIAL_NUMBER_PATTERN})\s*億",
      100.0, # 1 億 = 100 million
      "億",
    ),

    # 例如: 150, 188 百萬
    (
      rf"({FINANCIAL_NUMBER_PATTERN})\s*百萬",
      1.0,
      "百萬"
    ),

    # 例如: 1,046.09 billion
    (
      rf"({FINANCIAL_NUMBER_PATTERN})\s*billion",
      1000.0,
      "billion",
    ),

    #3 例如: 150,188 million
    (
      rf"({FINANCIAL_NUMBER_PATTERN})\s*million",
      1.0,
      "million",
    ),
  ]

  answer_values = []

  for pattern, multiplier, unit in answer_patterns:
    matches = re.findall(
      pattern,
      answer,
      flags=re.IGNORECASE,
    )

    for match in matches:

      cleaned_number = match.replace(",", "").strip()

      if not cleaned_number:
        continue

      value = float(cleaned_number)

      answer_values.append(
        {
          "raw_value": value,
          "unit": unit,
          "normalized": normalize_financial_value_to_million(
            value,
            unit
          ),
        }
      )


  # ----------------------------
  # 解析 retrieved contexts
  # ----------------------------

  context_values = []

  # 特別處理:
  # (In NT$ billions)
  # Net Revenue | 1,046.09

  if re.search(
    r"NT\$\s*billions?",
    context_text,
    flags=re.IGNORECASE,
  ):
    numbers = re.findall(
      FINANCIAL_NUMBER_PATTERN,
      context_text,
    )

    for number in numbers:
      cleaned_number = number.replace(",", "").strip()

      if not cleaned_number:
        continue

      value = float(cleaned_number)

      context_values.append(
        {
          "raw_value": value,
          "unit": "billion",
          "normalized": normalize_financial_value_to_million(
            value, 
            "billion"
          ),
        }
      )

  if re.search(
    r"millions?\s+of\s+New\s+Taiwan\s+dollars",
    context_text,
    flags=re.IGNORECASE,
  ):
    numbers = re.findall(
      FINANCIAL_NUMBER_PATTERN,
      context_text,
    )

    for number in numbers:
      cleaned_number = number.replace(",", "").strip()
      if not cleaned_number:
        continue

      value = float(cleaned_number)

      context_values.append(
        {
          "raw_value": value,
          "unit": "million",
          "normalized": normalize_financial_value_to_million(
            value,
            "million"
          ),
        }
      )

  # ---------------------------
  # 第一版 consistency check
  # ---------------------------

  if not answer_values or not context_values:
    return issues

  for answer_value in answer_values:
    matched = False
    for context_value in context_values:

      # normalized 全部以 million 表示
      difference = abs(
        Decimal(str(answer_value["normalized"]))
        - Decimal(str(context_value["normalized"]))
      )

      tolerance = max(
        abs(Decimal(str(context_value["normalized"]))) * Decimal('0.001'),
        Decimal('0.01'),
      )

      if difference <= tolerance:
        matched = True
        break

    if not matched:
      issues.append(
        (
          f"Answer financial value "
          f"{answer_value['raw_value']} {answer_value['unit']} "
          f"is not consistent with the retrieved evidence."
        )
      )
  return issues


def evidence_checker(state: FinancialResearchState) -> dict:
  """
  檢查 rag_executor 取得的 evidence，
  判斷目前資料是否足以完成原始研究問題。

  Node Input:
    question
    research_plan
    evidence

  Node Output:
    sufficient
    missing_information
    weak_evidence

  """

  question = state["standalone_question"]
  research_plan = state["research_plan"]
  evidence = state["evidence"]

  # 沒有任何 evidence 時，不需要浪費一次 LLM call
  if not evidence:
    return {
      "sufficient": False,
      "missing_information": ["No evidence was retrieved."],
      "weak_evidence": [],
      "unsupported_answer": [],
      "failure_type": "missing_evidence",
      "next_action": "retrieve_again"
    }

  # ---------------------------------
  # Layer 1: deterministic validation
  # ---------------------------------
  numeric_issues = []

  for item in evidence:
    issues = check_financial_unit_consistency(
      answer=item["answer"],
      retrieved_contexts=item["retrieved_contexts"]
    )

    numeric_issues.extend(issues)

  if numeric_issues:
    return {
      "sufficient": False,
      "missing_information": [],
      "weak_evidence": [],
      "unsupported_answer": numeric_issues,
      "failure_type": "answer_not_supported",
      "next_action": "regenerate_answer"
    }

  # ----------------------------------
  # Layer 2: LLM semantic validation
  # ----------------------------------

  checker_evidence = []

  for item in evidence:
    checker_evidence.append(
      {
        "task_id": item.get("task_id"),
        "company": item.get("company"),
        "period": item.get("period"),
        "topic": item.get("topic"),
        "answer": item.get("answer"),
        "retrieved_contexts": item.get(
          "retrieved_contexts",
          []
        ),
      }
    )

  checker_plan = [
    {
      "task_id": task.get("task_id"),
      "company": task.get("company"),
      "period": task.get("period"),
      "topic": task.get("topic"),
      "query": task.get("query"),
    } for task in research_plan
  ]

  system_prompt = """
  You are an evidence checker for a financial-report RAG system.

  Your job is NOT to answer the user's financial question.

  Your job is to determine whether the retrieved evidence is sufficient
  to answer the original research question.

  For a growth rate, the two underlying amounts suffice. The percentage
  will be computed later and need not appear in either document.
  Evaluate ONLY the supplied research plan and retrieved evidence.
  Do not use outside knowledge.
  Do not invent financial facts.

  Definitions:
  - missing_topics:
    Information required by the research plan but completely absent
    from the retrieved evidence.

  - weak_evidence:
    Evidence exists for a required topic, but the evidence
    is incomplete, ambiguous, irrelevant, internally inconsistent, or insufficiently supported by the retrieved contexts.

  Important:
  A completely missing topic belongs ONLY in missing_topics.
  Do NOT also report the same issue in weak_evidence.

  Evaluation rules:

  1. Check whether every required research task has corresponding evidence.

  2. For company comparisons, every required company must have evidence.

  3. For multi-period questions, every required period must have evidence.

  4. An answer alone is not sufficient.
     The answer must be supported by relevant retrieved_contexts.
  
  5. If no evidence exists for a required task:
    - add the missing information to missing_topics
    - do NOT add it to weak_evidence
  
  6. If evidence exists but is incomplete, ambiguous,
     irrelevant, contradictory, or poorly supported:
    - add the issue to weak_evidence
    - do NOT classify it as missing_topics unless the requried
      information is actually absent

  7. Set sufficient=true only when all required research tasks
     are covered and the available evidence is adequate to
     answer the original question.

  8. missing_topics and weak_evidence should be concise and specific.

  9. Do not perform the final comparison.
      Do not write the final financial report.

  10. Compare the generated answer against retrieved_contexts.

  11. Treat numerical inconsistencies as weak evidence, including:
      - incorrect values
      - incorrect units
      - incorrect periods
      - incorrect company attribution
      - unsupported calculations or conversions

  12. If retrieved_contexts contain sufficient evidence but the generated answer
      misrepresents that evidence, classify the issue as weak_evidence.

  13. Do not classify an answer-evidence inconsistency as missing_topics
      when the required source information is already present. 
  """

  user_prompt = f"""
  Original question:
  {question}

  Research plan:
  {checker_plan}

  Retrieved evidence:
  {checker_evidence}

  Determine whether the retrieved evidence is sufficient to complete the original research question.
  """

  completion = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt,
      },
      {
        "role": "user",
        "content": user_prompt,
      }
    ],
    response_format=EvidenceCheckResult,
    temperature=0,
  )

  check_result = completion.choices[0].message.parsed

  if check_result is None:
    raise ValueError(
      "evidence_checker failed to generate EvidenceCheckResult"
    )

  # ------------------------------
  # 根據 Evidence 檢查結果決定下一步
  # ------------------------------

  if check_result.missing_topics:
    failure_type = 'missing_evidence'
    next_action = "retrieve_again"

  elif check_result.weak_evidence:
    failure_type = "weak_evidence"
    next_action = "retrieve_again"

  elif check_result.sufficient:
    failure_type = "none"
    next_action = "proceed"

  else:

    # 防止 LLM 出現: 
    # sufficient = False, 
    # 但 missing_topics/ weak_evidence 都是空的
    failure_type = 'weak_evidence'
    next_action = "retrieve_again"


  return {
    "sufficient": check_result.sufficient,
    "missing_information": check_result.missing_topics,
    "weak_evidence": check_result.weak_evidence,
    "unsupported_answer": [],
    "failure_type": failure_type,
    "next_action": next_action
  }

def answer_regenerator(state: FinancialResearchState) -> dict:
  """
  對 answer_not_supported 的 evidence 重新產生回答

  注意:
  - 不重新執行 retrieval
  - 只使用既有 retrieved_contexts
  - 只重新產生 answer 與 retrieved evidence
    明顯不一致的 Evidence
  """

  evidence = state["evidence"]
  regenerated_evidence = []

  for item in evidence:

    # 再次確認這筆 Evidence 是否真的存在
    # answer / retrieved_contexts 的財務數值不一致
    issues = check_financial_unit_consistency(
      answer=item["answer"],
      retrieved_contexts=item["retrieved_contexts"],
    )

    # 這筆 Evidence 沒問題，不需要浪費 LLM call
    if not issues:
      continue

    system_prompt = """
    You are an answer regeneration component for a financial-report RAG system.

    Your task is to regenerate the answer using ONLY
    the supplied retrieved contexts.

    Rules:

    1. Do not use outside knowledge.
    2. Do not invent financial facts.
    3. Do not perform a new retrieval.
    4. Every financial number in the answer must be
       directly supported by the retrieved contexts.
    5. Preserve the EXACT financial unit used by the source.
    6. Do NOT translate or convert financial units unless explicitly required.
    7. If the source says "billion", keep "billion".
    8. If the source says "million", keep "million".
    9. Never change "billion" into "億" without mathematically
       converting the numerical value.
    10. Make sure the company and reporting period
        match the supplied query and evidence.
    11. Keep the answer concise.
    12. If the retrieved contexts do not contain enough
        information to answer the query, explicitly state
        that the available evidence is insufficient. 
    """

    user_prompt = f"""
    Query:
    {item["query"]}

    Previous answer:
    {item["answer"]}

    Detected consistency issues:
    {issues}

    Retrieved contexts:
    {item["retrieved_contexts"]}

    The previous answer FAILED validation.

    Correct every detected consistency issue.

    When a source explicitly states a financial unit,
    copy that unit exactly instead of translating it.

    Regenerate the answer so that it is faithfully
    supported by the retrieved contexts.
    """

    completion = client.chat.completions.parse(
      model=MODEL_NAME,
      messages=[
        {
          "role": "system",
          "content": system_prompt,
        },
        {
          "role": "user",
          "content": user_prompt
        }
      ],
      response_format=RegeneratedAnswer,
      temperature=0,
    )

    result = completion.choices[0].message.parsed

    if result is None:
      raise ValueError(
        "answer_regenerator failed to generate RegeneratedAnswer"
      )

    """
    不改 retrieved_contexts / metadata /sources , 
    只替換 answer
    """
    updated_item = item.copy()
    updated_item["answer"] = result.answer

    regenerated_evidence.append(updated_item)

  return {
    "evidence": regenerated_evidence,
    "regeneration_count": state.get(
      "regeneration_count",
      0,
    ) + 1,
    "unsupported_answer": []
  }


def failure_report_writer(state: FinancialResearchState) -> dict:
  """
  整理失敗原因，產生可供使用者理解的報告。

  優先處理 Task-level Failure，
  否則依照 Global Evidence Checker 的
  failure_type 產生報告。
  """

  failure_type = state.get(
    "failure_type",
    "none",
  )

  task_results = state.get(
    "task_results",
    [],
  )

  # 找出 Task-level 失敗的任務
  failed_tasks = [
    item
    for item in task_results
    if not item.get("sufficient", False)
  ]

  # 找出已成功的任務
  successful_tasks = [
    item
    for item in task_results
    if item.get("sufficient", False)
  ]

  # ------------------------
  # Case A: Task-level Failure
  # ----------------------------

  if failed_tasks:
    lines = [
      "本次研究未能取得全部必要的財報證據，"
      "因此不提供完整的財務比較結論。",
      "",
    ]

    if successful_tasks:
      lines.append("已完成的研究任務:")

      for task in successful_tasks:
        company = task.get("company") or task["task_id"]
        period = task.get("period") or ""

        lines.append(
          f"- {company} {period}: 證據檢查通過"
        )

      lines.append("")

    lines.append("未完成的研究任務:")

    for task in failed_tasks:
      company = task.get("company") or task["task_id"]
      period = task.get("period") or ""
      topic = task.get("topic") or ""

      retry_count = task.get(
        "retrieval_count",
        0,
      )

      task_failure = task.get(
        "failure_type",
        "missing_evidence",
      )

      if task_failure == "missing_evidence":
        reason = "缺少必要的財報證據"

      elif task_failure == "weak_evidence":
        reason = "取得的證據品質不足"

      else:
        reason = "研究任務未通過驗證"

      lines.append(
        f"- {company} {period} {topic}: "
        f"{reason}; "
        f"已重試 {retry_count} 次"
      )

    return {
      "final_answer": "\n".join(lines),
    }

  # -----------------------------------
  # Case B: Global Validation Failure
  # -----------------------------------
  if failure_type == "answer_not_supported":

    final_answer = (
      "目前產生的財務數值無法通過"
      "原始證據一致性驗證，"
      "因此不提供未經驗證的財務結論。"
    )

  elif failure_type == "missing_evidence":
    missing_information = state.get(
      "missing_information",
      []
    )

    final_answer = (
      "目前取得的資料不足以完整回答問題。"
    )

    if missing_information:
      final_answer += (
        "\n缺少的資訊:\n - "
        + "\n - ".join(missing_information)
      )

  elif failure_type == "weak_evidence":

    final_answer = (
      "目前取得的證據不足以可靠支持"
      "完整的財務結論。"
    )

  else:

    final_answer = (
      "本次研究流程無法產生"
      "通過驗證的最終回答。"
    )

  return {
    "final_answer": final_answer,
  }

def report_writer(state: FinancialResearchState) -> dict:
  """
  將已通過 evidence_checker 驗證的 Evidence
  整合成最終回答
  
  注意:
  - 不執行 retrieval
  - 不修改 evidence
  - 不使用外部知識
  - 只使用已驗證 Evidence
  """

  question = state["standalone_question"]
  evidence = state["evidence"]

  calculation_results = state.get(
    "calculation_results",
    []
  )

  if calculation_results and calculation_results[0]["operation"] == "growth_rate":
    result = calculation_results[0]
    a, b = result["operand_a"], result["operand_b"]
    return {"final_answer": (
      f"{result['company']} {result['topic']}從 {result['base_period']} 到 "
      f"{result['current_period']} 的成長率為 {result['result']:.2f}%。"
      f"（{a['currency']}，單位：百萬；計算式："
      f"({b['normalized_value']:,f} − {a['normalized_value']:,f}) ÷ {a['normalized_value']:,f} × 100%）"
    )}

  # 缺少必要的計算結果時，不讓模型自行補算未驗證的數字。
  if state.get("calculation_required") and not calculation_results:
    return {"final_answer": state.get("calculation_error") or "目前無法確認差額，因為計算器未取得有效的計算結果。"}

  system_prompt = """
  You are a financial research report writer for a RAG system.

  Your job is to answer the user's original question
  using ONLY the supplied validated evidence.

  Rules:

  1. Use only the supplied evidence.
  2. Do not use outside knowledge.
  3. Do not invent financial facts.
  4. Every financial number must be supported by the evidence.
  5. Financial unit consistency:
     - Preserve the numerical values and units
       from the validated evidence.
     - When calculation results are provided,
       use their values and units exactly.
     - "million" means 百萬.
     - "billion" means 十億.
     - Never translate "million" as 十億.
     - Never translate "billion" as 百萬.
     - Never change a financial unit without
       correctly converting the numerical value.
     - If uncertain, preserve the original
       English unit.
  6. Make sure company names and reporting periods are correct.
  7. If the question compares multiple companies, perform the
     comparison using the evidence for each company.
  8. For comparison questions, do not merely list the values.
     Explicitly state which company has the higher value.
  9. Never perform arithmetic yourself. If no calculation result is
     supplied, do not report a numerical difference.
  10. When calculation results are supplied,
      use those results as the authoritative calcualted values.
  11. Do not change or recompute supplied calculation results.
  12. Use financial terminology carefully.
      Do not translate "Net Revenue" as "淨收入".
      Use "營收" or "淨營收" instead.
  13. Do not claim information that is not present in the evidence.
  14. Keep the answer concise and suitable for a financial research response.
  15. Answer the original question directly.
  """
  # ==========
  # Notice: 第11 和12點是 MVP/Demo 階段暫時解，之後再用更好方式解
  # ==========

  user_prompt = f"""
  Original question:
  {question}

  Validated evidence:
  {evidence}

  Validated calculation results:
  {calculation_results}
  
  Write the final answer.
  """

  completion = client.chat.completions.parse(
    model=MODEL_NAME,
    messages=[
      {
        "role": "system",
        "content": system_prompt
      },
      {
        "role": "user",
        "content": user_prompt
      }
    ],
    response_format=ReportResult,
    temperature=0,
  )

  result = completion.choices[0].message.parsed

  if result is None:
    raise ValueError(
      "report_writer failed to generate ReportResult"
    )

  return {
    "final_answer": result.final_answer,
  }

