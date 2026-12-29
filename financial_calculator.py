"""財務計算核心：只接受已驗證證據，不依賴模型、向量庫或 LangGraph。"""
from decimal import Decimal, localcontext
from dataclasses import dataclass
from typing import Callable
import re

FINANCIAL_NUMBER_PATTERN = r"\d+(?:,\d{3})*(?:\.\d+)?"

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
  match = re.fullmatch(r"(\d{4})年?-?(?:(?:Q|第)([1-4一二三四])季?)?", re.sub(r"\s", "", value or ""), re.I)
  if not match:
    return None
  quarter = (match[2] or "0").translate(str.maketrans("一二三四", "1234"))
  return int(match[1]), int(quarter)



@dataclass(frozen=True)
class Operation:
  name: str
  unit: str
  pattern: str
  formula: Callable
  many: bool = False


def quotient(values, years):
  if values[1] <= 0:
    raise ValueError("分母必須大於零")
  return values[0] / values[1]


def percent(values, years):
  return quotient(values, years) * 100


def growth(values, years):
  if values[0] <= 0:
    raise ValueError("基期金額必須大於零")
  return (values[1] - values[0]) * 100 / values[0]


def cagr(values, years):
  if values[0] <= 0 or years < 1:
    raise ValueError("需要正基期且相隔至少一年")
  return ((values[1] / values[0]) ** (Decimal(1) / years) - 1) * 100


def gap(values, years):
  return abs(values[0] - values[1])


# 具體語意優先：毛利率差幾個百分點不是要求重新計算毛利率。
OPERATIONS = {
  "percentage_point_difference": Operation("百分點差異", "百分點", r"百分點|percentage points?", gap),
  "cagr": Operation("年複合成長率", "%", r"CAGR|複合年?(?:成長|增長)率|compound annual growth", cagr),
  "growth_rate": Operation("成長率", "%", r"成長率|增長率|年增率|季增率|growth rate|\b(?:YoY|QoQ)\b", growth),
  "percentage_of_total": Operation("占比", "%", r"[占佔]比|[占佔].*(?:多少|幾|%|％|百分)|百分之幾|percentage of|share of", percent),
  "ratio": Operation("比率", "倍", r"比率|比例|幾倍|多少倍|倍數|\bratio\b|how many times", quotient),
  "sum": Operation("合計", "million", r"加總|加起來|合計|總和|合起來|\bsum\b|combined", lambda v, y: sum(v), True),
  "average": Operation("平均值", "million", r"平均|average|\bmean\b", lambda v, y: sum(v)/len(v), True),
  "gross_margin": Operation("毛利率", "%", r"毛利率|gross (?:profit )?margin", percent),
  "operating_margin": Operation("營業利益率", "%", r"營業利益率|營業利潤率|營益率|operating (?:profit )?margin", percent),
  "difference": Operation("差額", "million", r"差額|差多少|相差|difference|how much (?:higher|lower)", gap),
}


def detect(question):
  if re.search(r"比較|誰|哪家|which|compare", question, re.I) and not re.search(
      r"多少|幾|百分點|加總|平均|合計|差額|相差|how (?:many|much)|difference", question, re.I):
    return None
  return next((key for key, spec in OPERATIONS.items() if re.search(spec.pattern, question, re.I)), None)


def metric(item):
  topic = (item.get("topic") or "").lower().strip()
  for key, names in {
      "net_income": {"稅後淨利", "本期淨利", "淨利", "net income", "net profit"},
      "parent_income": {"歸屬母公司淨利", "歸屬母公司業主淨利", "歸母淨利", "net income attributable to the parent company", "net income attributable to shareholders of the parent company"},
      "eps": {"eps", "每股盈餘", "earnings per share"},
      "basic_eps": {"基本每股盈餘", "基本eps", "basic eps", "basic earnings per share"},
      "diluted_eps": {"稀釋每股盈餘", "稀釋eps", "diluted eps", "diluted earnings per share"},
      "ocf": {"營業現金流", "營業活動現金流量", "operating cash flow", "cash flow from operations"},
      "fcf": {"自由現金流", "自由現金流量", "free cash flow"},
      "capex": {"資本支出", "capital expenditures", "capital expenditure"},
      "assets": {"總資產", "資產總額", "total assets"},
      "liabilities": {"總負債", "負債總額", "total liabilities"},
      "equity": {"股東權益", "權益總額", "shareholders' equity", "total equity"},
      "revenue": {"營收", "淨營收", "營業收入", "營業收入淨額", "revenue", "net revenue", "net sales"},
      "gross": {"毛利", "毛利額", "營業毛利", "gross profit"},
      "operating": {"營業利益", "營業利潤", "營益", "operating income", "operating profit"},
  }.items():
    if topic in names:
      return key
  return topic


