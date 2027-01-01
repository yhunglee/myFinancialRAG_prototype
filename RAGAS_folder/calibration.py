"""Phase 20 金融組離線盲評。export 交付副本；compare 以相同抽樣參數讀回。"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from RAGAS_folder.paired_report import read
from RAGAS_folder.score_graph import FIELDS, ROOT, sample

RUN = "matrix-p20b-financial"
RUBRIC = {
    "faithfulness": "回答的主張有多少可由所列片段支持？不要用參考答案補證。",
    "factual_correctness": "對照參考答案，事實是否正確且完整？核對公司、期間、單位、數值及因果。",
    "answer_relevancy": "回答是否直接切題？不依數字正誤評此項。",
    "context_recall": "參考答案的必要事實有多少可由所列片段支持？",
    "context_precision": "有用片段是否集中在前面，且少無關內容？",
}


def population(run=RUN, *, used=False):
    folder = ROOT / "gold-runs" / run
    if not folder.is_dir() or folder.resolve().parent != (ROOT / "gold-runs").resolve():
        raise ValueError("無效實驗目錄")
    rows = json.loads((ROOT / "gold300.json").read_bytes())
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("重複題號")
    cases = {}
    for row in rows:
        if row["refuse"]:
            continue
        # read 驗證裁判輸入摘要；sample 重建同樣的五段預算，不載入模型。
        result = read(folder, row, used=used)
        data = sample(row, result, used=used) if result else None
        if not data:
            raise ValueError(f"缺少可評回答：{row['id']}")
        cases[row["id"]] = (row["category"], dict(as_of=row["as_of"], **data), result["scores"])
    return cases


def build(cases, per_category, seed):
    groups = defaultdict(list)
    for qid, (category, data, scores) in cases.items():
        groups[category].append(qid)
    if not groups or not 1 <= per_category <= min(map(len, groups.values())):
        raise ValueError("每類題數須為正且不可超過最小分層")

    def rank(qid):
        return sha256(f"{seed}:{qid}".encode()).hexdigest()

    items, key = [], {}
    for ids in groups.values():
        for qid in sorted(ids, key=rank)[:per_category]:
            category, data, scores = cases[qid]
            code = rank(qid)[:16]
            key[code] = (category, scores)
            items.append(dict(code=code, **data, human=dict.fromkeys(FIELDS), note=""))
    form = dict(reviewer="", instructions="填 reviewer 代號。只改 human、note；0 不符合、0.5 部分、1 完全符合，可填區間內小數；無法判斷保留 null。請保留全部題目。",
                rubric=RUBRIC, items=sorted(items, key=lambda x: x["code"]))
    return form, key


def load_review(text):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("重複 JSON 欄位")
        return obj
    return json.loads(text, object_pairs_hook=unique)


def compare(form, key, review):
    if not isinstance(review, dict) or set(review) != set(form) or not isinstance(review["items"], list):
        raise ValueError("表單格式不符")
    reviewer = review["reviewer"]
    if not isinstance(reviewer, str) or any(review[k] != form[k] for k in ("rubric", "instructions")):
        raise ValueError("覆核者或規則格式不符")
    pending = {x["code"]: x for x in form["items"]}
    labels = {}
    for item in review["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("code"), str):
            raise ValueError("缺少盲碼")
        code = item["code"]
        original = pending.pop(code, None)
        human = item.get("human")
        if (not original or not isinstance(item.get("note"), str)
                or not isinstance(human, dict) or human.keys() != FIELDS.keys()
                or dict(item, human=original["human"], note="") != original):
            raise ValueError(f"{code}：重複、未知或內容已變更")
        for metric, value in human.items():
            if value is not None and (not reviewer.strip() or type(value) not in (int, float) or not 0 <= value <= 1):
                raise ValueError(f"{code}/{metric}：需署名及 0–1 分數，缺值用 null")
        labels[code] = human
    if pending:
        raise ValueError("漏題，請以 null 保留未評項目")

    metrics = {}
    for metric in FIELDS:
        differences = []
        missing_judge = missing_human = 0
        for code, human in labels.items():
            judge = key[code][1].get(metric)
            # Answer Relevancy 是餘弦相似度，可能為負。
            lower = -1 if metric == "answer_relevancy" else 0
            valid = type(judge) in (int, float) and lower <= judge <= 1
            missing_judge += not valid
            missing_human += human[metric] is None
            if valid and human[metric] is not None:
                differences.append(judge - human[metric])
        metrics[metric] = dict(paired=len(differences), missing_human=missing_human,
                               missing_judge=missing_judge, mae=mean(map(abs, differences)) if differences else None,
                               judge_minus_human=mean(differences) if differences else None)
    return dict(run=RUN, reviewer=reviewer.strip(), sampled=len(labels),
                strata=Counter(category for category, _ in key.values()), metrics=metrics)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["export", "compare"])
    parser.add_argument("form", type=Path)
    parser.add_argument("--per-category", type=int, default=5)
    parser.add_argument("--run", default=RUN)
    parser.add_argument("--used", action="store_true")
    parser.add_argument("--exclude-p21", action="store_true")
    parser.add_argument("--seed", type=int, default=21)
    args = parser.parse_args()
    try:
        cases = population(args.run, used=args.used)
        if args.exclude_p21:
            # 用舊版盲碼排除已看題目，避免把重複標註當成新抽樣。
            _, prior = build(population(), 5, 21)
            cases = {qid: v for qid, v in cases.items()
                     if sha256(f'21:{qid}'.encode()).hexdigest()[:16] not in prior}
        form, key = build(cases, args.per_category, args.seed)
        if args.action == "export":
            with args.form.open("x", encoding="utf8") as file:
                json.dump(form, file, ensure_ascii=False, indent=2, allow_nan=False)
            print(f"{len(key)}/{len(cases)} → {args.form}")
        else:
            review = load_review(args.form.read_text(encoding="utf-8-sig"))
            report = compare(form, key, review)
            report.update(run=args.run, evidence="used" if args.used else "round_robin")
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
