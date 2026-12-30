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
## 配對比較與五項 RAGAS

請在 repo 根目錄執行，下列 RUN_KEY 使用生成程序印出的資料夾名稱，不含路徑。配置與分數皆需保留在本機。生成與評分共用 GPU 時，延遲不可當成單一服務的效能數據。

1. 修正版先跑 `python run_gold_graph.py --run-label corrected-gemma4-16k --direct`，再以相同標籤去掉 `--direct` 續跑生成題。前者只選具明確規則的問題。全程凍結資料、程式及模型設定。
2. 舊版先用 `git archive --format=zip --output=.financial_data/base.zip 1fcf92e -- "*.py"`，以 `python -m zipfile -e .financial_data/base.zip .financial_data/replay-1fcf92e` 解到乾淨目錄，`python -m RAGAS_folder.replay_baseline` 會核對檔案並用新版觀測器另跑舊圖。原先的舊答案未存檢索紀錄，不可把重跑取得的原文套用在原先的回答上。
3. 分別執行 `python -m RAGAS_folder.score_graph RUN_KEY`，每題每個指標寫檢查點。評估實際回答（含錯誤拒答）；預期拒答另驗。實際取回的候選按版本輪取、最多五段，不是模型最後挑中的證據，也不等於全庫召回率。缺原文不算三項依賴原文的指標。裁判與生成使用同一個 local_model，Answer Relevancy 使用本機多語 MiniLM；更換裁判須另建結果目錄。單題先用 `--limit 1`。
4. `python -m RAGAS_folder.paired_report BEFORE_KEY AFTER_KEY` 只比較同題有效數據，列各指標實際分母。`mentioned_number` 僅為有無出現數值，`refusal_signal` 只檢查拒答訊號。若裁判否決核對正確的數字，保留兩份結果，複查標準答案是否缺乏主詞、時間及口徑，不為了分數調整標準答案。
