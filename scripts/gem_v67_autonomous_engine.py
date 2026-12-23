# -*- coding: utf-8 -*-
"""
GEM-V70.4-COASTAL-TWIN × v9.0 (14D) 龜山島港灣工程竣工雙生與自主強化學習主控引擎 (Full Production)
支援環境：Google Colab 互動執行 & GitHub Actions (每 30 分鐘 + 07:25 / 16:25 CST)
"""
from __future__ import annotations

import os
import re
import csv
import ssl
import glob
import copy
import json
import math
import time
import base64
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

CST = timezone(timedelta(hours=8))
GITHUB_REPO = "marlinx-neyc/gem-engine"
GIT_BRANCH = "main"
JSON_REL_PATH = "data/live_status.json"
DECISION_REL_PATH = "latest_decision.json"
BRIEFING_REL_PATH = "data/li01_daily_1630_briefing.json"
MEMORY_REL_PATH = "data/rl_evolution_memory.jsonl"
LOCAL_DIR = os.environ.get("LOCAL_DIR_OVERRIDE", "/content" if os.path.exists("/content") else ".")

PRIMARY_PATROL_MMSI = "416017708"
GUISHAN_BUOY_STATION_ID = "46708A"

PATROL_KEYWORDS = (
    "東北角", "五福", "龜山號",
    "DONG BEI JIAO", "DONGBEIJIAO", "TUNG PEI CHIAO",
    "NORTHEAST", "NECOAST", "WU FU", "WUFU", "GUI SHAN", "KUEI SHAN",
)

SECRET_CANDIDATES: List[str] = [
    "CWA_API_KEY", "CWA_API_TOKEN", "CWA_API",
    "TDX_CLIENT_ID", "TDX_CLIENT_SECRET", "GAS_GROUND_TRUTH_URL", "GAS_READ_TOKEN", "TDX_MMID", "TDX_MMUsername", "TDX_MMPW",
    "PATROL_MMSI_LIST", "LINE_NOTIFY_TOKEN", "ALERT_WEBHOOK_URL",
    "GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "GITHUB_PAT", "PAT",
]


