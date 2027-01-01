# Phase 21～30｜工作清單及驗收方法

以下是本輪實作分工，不是已通過清單。21、24、29 沿用既定方向，其餘依 Phase 20 缺口暫排。

- 21 人工校準：盲評後再與裁判比較。未回收人工標註時不得宣稱校準完成。
- 22 引文定位：模型只選原句 ID，程式取回原文。跨版本、錯段落、無證據要拒答。
- 23 歸因驗證：分清發言者、預期與實績；逐字引用不代表因果成立。
- 24 多模型：Gemma 維持預設，Bolt 限單季歸因。以同一組問題與截止日交替呼叫，同題請求和來源必須相同。
- 25 時間限制：用觀測日前後對照，檢查資料不可提前使用。
- 26 泛化：另留不同公司及問法，首次結果與修正後回歸分列。
- 27 流程可見性：Chainlit 顯示單季歸因、市場、數值與前提檢查；新增摘要不儲存原文。更新次數不是工具呼叫次數。
- 28 維運：用唯讀健檢確認本機資料來源、觀測時間及題庫分布。資料庫可讀不代表行情即時或向量齊全。
- 29 模組化單體：保持一套部署，先用直接匯入測試守住核心，再按維護需要移動程式。
- 30 驗收：彙整測試、雙模型配對、人工覆核、錯誤案例和回退操作。前述缺項須明列。

## 首輪實測（不含補測）

- `python -m RAGAS_folder.calibration compare .financial_data/calibration-p21.json`：250 題分五類，各抽 5 題。25 題尚無人工分數；不能推論裁判可靠度。新表使用 `export` 和不同檔名。
- `python -B -m RAGAS_folder.temporal_holdout`：8 家公司，24 題於觀測日符合原始資料，提前一天 24 題均拒答。單一觀測日，沒有測對話或生成路由。
- `p24-original` 首輪 100 次呼叫，F234 Bolt 在 2048 tokens 截斷，Graph 拒答。舊計時器只在 parse 成功後記錄，故缺一份檔案，報告以非零狀態退出。其餘 49 對請求與證據相符。Gemma／Bolt 分別有中文及引文 35／39 題、完整參考引句 27／32 題、P50 5.605／13.952 秒、P95 7.847／18.491 秒。不能據此判定因果正確。保留 Gemma 預設。
- `python -m RAGAS_folder.replay_selection` 只重播已有 Bolt 檔案的候選，缺件計入 missing，不是完整 Graph。`python -m RAGAS_folder.dual_bench retry4096 --retry-bolt F234` 使用隔離預算，不能合併首輪。新版計時器將 parse 例外另存 `.failure`。首輪程式指紋不同，重現請用當時版本或新標籤。

## 選句診斷（實驗用，未接入正式 Graph）

執行 `python -m RAGAS_folder.selection_audit`；另以 `python -m RAGAS_folder.replay_selection` 重播 Bolt，結果另存 `.financial_data/selection-p24-v2`。首次執行或續跑前須確認本機 `filings.sqlite3`、`raw/` 原始 PDF 和模型未變更；若更換檔案或模型，改用新目錄。F234 首輪缺件，故即使其餘 49 題均有結果，重播仍傳回非零。

- 固定 50 題：舊版可選完整參考句 25 題；保留新聞稿引號後的署名後為 26 題；另核對聯發科同版本 PDF 的講稿後為 46 題。只用原候選與講者段落交集，未擴充候選文字。未命中完整參考句：F226、F237、F244；首輪缺件：F234。這是用於調整規則的題組，不是新題泛化測試。
- 只在原始 PDF 摘要、版本、公司、期間、來源與頁面相符，且講稿起訖清楚時補核講者；不將講稿身分延伸到問答區。英文標頭仍為啟發式判斷。另拒絕含日文假名的答案，此檢查不能證明答案是繁體中文。
- F234 的 4096 tokens 補測完成，但引用車用產品發表，未答出 AI 與 Wi-Fi 7，不算正確，也不併入首輪。

### Bolt 固定候選重播結果

兩版各有相同 49 題，缺 F234。v1 → v2：附引文回答 10 → 20、完整參考句命中 6 → 19、拒答 39 → 29。v2 的 20 筆引文均逐字存在於原候選，頁碼和網址相符。F226 未命中完整參考句，但另一句明列 5G、WiFi 7、AI 普及帶動上半年營收成長，不能視為答錯。原始 Graph 在同批 49 題命中 32 題，仍高於 v2，故保留原路由。

v2 拒答原因：預測與實績 10、直接因果證據 9、證據不足或定位失敗 4、因果方向 3、數字 2、中文答案格式 1。這些是驗證器回報，並非人工判定模型錯誤。下一步優先核對預測與因果兩類是否誤拒，另留新題驗收。未重跑完整 Graph 或 RAGAS。

## 四個使用者能辨識的部分

1. 介面：`app.py`、`research_progress.py`、`chat_history.py`，顯示進度、保存對話，不直接查研究庫。
2. 研究：`agent_graph.py` 負責調度，`focused_evidence.py` 處理單季引文，`financial_calculator.py` 專責計算。模型服務由 `dual_models.py` 啟停。
3. 資料：`filing_store.py`、`filing_views.py`、`financial_market.py` 負責來源與可見版本，不依賴 UI 和 Graph。
4. 評測：`RAGAS_folder` 和 `tests` 可呼叫研究流程，研究流程不可反過來讀題庫。`tests/test_module_boundaries.py` 僅檢查指定檔案的直接靜態匯入，不代表所有依賴已解耦。

## Windows py313 操作

```bat
python research_health.py
python -m pytest tests/test_module_boundaries.py tests/test_research_health.py tests/test_research_progress.py tests/test_dual_report.py tests/test_dual_models.py -q
python -m RAGAS_folder.dual_bench p24-original
python -m RAGAS_folder.dual_report .financial_data/dual-p24-original
```

執行前關閉其他研究程序，確認 `lms ps`。雙模型實驗使用同一程序逐次呼叫，並非多請求同時推理。每題結果僅存在本機，未寫入正式對話。中斷後同設定重跑相同標籤；換版、改模型或重建索引必須換標籤，manifest 不是整個 Chroma 與模型權重的備份。報告排除缺件或證據不一致的題目，不足 50 對會回傳非零。引用命中、中文與速度均非正確率。

日常操作用 `start_dual.bat`，回退時退出雙模型程序，確認 LM Studio 保留所需的 Gemma `local_model`，清除 `RAG_ANALYST_MODEL`，設 `RAG_FILING_STORE=1` 後用 `start_chainlit.bat`。不刪除研究庫或對話庫。