def rate_operand(item):
  text = item.get("answer") or ""
  matches = list(re.finditer(r"(?<![\d.,])([+−-]?\d+(?:\.\d+)?)\s*[%％]", text))
  if len(matches) != 1 or text[:matches[0].start()].rstrip().endswith(("(", "（", "負", "-", "−")):
    return None
  match = matches[0]
  value = Decimal(match[1].replace("−", "-"))
  return {"evidence_id": item["evidence_id"], "task_id": item.get("task_id"),
          "label": " ".join(str(item.get(k) or "") for k in ("company", "period", "topic")),
          "source_text": match.group(), "normalized_value": value, "value": value,
          "unit": "%", "normalized_unit": "%", "currency": None}


def prepare(op, items, question):
  spec = OPERATIONS[op]
  if len(items) < 2 or (not spec.many and len(items) != 2):
    raise ValueError("請指定兩筆可比較的資料" if not spec.many else "至少需要兩筆資料")
  companies = {i.get("company_key") or i.get("company") for i in items}
  periods = [growth_period(i.get("period")) for i in items]
  topics = {metric(i) for i in items}
  years = None
  if op in {"growth_rate", "cagr"}:
    if len(companies) != 1 or not all(companies) or len(topics) != 1 or not all(topics):
      raise ValueError("需要相同公司及相同財務指標")
    if not all(periods) or periods[0] == periods[1] or bool(periods[0][1]) != bool(periods[1][1]):
      raise ValueError("請指定兩個不同季度或兩個不同年度")
    (start, first), (end, last) = sorted(zip(periods, items))
    items = [first, last]
    quarters = (end[0]-start[0])*4 + end[1]-start[1]
    years = Decimal(quarters)/4
    if re.search(r"年增|同比|YoY", question, re.I) and quarters != 4:
      raise ValueError("年增率需要前一年同期資料")
    if re.search(r"季增|環比|QoQ", question, re.I) and (not start[1] or quarters != 1):
      raise ValueError("季增率需要相鄰兩季資料")
  elif op in {"gross_margin", "operating_margin"}:
    profit = "gross" if op == "gross_margin" else "operating"
    if (topics != {profit, "revenue"} or len(companies) != 1 or not all(companies)
        or not all(periods) or len(set(periods)) != 1):
      raise ValueError("需要同一公司同期間的營收與對應利潤金額")
    items = sorted(items, key=lambda item: metric(item) == "revenue")
  elif op not in {"ratio", "percentage_of_total"} and len(topics) > 1:
    raise ValueError("財務指標不一致")
  if op in {"average", "sum", "percentage_point_difference"}:
    if not all(topics) or not all(periods) or not all(companies) or len({bool(p[1]) for p in periods}) > 1:
      raise ValueError("請確認公司、指標與期間粒度一致")
    if len(companies) > 1 and len(set(periods)) != 1:
      raise ValueError("跨公司比較需使用相同期間")
    if len({(i.get("company_key") or i.get("company"), p) for i, p in zip(items, periods)}) != len(items):
      raise ValueError("資料重複")
  return items, years


def verified_operand(item, extract):
  answer = extract(item)
  if "financial_fact" not in item:
    # 純算式呼叫沒有財報來源，明確標示不可當作原文引用。
    if "retrieved_contexts" in item or "metadata" in item:
      raise ValueError("尚未驗證財報原文")
    return {**answer, "origin": "answer_only"} if answer else None
  fact = item["financial_fact"]
  if not fact:
    raise ValueError("找不到唯一可核對的財報原文")
  value = Decimal(fact["value"])
  unit, currency = fact["unit"], fact["currency"]
  if unit == "per_share":
    raise ValueError("每股盈餘不能當成總金額計算")
  normalized = value if unit == "%" else normalize_financial_value_to_million(value, unit)
  if (not answer or answer["currency"] != currency or answer["normalized_value"] != normalized
      or (unit == "%") != (extract is rate_operand)):
    raise ValueError("財報原文與回答的金額、單位或幣別不一致")
  return {**answer, "value": value, "unit": unit, "normalized_value": normalized,
          "source_text": fact["source"]["original_text"], "origin": "retrieved_context",
          "financial_fact": fact}