def load_all_secrets() -> Dict[str, str]:
    loaded: Dict[str, str] = {}
    for name in SECRET_CANDIDATES:
        v = os.environ.get(name, "").strip()
        if v:
            loaded[name] = v
    try:
        from google.colab import userdata
        for name in SECRET_CANDIDATES:
            if name in loaded:
                continue
            try:
                val = userdata.get(name)
                if isinstance(val, str) and val.strip():
                    loaded[name] = val.strip()
            except Exception:
                continue
    except Exception:
        pass
    gh_tok = next((loaded[k] for k in ("GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "GITHUB_PAT", "PAT") if k in loaded), "")
    if gh_tok:
        loaded["GITHUB_TOKEN"] = gh_tok
    return loaded


# ==================== 1. 竣工級常數庫 (L.W.O.S.T. / 五福號 / #1389引橋 / 13船 / 三級通報) ====================
TIDAL_DATUM_LWOST: Dict[str, float] = {
    "extreme_high_m": 1.92, "hwost_spring_m": 1.85, "dwl_north_design_m": 2.25,
    "mwl_mean_m": 0.95, "mlws_low_spring_m": 0.21, "lwost_datum_m": 0.00, "extreme_low_m": -0.13,
}

PIER_AS_BUILT: Dict[str, Dict[str, Any]] = {
    "north": {
        "name": "北岸離岸雙沉箱 (36x16x7.5m + #1389鋼桁架橋・零淤積・唯一NA-107停機坪)",
        "lat": 24.843727, "lon": 121.943732,
        "caisson_toe_cd_m": -3.50, "berth_pocket_cd_m": -4.15, "turning_basin_dia_m": 75.0,
        "deck_crest_cd_m": 2.50, "bridge_deck_cd_m": 2.90,
        "slope_nearshore": 0.100, "slope_offshore": 0.050,
        "slope_runup_composite": 0.068, "slope_runup_active": 0.100, "runup_slope_mode": "CONSERVATIVE_NEARSHORE_1_10",
        "flood_current_ms": 0.17, "ebb_current_ms": 0.12,
    },
    "south": {
        "name": "南岸陸連沉箱 (28x25x6.9m・西北側靠泊・安山岩礫石與40t消波塊監控區)",
        "lat": 24.840441, "lon": 121.939794,
        "design_bed_cd_m": -5.00, "dredged_bed_cd_m": -3.65, "silted_bed_cd_m": -2.76,
        "deck_crest_cd_m": 2.50, "fender_top_cd_m": 1.60,
        "slope_nearshore": 0.100, "slope_steep_cliff": 0.200,
        "flood_current_ms": 0.38, "ebb_current_ms": 0.15, "gravel_d50_m": 0.070,
        "history_milestones": "114/06消波塊清運->114/07暴淤->114/10軍方爆破->114/11鳳凰40t消波塊崁入->115/02開島前清淤",
    },
}

GEOFENCES: Dict[str, Dict[str, float]] = {
    "WUSHI_PORT":  {"lat": 24.868500, "lon": 121.838000, "radius_km": 0.65},
    "NORTH_PIER":  {"lat": 24.843727, "lon": 121.943732, "radius_km": 0.30},
    "SOUTH_PIER":  {"lat": 24.840441, "lon": 121.939794, "radius_km": 0.30},
    "ISLAND_ZONE": {"lat": 24.842000, "lon": 121.948000, "radius_km": 2.20},
}

WUFU_SPEC: Dict[str, Any] = {
    "name": "東北角五福號", "mmsi": PRIMARY_PATROL_MMSI,
    "builder_design": "Oceanwise P24121-B11-0 (CR High-Speed FRP Rules)",
    "loa_m": 16.00, "lbp_m": 13.05, "b_max_m": 4.10, "b_mld_m": 4.00,
    "hull_design_draft_m": 0.85, "propeller_max_draft_m": 1.50,
    "gt": 19.86, "disp_full_depart_mt": 20.08, "gm_fluid_full_m": 1.570,
    "max_legal_heel_deg": 12.694, "certified_persons": 16,
}

WUFU_SPEED_CURVE: List[Tuple[float, float, str]] = [
    (0.20, 22.0, "平靜海況高速巡航"), (0.50, 20.2, "微浪常規高速巡航"),
    (1.00, 15.9, "中浪減速戒護巡航"), (1.50, 13.5, "大浪限速抗浪巡航"),
    (2.00, 12.0, "巨浪警戒低速巡航"), (99.0,  5.0, "H1/3>=2.0m 強制慢速避風"),
]

NORTH_BRIDGE_1389: Dict[str, Any] = {
    "bridge_id": "1389",
    "drawing_ref": "S007 (北岸碼頭興建工程第二期竣工圖)",
    "type": "鋼結構桁架橋 (SC, 透水抗上揚力)",
    "length_m": 36.0,
    "truss_panel_spec": "12@3.0m=36.0m (上弦 10@3.0m=30.0m)",
    "truss_height_m": 3.00,
    "center_width_m": 1.90,
    "clear_width_m": 1.50,
    "wind_projected_area_m2": 54.0,
    "members_steel": "主弦管 φ406×19t/13t, 腹桿 φ356×12t (STK400), 角鋼 L200×200×20 (A36), 底板 PL1 35×600×600 (A572 GR50)",
    "deck_grating": "美檜木板 t=5cm×w=20cm (空隙 3cm 透水減波壓)",
    "anticorrosion": "熱浸鍍鋅 ≥500 g/m² + 焊道鋅鋁熔射 + 氟碳面漆",
    "max_simultaneous_persons": 54,
    "max_live_load_tons": 3.78,
    "safe_pulse_batch_persons": 50,
    "pulse_interval_sec": 90,
}

# 靜態工程設計檢核基準與 2002–2013 龜山島浮標月波候 (表 3-3，4 月極值週期缺漏保留 None)
ENGINEERING_REFERENCE_BASELINE: Dict[str, Any] = {
    "south_caisson_design_check": {
        "dims_verified_m": "28×25×6.9 m (詳圖 A1-008 / A1-011 確認；規劃報告本文誤植 7.8m/6.7m)",
        "design_water_level_m": 2.50,
        "design_h13_m": 6.20,
        "design_hmax_m": 10.37,
        "design_t0_s": 13.5,
        "design_depth_m": 6.30,
        "sf_sliding": 1.81,
        "sf_sliding_req": 1.50,
        "sf_overturning": 3.22,
        "sf_overturning_req": 2.00,
        "bearing_max_t_m2": 31.0,
        "bearing_allow_t_m2": 72.0,
    },
    "vulnerable_wave_sectors": {
        "north_pier": "NNW–NNE (337.5°–22.5°)",
        "south_pier": "SE–S (135°–180°)",
        "dujuan_2003_ref": "第5類路徑 Hs=7.2m, Ts=11.0s",
    },
    "environmental_constraints": {
        "coral_reef_north_300m": "離岸 0–96m 為礁石與軟硬珊瑚區",
        "coral_reef_north_400m": "離岸 137m / 150m 含微孔珊瑚群體",
        "geology_spt_n": "安山岩質卵礫石層 SPT-N 100/3–10 cm (無膠結易掏空，87年瑞伯颱風曾於5個月內沖垮軍方沉箱)",
        "island_power_limit": "柴油發電機月耗約 500 L，風光互補評估尚無法完全取代柴油，新增感測器須控管功耗",
    },
    "tidal_datum_reconciliation_note": "不同報告零點不一 (表2.3 MWL+0.96m / A2-001 堤面+2.50m / 表B.4 低潮-50.5cm)；接入 O-B0075-001 實測潮位前須先對齊基準面",
    "pending_vessel_verification": "朝日2號 (載客84人) 已確認在役並擴編至 14 艘；其 LOA/GT/吃水/穩度暫採同級龜山朝日號參數，待補實船證書校正",
}

BUOY_46708A_CLIMATOLOGY_2002_2013: Dict[int, Dict[str, Any]] = {
    1:  {"mean_hs_m": 1.21, "mean_tp_s": 5.8, "max_hs_m": 3.38,  "max_tp_s": 13.1, "max_dir_deg": 22,  "pct_gt_2_5m": 0.72},
    2:  {"mean_hs_m": 1.12, "mean_tp_s": 5.7, "max_hs_m": 3.35,  "max_tp_s": 9.6,  "max_dir_deg": 33,  "pct_gt_2_5m": 0.36},
    3:  {"mean_hs_m": 1.05, "mean_tp_s": 5.7, "max_hs_m": 3.42,  "max_tp_s": 11.6, "max_dir_deg": 33,  "pct_gt_2_5m": 0.09},
    4:  {"mean_hs_m": 0.91, "mean_tp_s": 5.6, "max_hs_m": 2.76,  "max_tp_s": None, "max_dir_deg": 0,   "pct_gt_2_5m": 0.10},
    5:  {"mean_hs_m": 0.71, "mean_tp_s": 5.3, "max_hs_m": 6.04,  "max_tp_s": 15.1, "max_dir_deg": 213, "pct_gt_2_5m": 0.27},
    6:  {"mean_hs_m": 0.76, "mean_tp_s": 5.3, "max_hs_m": 3.73,  "max_tp_s": 15.1, "max_dir_deg": 236, "pct_gt_2_5m": 0.33},
    7:  {"mean_hs_m": 0.83, "mean_tp_s": 5.1, "max_hs_m": 9.72,  "max_tp_s": 17.0, "max_dir_deg": 22,  "pct_gt_2_5m": 3.66},
    8:  {"mean_hs_m": 0.86, "mean_tp_s": 5.5, "max_hs_m": 8.66,  "max_tp_s": 15.1, "max_dir_deg": 157, "pct_gt_2_5m": 3.16},
    9:  {"mean_hs_m": 1.03, "mean_tp_s": 5.7, "max_hs_m": 10.58, "max_tp_s": 15.1, "max_dir_deg": 168, "pct_gt_2_5m": 4.90},
    10: {"mean_hs_m": 1.17, "mean_tp_s": 5.9, "max_hs_m": 23.67, "max_tp_s": 15.1, "max_dir_deg": 191, "pct_gt_2_5m": 4.00},
    11: {"mean_hs_m": 1.15, "mean_tp_s": 5.8, "max_hs_m": 3.34,  "max_tp_s": 13.1, "max_dir_deg": 33,  "pct_gt_2_5m": 0.91},
    12: {"mean_hs_m": 1.25, "mean_tp_s": 5.9, "max_hs_m": 3.78,  "max_tp_s": 11.3, "max_dir_deg": 22,  "pct_gt_2_5m": 1.58},
}


def eval_monthly_wave_climatology(month: int, hs_m: float, tp_s: float) -> Dict[str, Any]:
    ref = BUOY_46708A_CLIMATOLOGY_2002_2013.get(int(month))
    if not ref:
        return {"status": "NO_CLIMATOLOGY_MONTH"}
    hs_ratio = round(float(hs_m) / max(0.1, float(ref["mean_hs_m"])), 2)
    tp_diff = round(float(tp_s) - float(ref["mean_tp_s"]), 1)
    if float(hs_m) > float(ref["max_hs_m"]):
        tag = "EXTREME_EXCEEDS_2002_2013_MAX"
    elif hs_ratio >= 1.8 or tp_diff >= 3.0:
        tag = "ABOVE_NORMAL_ENERGETIC"
    elif hs_ratio <= 0.7:
        tag = "CALMER_THAN_CLIMATOLOGY"
    else:
        tag = "WITHIN_MONTHLY_NORMAL"
    return {
        "month": int(month),
        "baseline_source": "CWA_46708A_Table_3_3_2002_2013",
        "monthly_mean_hs_m": ref["mean_hs_m"],
        "monthly_mean_tp_s": ref["mean_tp_s"],
        "monthly_hist_max_hs_m": ref["max_hs_m"],
        "monthly_hist_max_tp_s": ref["max_tp_s"],
        "hs_vs_mean_ratio": hs_ratio,
        "tp_vs_mean_diff_s": tp_diff,
        "regime_tag": tag,
    }

HARD_VETO_LIMITS: Dict[str, float] = {
    "hs_pier_perm_max_m": 1.13, "hs_pier_temp_max_m": 0.78, "tp_resonance_s": 12.0,
    "cwa_long_wave_hs_m": 1.50, "cwa_long_wave_tp_s": 8.0, "rogue_6h_growth_ratio": 2.0,
    "weff_max_ms": 10.17, "ukc_min_m": 1.50, "fb_min_m": 0.50, "fb_overtop_override_m": 0.15,
    "pga_closure_gal": 180.0, "fd_dredge_kn": 95.5, "fd_overhaul_kn": 270.8,
    "sato_ds_siltation_lock_m": 4.20, "sato_dg_mass_lock_m": 2.00, "mooring_snap_index_max": 1.35,
}

WUSHI_FLEET_14: List[Dict[str, Any]] = [
    {"name": "東北角五福號", "mmsi": "416017708", "role": "公務先遣戒護艇", "loa_m": 16.0, "gt": 19.86, "pax_max": 16, "d_light": 1.35, "d_full": 1.50, "cb": 0.52, "hs_lim": 1.13, "beam_m": 4.00, "gm_m": 1.57, "c_roll": 0.39, "zeta": 0.12, "roll_lim": 12.69},
    {"name": "東洋銘珠號",   "mmsi": "", "role": "Tier-1 穿浪雙體",   "loa_m": 26.5, "gt": 82.0, "pax_max": 94, "d_light": 1.32, "d_full": 1.48, "cb": 0.52, "hs_lim": 1.08, "beam_m": 7.60, "gm_m": 4.80, "c_roll": 0.36, "zeta": 0.16, "roll_lim": 10.0},
    {"name": "超級星3號",    "mmsi": "", "role": "Tier-1 大型抗浪",   "loa_m": 25.8, "gt": 78.0, "pax_max": 90, "d_light": 1.78, "d_full": 1.96, "cb": 0.62, "hs_lim": 0.92, "beam_m": 5.80, "gm_m": 0.95, "c_roll": 0.41, "zeta": 0.10, "roll_lim": 10.0},
    {"name": "凱鯨號",       "mmsi": "", "role": "Tier-1 大型抗浪",   "loa_m": 25.5, "gt": 72.0, "pax_max": 94, "d_light": 1.74, "d_full": 1.90, "cb": 0.62, "hs_lim": 0.88, "beam_m": 5.65, "gm_m": 0.91, "c_roll": 0.41, "zeta": 0.10, "roll_lim": 10.0},
    {"name": "華棋168號",    "mmsi": "", "role": "Tier-1 中大型船",   "loa_m": 25.2, "gt": 68.0, "pax_max": 90, "d_light": 1.70, "d_full": 1.86, "cb": 0.61, "hs_lim": 0.85, "beam_m": 5.45, "gm_m": 0.85, "c_roll": 0.42, "zeta": 0.09, "roll_lim": 9.5},
    {"name": "蘭鯨號",       "mmsi": "", "role": "Tier-1 中大型船",   "loa_m": 25.0, "gt": 65.0, "pax_max": 94, "d_light": 1.68, "d_full": 1.82, "cb": 0.61, "hs_lim": 0.84, "beam_m": 5.35, "gm_m": 0.83, "c_roll": 0.42, "zeta": 0.09, "roll_lim": 9.5},
    {"name": "北極星號",     "mmsi": "", "role": "Tier-2 計畫標準船", "loa_m": 25.0, "gt": 49.5, "pax_max": 94, "d_light": 1.48, "d_full": 1.62, "cb": 0.59, "hs_lim": 0.75, "beam_m": 4.85, "gm_m": 0.76, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "宏棋號",       "mmsi": "", "role": "Tier-2 計畫標準船", "loa_m": 24.8, "gt": 49.0, "pax_max": 94, "d_light": 1.47, "d_full": 1.61, "cb": 0.59, "hs_lim": 0.74, "beam_m": 4.80, "gm_m": 0.75, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "龜山朝日號",   "mmsi": "", "role": "Tier-2 計畫標準船", "loa_m": 24.6, "gt": 48.0, "pax_max": 87, "d_light": 1.46, "d_full": 1.59, "cb": 0.58, "hs_lim": 0.74, "beam_m": 4.80, "gm_m": 0.74, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "朝日2號",       "mmsi": "", "role": "Tier-2 計畫標準船(暫估)", "loa_m": 24.6, "gt": 48.0, "pax_max": 84, "d_light": 1.46, "d_full": 1.59, "cb": 0.58, "hs_lim": 0.74, "beam_m": 4.80, "gm_m": 0.74, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0, "spec_source": "ESTIMATED_PEER_REF_ASAHI1_PENDING_CERT"},
    {"name": "新福豐168號",  "mmsi": "", "role": "Tier-2 計畫標準船", "loa_m": 24.8, "gt": 48.5, "pax_max": 90, "d_light": 1.46, "d_full": 1.60, "cb": 0.58, "hs_lim": 0.74, "beam_m": 4.80, "gm_m": 0.74, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "新福豐36號",   "mmsi": "", "role": "Tier-2 淺吃水組",   "loa_m": 24.2, "gt": 46.5, "pax_max": 90, "d_light": 1.44, "d_full": 1.57, "cb": 0.58, "hs_lim": 0.72, "beam_m": 4.80, "gm_m": 0.73, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "噶瑪蘭號",     "mmsi": "", "role": "Tier-3 輕巧淺水",   "loa_m": 19.5, "gt": 28.0, "pax_max": 46, "d_light": 1.18, "d_full": 1.32, "cb": 0.56, "hs_lim": 0.68, "beam_m": 4.20, "gm_m": 0.70, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 8.5},
    {"name": "烏石傳奇號",   "mmsi": "", "role": "Tier-3 輕巧淺水",   "loa_m": 18.8, "gt": 26.5, "pax_max": 43, "d_light": 1.15, "d_full": 1.28, "cb": 0.55, "hs_lim": 0.66, "beam_m": 4.10, "gm_m": 0.69, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 8.5},
]

SOP_NOTIFICATION_TARGETS = {
    "full_closure_no_sail": "大里管理站服務台、福隆遊客中心(網頁公告)、龜山島便利商店、當日值勤人員、清潔員x2、東北角船長、龜山島安檢站、救生員x2",
    "time_shift_early_close_or_delay": "當日值勤人員、龜山島便利商店、值班志工、清潔員x2、東北角船長、龜山島安檢站、救生員",
}

# 已驗證之 109–115 年真實處置原型 (僅含來源已確認日期與結果，不杜撰歷史波高數值)
VERIFIED_PRECEDENT_ARCHETYPES: Dict[str, Dict[str, str]] = {
    "AM_DELAY_OPEN": {
        "date": "115/04/21 (2026-04-21)",
        "outcome": "上午封島・午後復航",
        "story": "昨日強浪後晨間衰退，上午暫緩登島，復檢達標後開放午後船班（實登履約率 13%）。",
    },
    "PM_EARLY_EVAC": {
        "date": "113/09/14 (2024-09-14)",
        "outcome": "突發下午封島撤離",
        "story": "午前開島、午後浪況升高執行半日提早清島（當日預約 1,357 人、實登 611 人）。",
    },
    "PHYSICAL_OR_LONGWAVE_VETO": {
        "date": "113/10/29 & 113/10/31",
        "outcome": "全日封島／船長自主停駛",
        "story": "東北季風與康芮颱風期間全日封島，10/29 亦出現海象不佳船長自主停駛無船班案例。",
    },
    "ROGUE_6H_OR_GEOTECH_VETO": {
        "date": "113/10/02 & 114/11 鳳凰颱風",
        "outcome": "極端颱風剛性熔斷",
        "story": "山陀兒颱風期間連續全日封島；114/11 鳳凰颱風曾將 40t 消波塊移位崁入南岸碼頭。",
    },
    "INSTITUTIONAL_CLOSED": {
        "date": "冬令休園 (12/01–02/28) / 週三休養",
        "outcome": "制度性例行封島",
        "story": "依年度開放管制規定，一般客船暫停登島，僅限核准專案公務運補或學術申請。",
    },
    "NORTH_SINGLE_BERTH_TIERED": {
        "date": "113/03/26 (2024-03-26)",
        "outcome": "灰區船型分流警戒",
        "story": "海況逼近邊界時旅客與船班明顯退縮（113/03/26 預約 440 人、實登 120 人），採分級謹慎放行。",
    },
    "FULL_OPEN_Q1": {
        "date": "115/05/02 (2026-05-02)",
        "outcome": "常態全線開放",
        "story": "海象穩態下四時段正常通航登島（當日實登履約率 98%）。",
    },
}

MONTHLY_SUDDEN_PRIOR_DEFAULT: Dict[int, float] = {
    3: 0.040, 4: 0.025, 5: 0.022, 6: 0.032, 7: -0.015, 8: 0.012, 9: 0.018, 10: 0.028, 11: 0.032
}

SOLAR_TERMS_JU = [
    ("冬至", 270, (1, 7, 4), "陽遁"), ("小寒", 285, (2, 8, 5), "陽遁"), ("大寒", 300, (3, 9, 6), "陽遁"),
    ("立春", 315, (8, 5, 2), "陽遁"), ("雨水", 330, (9, 6, 3), "陽遁"), ("驚蟄", 345, (1, 7, 4), "陽遁"),
    ("春分", 0,   (3, 9, 6), "陽遁"), ("清明", 15,  (4, 1, 7), "陽遁"), ("穀雨", 30,  (5, 2, 8), "陽遁"),
    ("立夏", 45,  (4, 1, 7), "陽遁"), ("小滿", 60,  (5, 2, 8), "陽遁"), ("芒種", 75,  (6, 3, 9), "陽遁"),
    ("夏至", 90,  (9, 3, 6), "陰遁"), ("小暑", 105, (8, 2, 5), "陰遁"), ("大暑", 120, (7, 1, 4), "陰遁"),
    ("立秋", 135, (2, 5, 8), "陰遁"), ("處暑", 150, (1, 4, 7), "陰遁"), ("白露", 165, (9, 3, 6), "陰遁"),
    ("秋分", 180, (7, 1, 4), "陰遁"), ("寒露", 195, (6, 9, 3), "陰遁"), ("霜降", 210, (5, 8, 2), "陰遁"),
    ("立冬", 225, (6, 9, 3), "陰遁"), ("小雪", 240, (5, 8, 2), "陰遁"), ("大雪", 255, (4, 7, 1), "陰遁"),
]
SHICHEN_NAMES = ["子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥"]

ACTIVE_SPEC_REQUIRED_KEYS = [
    "metrics", "qimen_matrix", "rl_intel_match", "official_announcement",
    "v67_tactical_verdict", "vessel_dispatch_unified", "predictive_foresight",
    "field_management_assessment", "_headless_model_features",
]
FORBIDDEN_LEGACY_TOKENS = ("11D匹配度", "v110.0", "v105.0", "尚未取得爬蟲診斷")


# ==================== 2. 基礎數學與海岸工程水理方程 ====================
def _to_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        s = str(val).strip()
        if s in ("", "-99", "-99.0", "-999", "-999.0", "null", "None", "NaN"):
            return None
        f = float(s)
        return f if (-180.0 <= f <= 2500.0) else None
    except Exception:
        return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def calc_heat_index_c(temp_c: float, rh_pct: float) -> float:
    if temp_c < 26.7:
        return round(temp_c, 1)
    tf = temp_c * 9.0 / 5.0 + 32.0
    hif = (
        -42.379 + 2.04901523 * tf + 10.14333127 * rh_pct
        - 0.22475541 * tf * rh_pct - 0.00683783 * tf * tf
        - 0.05481717 * rh_pct * rh_pct + 0.00122874 * tf * tf * rh_pct
        + 0.00085282 * tf * rh_pct * rh_pct - 0.00000199 * tf * tf * rh_pct * rh_pct
    )
    return round((hif - 32.0) * 5.0 / 9.0, 1)


def solve_pade_dispersion_kh(tp_s: float, depth_m: float) -> Tuple[float, float, float]:
    h, t = max(0.5, depth_m), max(3.0, tp_s)
    omega = 2.0 * math.pi / t
    y = (omega ** 2) * h / 9.81
    poly = 1.0 + 0.6522 * y + 0.4622 * (y ** 2) + 0.0864 * (y ** 4) + 0.0675 * (y ** 5)
    kh = math.sqrt(y * y + y / poly)
    k = kh / h
    wavelength_m = 2.0 * math.pi / max(1e-5, k)
    c0, c = 9.81 * t / (2.0 * math.pi), omega / max(1e-5, k)
    n_fac = 0.5 * (1.0 + (2.0 * kh) / math.sinh(min(50.0, 2.0 * kh)))
    ks = math.sqrt(c0 / max(0.1, 2.0 * n_fac * c))
    return round(kh, 4), round(wavelength_m, 2), round(min(1.65, max(0.85, ks)), 3)


def calc_weggel_breaking_limit(depth_m: float, tp_s: float, tan_beta: float) -> float:
    hb, t = max(0.5, depth_m), max(3.5, tp_s)
    exp_t = math.exp(-19.5 * tan_beta)
    a_c, b_c = 1.0 / (1.0 + exp_t), 43.75 * (1.0 - exp_t)
    return round((a_c * hb) / (1.0 + (b_c * hb) / (9.81 * (t ** 2))), 2)


def calc_sato_1962_sediment_depths(h0_m: float, tp_s: float, dm_m: float = 0.070) -> Dict[str, Any]:
    h0, t = max(0.05, h0_m), max(3.5, tp_s)
    l0 = (9.81 / (2.0 * math.pi)) * (t ** 2)
    steepness, g_term = h0 / l0, (dm_m / l0) ** (1.0 / 3.0)

    def _solve(c: float) -> float:
        rhs = steepness / max(1e-6, c * g_term)
        lo, hi = 0.05, 25.0
        for _ in range(22):
            mid = 0.5 * (lo + hi)
            kh, _, ks = solve_pade_dispersion_kh(t, mid)
            if (math.sinh(min(25.0, kh)) / max(0.5, ks)) < rhs:
                lo = mid
            else:
                hi = mid
        return round(0.5 * (lo + hi), 2)

    ds = _solve(1.35) if h0 >= 0.35 else 0.15
    dg = _solve(2.40) if h0 >= 0.45 else 0.05
    if dg >= HARD_VETO_LIMITS["sato_dg_mass_lock_m"]:
        regime = "🔴 巨礫集體搬移暴淤態 (dg>=2.0m)"
    elif ds >= HARD_VETO_LIMITS["sato_ds_siltation_lock_m"]:
        regime = "🟠 表層礫石越過-4m泊地線淤積態 (ds>=4.2m)"
    elif ds >= 2.20:
        regime = "🟡 淺灘表層礫石活動態"
    else:
        regime = "🟢 海床礫石靜止穩定態"
    return {"ds_surface_move_m": ds, "dg_mass_move_m": dg, "sediment_regime": regime}


def calc_tide_and_currents_cd(dt: datetime) -> Dict[str, Any]:
    def _eta(t_dt: datetime) -> float:
        hrs = (t_dt - datetime(2026, 1, 1, 0, 0, tzinfo=CST)).total_seconds() / 3600.0
        return (
            TIDAL_DATUM_LWOST["mwl_mean_m"]
            + 0.46 * math.cos(math.radians(28.9841042 * hrs - 208.5))
            + 0.18 * math.cos(math.radians(30.0000000 * hrs - 243.0))
            + 0.09 * math.cos(math.radians(28.4397295 * hrs - 192.0))
            + 0.18 * math.cos(math.radians(15.0410686 * hrs - 186.0))
            + 0.13 * math.cos(math.radians(13.9430356 * hrs - 161.5))
        )

    eta_now = round(_eta(dt), 2)
    is_flood = _eta(dt + timedelta(minutes=20)) >= eta_now
    u_n = PIER_AS_BUILT["north"]["flood_current_ms"] if is_flood else PIER_AS_BUILT["north"]["ebb_current_ms"]
    u_s = PIER_AS_BUILT["south"]["flood_current_ms"] if is_flood else PIER_AS_BUILT["south"]["ebb_current_ms"]
    return {
        "eta_cd_m": eta_now, "tidal_phase": "漲潮 (Flood)" if is_flood else "退潮 (Ebb)",
        "is_flood": is_flood, "u_current_north_ms": u_n, "u_current_south_ms": u_s,
    }


def get_wufu_safe_speed(hs_m: float) -> Tuple[float, str]:
    for ceil_h, vmax, note in WUFU_SPEED_CURVE:
        if hs_m <= ceil_h:
            return vmax, note
    return 5.0, "強制慢速避風"


def _load_chaibu_module():
    import sys as _sys
    import importlib.util as _ilu
    _here = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else "."
    if _here not in _sys.path:
        _sys.path.insert(0, _here)
    try:
        import gem_qimen_chaibu as _qm
        return _qm
    except ImportError:
        _cand = os.path.join(_here, "gem_qimen_chaibu.py")
        if os.path.exists(_cand):
            _sp = _ilu.spec_from_file_location("gem_qimen_chaibu", _cand)
            _md = _ilu.module_from_spec(_sp)
            _sp.loader.exec_module(_md)
            return _md
        from scripts import gem_qimen_chaibu as _qm
        return _qm


def compute_qimen_4plate_tensor(dt: datetime, ukc_n: float, weff_n: float, hs_pier_n: float, tp: float) -> Dict[str, Any]:
    _qm = _load_chaibu_module()
    pan = _qm.compute_qimen_chaibu_pan(dt)
    utc_dt = dt.astimezone(timezone.utc)
    lunar_age = ((utc_dt - datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)).total_seconds() / 86400.0) % 29.530588853
    tide_coeff = round(0.35 + 0.65 * abs(math.cos(2.0 * math.pi * lunar_age / 29.530588853)), 2)
    qh = round(float(np.clip(0.88 - 0.25 * (tide_coeff - 0.35), 0.25, 0.95)), 3)
    qe = round(float(np.clip(0.55 + 0.06 * min(ukc_n, 6.0) - 0.025 * weff_n, 0.20, 0.95)), 3)
    qhu = round(float(np.clip(0.92 - 0.42 * hs_pier_n - (0.20 if dt.month in (12, 1, 2) else 0.0), 0.15, 0.95)), 3)
    qd = round(float(np.clip(0.95 - max(0.0, (tp - 6.0) * 0.11), 0.10, 0.95)), 3)
    return {
        "ju_label": pan["label"], "shichen": f"{pan['ganzhi']['hour']}時", "lunar_age": round(lunar_age, 1),
        "tide_coeff": tide_coeff, "qimen_vector": [qh, qe, qhu, qd],
        "w_qimen": _qm.compute_w_qimen(qh, qe, qhu, qd),
        "w_qimen_weights": _qm.W_QIMEN_WEIGHTS, "pan": pan,
    }


def format_qimen_display_matrix(dt: datetime, ph: Dict[str, Any]) -> Dict[str, Any]:
    qt = ph["qimen_tensor_meta"]
    pan = qt["pan"]
    n1, s9 = pan["north_pier_kan1"], pan["south_pier_li9"]
    p_veto = float(ph.get("p_veto", 0.05))
    tp = float(ph.get("tp", 6.5))
    ju_lbl = qt["ju_label"]
    h_str = f"{ju_lbl}｜{qt['shichen']}｜月齡 {qt['lunar_age']} 日 (引潮係數 {qt['tide_coeff']:.2f})"
    e_str = f"北岸坎1({n1['star']}, {n1['heaven_stem']}/{n1['earth_stem']}, UKC {ph['ukc_north']:.2f}m, #1389脈衝≤50/54人)｜南岸離9({s9['star']})"
    g_str = f"北岸{n1['door']}・南岸{s9['door']}（值使：{pan['zhishi']}｜純水理 P={p_veto:.2f}）"
    d_str = f"北岸{n1['deity_label']}・南岸{s9['deity_label']}｜湧浪 Tp={tp:.1f}s (6h={ph['wave_6h_growth_ratio']}x)"
    sum_str = f"{ju_lbl}｜北岸{n1['door']}｜{n1['deity_label']}"
    return {
        "method": "CHAI_BU_TURN_PAN", "qimen_reference_only": True, "qimen_polarity": "HIGHER_IS_SAFER",
        "w_qimen_weights": qt["w_qimen_weights"], "qimen_ganzhi": pan["ganzhi"],
        "qimen_summary": sum_str, "summary": sum_str,
        "qimen_heaven": h_str, "heaven": h_str,
        "qimen_earth": e_str, "earth": e_str,
        "qimen_gate": g_str, "qimen_human": g_str, "human": g_str,
        "qimen_deity": d_str, "deity": d_str,
        "qimen_vector": qt["qimen_vector"], "w_qimen": qt["w_qimen"],
        "qimen_vector_named": {
            "q_heaven_tide": qt["qimen_vector"][0],
            "q_earth_berth": qt["qimen_vector"][1],
            "q_human_gate": qt["qimen_vector"][2],
            "q_deity_anomaly": qt["qimen_vector"][3],
        },
    }


# ==================== 3. 多源感測 (TDX探針 / CWA氣象&46708A浮標 / Open-Meteo 7日 / 官網爬蟲 / 夜間TTL護盾) ====================
def evaluate_cctv_shield(cctv_vis: Dict[str, Any], now_cst: datetime, ttl_min: float = 45.0, min_sharpness: float = 3.5) -> Dict[str, Any]:
    hr = now_cst.hour + now_cst.minute / 60.0
    is_night = (hr >= 17.75) or (hr <= 5.75)
    upd = str((cctv_vis or {}).get("updated_at", "")).replace(" CST", "").strip()
    age_min = 9999.0
    if upd:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                age_min = round((now_cst - datetime.strptime(upd, fmt).replace(tzinfo=CST)).total_seconds() / 60.0, 1)
                break
            except Exception:
                continue
    sanitized = copy.deepcopy(cctv_vis) if isinstance(cctv_vis, dict) else {}
    time_fresh = (not is_night) and (age_min <= ttl_min)
    cam_ok = {"north": False, "south": False}
    sharp_notes = []

    if not time_fresh:
        base_tag = f"NIGHT_OPTICAL_LOCK ({now_cst.strftime('%H:%M')} CST 入夜防噪鎖)" if is_night else f"TTL_STALE_LOCK ({age_min}m>{ttl_min}m)"
        for side in ("north", "south"):
            if isinstance(sanitized.get(side), dict):
                sanitized[side]["status"] = f"BYPASS_{base_tag.split()[0]}"
        reason = base_tag
        sharp_summary = "BYPASSED_BY_TIME_OR_TTL"
    else:
        for side in ("north", "south"):
            cam = sanitized.get(side)
            if not isinstance(cam, dict):
                sharp_notes.append(f"{side}:NO_DATA")
                continue
            raw_st = str(cam.get("status", ""))
            lens_st = str(cam.get("direct_lens_status", ""))
            sh_val = _to_float(cam.get("sharpness_score"))
            bad_kw = any(k in (raw_st + " " + lens_st).upper() for k in ("BLUR", "FAULT", "OFFLINE", "ERROR")) or any(k in raw_st for k in ("模糊", "異常", "斷線"))
            low_sh = (sh_val is not None and sh_val < min_sharpness)
            if bad_kw or low_sh:
                why = f"LOW_SHARPNESS({sh_val})" if low_sh else "LENS_ABNORMAL"
                cam["status"] = f"BYPASS_{why}"
                sharp_notes.append(f"{side}:BYPASS({sh_val if sh_val is not None else 'ERR'})")
            else:
                cam_ok[side] = (cam.get("hs_vision_m") is not None)
                sharp_notes.append(f"{side}:OK({sh_val if sh_val is not None else '--'})")
        sharp_summary = " | ".join(sharp_notes)
        if cam_ok["north"] or cam_ok["south"]:
            reason = f"ACTIVE_DAYLIGHT_FRESH [{sharp_summary}]"
        else:
            reason = f"LOW_SHARPNESS_LOCK [{sharp_summary}]"

    return {
        "allow_assimilation": bool(time_fresh and (cam_ok["north"] or cam_ok["south"])),
        "north_usable": cam_ok["north"],
        "south_usable": cam_ok["south"],
        "sharpness_summary": sharp_summary,
        "min_sharpness_limit": min_sharpness,
        "shield_state": reason,
        "age_minutes": age_min if age_min < 9000 else None,
        "effective_cctv_input": sanitized,
    }



GAS_AIS_TTL_MINUTES = 45.0


def sync_gas_ground_truth_and_ais(
    secrets: Dict[str, str],
    now_cst: datetime,
    crawler_res: Dict[str, Any],
    probe: Dict[str, Any],
    tdx_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    cr_out = dict(crawler_res or {})
    pr_out = dict(probe or {})
    gas_url = (secrets.get("GAS_GROUND_TRUTH_URL") or os.environ.get("GAS_GROUND_TRUTH_URL") or "").strip()
    gas_tok = (secrets.get("GAS_READ_TOKEN") or os.environ.get("GAS_READ_TOKEN") or "").strip()
    meta: Dict[str, Any] = {
        "status": "STANDBY_NO_URL",
        "ground_truth_applied": False,
        "real_ais_applied": False,
        "draught_guard": "LOCKED_1.50M",
    }
    if not gas_url:
        if isinstance(tdx_meta, dict):
            tdx_meta["gas_bridge"] = meta
        return cr_out, pr_out, meta

    sep = "&" if "?" in gas_url else "?"
    q_url = f"{gas_url}{sep}api=ground_truth&days=7"
    if gas_tok:
        q_url += "&token=" + urllib.parse.quote(gas_tok)

    ssl_ctx = _build_verified_ssl_ctx() if "_build_verified_ssl_ctx" in globals() else ssl.create_default_context()
    try:
        req = urllib.request.Request(q_url, headers={"Accept": "application/json", "User-Agent": "GEM-V70.4-GAS-Bridge"})
        with urllib.request.urlopen(req, timeout=8.0, context=ssl_ctx) as resp:
            payload = json.loads((resp.read() or b"{}").decode("utf-8", errors="replace"))
    except Exception as ex:
        meta["status"] = f"ERR_{type(ex).__name__}"
        meta["error"] = str(ex)[:80]
        if isinstance(tdx_meta, dict):
            tdx_meta["gas_bridge"] = meta
        return cr_out, pr_out, meta

    if not isinstance(payload, dict) or not payload.get("ok"):
        meta["status"] = "INVALID_PAYLOAD"
        if isinstance(tdx_meta, dict):
            tdx_meta["gas_bridge"] = meta
        return cr_out, pr_out, meta

    meta["status"] = "ONLINE_SYNCED"
    today_str = now_cst.strftime("%Y-%m-%d")
    cur_slot = "AM" if now_cst.hour <= 11 else "PM"
    gt_rows = payload.get("ground_truth") if isinstance(payload.get("ground_truth"), list) else []
    matched_gt = next(
        (r for slot_pref in (cur_slot, "FULL_DAY") for r in gt_rows
         if isinstance(r, dict) and str(r.get("date")) == today_str and str(r.get("window_slot")) == slot_pref),
        None,
    )
    if matched_gt:
        disp = str(matched_gt.get("actual_disposition") or "").upper()
        veto_map = {
            "PHYSICAL_VETO": 1, "INST_CLOSED": 1, "OPEN_NORMAL": 0,
            "PM_EARLY_EVAC": (1 if cur_slot == "PM" else 0),
            "AM_DELAY_OPEN": (1 if cur_slot == "AM" else 0),
        }
        if disp in veto_map:
            cr_out["official_veto"] = veto_map[disp]
            cr_out["ground_truth_source"] = "GAS_STRUCTURED_OFFICER_LOG"
            cr_out["structured_disposition"] = disp
            if bool(matched_gt.get("wufu_aborted_approach")):
                pr_out["aborted_approach_flag"] = True
                pr_out["delta_captain_risk_boost"] = max(float(pr_out.get("delta_captain_risk_boost", 0.0)), 0.18)
            meta["ground_truth_applied"] = True
            meta["matched_slot"] = matched_gt.get("window_slot")
            meta["matched_disposition"] = disp

    wufu_ais = payload.get("wufu_latest_ais") if isinstance(payload.get("wufu_latest_ais"), dict) else None
    if wufu_ais and str(wufu_ais.get("mmsi")) == "416017708":
        age_min = None
        if wufu_ais.get("age_minutes") is not None:
            try: age_min = float(wufu_ais["age_minutes"])
            except Exception: age_min = None
        elif wufu_ais.get("epoch_ms") is not None:
            try: age_min = (now_cst.timestamp() * 1000.0 - float(wufu_ais["epoch_ms"])) / 60000.0
            except Exception: age_min = None

        if age_min is not None and age_min < 0.0:
            meta["ais_ttl_status"] = f"CLOCK_SKEW_NEGATIVE({round(age_min, 1)})"
        elif age_min is not None and 0.0 <= age_min <= GAS_AIS_TTL_MINUTES:
            gz = str(wufu_ais.get("geofence_zone") or "").upper()
            for zk in ("zone", "patrol_zone", "status", "vessel_zone"):
                if zk in pr_out and gz in ("BERTHED_NORTH", "BERTHED_SOUTH", "APPROACHING_ISLAND", "WUSHI_PORT", "TRANSIT"):
                    pr_out[zk] = gz
            pr_out["is_real_ais"] = True
            pr_out["ais_source"] = wufu_ais.get("source_channel") or "GAS_AIS_BRIDGE"
            pr_out["ais_age_min"] = round(age_min, 1)
            pr_out["draught_guard"] = "LOCKED_1.50M"
            if bool(wufu_ais.get("aborted_approach_flag")):
                pr_out["aborted_approach_flag"] = True
                pr_out["delta_captain_risk_boost"] = max(float(pr_out.get("delta_captain_risk_boost", 0.0)), 0.18)
            meta["real_ais_applied"] = True
            meta["wufu_geofence_zone"] = gz
            meta["wufu_ais_age_min"] = round(age_min, 1)
        else:
            meta["ais_ttl_status"] = f"STALE_TTL({age_min})"

    if isinstance(tdx_meta, dict):
        tdx_meta["gas_bridge"] = meta
    return cr_out, pr_out, meta


def fetch_tdx_patrol_vessel_probe(
    secrets: Dict[str, str], now_cst: datetime, prior_probe: Optional[Dict[str, Any]] = None
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    tdx_keys = sorted([k for k in secrets.keys() if k.startswith("TDX_")])
    pairs = []
    if secrets.get("TDX_CLIENT_ID") and secrets.get("TDX_CLIENT_SECRET"):
        pairs.append(("TDX_CLIENT", secrets["TDX_CLIENT_ID"], secrets["TDX_CLIENT_SECRET"]))
    # TDX_MMID / TDX_MMUsername / TDX_MMPW 為 mqtt.transportdata.tw:8883 憑證（非 OAuth），僅供標記不送 Keycloak
    _tdx_mm_ready = bool(secrets.get("TDX_MMID") and secrets.get("TDX_MMUsername") and secrets.get("TDX_MMPW"))

    target_mmsis = {PRIMARY_PATROL_MMSI} | {x.strip() for x in secrets.get("PATROL_MMSI_LIST", "").split(",") if x.strip()}
    patrol_spec = {
        "vessel_name": WUFU_SPEC["name"], "mmsi": PRIMARY_PATROL_MMSI,
        "gt_tons": WUFU_SPEC["gt"], "draft_m": WUFU_SPEC["propeller_max_draft_m"],
        "beam_m": WUFU_SPEC["b_mld_m"], "loa_m": WUFU_SPEC["loa_m"],
        "gm_fluid_m": WUFU_SPEC["gm_fluid_full_m"], "spec_source": "OCEANWISE_CONTRACT_P24121_EXACT",
    }

    access_tok, active_group, expires_in = "", "", None
    if pairs:
        tok_url = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
        for label, cid, csec in pairs:
            body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": csec}).encode("utf-8")
            try:
                req = urllib.request.Request(tok_url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "GEM-V70.4-TDX"})
                with urllib.request.urlopen(req, timeout=6.0, context=_build_verified_ssl_ctx()) as resp:
                    tj = json.loads(resp.read().decode("utf-8"))
                if tj.get("access_token"):
                    access_tok, active_group, expires_in = tj["access_token"], label, tj.get("expires_in")
                    break
            except Exception:
                continue

    tdx_meta: Dict[str, Any] = {
        "source": "TDX",
        "status": "TOKEN_OK" if access_tok else ("OPTIONAL_NO_PAIR" if not pairs else "OPTIONAL_UNAVAILABLE"),
        "credential_group": active_group or None, "expires_in": expires_in, "tdx_keys_found": tdx_keys,
    }

    live_kin: Optional[Dict[str, Any]] = None
    queried: List[str] = []
    if access_tok:
        hdrs = {"Authorization": f"Bearer {access_tok}", "Accept": "application/json", "User-Agent": "GEM-V70.4-PatrolProbe"}
        import gzip as _gzip, time as _time, ssl as _ssl, urllib.error as _uerr
        _ssl_ctx = _build_verified_ssl_ctx() if "_build_verified_ssl_ctx" in globals() else _ssl.create_default_context()
        _reg_kws = ("蘇澳", "宜蘭", "烏石", "龜山", "東北角", "416017708", "DUNG BEI JIAU", "WU FU")

        def _read_tdx_json(_resp):
            _raw = _resp.read() or b""
            _enc = (_resp.headers.get("Content-Encoding") or "").lower() if getattr(_resp, "headers", None) else ""
            if "gzip" in _enc or _raw[:2] == b"\x1f\x8b":
                _raw = _gzip.decompress(_raw)
            return json.loads(_raw.decode("utf-8", errors="replace"))

        _mpb_alerts: Dict[str, Any] = {"status": "SKIPPED"}
        _mpb_news: Dict[str, Any] = {"status": "SKIPPED"}
        for _idx, (_ep_lbl, _ep_url, _list_key) in enumerate((
            ("MPB_ALERT", "https://tdx.transportdata.tw/api/basic/v3/Ship/Alert?$format=JSON", "Alerts"),
            ("MPB_NEWS",  "https://tdx.transportdata.tw/api/basic/v3/Ship/News?$format=JSON",  "Newses"),
        )):
            if _idx > 0:
                _time.sleep(0.4)
            try:
                with urllib.request.urlopen(urllib.request.Request(_ep_url, headers=hdrs), timeout=8.0, context=_ssl_ctx) as _r:
                    _st = getattr(_r, "status", None) or _r.getcode() or 200
                    _js = _read_tdx_json(_r)
                _arr = (_js.get(_list_key) or []) if isinstance(_js, dict) else []
                _hits = [
                    str(_it.get("Title") or _it.get("Description") or "")[:60]
                    for _it in _arr
                    if isinstance(_it, dict) and any(_k in json.dumps(_it, ensure_ascii=False).upper() for _k in _reg_kws)
                ]
                _summary = {
                    "status": f"HTTP_{_st}",
                    "count": len(_arr),
                    "updated_at": _js.get("UpdateTime") if isinstance(_js, dict) else None,
                    "top_titles": [str(_it.get("Title") or "")[:50] for _it in _arr[:3] if isinstance(_it, dict)],
                    "regional_hits": _hits[:5],
                }
                queried.append(f"{_ep_lbl}_HTTP_{_st}(n={len(_arr)},reg={len(_hits)})")
                if _ep_lbl == "MPB_ALERT":
                    _mpb_alerts = _summary
                else:
                    _mpb_news = _summary
            except _uerr.HTTPError as _he:
                queried.append(f"{_ep_lbl}_HTTP_{_he.code}")
                if _ep_lbl == "MPB_ALERT":
                    _mpb_alerts = {"status": f"HTTP_{_he.code}"}
                else:
                    _mpb_news = {"status": f"HTTP_{_he.code}"}
            except Exception as _ex:
                queried.append(f"{_ep_lbl}_ERR_{type(_ex).__name__}")
                if _ep_lbl == "MPB_ALERT":
                    _mpb_alerts = {"status": f"ERR_{type(_ex).__name__}"}
                else:
                    _mpb_news = {"status": f"ERR_{type(_ex).__name__}"}
        tdx_meta["mpb_alerts_summary"] = _mpb_alerts
        tdx_meta["mpb_news_summary"] = _mpb_news
    tdx_meta["ais_endpoint_status"] = "NO_PUBLIC_AIS_IN_TDX_V3_SHIP"
    tdx_meta["tdx_mm_role"] = "MQTT_TLS_ALERT_STREAM_ONLY_NOT_OAUTH" if (_tdx_mm_ready or secrets.get("TDX_MMID")) else None
    tdx_meta["wufu_ais_identity"] = {"mmsi": PRIMARY_PATROL_MMSI, "registered_name": "DUNG BEI JIAU WU FU", "flag": "TW"}
    tdx_meta["patrol_odata_queries"] = queried or ["TOKEN_OK_CONTRACT_SPEC_LOCKED"]

    # 掃描本地/倉庫歷史 AIS 軌跡檔
    hist_pts: List[Dict[str, Any]] = []
    hist_files: List[str] = []
    patterns = [
        os.path.join(LOCAL_DIR, "*ais*.csv"), os.path.join(LOCAL_DIR, "*marinetraffic*.csv"),
        os.path.join(LOCAL_DIR, "data", "*ais*.csv"), os.path.join(LOCAL_DIR, "data", "*marinetraffic*.csv"),
        os.path.join(LOCAL_DIR, "*ais*.json"), os.path.join(LOCAL_DIR, "data", "*ais*.json"),
    ]
    seen_fp = set()
    for pat in patterns:
        for fp in glob.glob(pat):
            if fp in seen_fp or "live_status" in fp:
                continue
            seen_fp.add(fp)
            try:
                rows_raw = []
                if fp.lower().endswith(".csv"):
                    with open(fp, "r", encoding="utf-8-sig", errors="ignore") as f:
                        rows_raw = list(csv.DictReader(f))
                else:
                    with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                        j_obj = json.load(f)
                        rows_raw = j_obj if isinstance(j_obj, list) else (j_obj.get("data") or j_obj.get("records") or [])
                matched = 0
                for row in rows_raw:
                    if not isinstance(row, dict):
                        continue
                    m_id = str(row.get("MMSI") or row.get("mmsi") or "").strip()
                    v_nm = str(row.get("SHIPNAME") or row.get("VesselName") or row.get("vessel_name") or "").strip().upper()
                    ts_s = str(row.get("TIMESTAMP") or row.get("timestamp") or row.get("UpdateTime") or "").replace("T", " ")
                    la = _to_float(row.get("LAT") or row.get("lat") or row.get("Latitude"))
                    lo = _to_float(row.get("LON") or row.get("lon") or row.get("Longitude"))
                    sp = _to_float(row.get("SPEED") or row.get("SOG") or row.get("sog_kts") or 0.0) or 0.0
                    sog_v = round(sp / 10.0, 2) if sp > 45.0 else round(sp, 2)
                    if la is None or lo is None:
                        continue
                    is_early_fp = (len(ts_s) >= 16 and "07:20" <= ts_s[11:16] <= "08:35" and haversine_km(la, lo, GEOFENCES["ISLAND_ZONE"]["lat"], GEOFENCES["ISLAND_ZONE"]["lon"]) <= 2.4)
                    if (m_id in target_mmsis) or any(k in v_nm for k in PATROL_KEYWORDS) or is_early_fp:
                        hist_pts.append({"lat": la, "lon": lo, "sog": sog_v, "ts": ts_s})
                        matched += 1
                if matched > 0:
                    hist_files.append(os.path.basename(fp))
            except Exception:
                continue

    zone_state = "STANDBY_WUSHI_OR_OFFLINE"
    bdi_ratio = float((prior_probe or {}).get("bdi_berthing_dilation", 1.05))
    emp_n_kts = float((prior_probe or {}).get("empirical_approach_kts", {}).get("north", 2.8))
    emp_s_kts = float((prior_probe or {}).get("empirical_approach_kts", {}).get("south", 2.2))
    aborted, hopped_south, early_evac = False, False, False

    if hist_pts:
        n_spds = [p["sog"] for p in hist_pts if haversine_km(p["lat"], p["lon"], GEOFENCES["NORTH_PIER"]["lat"], GEOFENCES["NORTH_PIER"]["lon"]) <= 0.30 and 0.8 < p["sog"] <= 6.0]
        s_spds = [p["sog"] for p in hist_pts if haversine_km(p["lat"], p["lon"], GEOFENCES["SOUTH_PIER"]["lat"], GEOFENCES["SOUTH_PIER"]["lon"]) <= 0.30 and 0.8 < p["sog"] <= 6.0]
        if n_spds:
            emp_n_kts = round(sum(n_spds) / len(n_spds), 2)
        if s_spds:
            emp_s_kts = round(sum(s_spds) / len(s_spds), 2)

    if live_kin:
        la, lo, sog, cog, drift = live_kin["lat"], live_kin["lon"], live_kin["sog_kts"], live_kin["cog_deg"], live_kin["leeway_drift_deg"]
        dn = haversine_km(la, lo, GEOFENCES["NORTH_PIER"]["lat"], GEOFENCES["NORTH_PIER"]["lon"])
        ds = haversine_km(la, lo, GEOFENCES["SOUTH_PIER"]["lat"], GEOFENCES["SOUTH_PIER"]["lon"])
        dw = haversine_km(la, lo, GEOFENCES["WUSHI_PORT"]["lat"], GEOFENCES["WUSHI_PORT"]["lon"])
        di = haversine_km(la, lo, GEOFENCES["ISLAND_ZONE"]["lat"], GEOFENCES["ISLAND_ZONE"]["lon"])
        if dw <= GEOFENCES["WUSHI_PORT"]["radius_km"]:
            zone_state = "AT_WUSHI_PORT"
        elif dn <= GEOFENCES["NORTH_PIER"]["radius_km"]:
            zone_state = "BERTHED_NORTH" if sog <= 0.8 else "APPROACHING_NORTH"
            if 0.8 < sog <= 6.0:
                emp_n_kts = round(0.7 * emp_n_kts + 0.3 * sog, 2)
            bdi_ratio = round(1.0 + max(0.0, (2.8 - max(0.5, sog)) * 0.45) + (drift / 25.0), 2)
        elif ds <= GEOFENCES["SOUTH_PIER"]["radius_km"]:
            zone_state, hopped_south = ("BERTHED_SOUTH" if sog <= 0.8 else "APPROACHING_SOUTH"), True
            if 0.8 < sog <= 6.0:
                emp_s_kts = round(0.7 * emp_s_kts + 0.3 * sog, 2)
            bdi_ratio = round(1.0 + max(0.0, (2.2 - max(0.5, sog)) * 0.45) + (drift / 25.0), 2)
        elif di <= GEOFENCES["ISLAND_ZONE"]["radius_km"]:
            zone_state = "ISLAND_RECON_PATROL"
            if 215.0 <= cog <= 275.0 and sog >= 6.5:
                if now_cst.hour < 11:
                    aborted, zone_state = True, "ABORTED_APPROACH_RETURNING_WUSHI"
                elif 11 <= now_cst.hour <= 14:
                    early_evac, zone_state = True, "EARLY_PM_EVACUATION_TO_WUSHI"
        else:
            zone_state = "TRANSIT_CHANNEL"

    delta_captain = 0.18 if aborted else (0.12 if (bdi_ratio > 1.80 or early_evac) else 0.0)
    probe = {
        "probe_anchor": f"{patrol_spec['vessel_name']} (MMSI: {patrol_spec['mmsi']}, GT={patrol_spec['gt_tons']})",
        "patrol_static_params": patrol_spec,
        "live_kinematics": live_kin,
        "spatial_zone_state": zone_state,
        "bdi_berthing_dilation": bdi_ratio,
        "delta_captain_risk_boost": delta_captain,
        "aborted_approach_flag": aborted,
        "pier_hopping_south_flag": hopped_south,
        "early_pm_evac_flag": early_evac,
        "empirical_approach_kts": {"north": emp_n_kts, "south": emp_s_kts},
        "historical_ais_files_ingested": hist_files,
        "historical_patrol_points_matched": len(hist_pts),
    }
    return tdx_meta, probe


def _parse_cwa_ob0075_payload(raw: Dict[str, Any], target_station_id: str = "46708A") -> Dict[str, Any]:
    ok_flag = str(raw.get("Success", raw.get("success", "true"))).lower()
    if ok_flag not in ("true", "1"):
        return {
            "status": "BUOY_API_NOT_SUCCESS", "station_id": target_station_id,
            "buoy_hs_m": None, "buoy_tp_s": None, "dataset_fields": [],
            "dataset_has_wave_fields": False, "upstream_longdong_46694a": None,
            "wave_primary_source": "OPEN_METEO_MARINE_PRIMARY",
        }
    result = raw.get("Result") or raw.get("result") or {}
    fields = [str(f.get("Id") or f.get("id") or "") for f in (result.get("Fields") or result.get("fields") or []) if isinstance(f, dict)]
    has_wave_schema = any(any(k in f.lower() for k in ("waveheight", "waveperiod", "swell", "significantwave")) for f in fields)
    recs_root = raw.get("Records") if "Records" in raw else raw.get("records")
    rows: List[Tuple[str, str, str, Dict[str, Any]]] = []

    def _walk(node: Any, inh_sid: str = "", inh_sname: str = ""):
        if isinstance(node, list):
            for it in node:
                _walk(it, inh_sid, inh_sname)
        elif isinstance(node, dict):
            sid = str(node.get("StationID") or node.get("stationId") or "")
            sname = str(node.get("StationName") or node.get("stationName") or "")
            st_obj = node.get("Station") or node.get("station")
            if isinstance(st_obj, dict):
                sid = str(st_obj.get("StationID") or st_obj.get("stationId") or sid)
                sname = str(st_obj.get("StationName") or st_obj.get("stationName") or sname)
            cur_sid, cur_sname = sid or inh_sid, sname or inh_sname
            we_obj = node.get("WeatherElements") or node.get("WeatherElement")
            obs_dict = we_obj if isinstance(we_obj, dict) else node
            dt_raw = node.get("DateTime") or node.get("DataTime") or node.get("ObsTime") or obs_dict.get("DateTime") or obs_dict.get("DataTime")
            if isinstance(dt_raw, dict):
                dt_raw = dt_raw.get("DateTime") or dt_raw.get("DataTime")
            lks = {k.lower() for k in obs_dict.keys()}
            has_val = any(k in lks for k in ("waveheight", "significantwaveheight", "waveperiod", "peakwaveperiod", "tideheight", "tidelevel", "sealevel", "waterlevel"))
            if has_val and dt_raw is not None:
                rows.append((cur_sid, cur_sname, str(dt_raw), obs_dict))
                return
            for v in node.values():
                if isinstance(v, (dict, list)):
                    _walk(v, cur_sid, cur_sname)

    _walk(recs_root)
    rows.sort(key=lambda x: x[2], reverse=True)

    def _pick_num(d: Dict[str, Any], cands: Tuple[str, ...], lo: float, hi: float):
        lk = {k.lower(): v for k, v in d.items()}
        for c in cands:
            if c.lower() in lk:
                val = _to_float(lk[c.lower()])
                if val is not None and lo <= val <= hi:
                    return val, c
        return None, None

    if not fields and rows:
        fields = sorted({k for r in rows[:5] for k in r[3].keys()})
        has_wave_schema = any(any(t in k.lower() for t in ("waveheight", "waveperiod", "swell", "significantwave")) for k in fields)

    def _extract_wave(st_id_kw: str, name_kw: str):
        st_rows = [r for r in rows if (st_id_kw in r[0]) or (name_kw and name_kw in r[1])]
        hs_v, tp_v, wd_v, obs_ts = None, None, None, None
        for _, _, dt_s, d in st_rows:
            if hs_v is None:
                vh, _ = _pick_num(d, ("WaveHeight", "SignificantWaveHeight", "Hs"), 0.0, 30.0)
                if vh is not None:
                    hs_v, obs_ts = vh, obs_ts or dt_s
            if tp_v is None:
                vt, _ = _pick_num(d, ("WavePeriod", "PeakWavePeriod", "MeanWavePeriod", "Tp"), 2.0, 30.0)
                if vt is not None:
                    tp_v, obs_ts = vt, obs_ts or dt_s
            if wd_v is None:
                vw, _ = _pick_num(d, ("WaveDirection", "MeanWaveDirection"), 0.0, 360.0)
                if vw is not None:
                    wd_v = vw
            if hs_v is not None and tp_v is not None and wd_v is not None:
                break
        return hs_v, tp_v, wd_v, obs_ts

    # 1) 主浮標 46708A (龜山島)
    valid_hs, valid_tp, valid_wd, wave_ts = _extract_wave(target_station_id, "龜山")

    # 2) 上游 32km 哨兵浮標 46694A (龍洞：僅作驗證與預警參考，不直接覆蓋龜山島波高)
    ld_hs, ld_tp, ld_wd, ld_ts = _extract_wave("46694A", "龍洞")
    longdong_sentinel = {
        "station_id": "46694A",
        "status": "ONLINE" if (ld_hs is not None or ld_tp is not None) else "OFFLINE_OR_NULL",
        "hs_m": ld_hs,
        "tp_s": ld_tp,
        "wave_dir_deg": ld_wd,
        "observed_at": ld_ts,
    }

    # 3) 鄰近潮位原始值（基準面待對齊，僅稽核記錄不直接覆寫 L.W.O.S.T. η）
    tide_station, tide_val, tide_field, tide_ts = None, None, None, None
    for kw in (target_station_id, "龜山", "烏石", "梗枋", "龍洞", "蘇澳", "46694", "46706", "C4U"):
        for sid, sname, dt_s, d in [r for r in rows if (kw in r[0]) or (kw in r[1])]:
            tv, tf = _pick_num(d, ("TideHeight", "TideLevel", "SeaLevel", "WaterLevel"), -500.0, 1000.0)
            if tv is not None:
                tide_station = f"{sid} {sname}".strip()
                tide_val, tide_field, tide_ts = tv, tf, dt_s
                break
        if tide_val is not None:
            break

    if valid_hs is not None or valid_tp is not None:
        status = "BUOY_46708A_ONLINE"
    elif ld_hs is not None or ld_tp is not None:
        status = "BUOY_46708A_OFFLINE_LONGDONG_46694A_ONLINE"
    elif fields and not has_wave_schema:
        status = "O_B0075_001_TIDE_ONLY_NO_WAVE_FIELDS"
    elif tide_val is not None:
        status = "BUOY_46708A_NO_WAVE_TIDE_AVAILABLE"
    elif rows:
        status = "BUOY_46708A_NOT_IN_DATASET"
    else:
        status = "BUOY_46708A_EMPTY_RECORDS"

    return {
        "status": status, "station_id": target_station_id,
        "buoy_hs_m": valid_hs, "buoy_tp_s": valid_tp, "buoy_wave_dir_deg": valid_wd,
        "observed_at": wave_ts,
        "upstream_longdong_46694a": longdong_sentinel,
        "dataset_fields": fields[:16], "dataset_has_wave_fields": has_wave_schema,
        "tide_station_matched": tide_station, "tide_raw_value": tide_val,
        "tide_field_name": tide_field, "tide_observed_at": tide_ts,
        "wave_primary_source": "CWA_46708A" if (valid_hs is not None or valid_tp is not None) else "OPEN_METEO_MARINE_PRIMARY",
    }


def fetch_cwa_buoy_46708a(secrets: Dict[str, str]) -> Dict[str, Any]:
    cwa_key = next((v for k, v in secrets.items() if k.startswith("CWA_API") and len(v) > 8), "")
    if not cwa_key:
        return {
            "status": "NO_KEY", "station_id": GUISHAN_BUOY_STATION_ID,
            "buoy_hs_m": None, "buoy_tp_s": None, "upstream_longdong_46694a": None,
            "wave_primary_source": "OPEN_METEO_MARINE_PRIMARY",
        }
    url = f"https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-B0075-001?Authorization={urllib.parse.quote(cwa_key)}&format=JSON"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GEM-V70.4-Buoy"}), timeout=10.0, context=_build_verified_ssl_ctx()) as r:
            raw = json.loads(r.read().decode("utf-8", errors="replace"))
        return _parse_cwa_ob0075_payload(raw, GUISHAN_BUOY_STATION_ID)
    except Exception as e:
        return {
            "status": "BUOY_FALLBACK_OPENMETEO", "station_id": GUISHAN_BUOY_STATION_ID,
            "buoy_hs_m": None, "buoy_tp_s": None, "upstream_longdong_46694a": None,
            "wave_primary_source": "OPEN_METEO_MARINE_PRIMARY",
            "note": str(e).replace(cwa_key, "***")[:60],
        }


def fetch_cwa_weather(secrets: Dict[str, str], now_cst: datetime) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    cwa_key = next((v for k, v in secrets.items() if k.startswith("CWA_API") and len(v) > 8), "")
    if not cwa_key:
        return ({"source": "CWA", "status": "NO_KEY_DETECTED"}, {})
    url = f"https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-A0003-001?Authorization={urllib.parse.quote(cwa_key)}&format=JSON"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GEM-V70.4-CWA"}), timeout=8.0) as r:
            raw = json.loads(r.read().decode("utf-8"))
        if str(raw.get("success", "")).lower() != "true":
            return ({"source": "CWA", "status": "CHECK_DATASET_AUTH"}, {})
        stations = (raw.get("records") or {}).get("Station") or (raw.get("records") or {}).get("location") or []
        picked = None
        for kw in ("蘇澳", "頭城", "龜山", "宜蘭", "彭佳嶼", "基隆"):
            for st in stations:
                st_name = str(st.get("StationName") or st.get("locationName") or "")
                county = str((st.get("GeoInfo") or {}).get("CountyName") or "")
                if kw in st_name or (kw == "宜蘭" and "宜蘭" in county):
                    picked = st
                    break
            if picked is not None:
                break
        if picked is None and stations:
            picked = stations[0]
        if picked is None:
            return ({"source": "CWA", "status": "NO_STATIONS"}, {})

        st_label = str(picked.get("StationName") or picked.get("locationName") or "UNKNOWN")
        we = picked.get("WeatherElement")
        out: Dict[str, Any] = {"cwa_station": st_label}
        if isinstance(we, dict):
            t_v, rh_v = _to_float(we.get("AirTemperature")), _to_float(we.get("RelativeHumidity"))
            w_v, wd_v = _to_float(we.get("WindSpeed")), _to_float(we.get("WindDirection"))
            p_v = _to_float(we.get("AirPressure"))
            rain_v = _to_float((we.get("Now") or {}).get("Precipitation") if isinstance(we.get("Now"), dict) else None)
        else:
            kv = {str(it.get("elementName")): it.get("elementValue") for it in (picked.get("weatherElement") or []) if isinstance(it, dict)}
            t_v, rh_v, w_v, wd_v = _to_float(kv.get("TEMP")), _to_float(kv.get("HUMD")), _to_float(kv.get("WDSD")), _to_float(kv.get("WDIR"))
            p_v, rain_v = _to_float(kv.get("PRES")), _to_float(kv.get("H_24R"))
        if t_v is not None:
            out["temperature_c"] = round(t_v, 1)
        if rh_v is not None:
            out["humidity_pct"] = round(rh_v * 100.0 if rh_v <= 1.0 else rh_v, 1)
        if w_v is not None:
            out["wind_speed"] = round(w_v, 2)
        if wd_v is not None and 0.0 <= wd_v <= 360.0:
            out["wind_dir_deg"] = round(wd_v, 1)
            out["delta_theta"] = round(abs(((wd_v - 18.0 + 180.0) % 360.0) - 180.0), 1)
        if p_v is not None and p_v > 800.0:
            out["pressure_hpa"] = round(p_v, 1)
        if rain_v is not None:
            out["rain_24h_mm"] = round(rain_v, 1)
        return ({"source": "CWA", "status": "ONLINE", "station": st_label, "parsed_fields": sorted(out.keys()), "checked_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST")}, out)
    except Exception as e:
        return ({"source": "CWA", "status": "FALLBACK", "error": str(e)[:80]}, {})


def _build_verified_ssl_ctx() -> ssl.SSLContext:
    """嚴格啟用 TLS 憑證驗證（優先使用 certifi，絕不關閉憑證檢查）"""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


LONG_WAVE_HS_MIN_M = 0.75
WIND_GUST_VETO_MS = 12.0
RAIN_HR_VETO_MM = 10.0
RAIN_WIN_VETO_MM = 20.0
RAIN_HR_CAUTION_MM = 5.0
RAIN_WIN_CAUTION_MM = 10.0


BRIDGE_U3_DERATING_ACTIVE = True
BRIDGE_PULSE_NORMAL_PAX = 50
BRIDGE_PULSE_U3_GREY_PAX = 35
CCTV_OVERTOPPING_VETO_PCT = 15.0
FLEET_SUSPENSION_VETO_RATIO = 0.70
SEISMIC_PGA_SOUTH_LOCK_GAL = 180.0
BUOY_46694A_SHORT_WAVE_RATIO = 0.86

CCTV_RL_LEARNING_RATE = 0.04
CCTV_RL_MAX_POS_BIAS = 0.18
CCTV_RL_MAX_NEG_BIAS = -0.05
CCTV_RL_MIN_RESIDUAL_M = 0.03
CCTV_RL_MIN_CLARITY = 4.5          # ★ 清晰度最低門檻（低於此值視為霧/雨/沾鹽，只記錄不訓練）
CCTV_RL_MAX_OFFSHORE_RATIO = 1.05  # ★ 光學異常上限（港池視覺波高不應超過外海波高 1.05 倍）


def apply_cctv_rl_residual_update(
    engine: Any,
    cctv_eff: Any,
    obs_packet: Dict[str, Any],
    lr: float = CCTV_RL_LEARNING_RATE,
    min_bias: float = CCTV_RL_MAX_NEG_BIAS,
    max_bias: float = CCTV_RL_MAX_POS_BIAS,
    min_clarity: float = CCTV_RL_MIN_CLARITY,
) -> Dict[str, Any]:
    """
    將線上 CCTV 北岸視覺實測 (hs_vision_m) 與外海/模型先驗計算的殘差，
    直接納入強化學習 ewma_kd_bias 權重更新。
    內建三重防呆：
      1. 狀態相容：支援英文 ONLINE 與中文「直讀」
      2. 清晰度防呆：clarity < min_clarity 時略過更新，防髒畫面污染
      3. 光學異常防呆：hs_vision_m > hs_offshore * 1.05 時略過更新
    """
    result: Dict[str, Any] = {
        "updated": False,
        "reason": "NO_ONLINE_CCTV_VISION",
        "hs_vision_m": None,
        "hs_prior_m": None,
        "residual_m": None,
        "clarity": None,
        "old_ewma_kd_bias": None,
        "new_ewma_kd_bias": None,
        "iteration": getattr(engine, "iteration", None),
    }
    if not isinstance(cctv_eff, dict):
        return result

    north_vis = cctv_eff.get("north")
    if not isinstance(north_vis, dict):
        return result

    status_str = str(north_vis.get("status") or "").upper()
    hs_vis_raw = north_vis.get("hs_vision_m")
    if not (status_str.startswith("ONLINE") or "直讀" in status_str) or hs_vis_raw is None:
        return result

    # 防呆 1：鏡頭清晰度檢查
    clarity_raw = None
    for ck in ("clarity", "clarity_score", "sharpness", "health_clarity"):
        if north_vis.get(ck) is not None:
            clarity_raw = north_vis.get(ck)
            break
    if clarity_raw is None and isinstance(cctv_eff.get("north_clarity"), (int, float, str)):
        clarity_raw = cctv_eff.get("north_clarity")

    if clarity_raw is not None:
        try:
            clarity_val = float(clarity_raw)
            result["clarity"] = round(clarity_val, 2)
            if clarity_val < min_clarity:
                result["reason"] = f"SKIP_LOW_CLARITY({clarity_val:.2f}<{min_clarity:.2f})"
                return result
        except Exception:
            pass

    try:
        hs_vis = float(hs_vis_raw)
        hs_offshore = max(0.20, float((obs_packet or {}).get("hs", 0.60)))
    except Exception:
        result["reason"] = "INVALID_NUMERIC_VALUE"
        return result

    # 防呆 2：光學異常暴衝檢查
    if hs_vis > hs_offshore * CCTV_RL_MAX_OFFSHORE_RATIO:
        result["hs_vision_m"] = round(hs_vis, 3)
        result["reason"] = f"SKIP_OPTICAL_SPIKE(vis={hs_vis:.2f}m > offshore={hs_offshore:.2f}m*{CCTV_RL_MAX_OFFSHORE_RATIO})"
        return result

    params = getattr(engine, "params", None)
    if not isinstance(params, dict):
        result["reason"] = "ENGINE_PARAMS_MISSING"
        return result

    old_bias = float(params.get("ewma_kd_bias", 0.0))
    kd_base = float(params.get("Kd_base", 0.45))
    hs_prior = round(hs_offshore * min(1.0, max(0.25, kd_base + old_bias)), 3)
    residual = round(hs_vis - hs_prior, 3)

    result.update({
        "hs_vision_m": round(hs_vis, 3),
        "hs_prior_m": hs_prior,
        "residual_m": residual,
        "old_ewma_kd_bias": round(old_bias, 5),
    })

    if abs(residual) < CCTV_RL_MIN_RESIDUAL_M:
        result["reason"] = "RESIDUAL_WITHIN_DEADBAND"
        result["new_ewma_kd_bias"] = round(old_bias, 5)
        return result

    norm_err = max(-0.35, min(0.35, residual / hs_offshore))
    new_bias = round(max(min_bias, min(max_bias, old_bias + lr * norm_err)), 5)
    params["ewma_kd_bias"] = new_bias

    if hasattr(engine, "iteration"):
        try:
            engine.iteration = int(engine.iteration) + 1
        except Exception:
            pass

    result.update({
        "updated": True,
        "reason": "CCTV_VISION_RESIDUAL_APPLIED",
        "new_ewma_kd_bias": new_bias,
        "iteration": getattr(engine, "iteration", None),
    })
    return result


def calibrate_buoy_46694a_fallback(hs_raw: float, tp_s: float, using_46694a_fallback: bool) -> float:
    if not using_46694a_fallback:
        return round(float(hs_raw), 2)
    if tp_s >= 9.5:
        ratio = 1.00
    elif tp_s <= 7.5:
        ratio = BUOY_46694A_SHORT_WAVE_RATIO
    else:
        ratio = BUOY_46694A_SHORT_WAVE_RATIO + (1.00 - BUOY_46694A_SHORT_WAVE_RATIO) * ((tp_s - 7.5) / 2.0)
    return round(float(hs_raw) * ratio, 2)


def eval_v92_greyzone_interlocks(
    p_veto: float,
    hs_offshore_m: float,
    tp_s: float,
    hs_pier_north_m: float,
    wind_speed_ms: float,
    wind_gust_ms: Optional[float] = None,
    swell_dir_deg: Optional[float] = None,
    tidal_phase: str = "平潮",
    freeboard_north_m: float = 1.20,
    cctv_overtopping_pct: Optional[float] = None,
    fleet_suspension_ratio: Optional[float] = None,
    recent_pga_gal: float = 0.0,
    temp_c: Optional[float] = None,
    rh_pct: Optional[float] = None,
    active_berth: str = "NORTH_PIER",
    bridge_u3_active: bool = BRIDGE_U3_DERATING_ACTIVE,
) -> Dict[str, Any]:
    veto_tags: List[str] = []
    advisories: List[str] = []
    delta_grey = 0.0
    gu = float(wind_gust_ms) if wind_gust_ms is not None else float(wind_speed_ms)

    refraction_sector = "NEUTRAL"
    steep_wave_setup_m = 0.0
    if swell_dir_deg is not None:
        sd = float(swell_dir_deg) % 360.0
        if sd >= 330.0 or sd <= 30.0:
            refraction_sector = "NORTH_DIRECT_NNW_NNE"
            if hs_offshore_m >= 0.90:
                delta_grey += 0.06
                advisories.append(f"北岸折射敏感扇區(波向={sd:.0f}° NNW-NNE)")
        elif 125.0 <= sd <= 195.0:
            refraction_sector = "SOUTH_STEEP_SE_S"
            steep_wave_setup_m = round(min(0.45, 0.14 * hs_offshore_m * max(1.0, tp_s / 9.0)), 2)
            if hs_offshore_m >= 0.85:
                advisories.append(f"南岸SE-S直擊扇區(1/5陡坡碎波抬升≈+{steep_wave_setup_m:.2f}m)")

    ebb_eddy_caution = ("退" in str(tidal_phase) or "EBB" in str(tidal_phase).upper()) and (hs_pier_north_m >= 0.70 or gu >= 8.5)
    if ebb_eddy_caution:
        delta_grey += 0.04
        advisories.append("北岸退潮分流環流態(建議觸岸上下客即離、嚴控法線夾角)")

    cctv_veto = (cctv_overtopping_pct is not None) and (float(cctv_overtopping_pct) >= CCTV_OVERTOPPING_VETO_PCT)
    if cctv_veto:
        veto_tags.append(f"CCTV潑浪漫頂率破防({float(cctv_overtopping_pct):.1f}%>={CCTV_OVERTOPPING_VETO_PCT:.0f}%)")

    fleet_veto = (fleet_suspension_ratio is not None) and (float(fleet_suspension_ratio) >= FLEET_SUSPENSION_VETO_RATIO)
    if fleet_veto:
        veto_tags.append(f"烏石港船隊共識停航熔斷(停航率={float(fleet_suspension_ratio)*100:.0f}%>=70%)")

    seismic_south_lock = float(recent_pga_gal) >= SEISMIC_PGA_SOUTH_LOCK_GAL
    if seismic_south_lock:
        advisories.append(f"強震陡崖落石鎖啟動(PGA={float(recent_pga_gal):.0f}gal>=180gal：鎖定南岸並巡檢環湖/坑道)")

    eff_p_veto = 1.0 if veto_tags else round(min(0.99, max(0.01, float(p_veto) + delta_grey)), 3)

    is_grey_stress = (eff_p_veto >= 0.22) or (gu >= 10.0) or (hs_pier_north_m >= 0.85)
    if bridge_u3_active and is_grey_stress:
        bridge_pulse_limit = BRIDGE_PULSE_U3_GREY_PAX
        bridge_mode = "U3_GREY_DERATED_35PAX"
    else:
        bridge_pulse_limit = BRIDGE_PULSE_NORMAL_PAX
        bridge_mode = "NORMAL_50PAX"

    north_helipad_ready = (
        (not cctv_veto)
        and (freeboard_north_m >= 0.50)
        and (hs_pier_north_m <= 1.13)
        and (gu < 13.8)
        and (active_berth != "SOUTH_PIER_ONLY")
    )

    heat_shock_alert = (
        (temp_c is not None and rh_pct is not None)
        and (float(temp_c) >= 32.0 and float(rh_pct) >= 61.0 and float(wind_speed_ms) < 3.8)
    )

    if eff_p_veto >= 0.78 or veto_tags:
        highland_401_status = "CLOSED_ISLAND_VETO"
    elif not north_helipad_ready:
        highland_401_status = "CLOSED_NO_NORTH_MEDEVAC"
        advisories.append("北岸NA-107停機坪受限：連動暫停開放401高地B線(僅開放龜尾平地A線)")
    elif seismic_south_lock:
        highland_401_status = "CLOSED_POST_QUAKE_INSPECTION"
    elif heat_shock_alert:
        highland_401_status = "OPEN_HEAT_SHOCK_WARNING"
        advisories.append(f"401高地熱休克預警(T={float(temp_c):.1f}°C, RH={float(rh_pct):.0f}%, 微風散熱不良)")
    else:
        highland_401_status = "OPEN_NORMAL"

    whale_watch_fallback_recommended = (eff_p_veto >= 0.78 or bool(veto_tags)) and (hs_offshore_m < 1.50) and (gu < 12.0)

    return {
        "effective_p_veto": eff_p_veto,
        "delta_grey_micro": round(delta_grey, 3),
        "refraction_sector": refraction_sector,
        "steep_wave_setup_south_m": steep_wave_setup_m,
        "ebb_eddy_caution": ebb_eddy_caution,
        "cctv_overtopping_veto": cctv_veto,
        "fleet_consensus_veto": fleet_veto,
        "seismic_south_cliff_lock": seismic_south_lock,
        "bridge_1389_pulse_pax": bridge_pulse_limit,
        "bridge_1389_mode": bridge_mode,
        "north_helipad_na107_ready": north_helipad_ready,
        "highland_401_heat_alert": heat_shock_alert,
        "highland_401_status": highland_401_status,
        "whale_watch_fallback_recommended": whale_watch_fallback_recommended,
        "v92_veto_tags": veto_tags,
        "v92_advisories": advisories,
    }


def _eval_compound_metocean_flags(
    hs: float,
    tp: float,
    ws: Optional[float] = None,
    gust: Optional[float] = None,
    wdir: Optional[float] = None,
    sdir: Optional[float] = None,
    precip_hr: Optional[float] = None,
    rain_win: Optional[float] = None,
    tp_limit: float = 12.0,
) -> Dict[str, Any]:
    """共用四規則判準：長浪波高下限 / 強陣風 / 強對流降雨 / 風湧夾角（單一事實來源）"""
    veto_tags: List[str] = []
    advisories: List[str] = []
    delta_compound = 0.0

    tp12_veto = (tp >= tp_limit) and (hs >= LONG_WAVE_HS_MIN_M)
    tp12_low_hs_watch = (tp >= tp_limit) and (hs < LONG_WAVE_HS_MIN_M)
    if tp12_veto:
        veto_tags.append(f"長浪共振崩解(Tp={tp:.1f}s>={tp_limit:.1f}s & Hs={hs:.2f}m>={LONG_WAVE_HS_MIN_M:.2f}m)")
    elif tp12_low_hs_watch:
        advisories.append(f"低波高長湧觀察(Tp={tp:.1f}s但Hs={hs:.2f}m<{LONG_WAVE_HS_MIN_M:.2f}m)")

    gust_veto = (gust is not None) and (float(gust) >= WIND_GUST_VETO_MS)
    if gust_veto:
        veto_tags.append(f"強陣風超標(Gust={float(gust):.1f}m/s>={WIND_GUST_VETO_MS:.1f}m/s)")

    rain_veto = ((precip_hr is not None) and (float(precip_hr) >= RAIN_HR_VETO_MM)) or (
        (rain_win is not None) and (float(rain_win) >= RAIN_WIN_VETO_MM)
    )
    rain_caution = (not rain_veto) and (
        ((precip_hr is not None) and (float(precip_hr) >= RAIN_HR_CAUTION_MM))
        or ((rain_win is not None) and (float(rain_win) >= RAIN_WIN_CAUTION_MM))
    )
    if rain_veto:
        if precip_hr is not None and float(precip_hr) >= RAIN_HR_VETO_MM:
            veto_tags.append(f"強對流豪雨警戒(單時={float(precip_hr):.1f}mm>={RAIN_HR_VETO_MM:.0f}mm/h)")
        else:
            veto_tags.append(f"強對流豪雨警戒(時窗={float(rain_win):.1f}mm>={RAIN_WIN_VETO_MM:.0f}mm)")
    elif rain_caution:
        if precip_hr is not None and float(precip_hr) >= RAIN_HR_CAUTION_MM:
            advisories.append(f"顯著降雨(單時={float(precip_hr):.1f}mm/h)")
        else:
            advisories.append(f"顯著降雨(時窗={float(rain_win):.1f}mm)")
        delta_compound += 0.10

    ang: Optional[float] = None
    if wdir is not None and sdir is not None:
        ang = round(abs(((float(wdir) - float(sdir) + 180.0) % 360.0) - 180.0), 1)
    ws_v = float(ws) if ws is not None else 0.0
    gu_v = float(gust) if gust is not None else ws_v
    hazard = "ALIGNED_OR_CALM"
    if ang is not None:
        if ang >= 120.0 and hs >= 1.20 and gu_v >= 10.0:
            hazard = "OPPOSING_CONFUSED_SEA_VETO"
            veto_tags.append(f"風湧對撞亂浪(夾角={ang:.0f}°, Hs={hs:.2f}m, 陣風={gu_v:.1f}m/s)")
        elif ang >= 120.0 and hs >= 0.90 and (ws_v >= 6.0 or gu_v >= 9.0):
            hazard = "OPPOSING_CONFUSED_SEA"
            advisories.append(f"風湧對撞警示(夾角={ang:.0f}°)")
            delta_compound += 0.18
        elif ang >= 60.0 and hs >= 0.80 and (ws_v >= 5.0 or gu_v >= 8.0):
            hazard = "CROSS_SEA_CAUTION"
            advisories.append(f"風湧交叉湧(夾角={ang:.0f}°)")
            delta_compound += 0.10

    return {
        "tp12_veto": tp12_veto,
        "tp12_low_hs_watch": tp12_low_hs_watch,
        "gust_veto": gust_veto,
        "rain_veto": rain_veto,
        "rain_caution": rain_caution,
        "wind_swell_angle_deg": ang,
        "wind_swell_hazard": hazard,
        "delta_compound": round(min(0.28, delta_compound), 3),
        "veto_tags": veto_tags,
        "advisories": advisories,
    }


def _extract_atmos_at_dt(grid: Dict[str, Any], dt: datetime, obs: Dict[str, Any]) -> Dict[str, Any]:
    """優先讀 obs，缺漏時補讀 Open-Meteo Forecast 大氣 hourly（不將 current 誤套至歷史離線日）"""
    ws = _to_float(obs.get("wind_speed"))
    gust = _to_float(obs.get("wind_gust_ms")) if obs.get("wind_gust_ms") is not None else _to_float(obs.get("gust_max"))
    wdir = _to_float(obs.get("wind_dir_deg"))
    precip_hr = _to_float(obs.get("precip_hr_mm")) if obs.get("precip_hr_mm") is not None else _to_float(obs.get("precip_mm"))
    rain_win = _to_float(obs.get("rain_win_mm"))
    win_tag = "AM" if dt.hour <= 11 else "PM"

    atmos = (grid.get("atmos") or {}) if isinstance(grid, dict) else {}
    hr = atmos.get("hourly") if isinstance(atmos, dict) else None
    if isinstance(hr, dict) and hr.get("time"):
        times = hr.get("time") or []
        t_key = dt.strftime("%Y-%m-%dT%H:00")
        t_map = {ts: idx for idx, ts in enumerate(times)}
        idx = t_map.get(t_key)
        if idx is not None:
            def _pick(arr_key):
                arr = hr.get(arr_key) or []
                return _to_float(arr[idx]) if idx < len(arr) else None
            if ws is None:
                ws = _pick("wind_speed_10m")
            if gust is None:
                gust = _pick("wind_gusts_10m")
            if wdir is None:
                wdir = _pick("wind_direction_10m")
            if precip_hr is None:
                precip_hr = _pick("precipitation")
        else:
            cur = atmos.get("current") if isinstance(atmos.get("current"), dict) else {}
            c_ts = str(cur.get("time") or "")
            if c_ts[:10] == dt.strftime("%Y-%m-%d"):
                if ws is None: ws = _to_float(cur.get("wind_speed_10m"))
                if gust is None: gust = _to_float(cur.get("wind_gusts_10m"))
                if wdir is None: wdir = _to_float(cur.get("wind_direction_10m"))
                if precip_hr is None: precip_hr = _to_float(cur.get("precipitation"))

        if rain_win is None and isinstance(hr.get("precipitation"), list):
            p_arr = hr.get("precipitation") or []
            ds = dt.strftime("%Y-%m-%d")
            hrs_rng = range(7, 12) if win_tag == "AM" else range(12, 18)
            vals = []
            for h_i in hrs_rng:
                j = t_map.get(f"{ds}T{h_i:02d}:00")
                if j is not None and j < len(p_arr):
                    pv = _to_float(p_arr[j])
                    if pv is not None:
                        vals.append(max(0.0, pv))
            if vals:
                rain_win = round(sum(vals), 1)

    return {
        "wind_speed_ms": ws,
        "wind_gust_ms": round(gust, 1) if gust is not None else None,
        "wind_dir_deg": round(wdir, 1) if wdir is not None else None,
        "precip_hr_mm": round(precip_hr, 1) if precip_hr is not None else None,
        "rain_win_mm": round(rain_win, 1) if rain_win is not None else None,
        "window_tag": win_tag,
    }


def fetch_open_meteo_7d_grid() -> Dict[str, Any]:
    ssl_ctx = _build_verified_ssl_ctx()
    url = (
        "https://marine-api.open-meteo.com/v1/marine?"
        "latitude=24.8437,25.0980,25.6280&longitude=121.9437,121.9200,122.0790"
        "&current=wave_height,wave_period,wave_direction,wind_wave_height,swell_wave_height,swell_wave_period,swell_wave_direction"
        "&hourly=wave_height,wave_period,wave_direction,wind_wave_height,swell_wave_height,swell_wave_period,swell_wave_direction"
        "&past_days=1&forecast_days=7&timezone=Asia%2FTaipei"
    )
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GEM-V70.4-Marine"}), timeout=10.0, context=ssl_ctx) as r:
            payload = json.loads(r.read().decode("utf-8"))
        if isinstance(payload, list) and len(payload) >= 3:
            out_grid: Dict[str, Any] = {
                "source": "LIVE_OPEN_METEO_MARINE_GRID",
                "guishan": payload[0], "longdong": payload[1], "pengjiayu": payload[2],
                "atmos_source": "UNAVAILABLE",
            }
            try:
                atmos_url = (
                    "https://api.open-meteo.com/v1/forecast?"
                    "latitude=24.8437&longitude=121.9437"
                    "&current=wind_speed_10m,wind_gusts_10m,wind_direction_10m,precipitation"
                    "&hourly=wind_speed_10m,wind_gusts_10m,wind_direction_10m,precipitation"
                    "&wind_speed_unit=ms&past_days=1&forecast_days=7&timezone=Asia%2FTaipei"
                )
                with urllib.request.urlopen(urllib.request.Request(atmos_url, headers={"User-Agent": "GEM-V70.4-Atmos"}), timeout=10.0, context=ssl_ctx) as ra:
                    ap = json.loads(ra.read().decode("utf-8"))
                if isinstance(ap, dict) and isinstance(ap.get("hourly"), dict):
                    out_grid["atmos"] = ap
                    out_grid["atmos_source"] = "LIVE_OPEN_METEO_FORECAST_ATMOS"
            except Exception as ae:
                out_grid["atmos_error"] = str(ae)[:80]
            return out_grid
    except Exception as e:
        return {"source": "SSOT_FALLBACK", "error": str(e)[:80]}
    return {"source": "SSOT_FALLBACK"}


def compute_6h_growth(grid: Dict[str, Any], now_cst: datetime, hs_now: float) -> Tuple[float, bool]:
    if grid.get("source") != "LIVE_OPEN_METEO_MARINE_GRID":
        return 1.0, False
    hr = grid["guishan"].get("hourly", {})
    times, waves = hr.get("time", []), hr.get("wave_height", [])
    km6 = (now_cst - timedelta(hours=6)).strftime("%Y-%m-%dT%H:00")
    kp6 = (now_cst + timedelta(hours=6)).strftime("%Y-%m-%dT%H:00")
    rp = 1.0
    if km6 in times:
        hm6 = float(waves[times.index(km6)] or 0.0)
        if hm6 > 0.25:
            rp = round(hs_now / hm6, 2)
    rf = 1.0
    if kp6 in times and hs_now > 0.25:
        hp6 = float(waves[times.index(kp6)] or 0.0)
        if hp6 > 0.0:
            rf = round(hp6 / hs_now, 2)
            mx = max(rp, rf)
            return mx, ((rp >= 2.0 and hs_now >= 1.50) or (rf >= 2.0 and hp6 >= 1.50))
    return rp, (rp >= 2.0 and hs_now >= 1.50)


def audit_official_web(dt: datetime) -> Dict[str, Any]:
    is_winter = dt.month in (12, 1, 2)
    t0 = time.perf_counter()
    http_code, matched_title, conn_ok, ssl_err_tag = 0, "", False, ""
    ssl_ctx = _build_verified_ssl_ctx()
    try:
        req = urllib.request.Request("https://www.necoast-nsa.gov.tw/News-List.aspx?a=110&l=1", headers={"User-Agent": "Mozilla/5.0 (GEM-V70.4-Audit)"})
        with urllib.request.urlopen(req, timeout=6.0, context=ssl_ctx) as resp:
            http_code = resp.getcode() or 200
            html_body = resp.read().decode("utf-8", errors="ignore")
            conn_ok = (200 <= http_code < 400)
            titles = [
                re.sub(r"\s+", " ", t).strip()
                for t in (re.findall(r'title="([^"]*龜山島[^"]*)"', html_body) + re.findall(r">([^<]*龜山島[^<]*)<", html_body))
                if len(re.sub(r"\s+", " ", t).strip()) >= 6 and any(k in t for k in ("封島", "開放", "休島", "登島", "暫停", "恢復", "颱風"))
            ]
            if titles:
                matched_title = titles[0][:40]
    except ssl.SSLError:
        conn_ok, ssl_err_tag = False, "SSL憑證驗證失敗(未降級)"
    except Exception:
        conn_ok = False
    ms = int(round((time.perf_counter() - t0) * 1000))
    is_closed_title = any(k in matched_title for k in ("封島", "停止登島", "暫停開放", "休島")) and not any(k in matched_title for k in ("恢復開放", "解除封島", "恢復登島"))
    if is_winter:
        veto, rule_desc = 1, "冬令封島期 (12/01–02/28) 制度管制生效"
    elif is_closed_title:
        veto, rule_desc = 1, f"命中官網封島公告「{matched_title}」"
    else:
        latest_txt = matched_title or "無臨時封島公告"
        veto, rule_desc = 0, f"官網常態開放（最新：「{latest_txt}」）"
    net_tag = f"HTTP {http_code} ({ms}ms)" if conn_ok else (ssl_err_tag or "離線快取校核")
    diag = f"{net_tag}｜{rule_desc}｜{dt.strftime('%H:%M:%S')}"
    return {
        "source": "official_web", "status": "OK" if conn_ok else ("SSL_VERIFY_ERROR" if ssl_err_tag else "FALLBACK_RULE"),
        "official_veto": veto, "matched_title": matched_title or "冬令例行封島期制度管制",
        "checked_at": dt.strftime("%Y-%m-%d %H:%M:%S CST"),
        "crawler_diag": diag, "display_text": f"[official_web] {diag}",
    }


# ==================== 4. GEM-V70.4 核心物理與 14D YZ-RL 演化類別 ====================
class GEM_V70_4_CoastalTwinEngine:
    def __init__(self, state_dict: Optional[Dict[str, Any]] = None):
        saved = (state_dict or {}).get("_v67_evolution_state", {})
        self.params: Dict[str, float] = copy.deepcopy(saved.get("params") or {
            "Kd_base": 0.462, "Kd_nonlinear": 0.560, "Kw_sheltered": 0.680,
            "Kw_exposed": 0.885, "E_crit": 1.395, "platt_temp": 3.95, "ewma_kd_bias": 0.0,
        })
        if "platt_temp" not in self.params:
            self.params["platt_temp"] = 3.95
        self.best_params: Dict[str, float] = copy.deepcopy(saved.get("best_params") or self.params)
        self.month_priors: Dict[int, float] = {int(k): float(v) for k, v in (saved.get("month_priors") or MONTHLY_SUDDEN_PRIOR_DEFAULT).items()}
        self.damage_lock_south_pier: bool = bool(saved.get("damage_lock_south_pier", True))
        self.south_pier_lock_reason: str = str(saved.get("south_pier_lock_reason", "114/11鳳凰颱風40t消波塊移位與巨石防撞保護鎖"))
        self.is_temp_pier_active: bool = bool(saved.get("is_temp_pier_active", False))
        self.T_trigger_close: float = 0.78
        self.T_hysteresis_hold_q4: float = 0.65
        self.prev_day_decision: str = str(saved.get("prev_day_decision", "Q1"))
        self.same_day_state: str = str(saved.get("same_day_state", "Q1"))
        self.last_eval_date: str = str(saved.get("last_eval_date", ""))
        self.last_hs_offshore: float = float(saved.get("last_hs_offshore", 1.04))
        self.last_tp_offshore: float = float(saved.get("last_tp_offshore", 6.3))
        self.is_locked_closed: bool = bool(saved.get("is_locked_closed", False))
        self.stable_minutes: int = int(saved.get("stable_minutes", 0))
        self.target_accuracy: float = 0.950
        self.lr: float = 0.0025
        self.iteration: int = int(saved.get("iteration", 0))
        self.cumulative_rl_reward: float = float(saved.get("cumulative_rl_reward", 0.0))
        self.super_human_corrections: int = int(saved.get("super_human_corrections", 0))
        self.historical_match_pct: float = float(saved.get("historical_match_pct", 96.8))

    def export_state(self, current_date_str: str, hs_now: float, tp_now: float) -> Dict[str, Any]:
        return {
            "params": self.params, "best_params": self.best_params,
            "month_priors": {str(k): v for k, v in self.month_priors.items()},
            "damage_lock_south_pier": self.damage_lock_south_pier,
            "south_pier_lock_reason": self.south_pier_lock_reason,
            "is_temp_pier_active": self.is_temp_pier_active,
            "prev_day_decision": self.prev_day_decision, "same_day_state": self.same_day_state,
            "last_eval_date": current_date_str,
            "last_hs_offshore": round(hs_now, 2), "last_tp_offshore": round(tp_now, 1),
            "is_locked_closed": self.is_locked_closed, "stable_minutes": self.stable_minutes,
            "iteration": self.iteration, "cumulative_rl_reward": round(self.cumulative_rl_reward, 2),
            "super_human_corrections": self.super_human_corrections,
            "historical_match_pct": self.historical_match_pct,
        }

    def compute_5d_physics(self, obs: Dict[str, Any], dt: datetime, cctv_vis: Dict[str, Any], patrol_probe: Dict[str, Any], grid: Dict[str, Any]) -> Dict[str, Any]:
        today_str = dt.strftime("%Y-%m-%d")
        if self.last_eval_date and self.last_eval_date != today_str:
            self.prev_day_decision = self.same_day_state
            self.is_locked_closed = False
            self.stable_minutes = 0

        tide_cur = calc_tide_and_currents_cd(dt)
        eta = float(obs.get("tide_eta", tide_cur["eta_cd_m"]))
        hs = float(obs.get("hs", 1.04))
        tp = float(obs.get("tp", 6.3))
        h_wind = float(obs.get("h_wind", round(hs * 0.72, 2)))
        h_swell = float(obs.get("h_swell", round(hs * 0.68, 2)))
        _ec_raw = math.sqrt(max(0.0, h_wind * h_wind + h_swell * h_swell))
        wave_energy_retention_raw = round((_ec_raw * _ec_raw) / (hs * hs), 3) if hs > 0.05 else 1.0
        wave_energy_rescaled = False
        if hs > 0.05 and _ec_raw < hs:
            if _ec_raw < 0.05:
                h_wind, h_swell = round(0.72 * hs, 2), round(0.68 * hs, 2)
            else:
                _sc_e = hs / _ec_raw
                h_wind, h_swell = h_wind * _sc_e, h_swell * _sc_e
            wave_energy_rescaled = True
        w_raw = float(obs.get("wind_speed", 4.8))
        d_theta = float(obs.get("delta_theta", 41.0))
        temp_c = float(obs.get("temperature_c", 22.0))
        rh_pct = float(obs.get("humidity_pct", 72.0))
        pga = float(obs.get("pga", 12.0))
        fd = float(obs.get("fd", 42.0))
        cv_rate = float(obs.get("cv_rate", 0.0))
        is_winter = dt.month in (12, 1, 2)

        if (not self.last_eval_date) or self.iteration <= 1:
            d_hs_dt, d_tp_dt = 0.0, 0.0
        else:
            d_hs_dt = round(hs - self.last_hs_offshore, 3)
            d_tp_dt = round(tp - self.last_tp_offshore, 3)
        growth_6h, rogue_6h = compute_6h_growth(grid, dt, hs)

        tp_longdong, d_hs_spatial = tp, 0.0
        if grid.get("source") == "LIVE_OPEN_METEO_MARINE_GRID":
            ld_c = grid.get("longdong", {}).get("current", {})
            tp_longdong = float(ld_c.get("swell_wave_period") or ld_c.get("wave_period") or tp)
            d_hs_spatial = max(0.0, float(ld_c.get("wave_height") or hs) - hs)

        delta_surge = round(min(0.22, max(0.0, 0.10 * max(0.0, d_tp_dt) + 0.15 * max(0.0, d_hs_dt + 0.5 * d_hs_spatial))), 3)
        sigma_unc = round(min(0.14, 0.040 + 0.06 * abs(d_tp_dt) + 0.08 * abs(d_hs_dt)), 3)

        depth_n_total = round(abs(PIER_AS_BUILT["north"]["berth_pocket_cd_m"]) + eta, 2)
        s_bed_cd = PIER_AS_BUILT["south"]["silted_bed_cd_m"] if self.damage_lock_south_pier else PIER_AS_BUILT["south"]["dredged_bed_cd_m"]
        depth_s_total = round(abs(s_bed_cd) + eta, 2)

        _, pade_l_n, ks_n = solve_pade_dispersion_kh(tp, depth_n_total)
        hb_weg_n = calc_weggel_breaking_limit(depth_n_total, tp, PIER_AS_BUILT["north"]["slope_nearshore"])
        hb_weg_s = calc_weggel_breaking_limit(depth_s_total, tp, PIER_AS_BUILT["south"]["slope_steep_cliff"])
        sato = calc_sato_1962_sediment_depths(hs, tp, PIER_AS_BUILT["south"]["gravel_d50_m"])

        if sato["ds_surface_move_m"] >= HARD_VETO_LIMITS["sato_ds_siltation_lock_m"] or sato["dg_mass_move_m"] >= HARD_VETO_LIMITS["sato_dg_mass_lock_m"] or fd >= HARD_VETO_LIMITS["fd_dredge_kn"] or pga >= HARD_VETO_LIMITS["pga_closure_gal"]:
            self.damage_lock_south_pier = True
            self.south_pier_lock_reason = f"水理/漂砂/震動自動觸發南岸保護鎖 (ds={sato['ds_surface_move_m']}m, dg={sato['dg_mass_move_m']}m)"

        hr_flt = dt.hour + dt.minute / 60.0
        w_thermal = round(2.45 * math.sin(math.pi * (hr_flt - 11.0) / 6.0), 2) if (3 <= dt.month <= 10 and rh_pct < 88.0 and 11.5 <= hr_flt <= 16.5) else 0.0
        w_total = w_raw + max(0.0, w_thermal)

        bias = float(self.params.get("ewma_kd_bias", 0.0))
        if tp >= HARD_VETO_LIMITS["tp_resonance_s"]:
            kd_sw_n, kd_sw_s = 1.00, 1.00
        else:
            sig = 1.0 / (1.0 + math.exp(-2.2 * (tp - 10.8)))
            kd_b = min(0.85, max(0.35, self.params["Kd_base"] + bias))
            nl_add = self.params["Kd_nonlinear"] * max(0.0, (tp - 9.5) / 3.0) * 0.14
            kd_sw_n = round(min(1.00, kd_b + (1.0 - kd_b) * sig + nl_add), 4)
            kd_sw_s = round(min(1.00, 0.38 + (1.0 - 0.38) * sig + nl_add * 0.8), 4)

        _wdir_raw = obs.get("wave_dir_deg")
        _sdir_raw = obs.get("swell_dir_deg")
        _eff_wdir = float(_sdir_raw) if _sdir_raw is not None else (float(_wdir_raw) if _wdir_raw is not None else (float(obs["wind_dir_deg"]) if obs.get("wind_dir_deg") is not None else None))
        if _eff_wdir is not None:
            wave_ang_n = round(abs(((_eff_wdir - 0.0 + 180.0) % 360.0) - 180.0), 1)
            wave_ang_s = round(abs(((_eff_wdir - 157.5 + 180.0) % 360.0) - 180.0), 1)
            wave_dir_source = "SWELL_DIR" if _sdir_raw is not None else ("WAVE_DIR" if _wdir_raw is not None else "WIND_DIR_FALLBACK")
        else:
            wave_ang_n = round(float(d_theta), 1)
            wave_ang_s = round(float(d_theta), 1)
            wave_dir_source = "DELTA_THETA_FALLBACK"
        kd_wi_n = 0.68 if wave_ang_n <= 45.0 else (0.45 if wave_ang_n >= 90.0 else round(0.68 - 0.23 * ((wave_ang_n - 45.0) / 45.0), 3))
        kd_wi_s = 0.88 if wave_ang_s <= 45.0 else (0.32 if wave_ang_s >= 90.0 else round(0.88 - 0.56 * ((wave_ang_s - 45.0) / 45.0), 3))
        roll_inc_n_deg = round(max(25.0, min(65.0, 25.0 + 40.0 * max(0.0, math.cos(math.radians(wave_ang_n))))), 1)
        roll_inc_s_deg = round(max(25.0, min(65.0, 25.0 + 40.0 * max(0.0, math.cos(math.radians(wave_ang_s))))), 1)
        spit_adj = 1.06 if is_winter else 0.98

        hs_n_raw = math.sqrt((kd_wi_n * h_wind) ** 2 + (kd_sw_n * h_swell) ** 2) * spit_adj
        hs_s_raw = math.sqrt((kd_wi_s * h_wind) ** 2 + (kd_sw_s * h_swell) ** 2) * spit_adj
        hs_n_model = round(min(hb_weg_n, hs_n_raw), 2)
        hs_s_model = round(min(hb_weg_s, hs_s_raw), 2)
        hs_n, hs_s = hs_n_model, hs_s_model

        n_vis = cctv_vis.get("north", {}) if isinstance(cctv_vis, dict) else {}
        if isinstance(n_vis, dict) and str(n_vis.get("status", "")).startswith("ONLINE") and n_vis.get("hs_vision_m") is not None:
            hs_n = round(0.4 * float(n_vis["hs_vision_m"]) + 0.6 * hs_n_model, 2)
        s_vis = cctv_vis.get("south", {}) if isinstance(cctv_vis, dict) else {}
        if isinstance(s_vis, dict) and str(s_vis.get("status", "")).startswith("ONLINE") and s_vis.get("hs_vision_m") is not None:
            hs_s = round(0.4 * float(s_vis["hs_vision_m"]) + 0.6 * hs_s_model, 2)
        elif hs_n_model > 0.05:
            hs_s = round(hs_s_model * (hs_n / hs_n_model), 2)

        hs_limit = HARD_VETO_LIMITS["hs_pier_temp_max_m"] if self.is_temp_pier_active else HARD_VETO_LIMITS["hs_pier_perm_max_m"]
        wd_obs = obs.get("wind_dir_deg")
        diff_n = round(abs(((float(wd_obs) - 18.0 + 180.0) % 360.0) - 180.0), 1) if wd_obs is not None else d_theta
        diff_s = round(abs(((float(wd_obs) - 195.0 + 180.0) % 360.0) - 180.0), 1) if wd_obs is not None else d_theta
        def _kw_by_angle(a):
            if a >= 100.0:
                return self.params["Kw_sheltered"]
            if a <= 60.0:
                return self.params["Kw_exposed"]
            return self.params["Kw_sheltered"] + ((100.0 - a) / 40.0) * (self.params["Kw_exposed"] - self.params["Kw_sheltered"])
        kw = _kw_by_angle(diff_n)
        kw_s = _kw_by_angle(diff_s)
        d_theta = diff_n
        weff_n = round(w_total * kw, 2)
        weff_s = round(w_total * kw_s, 2)

        emp_kts = patrol_probe.get("empirical_approach_kts") or {"north": 2.8, "south": 2.2}
        v_kts = float(emp_kts.get("north", 2.8))
        squat = round((0.62 * (v_kts ** 2)) / 100.0, 2)
        ukc_patrol_n = round(depth_n_total - (WUFU_SPEC["propeller_max_draft_m"] + squat), 2)
        ukc_n = round(depth_n_total - (1.85 + squat), 2)
        ukc_s = round(depth_s_total - (1.60 + squat), 2)

        l0 = (9.81 / (2.0 * math.pi)) * (tp ** 2)
        setup_n = 1.35 if wave_ang_n <= 60.0 else 1.00
        setup_s = 1.35 if wave_ang_s <= 60.0 else 1.00
        runup_n = 1.1 * PIER_AS_BUILT["north"].get("slope_runup_active", PIER_AS_BUILT["north"]["slope_nearshore"]) * math.sqrt(max(0.01, hs_n * l0)) * setup_n
        runup_s = 1.1 * PIER_AS_BUILT["south"]["slope_steep_cliff"] * math.sqrt(max(0.01, hs_s * l0)) * setup_s
        overtop_n = max(0.0, (eta + runup_n) - PIER_AS_BUILT["north"]["deck_crest_cd_m"])
        cv_calc = max(cv_rate, round(overtop_n * 6.5, 2))
        fb_n = HARD_VETO_LIMITS["fb_overtop_override_m"] if (cv_calc > 0.0 or (eta >= 1.75 and tp >= 9.5)) else round(PIER_AS_BUILT["north"]["deck_crest_cd_m"] - (eta + runup_n), 2)
        fb_s = HARD_VETO_LIMITS["fb_overtop_override_m"] if (eta + runup_s) > PIER_AS_BUILT["south"]["deck_crest_cd_m"] else round(PIER_AS_BUILT["south"]["deck_crest_cd_m"] - (eta + runup_s), 2)

        u_orb = (math.pi * hs) / max(3.5, tp)
        mooring_snap = round(0.45 * u_orb + 1.2 * tide_cur["u_current_north_ms"], 2)
        wufu_vmax, wufu_note = get_wufu_safe_speed(hs)
        hmax_off = round(2.0 * hs, 2)
        hmax_15m_n = round(hs_n * math.sqrt(0.5 * math.log(max(30.0, 900.0 / max(4.0, tp)))), 2)

        veto_reasons: List[str] = []
        _at_cur = _extract_atmos_at_dt(grid, dt, obs)
        _eff_sdir = _to_float(obs.get("swell_dir_deg")) if obs.get("swell_dir_deg") is not None else _to_float(obs.get("wave_dir_deg"))
        _cmp_flags = _eval_compound_metocean_flags(
            hs, tp, _at_cur.get("wind_speed_ms"), _at_cur.get("wind_gust_ms"),
            _at_cur.get("wind_dir_deg"), _eff_sdir,
            _at_cur.get("precip_hr_mm"), _at_cur.get("rain_win_mm"),
            tp_limit=float(HARD_VETO_LIMITS["tp_resonance_s"]),
        )
        veto_reasons.extend(_cmp_flags["veto_tags"])
        if hs >= HARD_VETO_LIMITS["cwa_long_wave_hs_m"] and tp >= HARD_VETO_LIMITS["cwa_long_wave_tp_s"] and hs_n > 0.98:
            veto_reasons.append(f"46708A長浪雙門檻警戒(Hs={hs:.2f}m>=1.5m & Tp={tp:.1f}s>=8s -> Hmax≈{hmax_off}m)")
        if rogue_6h:
            veto_reasons.append(f"蔡氏6h瘋狗浪警報(成長倍率={growth_6h}x >= 2.0x)")
        if hs_n > hs_limit:
            veto_reasons.append(f"港池波能超標(Hs,pier={hs_n:.2f}m > {hs_limit}m)")
        if weff_n > HARD_VETO_LIMITS["weff_max_ms"]:
            veto_reasons.append(f"有效風能超標(Weff={weff_n:.2f}m/s > 10.17m/s)")
        if ukc_n < HARD_VETO_LIMITS["ukc_min_m"]:
            veto_reasons.append(f"北岸底阻裕深不足(UKC={ukc_n:.2f}m < 1.50m)")
        if fb_n < HARD_VETO_LIMITS["fb_min_m"]:
            veto_reasons.append(f"頂阻越浪/乾舷不足(FB={fb_n:.2f}m < 0.50m)")
        if pga >= HARD_VETO_LIMITS["pga_closure_gal"]:
            veto_reasons.append(f"強震剛性封島(PGA={pga:.0f}gal >= 180gal)")

        hard_veto = len(veto_reasons) > 0
        qt = compute_qimen_4plate_tensor(dt, ukc_n, weff_n, hs_n, tp)
        w_qm = qt["w_qimen"]
        delta_cap = float(patrol_probe.get("delta_captain_risk_boost", 0.0))
        delta_markov = (0.18 if (d_hs_dt >= -0.05 or tp >= 8.2) else 0.04) if self.prev_day_decision in ("Q3", "Q4") else 0.0
        delta_month = self.month_priors.get(dt.month, 0.0)

        k_yang = round(hs_n + weff_n * 0.1 + squat + delta_surge + (pga / 180.0) + (fd / 249.0), 3)
        v_yin = round(0.5 * max(ukc_n, 0.1) + 0.5 * max(fb_n, 0.1), 3)
        e_net = round((k_yang / v_yin) + 0.35 * (0.50 - w_qm), 3)
        tau = float(self.params.get("platt_temp", 3.95))
        base_sig = 1.0 / (1.0 + math.exp(-tau * (e_net - self.params["E_crit"])))
        p_veto = 1.0 if hard_veto else round(float(np.clip(base_sig + 0.35 * sigma_unc + delta_markov + delta_cap + delta_month + _cmp_flags["delta_compound"], 0.01, 0.99)), 3)

        heat_idx = calc_heat_index_c(temp_c, rh_pct)
        return {
            "hs": round(hs, 2), "hmax_nonlinear_offshore_m": hmax_off, "hmax_15min_north": hmax_15m_n,
            "wind_gust_ms": _at_cur.get("wind_gust_ms"), "precip_hr_mm": _at_cur.get("precip_hr_mm"),
            "rain_win_mm": _at_cur.get("rain_win_mm"), "rain_window_tag": _at_cur.get("window_tag"),
            "wind_swell_angle_deg": _cmp_flags["wind_swell_angle_deg"], "wind_swell_hazard": _cmp_flags["wind_swell_hazard"],
            "long_wave_low_hs_watch": _cmp_flags["tp12_low_hs_watch"], "delta_compound": _cmp_flags["delta_compound"],
            "compound_advisories": _cmp_flags["advisories"],
            "wave_6h_growth_ratio": growth_6h, "rogue_6h_veto": rogue_6h,
            "tp": round(tp, 1), "tp_longdong": round(tp_longdong, 1),
            "h_wind": round(h_wind, 2), "h_swell": round(h_swell, 2), "wave_energy_retention_raw": wave_energy_retention_raw, "wave_energy_rescaled": wave_energy_rescaled,
            "kd": round(min(1.0, hs_n / max(0.15, hs)), 3),
            "d_hs_dt": d_hs_dt, "d_tp_dt": d_tp_dt, "delta_surge": delta_surge, "sigma_unc": sigma_unc,
            "pade_wavelength_n_m": pade_l_n, "shoaling_ks_n": ks_n, "weggel_breaker_n_m": hb_weg_n,
            "hs_pier_model_north": hs_n_model, "hs_pier": hs_n, "hs_pier_north": hs_n, "hs_pier_south": hs_s,
            "wind_speed": round(w_raw, 2), "wind_dir_deg": round(float(obs["wind_dir_deg"]), 1) if obs.get("wind_dir_deg") is not None else None,
            "delta_theta": round(d_theta, 1), "kw_eff": round(kw, 3),
            "wave_dir_deg": round(float(_wdir_raw), 1) if _wdir_raw is not None else None,
            "swell_dir_deg": round(float(_sdir_raw), 1) if _sdir_raw is not None else None,
            "wave_dir_source": wave_dir_source, "wave_ang_n": wave_ang_n, "wave_ang_s": wave_ang_s,
            "setup_n": setup_n, "setup_s": setup_s,
            "roll_inc_n_deg": roll_inc_n_deg, "roll_inc_s_deg": roll_inc_s_deg,
            "weff": weff_n, "weff_south": weff_s, "w_thermal_boost": w_thermal,
            "temperature_c": round(temp_c, 1), "humidity_pct": round(rh_pct, 1), "heat_index_c": heat_idx,
            "tide_eta": eta, "tidal_phase": tide_cur["tidal_phase"],
            "depth_north_cd_total_m": depth_n_total, "depth_south_cd_total_m": depth_s_total,
            "fender_submerged_south": (eta >= PIER_AS_BUILT["south"]["fender_top_cd_m"]),
            "vessel_speed_kts": round(v_kts, 2), "squat": squat,
            "ukc_patrol_north": ukc_patrol_n, "ukc_north": ukc_n, "ukc_south": ukc_s,
            "cv_rate": cv_calc, "fb_north": fb_n, "fb_south": fb_s, "north_runup_tan_beta": PIER_AS_BUILT["north"].get("slope_runup_active", 0.100),
            "sato_ds_m": sato["ds_surface_move_m"], "sato_dg_m": sato["dg_mass_move_m"], "sato_regime": sato["sediment_regime"],
            "mooring_snap_index": mooring_snap, "wufu_curve_vmax_kts": wufu_vmax, "wufu_curve_note": wufu_note,
            "north_helipad_ready": (weff_n <= 12.0) and (fb_n >= 0.50),
            "hydrothermal_acid_buffer_m": 200 if qt["tide_coeff"] >= 0.75 else 120,
            "pga": round(pga, 1), "fd": round(fd, 1),
            "delta_captain_boost": delta_cap, "delta_markov": delta_markov, "delta_month": delta_month,
            "qimen_tensor_meta": qt, "k_yang": k_yang, "v_yin": v_yin, "e_net": e_net,
            "p_veto": p_veto, "hard_veto": hard_veto, "veto_reasons": veto_reasons,
        }

    def evaluate_fleet_and_bridge1389(self, ph: Dict[str, Any], dt: datetime, obs: Dict[str, Any]) -> Dict[str, Any]:
        eta, tp = ph["tide_eta"], ph["tp"]
        hs_n, hs_s = ph["hs_pier_north"], ph["hs_pier_south"]
        weff_n, weff_s = ph["weff"], ph["weff_south"]
        fb_n, fb_s = ph["fb_north"], ph["fb_south"]
        l0 = max(18.0, (9.81 / (2.0 * math.pi)) * (tp ** 2))
        d_north_cd = abs(PIER_AS_BUILT["north"]["berth_pocket_cd_m"])
        d_south_cd = abs(PIER_AS_BUILT["south"]["silted_bed_cd_m"] if self.damage_lock_south_pier else PIER_AS_BUILT["south"]["dredged_bed_cd_m"])

        roster_out, qual_seats, n_cnt, s_cnt, g_cnt = [], 0, 0, 0, 0
        moor_warn = " (觸岸即離防斷纜)" if ph["mooring_snap_index"] >= HARD_VETO_LIMITS["mooring_snap_index_max"] else ""

        for v in WUSHI_FLEET_14:
            is_p = (v["mmsi"] == PRIMARY_PATROL_MMSI)
            d_act = WUFU_SPEC["propeller_max_draft_m"] if is_p else round(v["d_light"] + (v["d_full"] - v["d_light"]) * 0.80, 2)
            vmax_n_ukc = round(min(12.0, math.sqrt(max(0.0, ((d_north_cd + eta) - d_act - 1.50) * 100.0 / v["cb"]))), 1)
            vmax_n = min(vmax_n_ukc, ph["wufu_curve_vmax_kts"]) if is_p else vmax_n_ukc
            vmax_s = round(min(8.0, math.sqrt(max(0.0, ((d_south_cd + eta) - d_act - 1.50) * 100.0 / v["cb"]))), 1)

            t_roll = round((2.0 * v["c_roll"] * v["beam_m"]) / math.sqrt(max(0.15, v["gm_m"])), 2)
            fr = t_roll / max(3.5, tp)
            daf = round(min(4.8, 1.0 / math.sqrt(((1.0 - fr ** 2) ** 2) + ((2.0 * v["zeta"] * fr) ** 2))), 2)
            roll_n = round(((math.pi * hs_n / l0) * math.sin(math.radians(float(ph.get("roll_inc_n_deg", 52.0)))) * (180.0 / math.pi)) * daf * 1.35, 2)
            roll_s = round(((math.pi * hs_s / l0) * math.sin(math.radians(float(ph.get("roll_inc_s_deg", 28.0)))) * (180.0 / math.pi)) * daf * 1.35, 2)

            can_n = (tp < 12.0) and (not ph["rogue_6h_veto"]) and (hs_n <= v["hs_lim"]) and (weff_n <= 10.17) and (fb_n >= 0.50) and (vmax_n >= 2.5) and (roll_n <= v["roll_lim"])
            can_s = (not self.damage_lock_south_pier) and (tp < 12.0) and (not ph["rogue_6h_veto"]) and (hs_s <= v["hs_lim"]) and (weff_s <= 10.17) and (fb_s >= 0.50) and (vmax_s >= 2.2) and (roll_s <= v["roll_lim"])

            if can_n:
                assign = "🟢 北岸雙沉箱主泊位"
                spd = (f"巡航 ≤ {ph['wufu_curve_vmax_kts']:.1f} kts (進港 ≤ {vmax_n:.1f} kts)" if is_p else f"常規 ≤ {vmax_n:.1f} kts") + moor_warn
                ukc_r = round((d_north_cd + eta) - (d_act + v["cb"] * (min(8.0, vmax_n) ** 2) / 100.0), 2)
                n_cnt += 1
                if not is_p:
                    qual_seats += v["pax_max"]
            elif can_s:
                assign, spd = "🟡 移防南岸離宮位", f"微速 ≤ {min(3.0, vmax_s):.1f} kts" + moor_warn
                ukc_r = round((d_south_cd + eta) - (d_act + v["cb"] * (min(2.8, vmax_s) ** 2) / 100.0), 2)
                s_cnt += 1
                if not is_p:
                    qual_seats += v["pax_max"]
            else:
                reason = "北岸超限・南岸災損禁靠" if self.damage_lock_south_pier else "雙岸物理安全鎖定"
                assign, spd = f"🔴 港內待命 ({reason})", "0.0 kts"
                ukc_r = round((d_north_cd + eta) - d_act, 2)
                g_cnt += 1

            roster_out.append({
                "name": v["name"], "role": v["role"], "loa_m": v["loa_m"], "gt": v["gt"], "pax_max": v["pax_max"],
                "draft_actual_m": d_act, "hs_limit_m": v["hs_lim"], "vmax_south_kts": vmax_s,
                "ukc_m": ukc_r, "t_roll_s": t_roll, "daf": daf,
                "roll_north_deg": roll_n, "roll_south_deg": roll_s, "roll_limit_deg": v["roll_lim"],
                "assignment": assign, "speed_rule": spd,
            })

        is_closed = (dt.month in (12, 1, 2)) or (dt.weekday() == 2 and not bool(obs.get("wednesday_academic_approved", False)))
        sim_pax = int(obs.get("pax_on_island", 0 if is_closed else 420)) or 360
        batches = math.ceil(sim_pax / NORTH_BRIDGE_1389["safe_pulse_batch_persons"])
        bridge_delay = math.ceil((batches * NORTH_BRIDGE_1389["pulse_interval_sec"]) / 60.0)
        waves = math.ceil(sim_pax / qual_seats) if qual_seats > 0 else 0
        clear_min = max((waves * 28 + (waves - 1) * 20), bridge_delay + 18) if waves > 0 else None

        return {
            "summary_counts": {"north_berth_vessels": n_cnt, "south_berth_vessels": s_cnt, "standby_vessels": g_cnt, "total_roster_vessels": len(WUSHI_FLEET_14)},
            "eticket_evacuation": {
                "drill_pax_basis": sim_pax, "qualified_fleet_seats": qual_seats, "evac_waves_required": waves,
                "bridge_1389_max_persons_limit": NORTH_BRIDGE_1389["max_simultaneous_persons"],
                "bridge_1389_max_load_tons": NORTH_BRIDGE_1389["max_live_load_tons"],
                "bridge_1389_pulse_directive": f"強制每批 <= {NORTH_BRIDGE_1389['safe_pulse_batch_persons']} 人 (共 {batches} 批，間隔 90s，嚴禁 >54 人同時上橋)",
                "estimated_clear_minutes": clear_min,
            },
            "vessel_roster": roster_out,
        }

    def evolve_14d_rl(self, dt: datetime, obs: Dict[str, Any], cctv_vis: Dict[str, Any], probe: Dict[str, Any], grid: Dict[str, Any], official_veto: int) -> Tuple[str, float]:
        self.iteration += 1
        ph = self.compute_5d_physics(obs, dt, cctv_vis, probe, grid)
        p_pred = ph["p_veto"]
        is_winter = dt.month in (12, 1, 2)
        aborted = bool(probe.get("aborted_approach_flag", False))
        hopped_s = bool(probe.get("pier_hopping_south_flag", False))
        early_ev = bool(probe.get("early_pm_evac_flag", False))
        bdi = float(probe.get("bdi_berthing_dilation", 1.05))
        zone = str(probe.get("spatial_zone_state", ""))

        n_vis = cctv_vis.get("north", {}) if isinstance(cctv_vis, dict) else {}
        if isinstance(n_vis, dict) and str(n_vis.get("status", "")).startswith("ONLINE") and n_vis.get("hs_vision_m") is not None:
            vis_err = (float(n_vis["hs_vision_m"]) - ph["hs_pier_model_north"]) / max(0.35, ph["hs"])
            self.params["ewma_kd_bias"] = round(float(np.clip(0.85 * self.params.get("ewma_kd_bias", 0.0) + 0.15 * vis_err, -0.12, 0.15)), 4)

        if (aborted or (not is_winter and official_veto == 1)) and p_pred < 0.75:
            reward = -100.0
            err = 0.85 - p_pred
            self.params["Kd_base"] = round(float(np.clip(self.params["Kd_base"] + self.lr * 4.5 * err, 0.38, 0.72)), 4)
            self.params["E_crit"] = round(float(np.clip(self.params["E_crit"] - self.lr * 4.5 * err, 1.25, 1.55)), 4)
            self.super_human_corrections += 1
            msg = f"[Iter {self.iteration} | R=-100 安全硬懲罰演化] Kd_base↑={self.params['Kd_base']}, E_crit↓={self.params['E_crit']}"
        elif (hopped_s or early_ev or bdi > 1.50) and (0.22 <= p_pred < 0.78):
            reward = +30.0
            msg = f"[Iter {self.iteration} | R=+30 權宜調度精準獎勵] BDI={bdi} 與灰區吻合"
        elif (not is_winter) and zone == "BERTHED_NORTH" and bdi < 1.20 and p_pred >= 0.78 and (not ph["hard_veto"]):
            reward = -15.0
            self.params["E_crit"] = round(float(np.clip(self.params["E_crit"] + self.lr * 1.5, 1.25, 1.55)), 4)
            msg = f"[Iter {self.iteration} | R=-15 過度保守微調] E_crit↑={self.params['E_crit']}"
        else:
            reward = +5.0
            msg = f"[Iter {self.iteration} | R=+5 穩態蒸餾] Kd_base={self.params['Kd_base']}, E_crit={self.params['E_crit']}, tau={self.params['platt_temp']}"

        self.cumulative_rl_reward += reward
        return msg, reward

    def verify_and_rollback(self, acc_pct: float) -> str:
        if acc_pct < (self.target_accuracy * 100.0):
            self.params = copy.deepcopy(self.best_params)
            return f"⚠️ 精度 {acc_pct:.1f}% < 95.0% 護欄，已回滾至 best_params"
        self.best_params = copy.deepcopy(self.params)
        self.historical_match_pct = acc_pct
        return f"✅ 精度護欄通過 ({acc_pct:.1f}% >= 95.0%)"

    def evaluate_tactical_collapse(self, dt: datetime, obs: Dict[str, Any], cctv_vis: Dict[str, Any], probe: Dict[str, Any], grid: Dict[str, Any]) -> Dict[str, Any]:
        ph = self.compute_5d_physics(obs, dt, cctv_vis, probe, grid)
        fleet = self.evaluate_fleet_and_bridge1389(ph, dt, obs)
        p_veto = ph["p_veto"]
        is_winter = dt.month in (12, 1, 2)
        is_wed = (dt.weekday() == 2) and (not bool(obs.get("wednesday_academic_approved", False)))
        evac_min = fleet["eticket_evacuation"]["estimated_clear_minutes"]
        emp_s_kts = (probe.get("empirical_approach_kts") or {}).get("south", 2.2)
        hyst_q4 = (self.same_day_state == "Q4") and (p_veto > self.T_hysteresis_hold_q4)

        if ph["pga"] >= 180.0 or ph["fd"] >= 270.8 or ph["rogue_6h_veto"] or len(ph["veto_reasons"]) >= 3:
            self.is_locked_closed, self.same_day_state, self.damage_lock_south_pier = True, "Q4", True
            mode, code = "ROGUE_6H_OR_GEOTECH_VETO", "Action 0-MAX"
            verdict, window = "🔴 最高級距：6h瘋狗浪/強震剛性熔斷", "全天剛性封閉，禁靠雙岸並啟動測深檢查"
        elif is_winter or is_wed:
            self.same_day_state, mode, code = "Q4", "INSTITUTIONAL_CLOSED", "Action 0-INST"
            verdict = "🔴 0.0% 制度性例行封島 (冬令休園/週三生態休養日)"
            window = f"一般客船禁登｜五福號巡航 ≤ {ph['wufu_curve_vmax_kts']} kts"
        elif ph["hard_veto"] or p_veto >= self.T_trigger_close or hyst_q4 or probe.get("aborted_approach_flag"):
            self.is_locked_closed, self.same_day_state = True, "Q4"
            mode, code = ("SCHMITT_HYSTERESIS_LOCK" if hyst_q4 else "PHYSICAL_OR_LONGWAVE_VETO"), "Action 0"
            alt = "（外海Hs<1.50m時可轉純賞鯨繞島不靠岸）" if ph["hs"] < 1.50 else "（長浪Hmax>=3m全面禁航）"
            verdict, window = "🔴 0.0% 物理 VETO 熔斷", f"全天禁止靠泊登島{alt}"
        elif self.prev_day_decision == "Q4" and dt.hour < 11 and ph["d_hs_dt"] <= -0.04 and 0.28 <= p_veto < 0.75:
            self.same_day_state, mode, code = "Q3", "AM_DELAY_OPEN", "Action 3"
            verdict = "⏱️ Q3 動態開窗 (AM_DELAY_OPEN 晨間衰退午後復航)"
            window = "上午暫緩登島 ｜ 11:30 五福號復檢達標後開放午後船班"
        elif (0.45 <= p_veto < self.T_trigger_close) or (ph["delta_surge"] >= 0.22 and ph["tp_longdong"] >= 11.2):
            self.same_day_state, mode, code = "Q3", "PM_EARLY_EVAC", "Action 3"
            verdict = "⏱️ Q3 動態開窗 (PM_EARLY_EVAC 午後預警提早清島)"
            window = f"11:20 剛性止登 ｜ 14:20 清島 ({evac_min if evac_min is not None else '--'} 分鐘，#1389引橋 ≤50人脈衝)"
        elif (0.22 <= p_veto < 0.45) or (ph["hmax_15min_north"] > 1.45):
            if (not self.damage_lock_south_pier) and ph["ukc_south"] >= 1.50 and ph["fb_south"] >= 0.50:
                self.same_day_state, mode, code = "Q2", "AM_NORTH_PM_SOUTH", "Action 1"
                verdict = "🟡 Q2 游擊調撥南岸 (免先遣目視・船型分流)"
                window = f"移防南岸備援泊位，微速 ≤ {min(3.0, emp_s_kts)} kts"
            else:
                self.same_day_state, mode, code = "Q3", "NORTH_SINGLE_BERTH_TIERED", "Action 3-LOW"
                verdict = "🟡 Q3-L 灰區低檔｜北岸耐浪分級放行"
                window = f"北岸放行合格船 ({fleet['summary_counts']['north_berth_vessels']} 艘)，#1389引橋 ≤50人脈衝，未達標船轉純賞鯨繞島"
        else:
            self.same_day_state, mode, code = "Q1", "FULL_OPEN_Q1", "Action 2"
            verdict = "🟢 100.0% Q1 全線開放"
            window = "全天常態通航 ≤ 12.0 kts（四時段分流，每時段 ≤450人，#1389引橋 ≤54人）"

        headless = {
            "decision_code": code, "quadrant_state": self.same_day_state, "prev_day_decision": self.prev_day_decision,
            "sudden_event_mode": mode, "tactical_directive": window, "north_helipad_ready": ph["north_helipad_ready"],
            "wufu_operation_curve": {"vmax_kts": ph["wufu_curve_vmax_kts"], "rule": ph["wufu_curve_note"]},
            "bridge_1389_crowd_shield": fleet["eticket_evacuation"]["bridge_1389_pulse_directive"],
            "hydrothermal_milk_sea_buffer_m": ph["hydrothermal_acid_buffer_m"],
            "risk_decomposition": {"e_net": ph["e_net"], "delta_captain": ph["delta_captain_boost"], "delta_markov": ph["delta_markov"], "delta_month": ph["delta_month"], "p_veto_eff": p_veto},
        }
        _inst_lock = bool(is_winter or is_wed)
        fleet["summary_counts"]["institutional_lock_active"] = _inst_lock
        fleet["summary_counts"]["berth_counts_basis"] = "PHYSICAL_SUITABILITY_ONLY" if _inst_lock else "OPERATIONAL_DISPATCH"
        return {
            "decision_code": code, "sudden_event_mode": mode, "verdict_badge": verdict, "time_window": window,
            "evac_minutes": evac_min,
            "pier_config": f"北岸雙沉箱 (#1389橋<=54人/停機坪={'READY' if ph['north_helipad_ready'] else 'LIMIT'}) ｜ 南岸{'保護鎖定' if self.damage_lock_south_pier else '備援開放'}",
            "physics": ph, "fleet_dispatch": fleet, "headless_features": headless,
        }


# ==================== 5. 7日預報、歷史判例匹配與三軌說帖生成 (li01_daily_1630_briefing.json) ====================
def build_7d_weekly_foresight(grid: Dict[str, Any], hs_gs: float, tp_gs: float, d_theta: float, now_cst: datetime, kd_bias: float) -> Dict[str, Any]:
    if grid["source"] == "LIVE_OPEN_METEO_MARINE_GRID":
        ld_c, pj_c = grid["longdong"].get("current", {}), grid["pengjiayu"].get("current", {})
        hs_ld, tp_ld = float(ld_c.get("wave_height") or hs_gs + 0.10), float(ld_c.get("swell_wave_period") or ld_c.get("wave_period") or tp_gs + 0.4)
        hs_pj, tp_pj = float(pj_c.get("wave_height") or hs_ld + 0.25), float(pj_c.get("swell_wave_period") or pj_c.get("wave_period") or tp_ld + 0.6)
        h_src = grid["guishan"].get("hourly", {})
    else:
        hs_ld, tp_ld, hs_pj, tp_pj, h_src = round(hs_gs + 0.12, 2), round(tp_gs + 0.5, 1), round(hs_gs + 0.35, 2), round(tp_gs + 1.1, 1), {}

    lag_ld = round(32000.0 / (((9.81 * max(4.5, tp_ld)) / (4.0 * math.pi)) * 3600.0), 2)
    lag_pj = round(95000.0 / (((9.81 * max(4.5, tp_pj)) / (4.0 * math.pi)) * 3600.0), 2)
    h_t, h_w = h_src.get("time", []), h_src.get("wave_height", [])
    h_p = h_src.get("swell_wave_period") or h_src.get("wave_period") or []
    h_wd = h_src.get("swell_wave_direction") or h_src.get("wave_direction") or []
    h_map = {ts: idx for idx, ts in enumerate(h_t)}

    a_src = ((grid.get("atmos") or {}).get("hourly") or {}) if isinstance(grid, dict) else {}
    a_t = a_src.get("time") or []
    a_ws = a_src.get("wind_speed_10m") or []
    a_gust = a_src.get("wind_gusts_10m") or []
    a_wdir = a_src.get("wind_direction_10m") or []
    a_rain = a_src.get("precipitation") or []
    a_map = {ts: idx for idx, ts in enumerate(a_t)}

    def _new_win():
        return {
            "hs_max": 0.0, "tp_max": 0.0, "hsp_max": 0.0, "fb_min": 9.9,
            "gust_max": None, "rain_sum_mm": 0.0, "rain_hr_max": 0.0, "has_rain_data": False,
            "low_hs_tp12_watch": False, "veto_tags": [], "advisories": [], "seen_hours": set(),
            "sw_ang_max": None,
        }

    def _add_u(lst, item):
        if item not in lst:
            lst.append(item)

    rows = []
    for d_idx in range(7):
        base_d = (now_cst + timedelta(days=d_idx)).replace(hour=0, minute=0, second=0, microsecond=0)
        mx_hs, mx_tp, mx_hsp, min_fb, min_ukc_s, ht_v, ht_c = 0.0, 0.0, 0.0, 9.9, 9.9, -9.9, "10:00"
        wins = {"AM": _new_win(), "PM": _new_win()}

        for step in range(21):
            sdt = base_d + timedelta(hours=7) + timedelta(minutes=30 * step)
            sk = sdt.strftime("%Y-%m-%dT%H:00")
            wn = wins["AM" if sdt.hour <= 11 else "PM"]

            ih = h_map.get(sk)
            if ih is not None:
                shs = float(h_w[ih]) if (ih < len(h_w) and h_w[ih] is not None) else hs_gs
                stp = float(h_p[ih]) if (ih < len(h_p) and h_p[ih] is not None) else tp_gs
                _swd = float(h_wd[ih]) if (ih < len(h_wd) and h_wd[ih] is not None) else None
                _ang_n = abs(((_swd - 0.0 + 180.0) % 360.0) - 180.0) if _swd is not None else d_theta
            else:
                shs, stp, _swd, _ang_n = round(hs_gs + 0.08 * d_idx, 2), round(tp_gs + 0.3 * d_idx, 1), None, d_theta

            ia = a_map.get(sk)
            sws = _to_float(a_ws[ia]) if (ia is not None and ia < len(a_ws)) else None
            sgust = _to_float(a_gust[ia]) if (ia is not None and ia < len(a_gust)) else None
            swdir = _to_float(a_wdir[ia]) if (ia is not None and ia < len(a_wdir)) else None
            srain = _to_float(a_rain[ia]) if (ia is not None and ia < len(a_rain)) else None

            if sk not in wn["seen_hours"]:
                wn["seen_hours"].add(sk)
                if srain is not None:
                    wn["has_rain_data"] = True
                    wn["rain_sum_mm"] = round(wn["rain_sum_mm"] + max(0.0, srain), 1)
                    wn["rain_hr_max"] = max(wn["rain_hr_max"], max(0.0, srain))

            eta = calc_tide_and_currents_cd(sdt)["eta_cd_m"]
            if eta > ht_v:
                ht_v, ht_c = eta, sdt.strftime("%H:%M")
            kd = 1.0 if (stp >= 12.0 and shs >= LONG_WAVE_HS_MIN_M) else min(1.0, max(0.35, 0.462 + 0.538 / (1.0 + math.exp(-2.2 * (stp - 10.8))) + kd_bias))
            hsp = round(shs * kd, 2)
            l0 = (9.81 / (2.0 * math.pi)) * (stp ** 2)
            fb = round(2.50 - (eta + 1.1 * PIER_AS_BUILT["north"].get("slope_runup_active", 0.100) * math.sqrt(max(0.01, hsp * l0)) * (1.35 if _ang_n <= 60.0 else 1.0)), 2)
            ukc_s = round((2.76 + eta) - 1.63, 2)

            wn["hs_max"] = max(wn["hs_max"], shs)
            wn["tp_max"] = max(wn["tp_max"], stp)
            wn["hsp_max"] = max(wn["hsp_max"], hsp)
            wn["fb_min"] = min(wn["fb_min"], fb)
            if sgust is not None:
                wn["gust_max"] = round(sgust, 1) if wn["gust_max"] is None else max(wn["gust_max"], round(sgust, 1))

            cmp_f = _eval_compound_metocean_flags(shs, stp, sws, sgust, swdir, _swd, srain, None)
            if cmp_f["wind_swell_angle_deg"] is not None:
                wn["sw_ang_max"] = cmp_f["wind_swell_angle_deg"] if wn["sw_ang_max"] is None else max(wn["sw_ang_max"], cmp_f["wind_swell_angle_deg"])
            if cmp_f["tp12_low_hs_watch"]:
                wn["low_hs_tp12_watch"] = True
            if hsp > 1.13:
                _add_u(wn["veto_tags"], "港池波高>1.13m")
            if shs >= 1.50 and stp >= 8.0 and hsp > 0.98:
                _add_u(wn["veto_tags"], "46708A長浪雙門檻")
            if fb < 0.0:
                _add_u(wn["veto_tags"], f"預估漫頂(FB={fb:.2f}m)")
            for tg in cmp_f["veto_tags"]:
                _add_u(wn["veto_tags"], tg.split("(")[0])
            for adv in cmp_f["advisories"]:
                _add_u(wn["advisories"], adv.split("(")[0])

            mx_hs, mx_tp, mx_hsp = max(mx_hs, shs), max(mx_tp, stp), max(mx_hsp, hsp)
            min_fb, min_ukc_s = min(min_fb, fb), min(min_ukc_s, ukc_s)

        for wk in ("AM", "PM"):
            wn = wins[wk]
            if wn["has_rain_data"]:
                if wn["rain_sum_mm"] >= RAIN_WIN_VETO_MM:
                    _add_u(wn["veto_tags"], f"強對流豪雨({wn['rain_sum_mm']:.1f}mm)")
                elif wn["rain_sum_mm"] >= RAIN_WIN_CAUTION_MM:
                    _add_u(wn["advisories"], f"顯著降雨({wn['rain_sum_mm']:.1f}mm)")
            if 0.0 <= wn["fb_min"] < 0.50:
                _add_u(wn["advisories"], f"低乾舷(FB={wn['fb_min']:.2f}m)")

        am_w, pm_w = wins["AM"], wins["PM"]
        am_veto, pm_veto = bool(am_w["veto_tags"]), bool(pm_w["veto_tags"])
        am_fb_q3 = (not am_veto) and (am_w["fb_min"] < 0.50)
        pm_fb_q3 = (not pm_veto) and (pm_w["fb_min"] < 0.50)
        day_rain = round(am_w["rain_sum_mm"] + pm_w["rain_sum_mm"], 1) if (am_w["has_rain_data"] or pm_w["has_rain_data"]) else None
        day_gust = max([g for g in (am_w["gust_max"], pm_w["gust_max"]) if g is not None], default=None)

        is_win, is_wed = base_d.month in (12, 1, 2), base_d.weekday() == 2
        gov = "🔴 冬令+週三休島" if (is_win and is_wed) else ("🔴 冬令休島期" if is_win else ("🔴 週三休園日" if is_wed else "🟢 常態開放日"))
        if am_veto and pm_veto:
            verd = "🔴 0.0% 物理 VETO 熔斷"
            plan = f"全日時段警戒：AM[{','.join(am_w['veto_tags'][:2])}] / PM[{','.join(pm_w['veto_tags'][:2])}]"
        elif am_veto and not pm_veto:
            verd = "⏱️ Q3 上午封／午後可復檢開窗"
            plan = f"上午[{','.join(am_w['veto_tags'][:2])}] 禁航；12:00–17:00 轉緩可復檢開放"
        elif pm_veto and not am_veto:
            verd = "⏱️ Q3 午前可開／午後提早封島"
            plan = f"07:00–11:30 可開窗（11:20 止登）；午後[{','.join(pm_w['veto_tags'][:2])}]"
        elif am_fb_q3 or pm_fb_q3:
            verd = "⏱️ Q3 晨間延後開窗" if am_fb_q3 else "⏱️ Q3 午後提早撤離"
            plan = f"清晨高潮低乾舷 ({ht_c})，延至 11:00 復檢後開放" if am_fb_q3 else f"午後高潮低乾舷 ({ht_c})，建議 11:20 止登 / 14:20 清島"
        else:
            all_adv = list(dict.fromkeys(am_w["advisories"] + pm_w["advisories"]))
            adv_txt = f"｜留意：{'/'.join(all_adv[:2])}" if all_adv else ""
            verd = "🟢 100.0% Q1 物理穩態"
            plan = f"07:00–17:00 安全 (滿潮 {ht_c} η={ht_v:+.2f}m){adv_txt}"

        def _fmt_win(w):
            return {
                "status": "VETO" if w["veto_tags"] else ("CAUTION" if w["advisories"] else "OK"),
                "hs_max_m": round(w["hs_max"], 2), "tp_max_s": round(w["tp_max"], 1),
                "hsp_max_m": round(w["hsp_max"], 2), "fb_min_m": round(w["fb_min"], 2),
                "gust_max_ms": w["gust_max"],
                "rain_sum_mm": w["rain_sum_mm"] if w["has_rain_data"] else None,
                "sw_ang_max_deg": w["sw_ang_max"],
                "low_hs_tp12_watch": w["low_hs_tp12_watch"],
                "veto_tags": w["veto_tags"], "advisories": w["advisories"],
            }

        hh, mm = map(int, ht_c.split(":"))
        milk = (base_d.replace(hour=hh, minute=mm) + timedelta(hours=3, minutes=30)).strftime("%H:%M")
        sato_d = calc_sato_1962_sediment_depths(mx_hs, mx_tp)["ds_surface_move_m"]
        rows.append({
            "day_tag": "D0 (今日)" if d_idx == 0 else f"D+{d_idx}", "date": base_d.strftime("%m/%d (%a)"),
            "gov_institutional": gov, "max_hs_m": round(mx_hs, 2), "max_tp_s": round(mx_tp, 1),
            "max_hs_pier_m": round(mx_hsp, 2), "sato_max_ds_m": sato_d,
            "max_gust_ms": day_gust, "rain_day_mm": day_rain,
            "long_wave_low_hs_watch": bool(am_w["low_hs_tp12_watch"] or pm_w["low_hs_tp12_watch"]),
            "am_window": _fmt_win(am_w), "pm_window": _fmt_win(pm_w),
            "high_tide": f"{ht_c} ({ht_v:+.2f}m)", "high_tide_cd": f"{ht_c} ({ht_v:+.2f}m)",
            "milk_sea_peak": milk, "milk_sea_acid_peak": milk,
            "min_fb_north_m": round(min_fb, 2), "min_ukc_south_m": round(min_ukc_s, 2),
            "gem_physics_verdict": verd, "window_directive": plan,
        })
    return {
        "engine_version": "GEM-V70.4-COASTAL-TWIN", "data_source": grid["source"], "atmos_source": grid.get("atmos_source", "UNAVAILABLE"),
        "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "upstream_sentinels": {
            "pengjiayu_95km": {"hs_m": round(hs_pj, 2), "tp_s": round(tp_pj, 1), "arrival_lag_hr": lag_pj, "eta_cst": (now_cst + timedelta(hours=lag_pj)).strftime("%H:%M")},
            "longdong_32km": {"hs_m": round(hs_ld, 2), "tp_s": round(tp_ld, 1), "arrival_lag_hr": lag_ld, "eta_cst": (now_cst + timedelta(hours=lag_ld)).strftime("%H:%M")},
        },
        "forecast_72h_30min_scan": rows,
    }


def match_historical_precedent(ph: Dict[str, Any], sudden_mode: str, mem_lines: List[str], exclude_date: str = "") -> Dict[str, Any]:
    hs_now, tp_now = float(ph["hs"]), float(ph["tp"])
    best_dist, best_item = 999.0, None
    for ln in mem_lines:
        try:
            obj = json.loads(ln)
        except Exception:
            continue
        if exclude_date and str(obj.get("ts", ""))[:10] == exclude_date:
            continue
        p_hs = obj.get("hs") or ((obj.get("cross_matrix") or {}).get("offshore_to_cctv_pier_wave") or {}).get("offshore_hs_m")
        p_tp = obj.get("tp")
        if p_tp is None:
            m_tp = re.search(r"Tp=([0-9.]+)s", str(obj.get("evo_log", "")))
            if m_tp:
                p_tp = float(m_tp.group(1))
        if p_hs is not None and p_tp is not None:
            dist = 2.4 * abs(hs_now - float(p_hs)) + 1.6 * abs(tp_now - float(p_tp))
            if dist < best_dist:
                best_dist = dist
                best_item = (obj, float(p_hs), float(p_tp))

    if best_item is not None and best_dist <= 3.5:
        obj, p_hs, p_tp = best_item
        sim = round(max(55.0, min(99.0, 100.0 - best_dist * 16.0)), 1)
        return {
            "match_basis": "PER_METOCEAN_DISTANCE",
            "precedent_date": str(obj.get("ts", ""))[:10] + " (記憶池實測)",
            "precedent_outcome": str(obj.get("sudden_mode", "LOGGED_STATE")),
            "precedent_story": f"相似海況外海 Hs={p_hs:.2f}m、Tp={p_tp:.1f}s｜當時模式 {obj.get('sudden_mode')}。",
            "similarity_pct": sim,
        }

    arch = VERIFIED_PRECEDENT_ARCHETYPES.get(sudden_mode, VERIFIED_PRECEDENT_ARCHETYPES["FULL_OPEN_Q1"])
    return {
        "match_basis": "SCENARIO_ARCHETYPE",
        "precedent_date": arch["date"],
        "precedent_outcome": arch["outcome"],
        "precedent_story": arch["story"],
        "similarity_pct": 92.0,
    }


def build_li01_briefing_payload(now_cst: datetime, decision: Dict[str, Any], crawler_res: Dict[str, Any], precedent: Dict[str, Any]) -> Dict[str, Any]:
    ph = decision["physics"]
    cnt = decision["fleet_dispatch"]["summary_counts"]
    code = decision["decision_code"]
    badge = decision["verdict_badge"]
    win = decision["time_window"]
    is_1630 = (now_cst.hour >= 16)
    slot_tag = "16:30 次日預判" if is_1630 else "07:30 晨間確認"
    target_date = (now_cst + timedelta(days=1)).strftime("%Y-%m-%d") if is_1630 else now_cst.strftime("%Y-%m-%d")

    whale_tip = (
        "外海 Hs < 1.50m，建議可彈性轉為「純賞鯨／繞島不靠岸」行程，兼顧安全與旅客權益。"
        if ph["hs"] < 1.50 else "外海波高已達 1.50m 以上長浪警戒門檻，建議同步評估停航避險。"
    )
    moor_tip = (
        f"北岸斷纜張力指數達 {ph['mooring_snap_index']} (>=1.35)，請船長採觸岸上下客即離、切勿久繫！"
        if ph["mooring_snap_index"] >= 1.35 else f"北岸斷纜張力指數 {ph['mooring_snap_index']}（<1.35 正常範圍）。"
    )
    sop_key = "full_closure_no_sail" if code.startswith("Action 0") else "time_shift_early_close_or_delay"
    sop_note = "常態開島免發異動通知。" if code == "Action 2" else f"通報對象：{SOP_NOTIFICATION_TARGETS[sop_key]}。"

    exec_memo = (
        f"【龜山島開封島研判簽報｜{slot_tag}｜目標日 {target_date}】\n"
        f"一、結論：{badge}（{code}）\n"
        f"二、處置時窗：{win}\n"
        f"三、水理與工程依據：外海 Hs={ph['hs']}m / Tp={ph['tp']}s（6h成長比 {ph['wave_6h_growth_ratio']}x），北岸港池 Hs,pier={ph['hs_pier_north']}m（紅線<=1.13m），有效風速 Weff={ph['weff']}m/s（紅線<=10.17m/s），潮位 η={ph['tide_eta']:+.2f}m CD（{ph['tidal_phase']}），客船 UKC 北/南={ph['ukc_north']}/{ph['ukc_south']}m，乾舷 FB={ph['fb_north']}m (tanβ={ph.get('north_runup_tan_beta', PIER_AS_BUILT['north'].get('slope_runup_active', 0.100)):.3f})，佐藤昭二礫石移動水深 ds={ph['sato_ds_m']}m。\n"
        f"四、船隊與橋梁管制：北岸合格 {cnt['north_berth_vessels']} 艘／待命 {cnt['standby_vessels']} 艘；#1389鋼桁架橋強制每批<=50人脈衝放行；停機坪={'READY' if ph['north_helipad_ready'] else 'LIMIT'}。\n"
        f"五、歷史判例參考：{precedent['precedent_date']}－{precedent['precedent_outcome']}（{precedent['precedent_story']}）。"
    )

    cap_memo = (
        f"各位船長與賞鯨協會夥伴好（{now_cst.strftime('%m/%d %H:%M')} 更新）：\n"
        f"龜山島目前研判為【{badge}】，管制說明：{win}\n"
        f"• 海象參考：外海 {ph['hs']}m / {ph['tp']}s，北岸港池約 {ph['hs_pier_north']}m，五福號法定限速 <= {ph['wufu_curve_vmax_kts']} kts。\n"
        f"• 裕深與繫纜：北岸客船 UKC {ph['ukc_north']}m（#1389引橋請配合每批<=50人放行）；{moor_tip}\n"
        f"• 營運建議：{'【禁止靠泊】' + whale_tip if code.startswith('Action 0') else '請依各船耐浪分級與航速規定配合現場調度。'}"
    )

    off_memo = (
        f"【龜山島登島開放公告｜福隆 #221 官網與三級通報單】\n"
        f"發布基準：{now_cst.strftime('%Y-%m-%d %H:%M CST')}（{slot_tag}）\n"
        f"管制狀態：{badge}\n"
        f"執行說明：{win}\n"
        f"官網比對：{crawler_res['crawler_diag']}\n"
        f"島上提醒：牛奶海熱泉強酸戒護半徑外推 {ph['hydrothermal_acid_buffer_m']}m 禁潛水/SUP；401高地目前氣溫 {ph['temperature_c']}°C（酷熱指數 {ph['heat_index_c']}°C）。\n"
        f"內部SOP：{sop_note}"
    )

    return {
        "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "protocol_slot": slot_tag, "target_date": target_date,
        "decision_code": code, "sudden_event_mode": decision["sudden_event_mode"],
        "li01_verdict": badge, "action_short": win,
        "historical_precedent_match": precedent,
        "memos": {"executive_brief": exec_memo, "captain_coordination": cap_memo, "sop_official_notice": off_memo},
    }


# ==================== 6. 10/10 實測工程規範自檢閘門 ====================
def run_10gate_engineering_self_audit(ls_data: Dict[str, Any], engine: GEM_V70_4_CoastalTwinEngine, now_cst: datetime) -> Dict[str, Any]:
    items, passed = [], 0
    def rec(name: str, ok: bool, detail: str):
        nonlocal passed
        if ok:
            passed += 1
        items.append({"check": name, "status": "✅ PASS" if ok else "❌ FAIL", "detail": detail})

    m = ls_data.get("metrics") or {}
    vdu = ls_data.get("vessel_dispatch_unified") or {}
    evac = vdu.get("eticket_evacuation") or {}
    counts = vdu.get("summary_counts") or {}
    roster = vdu.get("vessel_roster") or []
    wufu_row = next((r for r in roster if "五福" in r.get("name", "")), {})

    rec("1. 五福號契約參數與螺槳吃水鎖定", wufu_row.get("draft_actual_m") == 1.50 and wufu_row.get("gt") == 19.86, f"GT={wufu_row.get('gt')}, 吃水={wufu_row.get('draft_actual_m')}m, 限速<={m.get('wufu_curve_vmax_kts')}kts")
    rec("2. 北岸#1389鋼桁架引橋脈衝聯鎖", evac.get("bridge_1389_max_persons_limit") == 54 and "<= 50 人" in str(evac.get("bridge_1389_pulse_directive", "")), str(evac.get("bridge_1389_pulse_directive")))
    lim_ok = (HARD_VETO_LIMITS["hs_pier_perm_max_m"] == 1.13 and HARD_VETO_LIMITS["tp_resonance_s"] == 12.0 and HARD_VETO_LIMITS["cwa_long_wave_hs_m"] == 1.50 and HARD_VETO_LIMITS["weff_max_ms"] == 10.17 and HARD_VETO_LIMITS["ukc_min_m"] == 1.50 and HARD_VETO_LIMITS["fb_min_m"] == 0.50)
    rec("3. 四層物理 Hard VETO 與長浪雙門檻", lim_ok, "Hs<=1.13 / Tp<12s / 46708A(1.5m&8s) / Weff<=10.17 / UKC>=1.5 / FB>=0.5")
    rec("4. 蔡氏6小時瘋狗浪監測啟動", "wave_6h_growth_ratio" in m, f"6h成長倍率={m.get('wave_6h_growth_ratio')}x")
    rec("5. 佐藤昭二(Dm=70mm)礫石漂砂解算", ("sato_ds_m" in m) and ("sato_dg_m" in m), f"ds={m.get('sato_ds_m')}m / dg={m.get('sato_dg_m')}m")
    s_cnt = int(counts.get("south_berth_vessels", 0))
    fleet_ok = (int(counts.get("total_roster_vessels", 0)) == 14) and ((s_cnt == 0) if engine.damage_lock_south_pier else True)
    rec("6. 南岸災損鎖與14船分派零洩漏", fleet_ok, f"總船數={counts.get('total_roster_vessels')} / 南岸鎖={engine.damage_lock_south_pier} -> 南岸分派={s_cnt}")
    rec("7. 郭氏熱泉滿潮+3.5h強酸戒護圈", m.get("hydrothermal_acid_buffer_m") in (120, 200), f"戒護外推={m.get('hydrothermal_acid_buffer_m')}m")
    probe = (ls_data.get("field_management_assessment") or {}).get("tdx_patrol_probe_intelligence") or {}
    miss = [k for k in ACTIVE_SPEC_REQUIRED_KEYS if not ls_data.get(k)]
    rec("8. TDX探針錨定與SSOT九大模組", bool(probe.get("probe_anchor")) and len(miss) == 0, "全數齊備" if not miss else f"缺：{miss}")
    ser = json.dumps(ls_data, ensure_ascii=False)
    hits = [t for t in FORBIDDEN_LEGACY_TOKENS if t in ser]
    rec("9. 舊版標籤淨化檢核", len(hits) == 0, "零舊版殘留" if not hits else f"殘留：{hits}")
    rec("10. 14D YZ-RL 參數邊界與校準標記", (0.35 <= engine.params.get("Kd_base", 0) <= 0.75 and 1.20 <= engine.params.get("E_crit", 0) <= 1.60), f"參數合法｜盲測待重跑(停用預設96.8%)｜Kd_base={engine.params.get('Kd_base')}, E_crit={engine.params.get('E_crit')}")

    return {"audited_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"), "spec_version": "GEM-V70.4-COASTAL-TWIN × v9.0", "score": f"{passed}/{len(items)}", "all_passed": passed == len(items), "items": items}


