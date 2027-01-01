# 金融研究測試：如何解讀結果

在專案根目錄使用 Windows py313，先依原有流程建立本機 SQLite、Chroma、官方原文與 `.financial_data/manifest.json`，並執行 `python gold_suite.py --check`。市場題需要對應觀測日的原始快照，重新下載最新行情無法重建舊版本。

## 明確數值與拒答

`python verify_release_graph.py` 將問題交給 LangGraph，各題建立獨立截止日快照，輸出 `.financial_data/verified-graph.csv`。此為已知問法回歸測試，不是未見題泛化測試。新路由限定啟用 Snapshot 的首輪問題。金額直接取自新聞稿或市場快照，不需要模型生成。未辨識問法回到既有流程。

- 此次 300 題中進入專用路由的 250 題：單值、跨季、同業、計算各 50 題，均通過首行結果與單位、運算元、公司、期間、來源網址比對。同業題另核對高低方向。尚未逐筆人工判讀引文是否支持全部主張。
- 48 題台幣數字誤標美元與 2 題僅憑本益比推算未來 EPS，均拒絕照算並通過理由訊號檢查。只有兩種錯誤型態，不能推論其他情境下的拒答表現。
- 250 題已暖機的圖執行時間 P50 約 26 ms、P95 約 58 ms。計時從快照建立後開始，不含模型載入、使用者介面與後續驗算。

## 營運歸因原句檢索

`python bench_attribution.py` 產生 `.financial_data/attribution-retrieval.csv`。12 題有日期的台積電新聞稿與 38 題無確定公告日期的聯發科逐字稿。後者只測不限日期的檢索。公司、季度與來源類別由問題解析，檢索完才查對原文，同網址及指定頁次內須包含完整參考句（忽略空白、大小寫與軟連字）。

以 K=5、10、20 順序列出命中題數，每欄分母都是同一批 50 題：

- 全庫向量：15、17、24。
- 限公司／季／文件類型向量：30、36、40。
- 限範圍向量與 BM25 以 RRF 融合：21、29、33。
- 限範圍向量加同頁相鄰原文：33、39、46。每個候選最多補左右各一段，僅在重疊相符時串接；額外讀取並非相同片段預算。此組為實驗，不會改寫現有生成式回答。

最後一組 K=20 未中 F226、F234、F237、F244。單句完整命中不代表答對；未命中也可能有等價證據。不同設定不可加總為獨立問題數。

## 全題生成流程

啟動 `local_model` 後以獨立程序執行 `python run_gold_graph.py --run-label gemma4-e2b-16k`。模型、提示配置或推理參數更動時換標籤。新資料夾按題庫、各日可見文件、專案根目錄 Python、測試入口及其他 SQLite 主檔等隔離；請在資料庫停止寫入且 WAL 已合併後執行。不得合併改版前 16 碼資料夾與新版結果。錯誤題重試；已完成題核對題目、日期、類別與 ID 後續跑。輸出訊號不是 RAGAS 成績。完整 300 題生成結果及人工或裁判評分另計，不可用上述兩組測試相加替代。
## 實際採用證據與獨立核對（P0-2～P0-4）

在 Windows py313 專案根目錄，以同一個 `local_model`（Gemma 4 E2B IT、16384 context）執行。先確認 `RAG_ANALYST_MODEL` 未設定。下列為本次標籤；更換資料、程式或模型要改用新標籤，不覆寫歷史結果。

```bat
python -B -m RAGAS_folder.matrix --label p02trace1 --strategies financial
python -B -m RAGAS_folder.trace_report matrix-p20b-financial matrix-p02trace1-financial
python -B -m RAGAS_folder.trace_holdout
python -B -m RAGAS_folder.calibration export .financial_data/p04-blind.json --run matrix-p02trace1-financial --used --exclude-p21 --seed 42
python -B -m RAGAS_folder.score_graph matrix-p02trace1-financial --used
python -B -m RAGAS_folder.paired_report matrix-p20b-financial matrix-p02trace1-financial --used
python -B -m RAGAS_folder.calibration compare .financial_data/review-p04.json --run matrix-p02trace1-financial --used --exclude-p21 --seed 42
```

- `contexts` 保留原始候選順序；預設 RAGAS 仍依來源輪取五段，並非純向量排名。`trace` 僅在金融組矩陣評測啟用，於取值或選句時記錄，不從參考答案回填。財報記頁碼與版本，行情記快照摘要及觀測日；未採用證據則留空。`evidence_id` 依內容與欄位計算以便辨別異動，不是來源真偽保證。
- `--used` 先核對來源、可見日期和片段，另存 `ragas-used-v1`，不覆蓋 `ragas-v1`。無選句的拒答只評不依賴原文的兩項；其餘三項缺值不補零。採用片段的精確度不能解讀為原始檢索排名品質。匯出表單與比對必須使用同一組參數；`--exclude-p21` 排除首輪盲評 25 題。
- `trace-coverage-v2.csv` 保留舊報表原值，新增 `five_decimal`、`used_decimal` 比較等值數字（例如 42 與 42.0，非單位轉換）。其中 `five_literal`、`used_literal` 只查運算元數值或完整參考引句是否出現，不能判定語意。`finance_check.evaluate` 另依實際答案格式、單位、方向、運算元、重算結果或逐字引文與頁碼評分，不把數值驗證與歸因正確率合成一個分數。`trace_holdout` 只測額外公司在同一行情快照的市場路由，非跨季泛化證明。

