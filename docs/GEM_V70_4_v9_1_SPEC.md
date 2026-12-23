# GEM-V70.4 × v9.1 龜山島港灣竣工雙生與海事戰術指揮中樞 技術規範書
- **修訂版次**：Rev. 2026-12-22 (v9.2.3-cctv-rl-zh)
- **基準系統**：最低潮位系統 `L.W.O.S.T. = ±0.00 m`（北岸甲板 `EL. +2.50 m` / `#1389` 引橋限載 `54 人`、脈衝 `≤50 人`；南岸甲板 `EL. +2.50 m` / 護舷頂 `EL. +1.60 m`）

## 1. 公務船五福號真實 AIS 身分與防髒資料規範
1. **AIS 靜態登記身分**：`MMSI: 416017708`、英文登記船名 **`DUNG BEI JIAU WU FU`**（國籍 `TW`、無 `IMO`、Oceanwise `P24121-B11-0`、$GT=19.86$）。
2. **禁止裸字「五福」模糊匹配**：避免誤中 TDX GTFS 高雄公車 `50五福幹線`；區域篩選關鍵字鎖定 `("蘇澳", "宜蘭", "烏石", "龜山", "東北角", "416017708", "DUNG BEI JIAU", "WU FU")`。
3. **禁止外部 AIS 吃水欄位直入 UKC**：外部 AIS 常見未設定上限值 `Draught = 25.5 m`，`UKC` 計算固定採用契約雙螺槳最低點保護吃水 **`1.50 m`**（船殼吃水 `0.85 m`）。舊版 `data/wufu_track.json` 屬水文推演備援假點位（`is_real_ais: false`），不作歷史真值回測。

## 2. TDX 雙憑證協定隔離與航港局 (`MPB`) 真實端點
1. **協定分流**：`TDX_CLIENT_ID` / `TDX_CLIENT_SECRET` 專供 Keycloak OAuth；`TDX_MMID` / `TDX_MMUsername` / `TDX_MMPW` 為 `mqtt.transportdata.tw:8883`（TLS）推播憑證，不得送入 Keycloak Token 端點。
2. **真實可用 REST 端點**：常駐探針僅呼叫 `/api/basic/v3/Ship/Alert?$format=JSON` 與 `/api/basic/v3/Ship/News?$format=JSON`（支援 `gzip` 解壓與嚴格 TLS `certifi`，誠實記錄 `HTTP_xxx` 狀態碼）。TDX `v3/Ship` 未收錄烏石港—龜山島娛樂漁船航線及公開 AIS 動態船位，固定標記 `ais_endpoint_status = "NO_PUBLIC_AIS_IN_TDX_V3_SHIP"`。

## 3. 四項複合海氣象物理判準與 7 日 AM/PM 半日獨立分窗
由單一純函式 `_eval_compound_metocean_flags()` 同時驅動即時 `compute_5d_physics()` 與 7 日預報 `build_7d_weekly_foresight()`，並由 `fetch_open_meteo_7d_grid()` 併抓 Open-Meteo Forecast 大氣網格（`wind_speed_10m, wind_gusts_10m, wind_direction_10m, precipitation`）：
1. **長浪共振雙條件**：$T_p \ge 12.0\text{ s} \land H_s \ge 0.75\text{ m}$ 觸發硬熔斷與 $K_d = 1.0$；若 $T_p \ge 12.0\text{ s}$ 但 $H_s < 0.75\text{ m}$，不硬熔斷，改標記 `long_wave_low_hs_watch = True`。
2. **強陣風硬熔斷**：`wind_gusts_10m` $\ge 12.0\text{ m/s}$ 觸發硬熔斷。
3. **強對流降雨與風湧夾角**（不單獨採用 $P_{\min} < 1002\text{ hPa}$）：
   - 降雨：單時 $\ge 10.0\text{ mm/h}$ 或半日時窗累積 $\ge 20.0\text{ mm}$ 觸發硬熔斷；單時 $5.0\text{–}10.0\text{ mm/h}$ 或時窗 $10.0\text{–}20.0\text{ mm}$ 疊加 $\Delta_{\text{compound}} +0.10$。
   - 風湧夾角 $\Delta\theta_{ws}$：$\ge 120^\circ \land H_s \ge 1.20\text{ m} \land \text{Gust} \ge 10.0\text{ m/s}$ 觸發 `OPPOSING_CONFUSED_SEA_VETO`；中度對撞疊加 $+0.18$；$\ge 60^\circ$ 交叉湧疊加 $+0.10$（$\Delta_{\text{compound}}$ 上限 `0.28`）。
4. **7 日 AM/PM 分窗與雨量去重**：拆分為 `AM`（`07:00–11:30`）與 `PM`（`12:00–17:00`），以 `seen_hours` 對同小時雨量去重，支援「上午封／午後可復檢開窗」與「午前可開／午後提早封島」。

## 4. 雙端戰情室 V3.1 視覺與誠實標示準則
1. 維持既有 5 條硬紅線橫尺不隱藏，新增複合海氣象膠囊（陣風、時窗雨量、風湧夾角、低波高長湧觀察、航港局 MPB 通阻）與 7 日 `AM`/`PM` 半日開窗速覽條。
2. MarineTraffic HUD 上方橫幅明標「TDX `v3/Ship` 航港局通阻 · 水文推演備援（即時 AIS 船位請看下方 MarineTraffic `416017708` / `DUNG BEI JIAU WU FU`）」。

- **自動稽核閘門**：`PASS` | errors=`0` warns=`0` | engine_sha256=`aee40c0f0757`

## 5. v9.2 灰區海陸生命線與結構健康聯鎖
1. **113 年退縮率蒸餾**：剔除 `MASK_NON_PHYSICAL`，以連續退縮率 $1 - (\text{實登}/\text{預約})$ 與半日封島樣本執行 $3\times/2\times$ PER 校準。
2. **#1389 引橋 U=3 降額**：灰區態（$P_{\text{veto}} \ge 0.22$ 或陣風 $\ge 10\text{ m/s}$ 或港池波 $\ge 0.85\text{ m}$）脈衝上限由 `50 人` 收緊至 `35 人`。
3. **401 高地與北岸唯一 NA-107 停機坪聯鎖**：$T \ge 32^\circ\text{C} \land RH \ge 61\% \land W < 3.8\text{ m/s}$ 發熱休克預警；北岸停機坪受限（含調撥南岸日）連動暫停開放 401 高地 B 線。
4. **微尺度防線**：龍洞 `46694A` 短浪折減 `0.86`／長湧 `1.00`、CCTV 漫頂率 $\ge 15\%$、烏石港船隊停航率 $\ge 70\%$、強震 `PGA >= 180 gal` 南岸陡崖落石鎖。
5. **CCTV 視覺殘差 RL 訓練**：北岸視覺在線（含中文「北岸直讀」與英文 `ONLINE`）時直接以 `hs_vision_m - hs_prior_m` 更新 `ewma_kd_bias`（夾制 ±0.18）並累計演化步數（冬令期照常訓練）。

- **全庫檔案指紋快照** (`2026-12-22 10:06 CST`)：
  - `scripts/gem_v67_autonomous_engine.py`: `50b4cad20650` (OK (AST PASS))
  - `docs/KNOWLEDGE_BASE.md`: `dd1e63fe9e1c` (OK)
  - `data/live_status.json`: `d1031ab8c1a3` (OK (JSON PASS))