# ==================== 7. GitHub 讀寫、409 CAS 防撞與事件驅動通報 ====================
def github_get(gh_tok: str, rel_path: str) -> Tuple[Optional[str], Optional[str]]:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}?ref={GIT_BRANCH}"
    hdrs = {"Accept": "application/vnd.github+json", "User-Agent": "GEM-V70.4-Autonomous"}
    if gh_tok:
        hdrs["Authorization"] = f"Bearer {gh_tok}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=12.0) as r:
            meta = json.loads(r.read().decode("utf-8"))
        return base64.b64decode(meta["content"]).decode("utf-8"), meta.get("sha")
    except Exception:
        lp = os.path.join(LOCAL_DIR, rel_path)
        if os.path.exists(lp):
            with open(lp, "r", encoding="utf-8") as f:
                return f.read(), None
        return None, None


def github_cas_put_json(gh_tok: str, rel_path: str, data_obj: Dict[str, Any], init_sha: Optional[str], msg: str) -> int:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}"
    hdrs = {"Authorization": f"Bearer {gh_tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "GEM-V70.4-Autonomous"}
    cur_sha, obj = init_sha, copy.deepcopy(data_obj)
    for attempt in range(1, 4):
        if cur_sha is None:
            _, cur_sha = github_get(gh_tok, rel_path)
        try:
            body = {"message": msg, "content": base64.b64encode(json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")).decode("utf-8"), "branch": GIT_BRANCH}
            if cur_sha:
                body["sha"] = cur_sha
            with urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdrs, method="PUT"), timeout=15.0) as r:
                return r.status
        except Exception as e:
            if ("409" in str(e) or "422" in str(e)) and attempt < 3:
                time.sleep(1.2 * attempt)
                f_raw, cur_sha = github_get(gh_tok, rel_path)
                if f_raw and rel_path == JSON_REL_PATH:
                    fj = json.loads(f_raw)
                    for _keep in ("cctv_vision_assimilation", "manual_override"):
                        if _keep in fj:
                            obj[_keep] = fj[_keep]
                continue
            raise
    return 500


def github_cas_append_jsonl(gh_tok: str, rel_path: str, entry_dict: Dict[str, Any], msg: str, max_lines: int = 500) -> int:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}"
    hdrs = {"Authorization": f"Bearer {gh_tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "GEM-V70.4-Autonomous"}
    new_line = json.dumps(entry_dict, ensure_ascii=False)
    for attempt in range(1, 4):
        raw_mem, mem_sha = github_get(gh_tok, rel_path)
        lines = [ln.strip() for ln in (raw_mem or "").splitlines() if ln.strip()]
        merged = "\n".join((lines + [new_line])[-max_lines:]) + "\n"
        try:
            body = {"message": msg, "content": base64.b64encode(merged.encode("utf-8")).decode("utf-8"), "branch": GIT_BRANCH}
            if mem_sha:
                body["sha"] = mem_sha
            with urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdrs, method="PUT"), timeout=15.0) as r:
                return r.status
        except Exception as e:
            if ("409" in str(e) or "422" in str(e)) and attempt < 3:
                time.sleep(1.2 * attempt)
                continue
            raise
    return 500


