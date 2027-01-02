# Financial Report RAG Prototype for Taiwan and U.S. Equities

## 雙模型（選用，Windows）

原本的 `start_chainlit.bat` 不變。雙模型沿用同一個 Graph、LM Studio 和研究索引，不新增服務。
Gemma 4 E2B (`local_model`) 保留一般任務；僅明確指定公司與單季的「法說會中／逐字稿中／新聞稿中」歸因交給 Bolt (`nemotron-bolt-e4b`)。數值驗算不改用模型。引文無法逐字核對時拒答，不暗中換模型。

前置：Anaconda `py313`、既有研究索引、LM Studio CLI、Gemma 4 E2B。首次下載 Bolt 後執行：

```bat
lms get https://huggingface.co/lmstudio-community/NVIDIA-Nemotron-3.5-Bolt-E4B-GGUF@Q4_K_M --gguf -y
start_dual.bat --check
start_dual.bat
```

`--check` 另需本機 `.financial_data/gold300.json`，不開 UI。用兩模型各跑三題真實 Graph，結果在 `.financial_data/dual-check.json`。每個模型至少一題有中文與可回查引文才通過連通性檢查，非因果正確率。`end_to_end_tps` 含提示處理；顯存是每題結束時整卡讀值，非峰值。

新載入時兩者均用 16K，Bolt 並行 1。若有其他模型或別名衝突，先自行確認 LM Studio 狀態；結束時只清理本次啟動的資源。顯存不足時可退出後使用原來的單模型入口。

## Cross-source research & evaluation / 跨來源研究與評測

From the repository root, use Windows py313. First complete the original corpus and TWSE setup below. New commands:

```bat
python issuer_filings.py
python issuer_index.py
python filing_store.py .financial_data/issuers.json
python external_finance.py --source all --start 2025-01
python verify_issuers.py
python gold_suite.py
python gold_suite.py --check
python architecture_bench.py
python run_gold_graph.py --limit 6
python run_gold_graph.py
```

- `issuer_filings.py --offline` rebuilds the 2023–25 main financial tables for ten issuers from local MOPS iXBRL. Q4 = annual minus nine months; missing publication dates exclude these rows from historical queries. SQLite stores the precise quarterly revenue; Chroma holds statement text, not all notes. Re-run both indexing commands after changing data.
- `set RAG_FILING_STORE=1` before startup. Try `聯電 2023Q1 至 2025Q4 整合研究 營收`, `聯發科 2025Q4 整合研究 法說會：AI` or `台積電 2025Q4 整合研究 外部資料 總經 估值` in a new conversation. Use `截至 YYYY-MM-DD` with 整合研究 for an explicit cutoff. External snapshots are dated separately, not quarter-end values. FRED is not vintage data. Watch for individual source errors and check actual SQLite coverage.
- 300 questions are generated locally from pinned issuer releases, calls and a 2026-12-30 TWSE snapshot. The build fails closed without the matching original market snapshot. Each of six groups has 50 cases, with shared source documents and templated questions, not independent held-out issuers. Calls with unknown posting date have null cutoff. The suite is distinct from `finance_judge.py --limit 51` on the older component benchmark.
- `run_gold_graph.py` needs LM Studio `local_model` on localhost:1234 and an isolated process without RAG_AS_OF. It uses the original question and cutoff, never the reference answer as input, and resumes completed JSON cases under `.financial_data/gold-runs/`. Errors are retained; move individual failed files aside to retry. Start a fresh folder after code, SQLite snapshot or model changes. Numeric mentions, citations and refusal flags are diagnostics, **not** a semantic correctness score.
- `architecture_bench.py` compares 24 revenue questions, not all 300. Naive uses unrestricted dense retrieval; advanced filters issuer/quarter and combines dense with BM25 via reciprocal rank fusion; agentic retries missing values with extra verified rows; financial_graph adds the explicit research route and uses LangGraph with SQLite and Chroma. First three are controlled retrieval pipelines sharing a verifier, not three general LLM agents. Different evidence budgets; latency includes query embedding where used. An abstention is not a fabricated amount.

## Financial corpus / 金融研究資料庫

Run `python filing_store.py` from the repo in py313 with the multilingual MiniLM model cached, or pass a trusted JSON manifest path. SQLite stores revisions; Chroma stores normalized vectors. This isolated research index does not replace the existing chat index. Text PDFs and UTF-8 text are supported; verify complex tables separately.

在專案根目錄執行 `python filing_store.py` 匯入內附三份 PDF；`python filing_store.py .financial_data/manifest.json` 匯入其他資料。清單為 JSON 陣列，每筆含 `ticker`（字串）、`period`（2025Q4）、`kind`（earnings/transcript/slides/filing）、`language`（en/zh）、`url`、`path`（專案內）及 `published`（YYYY-MM-DD 或 null，未知日期不供歷史查詢）。每公司、季度、種類、語言代表一個版本序列。清單需先核對來源與日期，僅匯入可信 PDF。解析文字與換行，不保證還原所有表格或掃描頁。失敗記在 SQLite failures，修復後重跑。`.financial_data/` 不進 Git，仍可能被雲端同步；此庫非對話庫。

Opt in before starting the agent: `set RAG_FILING_STORE=1` (Windows cmd). `set RAG_AS_OF=2025-12-31` pins a date-filtered snapshot for filing retrieval only, not conversation history or model knowledge. Restart after ingestion. Clear both variables to restore the default index.

在 Windows cmd 設定上述變數後啟動 Agent，可用新索引。日期限定只作用於財報檢索，請另開新對話。內附檔未核實公告日，指定歷史日期時會排除。台積電與聯發科部分英文首頁表格依欄位還原，單季任務在向量 Top-K 之外補入符合的表格列，保留衝突檢查。未支援版型只保留原始文字。

### Official sources / 官方資料與驗收

```bat
python sources_tw.py
python filing_store.py .financial_data/manifest.json
python audit_filings.py
python financial_market.py sync
python check_research_graph.py
```

The downloader validates 2023–2025 earnings releases (TSMC via SEC, MediaTek via IR) and available MediaTek transcripts. It reuses cached files. `--tsmc-transcripts` opts into attempting TSMC IR; access denial stops further requests to that host. Partial coverage is reported, not filled in. Check issuer terms before redistributing anything. `audit_filings.py` checks imported records, not completeness of the catalog. The six graph checks target this particular snapshot and its known gaps. TWSE monthly revenue and valuation use a separate local SQLite file; the first observation date is not backdated. The graph accepts explicit source requests, not automatic fusion of unrelated sources.