### P0 驗收紀錄（不以自動分數取代人工判斷）

- P21 原人工評分 25 題，每類 5 題；125 項配對中，事實正確性平均絕對差 0.564。數值直查五題人工均為 1、裁判均為 0。該指標只讀答案與參考答案，改片段不會修正其評分方式。
- 新金融組 300 題：200 題數值輸出與原版相同，均通過順序、金額、單位、結果重算及來源核對。相同新紀錄中，舊五段與採用證據的全部運算元等值覆蓋為 120/200、200/200；字面覆蓋 115/200、191/200。P21 部分給分的 9 題均由未命中轉為命中，不回填人工分數。
- 50 題歸因有 43 題逐字一致、6 題未作答、F245 全半形逗號不同。完整參考句命中 33/50 → 27/50，選句可能只節錄或引用其他句子。只有 F201 回答與舊版不同。50 題預期拒答兩版均拒答。另測八家未入題庫公司，觀測日 24/24 有據、提前一天 24/24 拒答；僅單日行情。
- 配對報表以各指標兩邊都有分數的題目為分母；執行中產生的報表只代表當下進度。第二輪人工抽樣不含 P21 舊題，兩輪不能視為同題前後測。移除 `--used` 可退回輪取五段，別把兩種評分混寫。

## 配對比較與五項 RAGAS

請在 repo 根目錄執行，下列 RUN_KEY 使用生成程序印出的資料夾名稱，不含路徑。配置與分數皆需保留在本機。生成與評分共用 GPU 時，延遲不可當成單一服務的效能數據。

1. 修正版先跑 `python run_gold_graph.py --run-label corrected-gemma4-16k --direct`，再以相同標籤去掉 `--direct` 續跑生成題。前者只選具明確規則的問題。全程凍結資料、程式及模型設定。
2. 舊版先用 `git archive --format=zip --output=.financial_data/base.zip 1fcf92e -- "*.py"`，以 `python -m zipfile -e .financial_data/base.zip .financial_data/replay-1fcf92e` 解到乾淨目錄，`python -m RAGAS_folder.replay_baseline` 會核對檔案並用新版觀測器另跑舊圖。原先的舊答案未存檢索紀錄，不可把重跑取得的原文套用在原先的回答上。
3. 分別執行 `python -m RAGAS_folder.score_graph RUN_KEY`，每題每個指標寫檢查點。評估實際回答（含錯誤拒答）；預期拒答另驗。實際取回的候選按版本輪取、最多五段，不是模型最後挑中的證據，也不等於全庫召回率。缺原文不算三項依賴原文的指標。裁判與生成使用同一個 local_model，Answer Relevancy 使用本機多語 MiniLM；更換裁判須另建結果目錄。單題先用 `--limit 1`。
4. `python -m RAGAS_folder.paired_report BEFORE_KEY AFTER_KEY` 只比較同題有效數據，列各指標實際分母。`mentioned_number` 僅為有無出現數值，`refusal_signal` 只檢查拒答訊號。若裁判否決核對正確的數字，保留兩份結果，複查標準答案是否缺乏主詞、時間及口徑，不為了分數調整標準答案。
## 同題四策略與原文核對

在 Windows py313 根目錄啟動本機 `local_model`（Gemma 4 E2B IT、16384 context），離線 embedding，使用全新標籤執行 `python -m RAGAS_folder.matrix --label p20b`。相同環境及標籤可續跑。`python -m RAGAS_folder.matrix_report p20b` 同時列各自已完成及交集，未滿四組各 300 題回傳非零。重跑裁判可用 `python -m RAGAS_folder.score_graph matrix-p20b-financial`。評估時金融圖的 SQL 與直接計算能力是策略的一部分，不是同工具預算的純檢索實驗。

- naive：日期內全庫向量前五；advanced：問題解析篩選、候選 20 中 BM25 與向量排名融合取五；agentic：增加缺季補查、各期首筆保障及單季歸因鄰片擴展。前三者共用問答提示，純文件型基線無結構化市場工具。financial：實際 LangGraph、日期快照、TWSE、財務公式與原文驗證。非舊版 24 題測試的直接擴樣。
- 單季具名法說會或新聞稿問題先依發行人、季度、文件類別檢索，跨公司合作問題以文件主體為準。只補同版同頁相鄰且重疊 120 字相符的文字。模型選段與摘錄須能核回該段，否則拒答。引文存在不保證因果正確或講者可靠，仍需逐筆評估。命中完整參考引文不等於回答正確。
- 逐題記錄 Chroma 讀取數與成功的 OpenAI SDK 呼叫用量。不包含 embedding、裁判、失敗呼叫成本。每次取樣後等待 0.5 秒，nvidia-smi 數字為整張卡已用 MiB，不是單程序獨占或絕對峰值；短題沒有樣本時留空。延遲不含初始載入。此測試會暫時包裝 SDK，限獨立程序使用。