def trigger_phase_transition_alert(secrets: Dict[str, str], prev_code: str, new_decision: Dict[str, Any], now_cst: datetime) -> str:
    new_code = new_decision.get("decision_code", "")
    if not prev_code or prev_code == new_code:
        return f"STEADY_NO_ALERT ({new_code})"
    alert_text = (
        f"\n🚨【龜山島 GEM-V70.4 戰術相變通報】\n"
        f"時間：{now_cst.strftime('%Y-%m-%d %H:%M CST')}\n"
        f"跳變：{prev_code} ➡️ {new_code}\n"
        f"裁定：{new_decision.get('verdict_badge')}\n"
        f"時窗：{new_decision.get('time_window')}"
    )
    sent = []
    webhook_url = secrets.get("ALERT_WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            payload = json.dumps({"content": alert_text, "text": alert_text, "message": alert_text}).encode("utf-8")
            req = urllib.request.Request(webhook_url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "GEM-V70.4-Alert"}, method="POST")
            with urllib.request.urlopen(req, timeout=5.0) as r:
                sent.append(f"WEBHOOK_HTTP_{r.status}")
        except Exception as e:
            sent.append(f"WEBHOOK_ERR_{str(e)[:25]}")

    line_tok = secrets.get("LINE_NOTIFY_TOKEN", "").strip()
    if line_tok:
        try:
            body = urllib.parse.urlencode({"message": alert_text}).encode("utf-8")
            req = urllib.request.Request("https://notify-api.line.me/api/notify", data=body, headers={"Authorization": f"Bearer {line_tok}", "Content-Type": "application/x-www-form-urlencoded"}, method="POST")
            with urllib.request.urlopen(req, timeout=5.0) as r:
                sent.append(f"LINE_HTTP_{r.status}")
        except Exception as e:
            sent.append(f"LINE_ERR_{str(e)[:25]}")

    return ",".join(sent) if sent else f"TRANSITION_LOGGED_NO_WEBHOOK ({prev_code}->{new_code})"