首批 2023Q1–2025Q4 的兩家公司共 24 份業績新聞稿，不等同 24 份完整財務報告。另收錄聯發科 11 份逐字稿；2023Q3 連結錯季已排除，台積電官網拒絕存取。`sources_tw.py` 會沿用已驗證的本機快取，非自動偵測官網更正。逐字稿未確認發布日期，歷史查詢排除。TWSE 只在執行 sync 時觀測，不能以資料月份倒推公告日。以下範例在啟用新索引後使用：

- `台積電 2023Q1 至 2025Q4 營收趨勢`：最早幾季可能缺更早比較基期。
- `聯發科 2023Q1 至 2025Q4 法說會逐字稿：AI`：逐季列第一個關鍵字命中、原文頁與連結，非管理層結論。
- `台積電 TWSE 快照 2026-12-30`：請改為實際觀測日，日期不得超過 RAG_AS_OF 限制。快照資料保存在 `.financial_data/market.sqlite3`。

### Quarterly retrieval benchmark / 跨年度檢索實驗

Run `python bench_releases.py` after `python audit_filings.py`. The 24 questions use known ticker, quarter and metric. Scores measure verified numeric extraction, not raw vector relevance, planner quality or end-to-end latency. The reference amount is checked against the same issuer release, not an independent provider. The file `.financial_data/release-benchmark.csv` records each setting, date, source and timing. The before-release control expects no documents in this particular corpus.

首批 38 份文件，1,372 個可見片段。先限定公司與季度，再檢索。完整索引的純向量 Top-5 / 10 / 20 分別核對成功 14 / 19 / 24 題（各 24 題）；補入已驗證數值列後均為 24 題。公告前一天與公告日另測 Top-5；前一天兩種方法都正確拒答 24 題，當日純向量 22 題、補列 24 題。以日為單位，不能模擬公告當日盤中時序。補列會增加讀取量；時間只計查詢與取值，不含向量編碼、模型和 UI。這不是 240 道不同題目，也不代表所有金融問題都能答對。

### Finance benchmark v1 / 金融元件基準

`python finance_bench.py` checks two pinned PDFs, builds an isolated index and writes `.financial_data/bench-{vector,hybrid}-{5,10,20}.json`. 60 component cases share nine source rows. Company, metric, period and operation are supplied; this is NOT an end-to-end or RAGAS score. Timings exclude embedding, planner and LLM. Hybrid retrieves extra checked rows beyond K.

60 題來自兩份 2025Q4 英文文件的 9 列及比較欄，不是 60 份獨立證據。27 題查值、18 題跨季差額／百分點、6 題跨公司差額、9 題日期拒答。拒答只驗未知公告日排除，不代表所有時間洩漏已解決。數值以新台幣百萬元或百分率比對，另核對頁碼、檔名及原文。結果僅適合比較檢索與計算，不能外推至其他公司或法說會。

`python finance_judge.py --limit 2` runs a local RAGAS pilot after the benchmark. Use LM Studio on 127.0.0.1:1234 with `gemma-4-e2b-it` exposed as `local_model`. It evaluates the two current-quarter revenue lookups by default, not all 60 cases. Missing scores fail the run; see the per-metric CSV files under `.financial_data/`.

評分使用元件輸出與完整檢索片段，不是生成報告。拒答另由程式核對。使用 `--limit 51` 可跑完基準的非拒答題；與原有 52 題不同，不能直接比較。生成式裁判的忠實度評分不能取代幣別、倍率及原文核對。

## Quick start / Windows 一鍵啟動與資料庫設定

On Windows, double-click **`start_chainlit.bat`**. It activates `py313`, initializes SQLite when needed and starts Chainlit on loopback. The first launch prompts for the `local` account password. This is a login password, not database encryption.

### 首次啟動

1. 確認已建立 Conda 環境 `py313` 並依下方安裝說明裝好套件。要進行財報問答，先開啟 LM Studio 的模型服務（`http://127.0.0.1:1234`），並確認已有 Chroma 財報資料。腳本不負責啟動模型或重新匯入財報。
2. 在檔案總管雙擊專案根目錄的 **`start_chainlit.bat`**。腳本會切換到專案目錄並啟用 `py313`。SQLite 是檔案型資料庫，不需另裝或啟動資料庫伺服器。
3. 若 `history.sqlite3` 不存在，腳本會自動建立檔案和資料表。若檔案已存在但尚未設定帳號，也會引導你設定 `local` 的密碼。請在終端機輸入兩次相同密碼（UTF-8 12–72 bytes，輸入時不顯示）；長度不符或兩次不一致會重新詢問。按 `Ctrl+C` 可取消，下次再啟動即可繼續。
4. 等待瀏覽器開啟，或前往 <http://127.0.0.1:8000>。使用帳號 `local` 和剛設定的密碼登入。左側可查看歷史對話。

### 每次啟動與關閉

- 之後仍雙擊同一個 `.bat`，沿用原密碼與對話。請保留終端機視窗，結束時按 `Ctrl+C`。若不想自動開瀏覽器，執行 `start_chainlit.bat --headless`。
- 若找不到 Conda，請在 Anaconda Prompt 執行 `conda activate py313`，切到專案目錄後再執行 `start_chainlit.bat`。若資料庫鎖定或無法讀取，請先關閉其他實例、檢查同步與檔案權限，**不要刪除原檔重試**。
- **重設登入密碼**：先停止 Chainlit，在專案目錄的 `py313` 環境執行 `python chat_history.py --reset`，依提示重新輸入兩次，再啟動。原有對話保留，舊登入失效。
- 不用批次檔時，在已啟用 `py313` 的專案目錄執行下列兩行。`--ensure` 只初始化尚未完成的設定，不會重設現有密碼。

```bash
python chat_history.py --ensure
python -m chainlit run app.py -w --host 127.0.0.1
```

### 本機歷史對話與安全性

- 個人單帳號版，僅供本機使用。登入密碼不會加密 SQLite 檔案，有本機檔案存取權的人仍可讀取對話。
- 第一則問題作為標題。左側歷史列表可搜尋、改名、刪除；點選可回看問答及研究步驟，接續提問。只有已完成的問答會還原為模型上下文，最近回答的已驗證證據供後續追問。新對話不沿用舊證據。不會補回過去未保存的對話，不保存附件。
- 預設使用 repo 根目錄的 `history.sqlite3`（與 `app.py` 同層），`.gitignore` 排除資料庫及其 WAL、SHM、journal。可預先設定 `RAG_HISTORY_DB` 指向本機檔案，設定密碼及啟動時須使用同一路徑。與 Chroma 分開，不需重新匯入財報。
- SQLite 檔內含明文問答、查詢證據、登入簽章密鑰及 bcrypt 密碼雜湊。請限制檔案存取權限，不要加入 Git 或分享。若 repo 位於 SynologyDrive，請另將資料庫及其附屬檔排除同步；Git 忽略規則不會阻止雲端同步，避免多台裝置同時開啟。停機後再備份；刪除對話會一併刪除資料列及證據，不代表安全抹除磁碟或既有備份。
- 回歸測試：`python -m pytest tests/test_chat_history.py -q`，使用獨立測試資料庫。

