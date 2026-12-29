"""離線產生的金融基準結果交給本機 RAGAS；不寫回既有分數。"""
import argparse
import json
from pathlib import Path

from filing_store import ROOT


def samples(path, limit):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    # 拒答由程式核對，避免無 context 時模型產生誤導性分數。
    valid = [row for row in rows if not row["refuse"]]
    valid.sort(key=lambda row: (row["tool"] != "lookup", row["keys"][0][2] != "2025Q4",
                                row["keys"][0][1] != "revenue"))
    for row in valid[:limit]:
        question = row["user_input"]
        label = question.removesuffix("是多少？").removesuffix("？")
        yield dict(user_input=question, response=f"{label}：{row['response']}。",
                   reference=f"{label}：{row['reference']}。", retrieved_contexts=row["retrieved_contexts"])


def main():
    from RAGAS_folder import evaluate_ragas as judge
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=ROOT / "bench-hybrid-5.json")
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit must be positive")
    batch = list(samples(args.input, args.limit))
    if not batch:
        parser.error("no eligible samples")
    judge.JUDGE_MODEL = "local_model"
    output = ROOT / f"{args.input.stem}-judge-{len(batch)}"
    output.mkdir(parents=True, exist_ok=True)
    judge.OUTPUT_ALL = output / "faithfulness.csv"
    judge.OUTPUT_REFERENCE = output / "reference.csv"
    llm = judge.create_judge_llm()
    faith = judge.evaluate_faithfulness(batch, llm)
    reference = judge.evaluate_reference_metrics(batch, llm)
    failed = False
    for df, names in [(faith, ["faithfulness"]), (reference, ["factual_correctness", "context_recall"])]:
        for name in names:
            valid = df[name].dropna()
            print(name, len(valid), "/", len(batch), "mean", valid.mean() if len(valid) else "N/A")
            failed |= len(valid) != len(batch)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