def calculate(op, evidence, ids, question=""):
  spec = OPERATIONS[op]
  try:
    if len(set(ids)) != len(ids) or any(key not in evidence for key in ids):
      raise ValueError("證據編號重複或不存在")
    with localcontext() as ctx:
      ctx.prec = 50
      items, years = prepare(op, [evidence[k] for k in ids], question)
      extract = rate_operand if op == "percentage_point_difference" else ground_operand
      operands = [verified_operand(i, extract) for i in items]
      if not all(operands):
        raise ValueError("需要明確的單一百分比" if extract is rate_operand else "每筆資料需有單一金額、單位與明確幣別")
      if len({x["currency"] for x in operands}) != 1:
        raise ValueError("請先統一幣別")
      values = [x["normalized_value"] for x in operands]
      # 「甲占兩者合計」與「甲占乙」的分母不同，不能直接套用同一比值。
      combined = op == "percentage_of_total" and bool(re.search(r"兩者合計|兩家合計|兩者總和|combined total", question, re.I))
      if combined:
        prepare("sum", items, question)
        values = [values[0], sum(values)]
      result = {"operation": op, "unit": spec.unit, "result": spec.formula(values, years),
                "currency": operands[0]["currency"], "operands": operands,
                "operand_a": operands[0], "operand_b": operands[1], "years": years, "combined": combined}
      return {"calculation_required": True, "calculation_results": [result], "calculation_error": ""}
  except ValueError as error:
    return {"calculation_required": True, "calculation_results": [],
            "calculation_error": f"無法計算{spec.name}：{error}。"}


def render(result):
  op = result["operation"]
  spec = OPERATIONS[op]
  money = spec.unit == "million"
  unit = f" million {result['currency']}" if money else spec.unit
  value = format(result["result"], ",f" if money else ",.2f")
  if op == "average" and result["result"].as_tuple().exponent < -6:
    value = format(result["result"], ",.6f")
  parts = []
  for operand in result["operands"]:
    fact = operand.get("financial_fact")
    if fact:
      source = fact["source"]
      citation = f"{fact['ticker']} {source['document_period']}，chunk {source['chunk_index']}"
      parts.append(f"{operand['label']}：{fact['value']} {fact['unit']}〔{citation}〕")
    else:
      parts.append(f"{operand['label']}：{operand['source_text']}")
  a, b = [format(o["normalized_value"], ",f") for o in result["operands"][:2]]
  formulas = {"difference": f"|{a} − {b}|", "growth_rate": f"({b} − {a}) ÷ {a} × 100%",
              "percentage_point_difference": f"|{a}% − {b}%|", "ratio": f"{a} ÷ {b}",
              "cagr": f"(({b} ÷ {a})^(1/{result['years']}) − 1) × 100%"}
  if result["combined"]:
    formula = f"{a} ÷ ({a} + {b}) × 100%"
  elif spec.many:
    terms = " + ".join(format(o["normalized_value"], ",f") for o in result["operands"])
    formula = terms if op == "sum" else f"({terms}) ÷ {len(parts)}"
  else:
    formula = formulas.get(op, f"{a} ÷ {b} × 100%")
  scale = f"（金額單位：百萬 {result['currency']}）" if result["currency"] else ""
  return f"{spec.name}為 {value}{unit}。\n" + "；".join(parts) + f"。\n計算式{scale}：{formula}"

def ordered_ids(op, evidence, question):
  """方向性問題必須能從問句辨認兩端，不能依 fan-in 順序猜測。"""
  ids = list(evidence)
  if op not in {"ratio", "percentage_of_total"} or len(ids) != 2:
    return ids
  text = question.lower()
  for key in ("company", "topic", "period"):
    words = [(item.get(key) or "").lower() for item in evidence.values()]
    if not all(words) or words[0] == words[1]:
      continue
    if op == "percentage_of_total" and re.search(r"兩者合計|兩家合計|兩者總和|combined total", text):
      numerator = re.split(r"[占佔]", text)[0]
      hits = [idx for idx, word in enumerate(words) if word in numerator]
      if len(hits) == 1:
        return [ids[hits[0]], ids[1-hits[0]]]
      continue
    positions = [text.rfind(word) for word in words]
    if min(positions) < 0 or positions[0] == positions[1]:
      continue
    # 只有列出公司名稱（例如「甲和乙的占比」）並未指定哪一方是分母。
    lo, hi = sorted(positions)
    if not re.search(r"是|為|[占佔]|除以|比|對|與|和|/|\b(?:to|of|is)\b", text[lo:hi]):
      continue
    if op == "percentage_of_total" and not re.search(r"[占佔]|是|為|\bof\b", text[lo:hi]):
      continue
    if positions[0] > positions[1]:
      ids.reverse()
    return ids
  return None