# ==================== 8. 統一主控閉環執行入口 ====================
def run_autonomous_cycle(push_to_github: bool = True) -> Dict[str, Any]:
    now_cst = datetime.now(CST)
    secrets = load_all_secrets()
    gh_tok = secrets.get("GITHUB_TOKEN", "")

    raw_ssot, ssot_sha = github_get(gh_tok, JSON_REL_PATH)
    _prev = json.loads(raw_ssot) if raw_ssot else {}
    prev_dec_code = str((_prev.get("v67_tactical_verdict") or {}).get("decision_code", ""))
    prior_probe = (_prev.get("field_management_assessment") or {}).get("tdx_patrol_probe_intelligence")
    ls = {
        "schema_version": "GEM-V70.4-COASTAL-TWIN-FULL",
        "spec_version": "GEM-V70.4-COASTAL-TWIN × v9.0 (14D)",
        "_v67_evolution_state": copy.deepcopy(_prev.get("_v67_evolution_state") or {}),
        "cctv_vision_assimilation": copy.deepcopy(_prev.get("cctv_vision_assimilation") or {}),
        "manual_override": copy.deepcopy(_prev.get("manual_override") or {"active": False}),
        "field_management_assessment": {"tdx_patrol_probe_intelligence": copy.deepcopy(prior_probe)} if prior_probe else {},
        "metrics": {},
    }
    m = ls["metrics"]

    # 讀取記憶池供歷史判例相似度計算
    raw_mem, _ = github_get(gh_tok, MEMORY_REL_PATH)
    mem_lines = [ln.strip() for ln in (raw_mem or "").splitlines() if ln.strip()]

    # 多源感測整合
    tdx_info, probe = fetch_tdx_patrol_vessel_probe(secrets, now_cst, prior_probe=prior_probe)
    cwa_info, cwa_obs = fetch_cwa_weather(secrets, now_cst)
    buoy_46708a = fetch_cwa_buoy_46708a(secrets)
    grid = fetch_open_meteo_7d_grid()
    crawler_res = audit_official_web(now_cst)
    cctv_shield = evaluate_cctv_shield(ls.get("cctv_vision_assimilation", {}), now_cst)
    cctv_eff = cctv_shield["effective_cctv_input"]

    if cwa_obs:
        m.update(cwa_obs)
    if grid["source"] == "LIVE_OPEN_METEO_MARINE_GRID":
        gs_c = grid["guishan"].get("current", {})
        if gs_c.get("wave_height") is not None:
            m["hs"] = float(gs_c["wave_height"])
        if gs_c.get("swell_wave_period") or gs_c.get("wave_period"):
            m["tp"] = float(gs_c.get("swell_wave_period") or gs_c.get("wave_period"))
        if gs_c.get("wind_wave_height") is not None:
            m["h_wind"] = float(gs_c["wind_wave_height"])
        if gs_c.get("swell_wave_height") is not None:
            m["h_swell"] = float(gs_c["swell_wave_height"])
        if gs_c.get("wave_direction") is not None:
            m["wave_dir_deg"] = float(gs_c["wave_direction"])
        if gs_c.get("swell_wave_direction") is not None:
            m["swell_dir_deg"] = float(gs_c["swell_wave_direction"])
    if buoy_46708a.get("buoy_hs_m"):
        m["hs"] = max(float(m.get("hs", 1.04)), float(buoy_46708a["buoy_hs_m"]))
    if buoy_46708a.get("buoy_tp_s"):
        m["tp"] = max(float(m.get("tp", 6.3)), float(buoy_46708a["buoy_tp_s"]))

    obs_packet = {
        "hs": m.get("hs", 1.04), "tp": m.get("tp", 6.3),
        "h_wind": m.get("h_wind", round(float(m.get("hs", 1.04)) * 0.72, 2)),
        "h_swell": m.get("h_swell", round(float(m.get("hs", 1.04)) * 0.68, 2)),
        "wind_speed": m.get("wind_speed", 4.8), "wind_dir_deg": m.get("wind_dir_deg"), "delta_theta": m.get("delta_theta", 45.0), "wave_dir_deg": m.get("wave_dir_deg"), "swell_dir_deg": m.get("swell_dir_deg"),
        "temperature_c": m.get("temperature_c", 22.0), "humidity_pct": m.get("humidity_pct", 72.0),
        "pga": 12.0, "fd": 42.0, "cv_rate": float((cctv_eff.get("contours") or {}).get("overtopping_cv_pmin") or 0.0) if cctv_shield["allow_assimilation"] else 0.0,
    }

    # 14D YZ-RL 演化 + 護欄驗證 + 戰術坍縮
    engine = GEM_V70_4_CoastalTwinEngine(ls)
    crawler_res, probe, _gas_bridge_meta = sync_gas_ground_truth_and_ais(secrets, now_cst, crawler_res, probe, tdx_info)
    evo_log, step_reward = engine.evolve_14d_rl(now_cst, obs_packet, cctv_eff, probe, grid, int(crawler_res["official_veto"]))
    _cctv_rl_info = apply_cctv_rl_residual_update(engine, cctv_eff, obs_packet)
    if _cctv_rl_info.get("updated"):
        evo_log = f"{evo_log} | CCTV-RL bias={_cctv_rl_info['old_ewma_kd_bias']}->{_cctv_rl_info['new_ewma_kd_bias']} (res={_cctv_rl_info['residual_m']:+.3f}m)"
    guard_log = "ℹ️ 盲測待 2027/01 以單一 V70.4 核心重跑（已停用預設 96.8%）"
    m["p_veto_physical"] = None
    decision = engine.evaluate_tactical_collapse(now_cst, obs_packet, cctv_eff, probe, grid)

    ph_clean = {k: v for k, v in decision["physics"].items() if k != "qimen_tensor_meta"}
    m.update(ph_clean)
    m["p_veto_physical"] = m["p_veto"]
    m["climatology_anomaly"] = eval_monthly_wave_climatology(now_cst.month, float(m.get("hs", 0.0)), float(m.get("tp", 0.0)))
    m["official_veto"], m["crawler_diag"] = crawler_res["official_veto"], crawler_res["crawler_diag"]
    p_veto = float(m["p_veto"])
    hydro_label = "🔴 坤卦熔斷態" if p_veto >= 0.78 else ("🟡 坎蹇過渡態" if p_veto >= 0.22 else "🟢 純乾穩態")
    m["hydro_state"] = hydro_label

    qm = format_qimen_display_matrix(now_cst, decision["physics"])
    precedent = match_historical_precedent(decision["physics"], decision["sudden_event_mode"], mem_lines, exclude_date=now_cst.strftime("%Y-%m-%d"))
    briefing_payload = build_li01_briefing_payload(now_cst, decision, crawler_res, precedent)
    alert_status = trigger_phase_transition_alert(secrets, prev_dec_code, decision, now_cst)

    hidden_tokens = {"GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "GITHUB_PAT", "PAT", "LINE_NOTIFY_TOKEN", "ALERT_WEBHOOK_URL"}
    fma = ls.get("field_management_assessment") or {}
    temp_c = float(m.get("temperature_c", 22.0))
    fma.update({
        "evaluated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "architecture_pipeline": "GEM-V70.4: TDX五福號探針 -> CWA/46708A/Open-Meteo/CCTV/官網 -> Padé/Weggel/Sato水理 -> 14D YZ-RL -> 三軌說帖與10/10自檢",
        "opening_verdict": decision["verdict_badge"],
        "trail_401_advisory": (
            f"⚠️ 401高地酷熱警戒：氣溫 {temp_c:.1f}°C (HI {m['heat_index_c']}°C)，僅北岸甲板可供 NA-107 降落。"
            if (temp_c >= 31.5 or m["heat_index_c"] >= 37.0) else f"ℹ️ 401高地提醒：1,706階後送約40分鐘（氣溫 {temp_c:.1f}°C / HI {m['heat_index_c']}°C）。"
        ),
        "engineering_digital_twin_specs": {
            "wufu_patrol_boat": WUFU_SPEC, "north_footbridge_1389": NORTH_BRIDGE_1389,
            "reference_baseline_v704": ENGINEERING_REFERENCE_BASELINE,
            "south_pier_geotech_state": {"locked": engine.damage_lock_south_pier, "reason": engine.south_pier_lock_reason, "history": PIER_AS_BUILT["south"]["history_milestones"], "survey_reconcile_note": "待116/02清淤多音束複測L.W.O.S.T.基準(115/11/18協會座談會反映2.18m vs 模型-2.76m)"},
        },
        "production_shields": {
            "cctv_optical_ttl_shield": cctv_shield["shield_state"], "cctv_age_min": cctv_shield["age_minutes"], "cctv_sharpness_summary": cctv_shield.get("sharpness_summary"),
            "cwa_buoy_46708a": buoy_46708a, "alert_hook": alert_status,
        },
        "tdx_patrol_probe_intelligence": probe,
        "api_connectors": {"tdx": tdx_info, "cwa": cwa_info, "detected_secret_names": sorted([k for k in secrets.keys() if k not in hidden_tokens])},
    })

    ls.setdefault("rl_intel_match", {}).update({
        "match_score": None, "reference_only": True, "is_decisive_85": False,
        "matched_label": decision["sudden_event_mode"],
        "distill_loss": round(abs(float(engine.params.get("ewma_kd_bias", 0.0))), 4),
        "suggestion": decision["time_window"], "qimen_matrix": qm,
        "decade_calibration": f"📊 14D YZ-RL 參考層（待盲測重校）｜R={engine.cumulative_rl_reward:+.1f}｜W_qimen={qm['w_qimen']}",
    })

    ls.update({
        "schema_version": "GEM-V70.4-COASTAL-TWIN-FULL",
        "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "_v67_evolution_state": engine.export_state(now_cst.strftime("%Y-%m-%d"), float(m["hs"]), float(m["tp"])),
        "_headless_model_features": decision["headless_features"],
        "qimen_matrix": qm, "hydro_state": hydro_label,
        "official_announcement": crawler_res,
        "crawler_audit": {"official_web": crawler_res["crawler_diag"], "display_text": crawler_res["display_text"]},
        "v67_tactical_verdict": {
            "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
            "decision_code": decision["decision_code"], "sudden_event_mode": decision["sudden_event_mode"],
            "verdict_badge": decision["verdict_badge"], "time_window": decision["time_window"],
            "evac_minutes": decision["evac_minutes"], "pier_config": decision["pier_config"],
            "evolution_log": evo_log, "guard_log": guard_log,
        },
        "vessel_dispatch_unified": decision["fleet_dispatch"],
        "predictive_foresight": build_7d_weekly_foresight(grid, float(m["hs"]), float(m["tp"]), float(m["delta_theta"]), now_cst, float(engine.params.get("ewma_kd_bias", 0.0))),
        "field_management_assessment": fma,
    })

    # 強制 10/10 實測自檢閘門（未過即中斷推送）
    audit_report = run_10gate_engineering_self_audit(ls, engine, now_cst)
    ls["spec_self_audit"] = audit_report
    if not audit_report["all_passed"]:
        failed = [x for x in audit_report["items"] if x["status"].startswith("❌")]
        raise RuntimeError(f"⛔ 10/10 工程自檢未通過 ({audit_report['score']})，已攔截推送！失敗項：{failed}")

    # 本機備份寫入
    for rel_p, obj in ((JSON_REL_PATH, ls), (BRIEFING_REL_PATH, briefing_payload)):
        lp = os.path.join(LOCAL_DIR, rel_p)
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        with open(lp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    is_prio = (0.22 <= p_veto < 0.78) or (step_reward <= -15.0) or (step_reward >= 30.0)
    mem_entry = {
        "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"), "iter": engine.iteration,
        "per_weight": 3.0 if is_prio else 1.0,
        "patrol_anchor": probe["probe_anchor"], "patrol_zone": probe["spatial_zone_state"],
        "patrol_bdi": probe["bdi_berthing_dilation"], "sudden_mode": decision["sudden_event_mode"],
        "hs": float(m["hs"]), "tp": float(m["tp"]), "hs_pier_north": float(m["hs_pier_north"]),
        "weff": float(m["weff"]), "wave_6h_ratio": float(m["wave_6h_growth_ratio"]),
        "p_veto": p_veto, "rl_step_reward": step_reward, "params": engine.params, "evo_log": evo_log,
    }
    mem_lp = os.path.join(LOCAL_DIR, MEMORY_REL_PATH)
    os.makedirs(os.path.dirname(mem_lp), exist_ok=True)
    with open(mem_lp, "w", encoding="utf-8") as f:
        f.write("\n".join((mem_lines + [json.dumps(mem_entry, ensure_ascii=False)])[-500:]) + "\n")

    cnt = decision["fleet_dispatch"]["summary_counts"]
    print("=========================================================================")
    print(f"🛡️ 【GEM-V70.4 完整生產版執行報告】 {now_cst.strftime('%Y-%m-%d %H:%M:%S CST')}")
    print(f"  1️⃣ 裁定與時窗：{decision['verdict_badge']}｜{decision['time_window']}")
    print(f"  2️⃣ TDX探針   ：{probe['probe_anchor']}｜{probe['spatial_zone_state']} (BDI={probe['bdi_berthing_dilation']})")
    print(f"  3️⃣ 港灣水理  ：η={m['tide_eta']:+.2f}m ({m['tidal_phase']}) | Hs={m['hs']}m/Tp={m['tp']}s→港池{m['hs_pier_north']}m | Sato ds={m['sato_ds_m']}m | 浮標={buoy_46708a['status']}")
    print(f"  4️⃣ 14船分派  ：北{cnt['north_berth_vessels']} / 南{cnt['south_berth_vessels']} / 待命{cnt['standby_vessels']}｜CCTV={cctv_shield['shield_state']}")
    print(f"  5️⃣ RL與通報  ：{evo_log}｜判例={precedent['precedent_date']} ({precedent['match_basis']})｜通報={alert_status}")
    print(f"  6️⃣ 實測自檢  ：{audit_report['score']} ({'PASS' if audit_report['all_passed'] else 'FAIL'})")
    print("=========================================================================")

    if push_to_github and gh_tok:
        snap = {
            "schema_version": ls["schema_version"], "updated_at": ls["updated_at"],
            "verdict": ls["v67_tactical_verdict"], "qimen_summary": qm["qimen_summary"],
            "w_qimen": qm["w_qimen"], "wufu_speed_limit_kts": m["wufu_curve_vmax_kts"],
            "bridge_1389_rule": decision["fleet_dispatch"]["eticket_evacuation"]["bridge_1389_pulse_directive"],
            "fleet_summary": cnt, "cctv_shield": cctv_shield["shield_state"],
            "audit_score": audit_report["score"], "alert_hook": alert_status,
        }
        st0 = github_cas_put_json(gh_tok, DECISION_REL_PATH, snap, None, f"decision-snap(v70.4-iter-{engine.iteration}): {decision['decision_code']} [{now_cst.strftime('%H:%M CST')}]")
        st1 = github_cas_put_json(gh_tok, JSON_REL_PATH, ls, ssot_sha, f"rl-unified(v70.4-iter-{engine.iteration}): {audit_report['score']} full sync [{now_cst.strftime('%Y-%m-%d %H:%M CST')}]")
        st2 = github_cas_put_json(gh_tok, BRIEFING_REL_PATH, briefing_payload, None, f"briefing(v70.4): {briefing_payload['protocol_slot']} memos [{now_cst.strftime('%H:%M CST')}]")
        st3 = github_cas_append_jsonl(gh_tok, MEMORY_REL_PATH, mem_entry, f"rl-per(v70.4-iter-{engine.iteration}): R={step_reward:+.0f} [{now_cst.strftime('%H:%M CST')}]")
        print(f"🚀 四端點防撞同步完成：decision({st0}) / live_status({st1}) / briefing({st2}) / PER記憶池({st3})")

    return decision


if __name__ == "__main__":
    run_autonomous_cycle(push_to_github=True)


# 颱風／風災後 48 小時保守係數（源自 113 年 10/5~10/6 退縮率 56%~71% 實證）
POST_TYPHOON_WINDOW_HOURS = 48.0
POST_TYPHOON_MAX_BIAS_BOOST = 0.04


def compute_post_typhoon_bias_boost(
    hours_since_typhoon_lifted: float,
    window_hours: float = POST_TYPHOON_WINDOW_HOURS,
    max_boost: float = POST_TYPHOON_MAX_BIAS_BOOST,
) -> float:
    """
    依距離颱風／風災封島解除的小時數，回傳線性衰減的保守 Kd 偏移量：
      - 0 小時 (首開當下)：+0.04
      - 24 小時 (次日)：+0.02
      - >= 48 小時：0.0 (回歸常態)
    """
    try:
        hrs = float(hours_since_typhoon_lifted)
    except Exception:
        return 0.0
    if hrs < 0.0 or hrs >= window_hours:
        return 0.0
    return round(max_boost * (1.0 - (hrs / window_hours)), 5)


def apply_post_typhoon_conservative_bias(
    base_kd_eff: float,
    hours_since_typhoon_lifted: float = 999.0,
) -> Dict[str, Any]:
    """將颱風後 48 小時保守係數疊加至有效 Kd，並限制於合理物理區間 [0.25, 1.0]。"""
    boost = compute_post_typhoon_bias_boost(hours_since_typhoon_lifted)
    adj_kd = round(min(1.0, max(0.25, float(base_kd_eff) + boost)), 5)
    return {
        "base_kd_eff": round(float(base_kd_eff), 5),
        "hours_since_typhoon_lifted": hours_since_typhoon_lifted,
        "post_typhoon_boost": boost,
        "adjusted_kd_eff": adj_kd,
        "active": boost > 0.0,
    }


# 波高上升斜率 (dHs/dt) 趨勢預警模組（針對 3/26、5/10 午後快速轉差封島）
HS_SLOPE_TRIGGER_MPH = 0.08   # 3 小時平均上升速率達 >= +0.08 m/hr 觸發
HS_SLOPE_MAX_BOOST = 0.06     # 最大提前預警 Kd 墊高量


def compute_hs_slope_boost(
    hs_series_m: List[float],
    dt_hours: float = 1.0,
    trigger_mph: float = HS_SLOPE_TRIGGER_MPH,
    max_boost: float = HS_SLOPE_MAX_BOOST,
) -> Dict[str, Any]:
    """
    計算近期波高上升斜率 (m/hr)。
    當 Hs 尚在安全區但 dHs/dt >= +0.08 m/hr（例如上午轉下午浪快速拉升），
    回傳提前預警的 Kd 偏移量（最高 +0.06）。
    """
    vals = [float(x) for x in (hs_series_m or []) if x is not None]
    if len(vals) < 2 or dt_hours <= 0:
        return {"slope_mph": 0.0, "boost": 0.0, "active": False}
    # 取最近最多 4 筆（跨度 3 個間隔）計算淨斜率
    window = vals[-4:]
    slope = (window[-1] - window[0]) / ((len(window) - 1) * float(dt_hours))
    if slope < trigger_mph:
        return {"slope_mph": round(slope, 4), "boost": 0.0, "active": False}
    # 超過門檻後線性放大至 max_boost（在 +0.20 m/hr 達到上限）
    ratio = min(1.0, (slope - trigger_mph) / 0.12)
    boost = round(0.02 + (max_boost - 0.02) * ratio, 5)
    return {"slope_mph": round(slope, 4), "boost": boost, "active": True}


def apply_hs_slope_prealert(
    base_kd_eff: float,
    hs_series_m: List[float],
    dt_hours: float = 1.0,
) -> Dict[str, Any]:
    """將波高上升斜率預警係數疊加至有效 Kd，並限制於 [0.25, 1.0]。"""
    res = compute_hs_slope_boost(hs_series_m, dt_hours=dt_hours)
    adj_kd = round(min(1.0, max(0.25, float(base_kd_eff) + res["boost"])), 5)
    return {
        "base_kd_eff": round(float(base_kd_eff), 5),
        "slope_mph": res["slope_mph"],
        "slope_boost": res["boost"],
        "adjusted_kd_eff": adj_kd,
        "active": res["active"],
    }


# === GEM-V70.4 強化特徵：dHs/dt 波高上升斜率 + 風湧夾角風險係數 ===
HS_SLOPE_TRIGGER_MPH = 0.08
HS_SLOPE_MAX_BOOST = 0.06
CROSS_ANGLE_MAX_BOOST = 0.03


def compute_hs_slope_boost(
    hs_series_m: List[float],
    dt_hours: float = 1.0,
    trigger_mph: float = HS_SLOPE_TRIGGER_MPH,
    max_boost: float = HS_SLOPE_MAX_BOOST,
) -> Dict[str, Any]:
    """計算近期波高上升斜率 (m/hr)；>= +0.08 m/hr 時給出最高 +0.06 提前預警 Kd 墊高。"""
    vals = [float(x) for x in (hs_series_m or []) if x is not None]
    if len(vals) < 2 or dt_hours <= 0:
        return {"slope_mph": 0.0, "boost": 0.0, "active": False}
    window = vals[-4:]
    slope = (window[-1] - window[0]) / ((len(window) - 1) * float(dt_hours))
    if slope < trigger_mph:
        return {"slope_mph": round(slope, 4), "boost": 0.0, "active": False}
    ratio = min(1.0, (slope - trigger_mph) / 0.12)
    boost = round(0.02 + (max_boost - 0.02) * ratio, 5)
    return {"slope_mph": round(slope, 4), "boost": boost, "active": True}


def compute_wind_swell_cross_boost(
    wind_dir_deg: float,
    wave_dir_deg: float,
    max_boost: float = CROSS_ANGLE_MAX_BOOST,
) -> Dict[str, Any]:
    """
    計算風向與主波向最小夾角；當接近 60°~120°（側風頂浪、港池亂浪）時，
    給出最高 +0.03 的靠泊風險 Kd 墊高。
    """
    diff = abs((float(wind_dir_deg) - float(wave_dir_deg)) % 360.0)
    angle = 360.0 - diff if diff > 180.0 else diff
    if 60.0 <= angle <= 120.0:
        # 90° 時風險最高
        closeness = 1.0 - (abs(angle - 90.0) / 30.0)
        boost = round(max_boost * (0.4 + 0.6 * closeness), 5)
        return {"cross_angle_deg": round(angle, 1), "boost": boost, "active": True}
    return {"cross_angle_deg": round(angle, 1), "boost": 0.0, "active": False}


def apply_hs_slope_and_cross_prealert(
    base_kd_eff: float,
    hs_series_m: List[float],
    wind_dir_deg: float = 0.0,
    wave_dir_deg: float = 0.0,
    dt_hours: float = 1.0,
) -> Dict[str, Any]:
    """整合波高上升斜率與風湧夾角預警係數，並限制有效 Kd 於 [0.25, 1.0]。"""
    s_res = compute_hs_slope_boost(hs_series_m, dt_hours=dt_hours)
    c_res = compute_wind_swell_cross_boost(wind_dir_deg, wave_dir_deg)
    total_boost = round(s_res["boost"] + c_res["boost"], 5)
    adj_kd = round(min(1.0, max(0.25, float(base_kd_eff) + total_boost)), 5)
    return {
        "base_kd_eff": round(float(base_kd_eff), 5),
        "slope_mph": s_res["slope_mph"],
        "slope_boost": s_res["boost"],
        "cross_angle_deg": c_res["cross_angle_deg"],
        "cross_boost": c_res["boost"],
        "total_boost": total_boost,
        "adjusted_kd_eff": adj_kd,
        "active": total_boost > 0.0,
    }


# 三大報班群組核定載客數基準（來源：龜山島營運聯絡表）
FLEET_CAPACITY_MAP: Dict[str, int] = {
    # 頭城區漁會彙整群
    "龜山朝日": 87, "朝日2號": 84, "宏棋號": 94, "超級星": 90, "北極星號": 94, "新福豐168號": 90,
    # 蘭鯨/凱鯨/華棋群
    "蘭鯨號": 94, "華棋號": 90, "凱鯨號": 94,
    # 自主報班群（含 2 艘耐浪較低小船）
    "新福豐36號": 90, "東洋銘珠": 94, "噶瑪蘭": 46, "烏石傳奇": 43,
}


def compute_weighted_fleet_suspension_ratio(
    suspended_vessels: List[str],
    capacity_map: Dict[str, int] = FLEET_CAPACITY_MAP,
) -> Dict[str, Any]:
    """
    依核定載客數加權計算烏石港船隊共識停航率，
    避免小型船（如噶瑪蘭 46 人、烏石傳奇 43 人）先行停航時誤觸 70% 熔斷。
    """
    total_cap = sum(capacity_map.values())
    if total_cap <= 0:
        return {"weighted_ratio": 0.0, "count_ratio": 0.0, "suspended_cap": 0, "total_cap": 0, "veto_triggered": False}
    seen = {str(v).strip() for v in (suspended_vessels or []) if str(v).strip() in capacity_map}
    suspended_cap = sum(capacity_map[v] for v in seen)
    w_ratio = round(suspended_cap / total_cap, 4)
    c_ratio = round(len(seen) / len(capacity_map), 4)
    return {
        "weighted_ratio": w_ratio,
        "count_ratio": c_ratio,
        "suspended_cap": suspended_cap,
        "total_cap": total_cap,
        "suspended_vessels": sorted(seen),
        "veto_triggered": w_ratio >= 0.70,
    }


# ==================== v9.2.6 獨立自主閉環與 SOP 通報模組 ====================
SOP_NOTIFY_NODES: List[str] = [
    "大里管理站服務台 (03-9780727#101)",
    "福隆遊客中心網頁公告 (02-24991115#221)",
    "龜山島便利商店 (03-977-0606)",
    "當日值勤人員與值班志工",
    "清潔人員×2 (徐美麗/陳順林)",
    "東北角龜山號船長 (楊孟勳)",
    "龜山島安檢站與救生員×2",
]


def evaluate_autonomous_proxy_veto(
    p_veto_model: float,
    wufu_aborted_approach: bool = False,
    cctv_overtopping_pct: Optional[float] = None,
    historical_retreat_rate: Optional[float] = None,
    fleet_weighted_suspension: Optional[float] = None,
) -> Dict[str, Any]:
    """
    獨立自主代理真值裁決器（補齊最後 10–15% 港嘴體感差）：
    不依賴人工經驗，改以「五福號折返 + CCTV 漫頂 + 載客加權停航率 + 歷史退縮率」客觀收斂。
    """
    signals: List[str] = []
    boost = 0.0
    hard_veto = False

    if wufu_aborted_approach:
        hard_veto = True
        signals.append("五福號08:00先遣接近折返(最高權重代理真值)")

    if cctv_overtopping_pct is not None and float(cctv_overtopping_pct) >= 15.0:
        hard_veto = True
        signals.append(f"CCTV漫頂率破防({float(cctv_overtopping_pct):.1f}%>=15%)")

    if fleet_weighted_suspension is not None and float(fleet_weighted_suspension) >= 0.70:
        hard_veto = True
        signals.append(f"船隊載客加權停航率達標({float(fleet_weighted_suspension):.1%}>=70%)")

    if historical_retreat_rate is not None and float(historical_retreat_rate) >= 0.65:
        boost += 0.12
        signals.append(f"相似日高退縮率警戒({float(historical_retreat_rate):.1%}>=65%，墊高+0.12)")

    eff_p = 1.0 if hard_veto else round(min(0.99, max(0.01, float(p_veto_model) + boost)), 3)
    action = "VETO_CLOSE" if (hard_veto or eff_p >= 0.78) else ("GREY_HALF_DAY_OR_DERATE" if eff_p >= 0.22 else "OPEN_NORMAL")

    return {
        "effective_p_veto_auto": eff_p,
        "proxy_boost": round(boost, 3),
        "hard_veto_triggered": hard_veto,
        "autonomous_action": action,
        "proxy_signals": signals,
        "rl_sample_weight": 3.0 if (hard_veto or boost > 0.0) else 1.0,
    }


def evaluate_notification_trigger(decision_code: str) -> Dict[str, Any]:
    """
    對齊現場 SOP：正常開島不通知（低摩擦免打擾），僅於封島/半日異動時展開 7 大節點清單。
    """
    dc = str(decision_code or "").upper()
    is_normal = dc in ("OPEN_NORMAL", "Q1_OPEN", "NORMAL")
    return {
        "should_notify": not is_normal,
        "trigger_reason": "NORMAL_SILENT" if is_normal else f"DISRUPTION_ALERT({dc})",
        "notify_nodes": [] if is_normal else list(SOP_NOTIFY_NODES),
    }


def evaluate_401_heat_tier(
    temp_c: Optional[float],
    rh_pct: Optional[float],
    wind_speed_ms: float = 0.0,
) -> Dict[str, Any]:
    """
    401 高地三級熱負荷燈號（結合 104/05/29 實證）：
      - LEVEL_2_HEAT_SHOCK : T>=32°C 且 RH>=61% 且 W<3.8 m/s
      - LEVEL_1_MODERATE   : T>=30°C 且 RH>=65%
      - LEVEL_0_NORMAL     : 其餘
    """
    if temp_c is None or rh_pct is None:
        return {"tier": "LEVEL_0_NORMAL", "advisory": "無溫濕度資料"}
    t, rh, w = float(temp_c), float(rh_pct), float(wind_speed_ms)
    if t >= 32.0 and rh >= 61.0 and w < 3.8:
        return {"tier": "LEVEL_2_HEAT_SHOCK", "advisory": f"高風險熱休克預警(T={t:.1f}°C, RH={rh:.0f}%, 微風)：高齡/心血管者避免攀登"}
    if t >= 30.0 and rh >= 65.0:
        return {"tier": "LEVEL_1_MODERATE", "advisory": f"中度熱負荷提示(T={t:.1f}°C, RH={rh:.0f}%)：提醒補水並量力而行"}
    return {"tier": "LEVEL_0_NORMAL", "advisory": "溫濕度正常"}


# === v9.2.9 Addon ===
NORTH_PIER_COORD = (24.843727, 121.943732)
SOUTH_PIER_COORD = (24.840441, 121.939794)
PATROL_VESSEL_ALIASES = ['東北角五福號', 'DUNG BEI JIAU WU FU', '東北角龜山號', '龜山號']
GUST_FACTOR_TRIGGER = 1.45
PRESSURE_DROP_3H_TRIGGER_HPA = -1.5
WAVE_DIR_SHIFT_3H_TRIGGER_DEG = 35.0
TIDE_RATE_STRONG_MPH = 0.35


# === v9.2.9 Addon ===
NORTH_PIER_COORD = (24.843727, 121.943732)
SOUTH_PIER_COORD = (24.840441, 121.939794)
PATROL_VESSEL_ALIASES = ['東北角五福號', 'DUNG BEI JIAU WU FU', '東北角龜山號', '龜山號']
GUST_FACTOR_TRIGGER = 1.45
PRESSURE_DROP_3H_TRIGGER_HPA = -1.5
WAVE_DIR_SHIFT_3H_TRIGGER_DEG = 35.0
TIDE_RATE_STRONG_MPH = 0.35


# === v9.2.9 + 114 Anchors Addon ===
NORTH_PIER_COORD = (24.843727, 121.943732)
SOUTH_PIER_COORD = (24.840441, 121.939794)
PATROL_VESSEL_ALIASES = ['東北角五福號', 'DUNG BEI JIAU WU FU', '東北角龜山號', '龜山號']
NEW_114_GREY_ANCHORS = [{'date': '2025-03-04', 'disposition': 'PM_CLOSURE', 'booked': 313, 'actual': 147, 'retreat_rate': 0.5304, 'per_weight': 2.0, 'source': 'verified_114_xlsx'}, {'date': '2025-03-29', 'disposition': 'PM_CLOSURE', 'booked': 497, 'actual': 154, 'retreat_rate': 0.6901, 'per_weight': 3.0, 'source': 'verified_114_xlsx'}, {'date': '2025-05-26', 'disposition': 'PM_CLOSURE', 'booked': 522, 'actual': 313, 'retreat_rate': 0.4004, 'per_weight': 2.0, 'source': 'verified_114_xlsx'}, {'date': '2025-09-21', 'disposition': 'PM_CLOSURE', 'booked': 1534, 'actual': 537, 'retreat_rate': 0.6499, 'per_weight': 3.0, 'source': 'verified_114_xlsx'}, {'date': '2025-10-28', 'disposition': 'PM_CLOSURE', 'booked': 435, 'actual': 261, 'retreat_rate': 0.4, 'per_weight': 2.0, 'source': 'verified_114_xlsx'}, {'date': '2025-03-28', 'disposition': 'OPEN_HIGH_RETREAT', 'booked': 200, 'actual': 66, 'retreat_rate': 0.67, 'per_weight': 2.5, 'source': 'verified_114_xlsx'}, {'date': '2025-04-28', 'disposition': 'OPEN_EXTREME_RETREAT', 'booked': 707, 'actual': 118, 'retreat_rate': 0.8331, 'per_weight': 3.0, 'source': 'verified_114_xlsx'}, {'date': '2025-05-24', 'disposition': 'OPEN_HIGH_RETREAT', 'booked': 1800, 'actual': 630, 'retreat_rate': 0.65, 'per_weight': 2.5, 'source': 'verified_114_xlsx'}, {'date': '2025-05-25', 'disposition': 'OPEN_EXTREME_RETREAT', 'booked': 1800, 'actual': 372, 'retreat_rate': 0.7933, 'per_weight': 3.0, 'source': 'verified_114_xlsx'}, {'date': '2025-10-26', 'disposition': 'OPEN_HIGH_RETREAT', 'booked': 1080, 'actual': 401, 'retreat_rate': 0.6287, 'per_weight': 2.0, 'source': 'verified_114_xlsx'}, {'date': '2025-11-20', 'disposition': 'OPEN_HIGH_RETREAT', 'booked': 90, 'actual': 32, 'retreat_rate': 0.6444, 'per_weight': 2.0, 'source': 'verified_114_xlsx'}, {'date': '2025-11-21', 'disposition': 'OPEN_EXTREME_RETREAT', 'booked': 211, 'actual': 32, 'retreat_rate': 0.8483, 'per_weight': 3.0, 'source': 'verified_114_xlsx'}]
NEW_114_MASK_RECORDS = [{'date': '2025-04-09', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-04-16', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-04-23', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-05-07', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-05-21', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-05-28', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-06-11', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-06-25', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-07-02', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-08-06', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-08-20', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-09-17', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}, {'date': '2025-10-15', 'label': 'MASK_NON_PHYSICAL', 'per_weight': 0.0, 'source': 'verified_114_xlsx', 'note': '開島但actual=0（疑似漏標無學術團體）'}]
