"""以已查核資料編排投資研究報告，不把情境或資料覆蓋度當成報酬機率。"""
import re
from autonomous_research import debate
from quarterly_research import shift, change


def synopsis(ticker, end, facts, missing):
    now, prior = facts.get(end, {}), facts.get(shift(end, -4), {})
    support, risks = debate(ticker, end, facts)
    metrics = ("revenue", "gross_margin", "operating_margin", "ocf", "fcf", "assets", "liabilities", "equity")
    count = sum(k in now for k in metrics)
    growth = change(now.get("revenue"), prior.get("revenue"))
    margin = change(now.get("gross_margin"), prior.get("gross_margin"))
    if growth is None or margin is None:
        thesis = "缺少同口徑年增比較，無法確認營收與獲利能力是否同步改善。"
    elif growth > 0 and margin > 0:
        thesis = "營收與毛利率同步年增，支持營運改善論點；仍需觀察增長能否轉為持續現金流。"
    elif growth > 0 and margin < 0:
        thesis = "營收成長但毛利率下滑，規模擴大沒有同步改善單位獲利能力。"
    elif growth < 0 and margin < 0:
        thesis = "營收與毛利率同步年減，復甦假設仍需後續財報支持。"
    else:
        thesis = "未見營收與毛利率同步上升；應分開追蹤銷售規模與利潤率。"
    confidence = "低" if count < 4 or growth is None or margin is None else "中" if missing or count < len(metrics) else "高"
    return [f"### {ticker}｜投資論點", thesis,
            f"**證據信心：{confidence}**。本季核心項目 {count}/{len(metrics)}；依營收、毛利率、營益率、營業及自由現金流、資產、負債、權益的可核對程度評估，非股價上漲機率。",
            "**多方情境**：" + ("；".join(support) + "。若正向訊號延續，且現金流能支應投資，將支持成長假設。" if support else "若後續營收與毛利率同步回升，才有條件支持改善論點。"),
            "**基準情境**：僅以已揭露實績為觀察基準，不將單季數字直接年化。",
            "**空方情境／反方**：" + ("；".join(risks) + "。" if risks else "") + "若毛利率承壓或自由現金流轉弱，成長論點需重估。"]


def compose(periods, facts, lines, missing):
    end = periods[-1]
    header = [f"# 投資研究報告｜{'、'.join(facts)}｜{end}",
              f"觀察期間：{periods[0]} 至 {end}。資料來自本機季報，不含即時行情。情境為條件分析，不是買賣指令。"]
    for ticker, values in facts.items():
        header.extend(synopsis(ticker, end, values, missing))
    if missing:
        header.append("**研究結論**：證據未齊，不能據此確認合理買入價或長期投資適合性。各項缺口列於文末。")
    else:
        header.append("**研究結論**：估值取決於輸入假設，應與風險、實績及後續財測一併評估。")
    header.extend(["## 研究過程與依據", *lines, "## 後續追蹤",
                   "下次公布季報時，核對營收年增、毛利率與自由現金流是否支持上述情境，並重新比對管理層指引。",
                   "引用格式：公司代號、來源文件季度、原文 chunk 編號。比較期可能早於文件季度。"])
    if missing:
        header.extend(["## 證據缺口", "\n".join("- " + x for x in dict.fromkeys(missing))])
    return "\n\n".join(header)


def attachment(state):
    # 檔名僅使用已正規化的股票代號及季度，使用者輸入不作為路徑。
    answer = state.get("final_answer", "")
    match = re.match(r"^# 投資研究報告｜([A-Z0-9.、]+)｜(20\d\dQ[1-4])\n", answer)
    if not match:
        return None
    return f"research-{match[1].replace('、', '-')}-{match[2]}.md", answer.encode("utf-8")
