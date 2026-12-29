"""研究類型與公司數量是兩個獨立維度；保留既有數值查詢及計算路由。"""
import re


DRIVER = r"原因|為何(?!值|[？?，,。]|\s|$)|為什麼|怎麼會|驅動|動能|帶動|歸因|主因|why|drivers?|dr[oi]ve|reasons?|causes?"
OUTLOOK = r"展望|指引|預期|預測|看待|outlook|guidance|forecast|expectations?"
RISK = r"風險|挑戰|risks?|challenges?"
ANALYSIS = r"營運表現|經營表現|基本面|財務表現|營運分析|分析師|fundamental|performance|business review"
REVENUE = r"營收|營業收入|revenue|sales"
MARGIN = r"毛利率|gross (?:profit )?margin"


def research_type_router(state):
    # 多輪問題改寫可能省略原始的問法，兩者都要保留。
    question = state.get("question", "") + " " + state["standalone_question"]
    def asks(pattern):
        return bool(re.search(pattern, question, re.I))

    drivers, outlook, risk = map(asks, (DRIVER, OUTLOOK, RISK))
    broad = asks(ANALYSIS)
    interpret = asks(r"分析|解讀|評估|analy[sz]e|analysis|assess")
    if not (drivers or outlook or risk or broad or interpret):
        return {"research_type": "quantitative", "analysis_plan": []}

    # 僅詢問指引或風險時，不把歷史金額當成未來預測。
    focus = [key for key, pattern in (("revenue", REVENUE), ("margin", MARGIN)) if asks(pattern)]
    unsupported = asks(r"現金流|每股盈餘|淨利|EPS|cash flow|net income|估值|競爭優勢|負債")
    generic = interpret and not (drivers or outlook or risk or focus or unsupported)
    overview = broad or generic
    metrics = ["revenue", "margin"] if overview else focus
    plan = []
    requests_value = asks(r"是多少|金額|數字|how much|what was")
    current = not (outlook or risk) and (interpret or asks(r"多少|幾%|what is"))
    if overview or (focus and (current or requests_value)):
        plan.extend(metrics)
    if drivers or overview or (interpret and not (outlook or risk)):
        plan.extend(m + "_drivers" for m in metrics or ["unknown"])
    if outlook or generic:
        plan.append("outlook")
    if risk or generic:
        plan.append("risk")
    if unsupported:
        plan = [section for section in plan if section != "unknown_drivers"] + ["unsupported"]
    kind = "hybrid" if any(m in plan for m in ("revenue", "margin")) else "qualitative"
    return {"research_type": kind, "analysis_plan": plan}