## Project Overview

This project is an independently developed prototype for portfolio presentation and technical capability demonstration.

It explores local Retrieval-Augmented Generation (RAG) and Agentic RAG workflows for retrieving and comparing information from corporate financial reports across Taiwan and U.S. equity markets.

![Repo's Agentic RAG flow](./screenshots/agentic-rag-flow-financial-report-en.jpg)
![Repo's Agentic RAG Architecture](./screenshots/agentic-rag-architecture-financial-report-en.jpg)
[![Agentic RAG Demo Video](http://img.youtube.com/vi/OMk06F71ruU/0.jpg)](https://www.youtube.com/watch?v=OMk06F71ruU "Agentic RAG YouTube Demo")
[![RAG Demo Video](http://img.youtube.com/vi/IZwksbgmWEw/0.jpg)](https://www.youtube.com/watch?v=IZwksbgmWEw "YouTube Demo")

![Multi-turn Conversation](./screenshots/multirounds-chat-terminal.png)

### Notice

This project is under active development and is not a production-ready system.

## Prerequisites

1. Install **LM Studio** and load a compatible local instruction model such as **Gemma4-E2B-Instruct**. Enable **Developer → Server API** and make the OpenAI-compatible API endpoint accessible through localhost, for example:

   ```text
   http://127.0.0.1:1234
   ```

2. Install NVIDIA CUDA 13.1 or 12.6 if GPU acceleration is required.

3. Install Python 3.13.

4. Install the required Python packages:

   ```bash
   pip install -r requirements.txt
   ```

5. Configure the `pipeline.ingest_pdf(...)` parameters at the end of `financial_ingestion_advanced.py` for each financial report before building the local ChromaDB knowledge base.

## Usage

Start the Chainlit interface:

```bat
start_chainlit.bat
```

## Financial analyst

Phase 12: `TSMC and MediaTek 2025Q4 investment research report` builds a cited Markdown report with a thesis, conditional bull/base/bear cases, risk, valuation and evidence gaps. Download the `.md` file from the current Chainlit response. The history stores the text, not a durable attachment. `.files/` is ignored by Git, not encrypted. To include pricing scenarios, use one company and append the Phase 10 parameters. Evidence confidence is a coverage heuristic, not a probability of gain.

Phase 11: `TSMC autonomous research 2025Q4` plans local studies, inspects the latest requested filing, follows gaps back to available comparative periods, checks conflicts and tests the opposing case. Rule-based, bounded by the local filing inventory; not a web crawler.

Phase 10: P/E, P/B and FCFE DCF. **Hypothetical inputs only**, not market quotes: `TSMC 2025Q4 valuation price=TWD120 shares=100000000 ttm_eps=TWD10 bvps=TWD20 fcfe=TWD1billion growth=4% discount=9% terminal=2% years=5 bear=1% bull=7% step=1%`. Supply annual equity cash flow, or explicitly opt into `fcfe=ttm_fcf` as a proxy.

Phase 9: `TSMC guidance vs actual 2025Q4` checks dated guidance against same-basis actuals and quotes management and risk disclosures. Earnings calls require indexed text with identifiable speakers; there is no live transcript feed.

Phase 8: `TSMC MediaTek peer comparison 2025Q4` compares same-period revenue, margins and YoY growth. The median represents only the named sample. No currency conversion or ranking incomplete samples.

Phase 7: `TSMC 2025Q4 financial health` reports profitability, leverage, liquidity, cash flow and efficiency. Quarterly ROE/ROA require net income and two consecutive balance sheets; no annualization.

Phase 6: `TSMC 2025Q4 last 4 quarters revenue trend` uses local filings, exact prior quarters and YoY baselines. Missing periods are not interpolated.

Ask `Analyze TSMC 2025Q4 performance, growth drivers and risks.` The rule-based router distinguishes quantitative, qualitative and hybrid questions. For one company and quarter, the analyst scans matching Chroma chunks once and dispatches parallel LangGraph sections. Numeric claims reuse the financial fact parser; qualitative sections use explicit statements, with limited template-based interpretation. Missing sections are marked separately. When both driver quotes are verified, the local model drafts a Chinese contrast. Python checks known factors against each clause’s source, then the same model reviews the draft in a fresh request. Only approved text appears with both citations. Unsupported phrasing, timeout or rejection leaves the original report intact. This limited vocabulary and same-model review cannot guarantee correctness.

## Current Scope

The current prototype focuses primarily on **financial-report retrieval, evidence validation, numerical comparison, and multi-turn financial Q&A**.

It does not yet attempt to provide comprehensive qualitative investment research, valuation recommendations, or investment advice.

## Features

### ✅ Core RAG Pipeline

1. **Financial document ingestion**

   * Extracts financial-report content and tables into Markdown.
   * Supports fixed-size chunking with overlapping sliding windows.
   * Supports OCR-based fallback for scanned or layout-heavy documents.

2. **Query processing and multi-turn conversation**

   * Rewrites or contextualizes follow-up questions into standalone queries.
   * Resolves conversational references such as companies, periods, and previously discussed subjects.
   * Uses structured outputs where appropriate for downstream processing.

3. **Stock entity normalization**

   * Converts company names, aliases, nicknames, and stock symbols into canonical ticker representations.
   * Supports Taiwan and U.S. equity naming conventions.

4. **Metadata-aware retrieval**

   * Uses metadata filters such as ticker, year, and quarter to constrain vector retrieval to the intended reporting scope.

5. **Idempotent vector upsert**

   * Uses deterministic vector IDs based on:

   ```text
   Market-StockTicker-Year-Quarter-ChunkIndex
   ```

   This allows repeated ingestion without creating duplicate vector records for the same chunks.

6. **Separation of knowledge-base data and conversational state**

   * ChromaDB stores the persistent financial-report knowledge base.
   * Conversation state is managed separately by the application layer.

7. **Chainlit GUI**

   * Provides an interactive browser-based chat interface.
   * Displays Agentic RAG execution stages in collapsible steps.
   * Supports multi-turn conversations.

### ✅ RAG Evaluation with RAGAS

A local RAGAS evaluation workflow has been implemented with the following metrics:

* Faithfulness
* Factual Correctness
* Context Recall

The current local judge model is:

```text
qwen3.5-9b
```

Evaluation datasets, intermediate retrieval results, and evaluation outputs are stored under:

```text
RAGAS_folder/
```

### ✅ Agentic RAG with LangGraph

The `agentic-flow` branch extends the original RAG pipeline into a stateful Agentic RAG workflow implemented with LangGraph.

Current workflow:

```text
User Question
    ↓
Contextualize Question
    ↓
Intent Router
    ↓
Research Planner
    ↓
Evidence Reuse Checker
    ↓
RAG Executor
    ↓
Evidence Checker
    ↓
┌─────────────────────────────────────┐
│ proceed                             │
│ retrieve again                      │
│ regenerate unsupported answer       │
│ stop after retry limit              │
└─────────────────────────────────────┘
    ↓
Calculator
    ↓
Report Writer
    ↓
Final Answer
```

Implemented Agentic RAG capabilities include:

1. **Conversation contextualization**

   * Converts follow-up questions into standalone research questions.
   * Preserves company, reporting period, metric, and comparison constraints from previous turns when appropriate.

2. **Intent routing**

   * Classifies questions into:

     * `single_company`
     * `peer_comparison`
     * `industry_research`
     * `general_financial_question`

3. **Automatic research planning**

   * Decomposes a financial research request into independent retrieval tasks.
   * Separates multi-company comparisons into company-level research tasks.

4. **RAG task execution**

   * Executes generated research tasks against the existing financial-report RAG pipeline.
   * Applies company and reporting-period metadata filters before vector retrieval.
   * ✅ **LangGraph-native Fan-out / Fan-in (completed)**: `Send` dispatches independent research tasks to parallel `research_task_worker` branches. `fan_in_gate` checks the combined results before routing the next step.
   * Parallelized financial-report ResearchTasks with Python asyncio and worker threads, cutting research-stage latency by 32% and end-to-end latency by 24% versus sequential execution.


5. **Evidence validation**

   * Evaluates whether retrieved evidence is sufficient to support the requested answer.
   * Identifies missing or weak evidence.
   * Prevents unsupported generated answers from directly reaching the final report.

6. **Controlled retry loops**

   * Supports additional retrieval when evidence is insufficient.
   * Supports answer regeneration when an answer is not supported by retrieved evidence.
   * Applies retry limits to prevent infinite Agentic loops.

7. **Validated evidence reuse**

   * Reuses evidence that passed validation in previous conversation turns when company, period, and topic still match the new research task.
   * Avoids unnecessary repeated vector retrieval for suitable follow-up questions.

8. **Deterministic calculator tool**

   * Detects when a user explicitly requests a numerical difference.
   * Uses the LLM only to identify calculation operands.
   * Performs unit normalization and arithmetic in Python rather than relying on LLM arithmetic.
   * Current supported operation:

   ```text
   difference
   ```

9. **Report generation**

   * Produces the final response only after the evidence-validation and calculation stages have completed.

10. **Agent execution visibility in Chainlit**

    * Displays major LangGraph nodes and intermediate results through nested/collapsible execution steps.
    * Keeps the final answer readable while still allowing the execution process to be inspected.

## Architecture Highlights

### 1. Document Parsing with Strategy Pattern and Graceful Fallback

Financial document extraction is abstracted behind a common `DocumentExtractor` interface.

The current strategy is:

```text
Anydoc
   ↓ parsing failure / insufficient extracted content
Docling
```

The system first attempts document extraction using [Anydoc](https://github.com/firecrawl/anydoc).

If parsing fails or the extracted content is insufficient, the pipeline automatically falls back to [Docling](https://github.com/docling-project/docling), which provides OCR and layout-aware document processing.

This design allows additional document parsers to be introduced without tightly coupling them to the ingestion pipeline.

### 2. Adapter-Style Normalization for Tickers and Database Metadata

The retrieval pipeline separates user-facing stock representations from the ticker format stored in the vector database.

Entity normalization supports:

* ticker symbols
* formal company names
* aliases
* commonly used company nicknames
* market-specific ticker representations

The retrieval layer adapts normalized company entities into the metadata format required by ChromaDB.

### 3. Graceful Degradation in Query Processing

The non-Agentic RAG pipeline first attempts LLM-based structured query decomposition.

If structured parsing fails—for example, because the local model returns Markdown or invalid JSON—the system can fall back to simpler query rewriting, entity normalization, and vector retrieval instead of immediately terminating the request.

### 4. Evidence-Gated Agentic Workflow

The Agentic RAG workflow does not directly trust the first generated answer.

Retrieved evidence is checked before the system decides whether to:

```text
proceed
retrieve_again
regenerate_answer
stop
```

Both retrieval and regeneration paths have bounded retry counts to prevent infinite execution loops.

### 5. LLM Planning + Deterministic Execution

For numerical operations, the LLM is responsible for understanding user intent and identifying operands, while Python performs unit normalization and arithmetic.

This separates probabilistic language understanding from deterministic computation.

## Main Files

### Core RAG

* `myrag_module.py`

  * Core financial RAG service
  * Vector retrieval
  * Metadata filtering
  * Query decomposition and rewriting
  * LM Studio integration

* `financial_ingestion_advanced.py`

  * Financial-report ingestion pipeline
  * Anydoc / Docling fallback
  * Chunking
  * Embedding generation
  * ChromaDB upsert

* `entity_normalizer.py`

  * Company-name and ticker normalization

* `rag_event.py`

  * Structured RAG event representation

* `rag6_practice.py`

  * RAG execution example

### Agentic RAG

* `agent_state.py`

  * LangGraph shared state definition

* `agent_node.py`

  * Agent nodes
  * Research planning
  * Evidence reuse
  * Evidence validation
  * Retry logic
  * Calculator
  * Report writer

* `agent_graph.py`

  * LangGraph graph definition
  * Conditional routing
  * Retry loops

* `app.py`

  * Chainlit Agentic RAG user interface
  * Conversation history
  * Validated evidence persistence across turns
  * Agent execution-step visualization

### Evaluation

* `RAGAS_folder/ragas_generate_dataset.py`
* `RAGAS_folder/evaluate_ragas.py`
* `RAGAS_folder/base_dataset.json`

### Tests

The project also contains dedicated tests for major Agentic workflow components, including:

* intent routing
* Agent graph execution
* answer regeneration loops
* retrieval retry loops
* evidence reuse
* calculator behavior

## Planned Enhancements

The following capabilities are not yet implemented or are outside the current MVP scope:

1. **HyDE — Hypothetical Document Embeddings**

2. **Extend research routing**

   * Extend multi-company and multi-quarter research to more aliases, languages and non-calendar fiscal years.

3. **Hybrid retrieval**

   * Dense vector retrieval
   * BM25 / lexical retrieval
   * Re-ranking

4. **Financial terminology normalization**

   * Centralized normalization for financial metrics, aliases, abbreviations, and equivalent terminology.

5. **Additional deterministic financial tools**

   * Extend the existing ratios, growth, percentage-point and peer tools to FX-adjusted comparisons and restatements.

6. **More advanced qualitative research**

   * Broaden the existing fundamental and management checks to more statement layouts and sources.
   * Business and industry interpretation

7. **Multi-hop Agentic RAG evaluation**

   * Evaluate retrieval and answer quality for questions requiring multiple pieces of evidence.

8. **Broader financial-report coverage**

   * Additional companies
   * Additional quarters
   * Additional Taiwan and U.S. equities

## System Requirements

The project is designed to run locally.

The current development environment has been validated on a laptop equipped with:

* NVIDIA RTX 4080 Laptop GPU
* 64 GB system memory
* Python 3.13
* LM Studio
* Local LLM inference
* ChromaDB

The prototype has been tested with local Gemma-family models.

GPU acceleration is recommended for embedding generation, document processing, and local LLM inference.

CPU-only execution is possible for some components but will be significantly slower.

## FAQ

### 1. How are financial-report tables parsed?

Documents containing structured contextual tables are first processed using **Anydoc**, which preserves the extracted content in Markdown.

### 2. What happens with scanned financial reports?

If Anydoc fails or extracts insufficient content, the pipeline falls back to **Docling**, which supports OCR and layout-aware processing.

### 3. What data is currently included in the knowledge base?

The current demonstration knowledge base primarily contains 2025 Q4 financial reports for:

* TSMC (`2330`)
* MediaTek (`2454`)

The repository also contains financial-report samples used during development and testing.

### 4. Which RAGAS version is used?

RAGAS v0.4.3 caused compatibility issues in the local evaluation environment.

After debugging the integration, the evaluation environment was downgraded to:

```text
RAGAS v0.4.1
```

### 5. Why is Qwen thinking disabled during RAGAS evaluation?

When using Qwen3.5 through LM Studio as the local judge model, thinking mode may consume a large portion of the output-token budget and repeatedly exceed the configured maximum output length.

For this reason, thinking is disabled during the RAGAS judge workflow.

### 6. Current RAGAS Evaluation Results

For the separate financial benchmark, see [validation](RESEARCH_VALIDATION.md). The default view samples five candidates across sources. `--used` scores only evidence recorded at execution, not retrieval rank. Numeric recomputation and quotation matching do not grade causal explanations.

Comparison between `top_k = 5` and `top_k = 10`:

```text
top_k = 5
========================================
RAGAS Evaluation Summary
========================================
faithfulness             : 0.5338
factual_correctness      : 0.2112
context_recall           : 0.6587

----------------------------------------

top_k = 10
========================================
RAGAS Evaluation Summary
========================================
faithfulness             : 0.5894
factual_correctness      : 0.2142
context_recall           : 0.7320
```

Increasing `top_k` from 5 to 10 improved both Faithfulness and Context Recall in the current evaluation dataset, although Factual Correctness remained relatively low and requires further investigation.

## Known Limitations

1. The current project is a prototype and has not been designed for production-scale multi-user deployment.

2. Some underlying RAG service state is not yet fully isolated for concurrent multi-user scenarios.

3. The calculator supports differences, growth, ratios and other validated operations; unsupported units and mixed currencies require additional evidence.

4. Evidence reuse currently uses rule-based matching of company, reporting period, and financial topic.

5. The knowledge base is intentionally small and intended for architecture demonstration rather than broad market coverage.

6. The project currently focuses on retrieving and comparing reported financial information rather than providing investment recommendations.

## License

AGPL-v3

## Key Document Processing Packages

1. [Anydoc](https://github.com/firecrawl/anydoc)
2. [Docling](https://github.com/docling-project/docling)

```bibtex
@techreport{Docling,
  author = {Deep Search Team},
  month = {8},
  title = {Docling Technical Report},
  url = {https://arxiv.org/abs/2408.09869},
  eprint = {2408.09869},
  doi = {10.48550/arXiv.2408.09869},
  version = {1.0.0},
  year = {2024}
}
```


---

# 台美股公司財報 RAG 產品雛形

## 專案概述

本專案為獨立開發的作品集專案，用於展示 RAG、Agentic RAG、LLM 應用與 Python 系統整合能力。

專案探索如何在地端建立台股與美股公司財報的 Retrieval-Augmented Generation（RAG）與 Agentic RAG 環境，用於財報資料檢索、跨公司比較與多輪金融問答。

![本產品 Agentic RAG 流程](./screenshots/agentic-rag-flow-financial-report-zh.jpg)
![本產品 Agentic RAG 架構](./screenshots/agentic-rag-architecture-financial-report-zh.jpg)
[![Agentic RAG Demo 影片](http://img.youtube.com/vi/OMk06F71ruU/0.jpg)](https://www.youtube.com/watch?v=OMk06F71ruU "Agentic RAG YouTube Demo")
[![RAG Demo 影片](http://img.youtube.com/vi/IZwksbgmWEw/0.jpg)](https://www.youtube.com/watch?v=IZwksbgmWEw "RAG YouTube Demo")

![多輪對話](./screenshots/multirounds-chat-terminal.png)

### 提醒

本專案仍持續開發中，目前屬於產品雛形，並非 Production-ready 系統。

## 使用前的前置作業

1. 安裝 **LM Studio**，並載入相容的本機 Instruction Model，例如 **Gemma4-E2B-Instruct**。啟用 **Developer → Server API**，並令 OpenAI-compatible API 可以透過 localhost 存取，例如：

   ```text
   http://127.0.0.1:1234
   ```

2. 若需要 GPU 加速，安裝 NVIDIA CUDA 13.1 或 12.6。

3. 安裝 Python 3.13。

4. 安裝其他 Python 套件：

   ```bash
   pip install -r requirements.txt
   ```

5. 建立財報知識庫前，修改 `financial_ingestion_advanced.py` 最後的 `pipeline.ingest_pdf(...)` 參數，設定財報檔案、股票代號、市場、年度與季度，再寫入本機 ChromaDB。

## 使用方式

啟動 Chainlit 對談介面：

```bat
start_chainlit.bat
```

## 金融分析師

Phase 12：在 Chainlit 提問 `台積電與聯發科 2025Q4 投資研究報告`，可下載含引文、正反論點、多空情境、風險、估值及證據缺口的 Markdown 報告。附件限本次連線，歷史保留文字。`.files/` 不進 Git，但不加密也不阻止雲端同步。估值情境請指定單一公司並附 Phase 10 參數。

信心等級衡量資料覆蓋度，不是投資勝率。當季八個核心項目不足四項或缺營收、毛利率年增比較時為低；有缺口或項目未齊為中；全齊且無缺口才為高。未取得足夠行情與假設時不產生價格目標。研究模式走 `quarterly_research` 分支；跨季只使用不晚於指定終點的文件，依季度而非實際公告日期篩選，不可視為無前視偏差的回測資料。

Phase 11：`自主研究台積電 2025Q4`。依公司數及問題規劃研究項目，先查本期，再依缺口及比較欄追加查核已收錄的基期，各季最多讀一次。衝突值排除，列正反證據及可推翻論點的條件。採有限規則，不會上網或無限重試。

Phase 10：本益比、股價淨值比、股東現金流折現。**純假設示範，不是行情**：`台積電 2025Q4 估值 股價=TWD120 股數=1億股 近四季EPS=TWD10 每股淨值=TWD20 fcfe=TWD10億 growth=4% discount=9% terminal=2% years=5 bear=1% bull=7% step=1%`。年度 FCFE 非公司自由現金流；若要用近四季 FCF 代理需明示 `fcfe=ttm_fcf`。未提供市價時不猜填。

Phase 9：`台積電 2025Q4 歷史財測與實績、法說會及風險分析`。依揭露季列出原文，營收、毛利率及營益率只比對可核對的同口徑實績。需先匯入法說會文字並能辨識講者，不會自動下載逐字稿。

Phase 8：`台積電與聯發科 2025Q4 同業比較`。以同季營收、毛利率、營益率、營收年增率衡量相對表現；僅列指定樣本中位數，不代表全產業。混幣不換算，樣本不全不排名。

Phase 7：`台積電 2025Q4 財務健檢` 包含獲利、槓桿、流動性、現金流及效率。單季 ROE、ROA 與總資產週轉率採相鄰季末平均存量，不年化。缺資料不以歸母淨利冒充合併淨利。

Phase 6：`台積電最近四季營收與毛利率趨勢及動能`，或 `台積電 2024Q4 至 2025Q4 營收趨勢`。依本機最新季報或指定終點回溯，最長 12 季。營收算增幅，毛利率算百分點，僅相鄰季辨識反轉。

在 Chainlit 輸入 `分析台積電 2025Q4 的營運表現、成長原因及風險`，或 `台積電 2025Q4 毛利率改善的原因是什麼？`。不需重建向量庫。

- `research_type_router` 用中英文關鍵字區分量化、質化、混合問題。一般數值題沿用原本的查詢與計算流程。
- 原有單季歸因模式限單一公司及單一季度。以公司和財報期間篩選 Chroma，讀取該季報片段後以 `Send` 平行處理各項目，再依問題順序彙整。
- 目前支援營收、毛利率、兩者的變動原因，以及明確的公司展望與風險敘述。數值使用 `extract_fact`，歸因以英文財報同句明示為主。逐項重新核對來源及數字並標示 chunk，部分原文附規則式中文解讀。
- 營收及毛利率皆有可核對的歸因原文時，本機模型才會產生對照解讀。Python 逐句核對已知動因，再由同一模型以獨立請求覆核。通過才附上兩筆引用，否則保留原報告。詞彙表有限，可能略過正確解讀；同模型覆核仍可能誤判，不能取代原文查核。
- 無法核對的項目標記證據不足，保留能回答的部分。沒有找到風險揭露不代表沒有風險。跨季、同業、估值及報告請使用上方研究問法；不提供個人化買賣指令。

## 目前產品範圍

目前產品雛形主要聚焦於：

* 財報資料檢索
* Evidence 驗證
* 數字比較
* 跨公司財報查詢
* 多輪金融問答

目前尚未以完整的質化投資研究、估值建議或投資建議作為主要功能。

## 功能特點

### ✅ RAG 核心功能

1. **財報文件匯入**

   * 將財報內容與表格轉換為 Markdown。
   * 使用 fixed-size chunking 與 overlapping sliding window。
   * 對掃描文件或複雜版面提供 OCR fallback。

2. **Query processing 與多輪對話**

   * 將追問問題改寫或 contextualize 成可獨立理解的問題。
   * 處理公司、季度與前文主詞等指代關係。
   * 在適合的階段使用 Structured Output，讓後續程式可以可靠處理 LLM 輸出。

3. **股票實體正規化**

   * 將公司正式名稱、股票代號、俗稱、綽號與別名轉換成統一的 canonical ticker。
   * 支援台股與美股不同的股票名稱表示方式。

4. **Metadata-aware Retrieval**

   * 使用 ticker、year、quarter 等 metadata filter，限制向量搜尋範圍，降低跨公司或跨季度的錯誤檢索。

5. **Idempotent Vector Upsert**

   * 使用 deterministic ID：

   ```text
   Market-StockTicker-Year-Quarter-ChunkIndex
   ```

   重複匯入相同財報時，不會因為相同 chunk 重複產生不同的向量紀錄。

6. **知識庫與對話狀態分離**

   * ChromaDB 負責持久化保存財報知識庫。
   * Conversation state 則由應用層另外管理。

7. **Chainlit GUI**

   * 提供瀏覽器形式的聊天介面。
   * 顯示 Agentic RAG 各執行階段。
   * 支援多輪對話。
   * Agent 執行過程可透過收合式步驟查看，避免中間流程影響最終回答的閱讀體驗。

### ✅ RAGAS 評測流程

已建立在地端 RAGAS 評測流程，目前包含：

* Faithfulness
* Factual Correctness
* Context Recall

目前使用的本機裁判模型：

```text
qwen3.5-9b
```

評測資料集、中間 Retrieval 結果與評測輸出位於：

```text
RAGAS_folder/
```

### ✅ 使用 LangGraph 建立 Agentic RAG

`agentic-flow` 分支將原本的 RAG pipeline 擴充為具有狀態、條件路由與自主重試能力的 LangGraph Agentic RAG。

目前流程：

```text
使用者問題
    ↓
Contextualize Question
    ↓
Intent Router
    ↓
Research Planner
    ↓
Evidence Reuse Checker
    ↓
RAG Executor
    ↓
Evidence Checker
    ↓
┌─────────────────────────────┐
│ proceed                     │
│ retrieve again              │
│ regenerate unsupported      │
│ retry 超過限制後停止         │
└─────────────────────────────┘
    ↓
Calculator
    ↓
Report Writer
    ↓
最終回答
```

目前已實作以下 Agentic RAG 功能：

1. **Conversation Contextualization**

   * 利用對話歷史，將追問解析為 standalone question，補回前文中的公司、期間、財務指標與比較條件。
   * 在適當情況保留前一輪的公司、財報期間、金融指標與比較條件。

2. **Intent Router**

   * 將使用者問題分類成：

   ```text
   single_company
   peer_comparison
   industry_research
   general_financial_question
   ```

3. **Research Planner**

   * 自動將研究問題拆解成多個獨立 Research Tasks。
   * 公司比較問題會拆成個別公司的 Retrieval Task，再由後續階段統整。

4. **RAG Executor**

   * 使用既有財報 RAG Pipeline 執行 Research Tasks。
   * 在向量搜尋前依照公司與財報期間建立 Metadata Filter。
   * ✅ **LangGraph 原生 Fan-out / Fan-in（已完成）**：透過 `Send` 將獨立研究任務分派給平行執行的 `research_task_worker`，由 `fan_in_gate` 檢查彙整結果並決定下一步。
   * 以 Python asyncio 與 worker thread 平行執行獨立財報 ResearchTask；在五次雙公司比較測試中，ResearchTask 平行執行階段相較於循序執行，平行執行的平均延遲降低時間約 32% ，端到端延遲降低約 24% 。

5. **Evidence Checker**

   * 判斷取得的 Evidence 是否足以支援回答。
   * 識別 missing evidence 與 weak evidence。
   * 避免沒有被檢索資料支持的回答直接進入最終報告。

6. **Controlled Retry Loop**

   * Evidence 不足時可重新檢索。
   * Answer 無法被 Evidence 支持時，可根據既有 retrieved context 重新產生答案。
   * Retrieval 與 Regeneration 均設有最大重試次數，避免 Agent Graph 形成無限迴圈。

7. **Validated Evidence Reuse**

   * 對上一輪已經通過 Evidence Checker 的證據進行比對。
   * 若新一輪 Research Task 的公司、財報期間與 Topic 相同，可以直接重複使用 Evidence。
   * 避免適合的 follow-up question 重複執行 Vector Retrieval。

8. **Deterministic Calculator Tool**

   * 判斷使用者是否明確要求數字差額。
   * LLM 僅負責理解計算意圖與找出 operands。
   * 真正的單位正規化與數學計算由 Python 執行，避免依賴 LLM 直接做 arithmetic。
   * 目前支援：

   ```text
   difference
   ```

9. **Report Writer**

   * Evidence validation 與必要計算完成後，再產生最終回答。

10. **Chainlit Agent Execution Visualization**

    * 可以查看 LangGraph 各 Node 的執行階段與中間結果。
    * 使用收合式步驟呈現，讓最終回答仍保持容易閱讀。

## 架構亮點

### 1. 文件解析採 Strategy Pattern 與 Graceful Fallback

財報解析器透過共同的 `DocumentExtractor` 介面抽象化。

目前執行策略：

```text
Anydoc
   ↓ 解析失敗 / 取得內容不足
Docling
```

系統會先使用 [Anydoc](https://github.com/firecrawl/anydoc) 解析文件。

若解析發生 Exception，或取得的內容不足，則自動 fallback 到具備 OCR 與 Layout Processing 能力的 [Docling](https://github.com/docling-project/docling)。

因此未來需要增加或替換文件解析工具時，不需要將解析工具與 ingestion pipeline 緊密綁定。

### 2. 股票實體與 Vector DB Metadata 採 Adapter-style Normalization

系統將使用者輸入的股票名稱表示方式，與 Vector DB 實際保存的 ticker metadata 分離。

Entity Normalizer 可以處理：

* 股票代號
* 公司正式名稱
* 公司別名
* 市場常見俗稱與綽號
* 不同市場的 ticker representation

Retrieval Layer 再將 canonical entity 轉換成 ChromaDB 查詢所需要的 metadata 格式。

### 3. Query Processing 的 Graceful Degradation

非 Agentic RAG Pipeline 會優先嘗試透過 LLM 將問題轉成 Structured Query。

如果 Structured Output 失敗，例如：

* LLM 回傳 Markdown
* JSON 格式錯誤
* Structured parsing 發生 Exception

系統不會立即終止，而可以降級到較簡單的 Query Rewrite、Entity Normalization 與 Vector Retrieval 流程。

### 4. Evidence-gated Agentic Workflow

Agentic RAG 不直接相信第一次產生的回答。

取得 Evidence 後，Evidence Checker 會先判斷下一步：

```text
proceed
retrieve_again
regenerate_answer
stop
```

Retrieval 與 Answer Regeneration 均設有 Retry Limit，避免 Agent 自主迴圈無限制執行。

### 5. LLM Planning + Deterministic Execution

數值計算流程將「語言理解」與「真正的數學運算」分開：

```text
LLM
↓
理解計算意圖
找出 operands
↓
Python
↓
單位正規化
確定性數學計算
```

讓 probabilistic LLM 負責理解問題，deterministic Python 負責需要精確性的金融計算。

## 主要檔案

### Core RAG

* `myrag_module.py`

  * 財報 RAG 核心服務
  * Vector Retrieval
  * Metadata Filtering
  * Query decomposition / rewrite
  * LM Studio 整合

* `financial_ingestion_advanced.py`

  * 財報 ingestion pipeline
  * Anydoc / Docling fallback
  * Chunking
  * Embedding
  * ChromaDB upsert

* `entity_normalizer.py`

  * 公司名稱與股票代號正規化

* `rag_event.py`

  * RAG Event 結構

* `rag6_practice.py`

  * RAG 執行範例

### Agentic RAG

* `agent_state.py`

  * LangGraph 共用 State

* `agent_node.py`

  * Agent Nodes
  * Research Planning
  * Evidence Reuse
  * Evidence Validation
  * Retry Logic
  * Calculator
  * Report Writer

* `agent_graph.py`

  * LangGraph Graph
  * Conditional Routing
  * Retry Loop

* `app.py`

  * Chainlit Agentic RAG UI
  * Conversation History
  * 跨回合保留已驗證 Evidence
  * Agent 執行階段視覺化

### Evaluation

* `RAGAS_folder/ragas_generate_dataset.py`
* `RAGAS_folder/evaluate_ragas.py`
* `RAGAS_folder/base_dataset.json`

### Tests

專案亦包含針對 Agentic RAG 主要流程的測試，例如：

* Intent Router
* Agent Graph
* Answer Regeneration Loop
* Retrieval Retry Loop
* Evidence Reuse
* Calculator

## 尚未實作 / Roadmap

目前 MVP 尚未實作，或仍預計進一步擴充的功能：

1. **HyDE（Hypothetical Document Embeddings）**

2. **擴充研究路由**

   * 擴充既有多公司及跨季研究的別名、多語系與非曆年制財季支援。

3. **Hybrid Retrieval**

   * Dense Vector Retrieval
   * BM25 / Lexical Search
   * Re-ranking

4. **金融術語正規化**

   * 建立中央化 Financial Terminology Normalization。
   * 處理金融指標的正式名稱、縮寫、別名與同義詞。

5. **更多 Deterministic Financial Tools**

   * 在比率、成長率、百分點及多公司比較上加入匯率與重編財報調整。

6. **更完整的質化金融研究**

   * 擴充基本面與管理層展望支援的版型與資料來源。
   * 公司營運與產業解讀

7. **Multi-hop Agentic RAG Evaluation**

   * 驗證需要組合多份 Evidence 才能回答的問題品質。

8. **擴充財報 Knowledge Base**

   * 更多公司
   * 更多季度
   * 更多台股與美股資料

9. **原生工具呼叫（Native Tool Calling）**

   * 在現有結構化輸出流程之外，透過 `tools` 宣告財報檢索與金融計算工具，讓模型依問題回傳 `tool_calls`，也可選擇不呼叫工具。
   * 由 Python 驗證工具名稱與參數、執行工具並回傳結果。沿用現有的原文取值、期間與幣別檢查及精確計算，不讓模型自行補算。
   * 使用 LM Studio 實測「先查財報、再算差額」與不需工具的問題，確認無效參數、證據不足或達到呼叫上限時能安全停止。

   * 實驗入口：在 Windows CMD 執行 `set RAG_FILING_STORE=1`、`set RAG_NATIVE_RELEASE=1` 再執行 `start_chainlit.bat`。只影響新對話中可由 `release_math.intent` 明確解析的新聞稿差額題。`set RAG_NATIVE_RELEASE=` 後重啟即可恢復直接運算。
   * Python 限定資料範圍與工具順序，模型可停止或請求工具。最多查一次、算一次，再由模型停止；無效或未完成時拒答。不是自由規劃的研究代理。`python -m RAGAS_folder.check_native` 以本機 `local_model` 實測問候及一題差額；加 `--offline` 使用模擬呼叫回放 76 題。兩者都需要本機 P0-4 封存，不等於完整 Graph 測試。

單季歸因：若引文不符或特定主題、展望範圍不合，最多重選一次。法說會重選可從同公司同季已讀資料補入最多 8 段主題相符的候選，不再查向量庫；原排名不變。達財測上緣不等於超過財測。模型明確拒答時不重選。詞彙檢查不能保證翻譯及因果解讀正確。

**Experimental native calls:** Only supported release differences use this opt-in path. Python validates scope, source values and operation. Set `RAG_FILING_STORE=1` and `RAG_NATIVE_RELEASE=1` before launch; unset the latter to revert. Focused attribution retries sentence selection at most once. Transcript retries may append up to eight topic matches from the same scoped document pool without another vector query. Reaching the high end of guidance is not a beat.

## 系統需求

本專案以地端執行為主要設計目標。

目前開發與驗證環境：

* NVIDIA RTX 4080 Laptop GPU
* 64 GB 系統記憶體
* Python 3.13
* LM Studio
* Local LLM
* ChromaDB

目前已使用 Gemma 系列本機模型進行測試。

Embedding、文件解析與本機 LLM Inference 建議使用 GPU 加速。

部分元件亦可使用 CPU-only 執行，但速度會明顯較慢。

## FAQ

### 1. 財報中的表格如何解析？

具有結構與上下文的財報文件會優先使用 **Anydoc** 解析，並將結果保存為 Markdown。

### 2. 掃描版財報如何處理？

如果 Anydoc 解析失敗，或抽取出的內容不足，Pipeline 會自動 fallback 到 **Docling**，使用 OCR 與 Layout-aware processing 處理。

### 3. 目前 Knowledge Base 有哪些資料？

目前 Demo Knowledge Base 主要包含：

* 台積電（TSMC，`2330`）2025 Q4 財報
* 聯發科（MediaTek，`2454`）2025 Q4 財報

Repository 內亦包含開發與測試期間使用的財報樣本。

### 4. 使用哪一個 RAGAS 版本？

RAGAS v0.4.3 在目前本機評測環境發生相容性問題。

經過除錯後，目前 Evaluation Environment 使用：

```text
RAGAS v0.4.1
```

### 5. 為什麼 RAGAS 裁判模型需要關閉 Qwen Thinking？

透過 LM Studio 使用 Qwen3.5 作為本機 Judge Model 時，Thinking Mode 容易消耗大量 Output Token Budget，導致評測過程反覆超過設定的最大 Output Token 數。

因此目前在 RAGAS Judge Workflow 中停用 Thinking。

### 6. 目前 RAGAS 評測結果

金融題庫另見[驗收說明](RESEARCH_VALIDATION.md)。預設依來源輪取五段，`--used` 只評執行時採用的證據，不代表檢索排名。數值重算與逐字引用核對均不能判定因果解讀是否正確。

`top_k = 5` 與 `top_k = 10` 比較：

```text
top_k = 5
========================================
RAGAS Evaluation Summary
========================================
faithfulness             : 0.5338
factual_correctness      : 0.2112
context_recall           : 0.6587

----------------------------------------

top_k = 10
========================================
RAGAS Evaluation Summary
========================================
faithfulness             : 0.5894
factual_correctness      : 0.2142
context_recall           : 0.7320
```

以目前 Evaluation Dataset 而言，`top_k` 從 5 增加到 10 後，Faithfulness 與 Context Recall 均提升；Factual Correctness 則僅小幅增加，仍屬於後續需要分析與改善的項目。

## 已知限制

1. 本專案目前為 Prototype，尚未以 Production-scale 多使用者部署為設計目標。

2. 部分底層 RAG Service State 尚未針對 Concurrent Multi-user Scenario 完全隔離。

3. Calculator 支援差額、成長率、比率等已驗證運算；幣別不同或單位不明時不直接計算。

4. Evidence Reuse 目前主要以 company、reporting period 與 financial topic 的 rule-based matching 判斷。

5. Knowledge Base 刻意維持較小規模，目前主要用於展示 RAG 與 Agentic RAG 架構，而非提供完整市場覆蓋。

6. 目前主要聚焦在已揭露財報資訊的 Retrieval 與 Comparison，不提供投資建議。

## 軟體授權

AGPL-v3

## 主要文件處理套件

1. [Anydoc](https://github.com/firecrawl/anydoc)
2. [Docling](https://github.com/docling-project/docling)

```bibtex
@techreport{Docling,
  author = {Deep Search Team},
  month = {8},
  title = {Docling Technical Report},
  url = {https://arxiv.org/abs/2408.09869},
  eprint = {2408.09869},
  doi = {10.48550/arXiv.2408.09869},
  version = {1.0.0},
  year = {2024}
}
```
