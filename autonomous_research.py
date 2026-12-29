"""受限研究迴圈：先讀本期，依缺口追查基期，再用比較欄交叉核對。"""
import asyncio
from decimal import localcontext

from financial_analyst import select_sources
from quarterly_research import amount, change, cite, collect, shift


TASKS = {"trend": "趨勢", "health": "財務健檢", "management": "揭露與風險",
         "peer": "同業比較", "valuation": "估值"}


def design(requested, count):
    plan = ["trend", "health", "management"]
    if count > 1:
        plan.append("peer")
    if "valuation" in requested or "report" in requested:
        plan.append("valuation")
    return plan


def cross_check(primary, comparison):
    matched, conflicts = 0, []
    with localcontext() as ctx:
        ctx.prec = 50
        for key in sorted(primary.keys() & comparison.keys()):
            a, b = primary[key], comparison[key]
            same = all(a[k] == b[k] for k in ("period", "ticker", "currency", "metric"))
            units = {a["unit"], b["unit"]}
            if same and (len(units) == 1 or units <= {"million", "billion"}) and amount(a) == amount(b):
                matched += 1
            else:
                conflicts.append(key)
                del primary[key]
    return matched, conflicts


def debate(ticker, period, facts):
    support, risks = [], []
    now = facts.get(period, {})
    for key, label in (("revenue", "營收"), ("gross_margin", "毛利率"), ("operating_margin", "營益率")):
        a = now.get(key)
        b = facts.get(shift(period, -4), {}).get(key)
        delta = change(a, b)
        if delta is None or not delta:
            continue
        if key == "revenue":
            message = f"{label}年增 {delta:+.2f}%"
        else:
            message = f"{label}年{'增' if delta > 0 else '減'} {delta.copy_abs():.2f} 個百分點"
        (support if delta > 0 else risks).append(message + cite(a) + cite(b))
    cash = now.get("fcf")
    if cash and amount(cash):
        positive = amount(cash) > 0
        (support if positive else risks).append("單季自由現金流為" + ("正" if positive else "負") + cite(cash))
    return support, risks


def fetch(collection, ticker, period):
    where = {"$and": [{"ticker": ticker.split('.')[0]}, {"year": int(period[:4])}, {"quarter": period[4:]}]}
    return select_sources(collection.get(where=where, include=["documents", "metadatas"]), ticker, period)


async def investigate(collection, ticker, periods, plan, inventory):
    end = periods[-1]
    sources = {end: await asyncio.to_thread(fetch, collection, ticker, end)}
    baseline = await asyncio.to_thread(collect, ticker, periods, sources, plan)
    # 優先查前季及去年同期。完整比較數字仍需回到原季報驗證，不重試相同查詢。
    targets = list(dict.fromkeys([shift(end, -1), shift(end, -4), *reversed(periods[:-1]), *sorted(baseline, reverse=True)]))
    targets = [p for p in targets if p < end and p in inventory and p in baseline]
    targets.sort(key=lambda p: bool(baseline[p]))
    for p in targets:
        sources[p] = await asyncio.to_thread(fetch, collection, ticker, p)
    facts = await asyncio.to_thread(collect, ticker, periods, sources, plan)
    count, gaps = 0, []
    for p in targets:
        if not sources[p]:
            continue
        matched, conflicts = cross_check(facts[p], baseline[p])
        count += matched
        gaps.extend(f"{ticker} {p} {k} 與比較欄衝突，已排除" for k in conflicts)
    reasons = [p + ("（交叉比對）" if baseline[p] else "（補缺）") for p in targets]
    trace = f"{ticker} 追加查核：" + ("、".join(reasons) or "本機沒有可追加的基期文件")
    trace += f"；原季報與本期比較欄一致 {count} 項。已查完可用基期，未聯網。"
    return sources, facts, trace, gaps


def arguments(ticker, end, facts):
    support, risks = debate(ticker, end, facts)
    lines = [f"### {ticker}｜交叉檢視", "**支持論點**：" + ("；".join(support) or "缺乏足夠正面訊號。"),
             "**反方論點**：" + ("；".join(risks) or "未找到可比的惡化訊號，不代表沒有下行風險。")]
    if support and risks:
        lines.append("正反證據並存，不能只用單一成長指標判斷整體改善。")
    elif support:
        lines.append("反證條件：若後續營收或毛利率轉弱，應重新評估成長持續性；單季改善不足以證明長期優勢。")
    elif risks:
        lines.append("反證條件：若後續利潤率與現金流回升，單季疲弱未必代表結構性衰退。")
    return lines
