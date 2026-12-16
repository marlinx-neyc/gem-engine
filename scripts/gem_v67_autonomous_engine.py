# -*- coding: utf-8 -*-
"""
GEM-V69.0-DIGITAL-TWIN × v9.0 (14D) 龜山島海事工程數位雙生與自主強化學習主控引擎
單一核心雙模式：
  - run_autonomous_cycle() : 每 30 分鐘雲端 GitHub Actions / Colab 實時多源同化、9/9 規範自檢與雙 SSOT 防撞推播
  - run_unified_calibration_109_115() : 零訓練/推論偏差 (Zero Train-Serve Skew) 跨年座標尋優預訓練與 115 年盲測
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
MEMORY_REL_PATH = "data/rl_evolution_memory.jsonl"
LOCAL_DIR = os.environ.get("LOCAL_DIR_OVERRIDE", "/content" if os.path.exists("/content") else ".")

PRIMARY_PATROL_MMSI = "416017708"
GUISHAN_BUOY_STATION_ID = "46708A"  # 中央氣象署龜山島資料浮標站官方代號

PATROL_KEYWORDS = (
    "東北角", "五福", "龜山號",
    "DONG BEI JIAO", "DONGBEIJIAO", "TUNG PEI CHIAO",
    "NORTHEAST", "NECOAST", "WU FU", "WUFU", "GUI SHAN", "KUEI SHAN",
)

SECRET_CANDIDATES: List[str] = [
    "CDSE_CLIENT_ID", "CDSE_CLIENT_SECRET", "CDS_API_KEY", "CMEMS_USER", "CMEMS_PASS",
    "CWA_API_KEY", "CWA_API_TOKEN", "CWA_API", "ESTAT_API_KEY", "GEMINI_API_KEY",
    "TDX_CLIENT_ID", "TDX_CLIENT_SECRET", "TDX_MMID", "TDX_MMPW", "TDX_MMURL",
    "TGOS_API_KEY", "PATROL_MMSI_LIST", "LINE_NOTIFY_TOKEN",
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


# ==================== 1. 工程設計圖級物理常數庫 (五福號契約書 + 北岸1389人行橋 + 南岸清淤報告) ====================
WUFU_OFFICIAL_NAVAL_SPEC: Dict[str, Any] = {
    "name": "東北角五福號",
    "mmsi": PRIMARY_PATROL_MMSI,
    "builder_design": "Oceanwise P24121-B11-0 (CR High-Speed FRP Rules)",
    "loa_m": 16.00,
    "lbp_m": 13.05,
    "b_max_m": 4.10,
    "b_mld_m": 4.00,
    "depth_mld_m": 1.70,
    "hull_design_draft_m": 0.85,
    "propeller_max_draft_m": 1.50,  # 螺槳最低點保護紅線 (< 1.50m)
    "gt": 19.86,
    "nt": 9.97,
    "disp_light_mt": 16.50,
    "disp_full_depart_mt": 20.08,
    "gm_fluid_full_m": 1.570,       # 滿載自由液面修正定傾中心高 (實測計算書 6-3)
    "max_legal_heel_deg": 12.694,   # 客船管理規則第45條滿載容許傾側角
    "engines_hp": "2 x 420 HP Medium Duty Diesel",
    "trial_speed_kts": 21.0,
    "design_speed_kts": 22.5,
    "certified_persons": 16,
    "deadrise_deg": 17.0,
    "design_accel_g": 0.90,
}

# 五福號穩度計算書第 II 節：官方波高(H1/3) vs 最高允許航速曲線 (Operation Limit Curve)
WUFU_OPERATION_LIMIT_CURVE: List[Tuple[float, float, str]] = [
    (0.20, 22.0, "平靜海況高速巡航"),
    (0.50, 20.2, "微浪常規高速巡航"),
    (1.00, 15.9, "中浪減速戒護巡航"),
    (1.50, 13.5, "大浪限速抗浪巡航"),
    (2.00, 12.0, "巨浪警戒低速巡航"),
    (99.0,  5.0, "H1/3 >= 2.0m 法定強制慢速尋求掩蔽 (Seek Shelter)"),
]

# 北岸碼頭人行鋼桁架橋 (特殊性橋梁維護管理計畫 系統編號 1389)
NORTH_FOOTBRIDGE_1389_SPEC: Dict[str, Any] = {
    "bridge_id": "1389",
    "type": "鋼結構桁架橋 (SC)",
    "length_m": 36.0,
    "clear_width_m": 1.50,
    "min_headroom_m": 1.50,
    "wind_projected_area_m2": 54.0,
    "max_simultaneous_persons": 54,     # 法定同時乘載人數硬上限
    "max_live_load_tons": 3.78,         # 法定承載重量硬上限 (公噸)
    "safe_pulse_batch_persons": 50,     # 94人大船上下客脈衝分段放行人數
    "pulse_interval_sec": 90,
    "seismic_sds_level2_g": 0.80,       # 宜蘭震區 S_II_S = 0.8g
}

PIER_SPECS_V69: Dict[str, Dict[str, Any]] = {
    "north": {
        "name": "北岸碼頭 (坎一宮・36m鋼桁架橋#1389・唯一空勤NA-107起降甲板)",
        "lat": 24.843727, "lon": 121.943732,
        "base_depth_m": 6.20, "expanded_depth_m": 8.50,
        "crest_elev_m": 3.20, "slope_tan_beta": 0.083,
    },
    "south": {
        "name": "南岸碼頭 (離九宮・重力式沉箱・安山岩礫石與40t消波塊動態監控區)",
        "lat": 24.840441, "lon": 121.939794,
        "base_depth_m": 5.80, "dredged_11502_depth_m": 4.35, "silted_depth_m": 3.71,
        "crest_elev_m": 2.80, "slope_tan_beta": 0.200,
        "history_milestones": "114/06消波塊清運(340萬)->114/07丹娜絲薇帕暴淤->114/10軍方爆破(76萬)->114/11鳳凰40t消波塊崁入->115/02開島前清淤(66萬)",
    },
}

GEOFENCES: Dict[str, Dict[str, float]] = {
    "WUSHI_PORT":  {"lat": 24.868500, "lon": 121.838000, "radius_km": 0.65},
    "NORTH_PIER":  {"lat": 24.843727, "lon": 121.943732, "radius_km": 0.30},
    "SOUTH_PIER":  {"lat": 24.840441, "lon": 121.939794, "radius_km": 0.30},
    "ISLAND_ZONE": {"lat": 24.842000, "lon": 121.948000, "radius_km": 2.20},
}

HARD_VETO_LIMITS_V69: Dict[str, float] = {
    "hs_pier_perm_max_m": 1.13,
    "hs_pier_temp_max_m": 0.78,
    "tp_resonance_s": 12.0,
    "cwa_long_wave_hs_m": 1.50,      # 十年氣候報告：長浪警戒 Hs >= 1.5m (配合 Tp >= 8.0s -> Hmax ≈ 3.0m)
    "cwa_long_wave_tp_s": 8.0,
    "rogue_6h_growth_ratio": 2.0,    # 蔡氏急速成長波浪：6小時波高翻倍且 > 1.5m
    "weff_max_ms": 10.17,
    "ukc_min_m": 1.50,
    "fb_min_m": 0.50,
    "fb_overtop_override_m": 0.15,
    "pga_closure_gal": 180.0,
    "fd_dredge_kn": 95.5,
    "fd_overhaul_kn": 270.8,
}

# 結合《船家聯絡電話114》真實核定載客數與《五福號設計計算書》真實 GM/螺槳保護吃水校正之船隊名冊
WUSHI_FLEET_ROSTER: List[Dict[str, Any]] = [
    {"name": "東北角五福號", "mmsi": "416017708", "role": "公務先遣戒護艇", "ct": "公務艇", "gt": 19.86, "pax_max": 16,  "d_light": 1.35, "d_full": 1.50, "cb": 0.52, "hs_lim": 1.13, "beam_m": 4.00, "gm_m": 1.57, "c_roll": 0.39, "zeta": 0.12, "roll_lim": 12.69},
    {"name": "東洋銘珠號",   "mmsi": "",          "role": "Tier-1 穿浪雙體", "ct": "CT4",   "gt": 82.00, "pax_max": 94,  "d_light": 1.32, "d_full": 1.48, "cb": 0.52, "hs_lim": 1.08, "beam_m": 7.60, "gm_m": 4.80, "c_roll": 0.36, "zeta": 0.16, "roll_lim": 10.00},
    {"name": "超級星3號",    "mmsi": "",          "role": "Tier-1 大型抗浪", "ct": "CT4",   "gt": 78.00, "pax_max": 90,  "d_light": 1.78, "d_full": 1.96, "cb": 0.62, "hs_lim": 0.92, "beam_m": 5.80, "gm_m": 0.95, "c_roll": 0.41, "zeta": 0.10, "roll_lim": 10.00},
    {"name": "凱鯨號",       "mmsi": "",          "role": "Tier-1 大型抗浪", "ct": "CT4",   "gt": 72.00, "pax_max": 94,  "d_light": 1.74, "d_full": 1.90, "cb": 0.62, "hs_lim": 0.88, "beam_m": 5.65, "gm_m": 0.91, "c_roll": 0.41, "zeta": 0.10, "roll_lim": 10.00},
    {"name": "華棋168號",    "mmsi": "",          "role": "Tier-1 中大型船", "ct": "CT4",   "gt": 68.00, "pax_max": 90,  "d_light": 1.70, "d_full": 1.86, "cb": 0.61, "hs_lim": 0.85, "beam_m": 5.45, "gm_m": 0.85, "c_roll": 0.42, "zeta": 0.09, "roll_lim": 9.50},
    {"name": "蘭鯨號",       "mmsi": "",          "role": "Tier-1 中大型船", "ct": "CT4",   "gt": 65.00, "pax_max": 94,  "d_light": 1.68, "d_full": 1.82, "cb": 0.61, "hs_lim": 0.84, "beam_m": 5.35, "gm_m": 0.83, "c_roll": 0.42, "zeta": 0.09, "roll_lim": 9.50},
    {"name": "北極星號",     "mmsi": "",          "role": "Tier-2 漁會主力", "ct": "CT3",   "gt": 49.50, "pax_max": 94,  "d_light": 1.48, "d_full": 1.62, "cb": 0.59, "hs_lim": 0.75, "beam_m": 4.95, "gm_m": 0.76, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.00},
    {"name": "宏棋號",       "mmsi": "",          "role": "Tier-2 漁會主力", "ct": "CT3",   "gt": 49.00, "pax_max": 94,  "d_light": 1.47, "d_full": 1.61, "cb": 0.59, "hs_lim": 0.74, "beam_m": 4.90, "gm_m": 0.75, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.00},
    {"name": "龜山朝日號",   "mmsi": "",          "role": "Tier-2 淺吃水組", "ct": "CT3",   "gt": 48.00, "pax_max": 87,  "d_light": 1.46, "d_full": 1.59, "cb": 0.58, "hs_lim": 0.74, "beam_m": 4.85, "gm_m": 0.74, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.00},
    {"name": "新福豐36號",   "mmsi": "",          "role": "Tier-2 淺吃水組", "ct": "CT3",   "gt": 46.50, "pax_max": 90,  "d_light": 1.44, "d_full": 1.57, "cb": 0.58, "hs_lim": 0.72, "beam_m": 4.80, "gm_m": 0.73, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.00},
    {"name": "噶瑪蘭號",     "mmsi": "",          "role": "Tier-3 輕巧淺水", "ct": "CT2",   "gt": 28.00, "pax_max": 46,  "d_light": 1.18, "d_full": 1.32, "cb": 0.56, "hs_lim": 0.68, "beam_m": 4.20, "gm_m": 0.70, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 8.50},
    {"name": "烏石傳奇號",   "mmsi": "",          "role": "Tier-3 輕巧淺水", "ct": "CT2",   "gt": 26.50, "pax_max": 43,  "d_light": 1.15, "d_full": 1.28, "cb": 0.55, "hs_lim": 0.66, "beam_m": 4.10, "gm_m": 0.69, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 8.50},
]

MONTHLY_SUDDEN_PRIOR_DEFAULT: Dict[int, float] = {
    3: 0.038, 4: 0.025, 5: 0.022, 6: 0.032, 7: -0.015, 8: 0.012, 9: 0.018, 10: 0.024, 11: 0.028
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


def get_wufu_safe_speed_limit(hs_offshore_m: float) -> Tuple[float, str]:
    """依據五福號設計計算書第 II 節 Operation Limit Curve 回傳法定最高安全航速"""
    for h_ceil, v_lim, desc in WUFU_OPERATION_LIMIT_CURVE:
        if hs_offshore_m <= h_ceil:
            return v_lim, desc
    return 5.0, "Seek Shelter"


# ==================== 2. 多源感測、46708A 浮標、6h 瘋狗浪偵測與 TDX 公務船探針 ====================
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


def calc_astronomical_tide_eta(dt: datetime) -> float:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=CST)
    hrs = (dt - t0).total_seconds() / 3600.0
    m2 = 0.54 * math.cos(math.radians(28.9841042 * hrs - 208.5))
    s2 = 0.21 * math.cos(math.radians(30.0000000 * hrs - 243.0))
    n2 = 0.11 * math.cos(math.radians(28.4397295 * hrs - 192.0))
    k1 = 0.23 * math.cos(math.radians(15.0410686 * hrs - 186.0))
    o1 = 0.17 * math.cos(math.radians(13.9430356 * hrs - 161.5))
    return round(0.35 + m2 + s2 + n2 + k1 + o1, 2)


def evaluate_cctv_validity_shield(cctv_vis: Dict[str, Any], now_cst: datetime, ttl_minutes: float = 45.0) -> Dict[str, Any]:
    hr_flt = now_cst.hour + now_cst.minute / 60.0
    is_night = (hr_flt >= 17.75) or (hr_flt <= 5.75)
    updated_str = str((cctv_vis or {}).get("updated_at", "")).replace(" CST", "").strip()
    age_min = 9999.0
    if updated_str:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                dt_parsed = datetime.strptime(updated_str, fmt).replace(tzinfo=CST)
                age_min = round((now_cst - dt_parsed).total_seconds() / 60.0, 1)
                break
            except Exception:
                continue
    is_stale = age_min > ttl_minutes
    allow = (not is_night) and (not is_stale)
    reason = "ACTIVE_DAYLIGHT_FRESH" if allow else (
        f"NIGHT_OPTICAL_LOCK ({now_cst.strftime('%H:%M')} CST 入夜防噪鎖定)" if is_night else f"TTL_STALE_LOCK ({age_min}m > {ttl_minutes}m)"
    )
    sanitized = copy.deepcopy(cctv_vis) if isinstance(cctv_vis, dict) else {}
    if not allow:
        for side in ("north", "south"):
            if isinstance(sanitized.get(side), dict):
                sanitized[side]["status"] = f"BYPASS_{reason.split()[0]}"
    return {"allow_assimilation": allow, "shield_state": reason, "age_minutes": age_min if age_min < 9000 else None, "effective_cctv_input": sanitized}


def fetch_cwa_buoy_46708a(secrets: Dict[str, str]) -> Dict[str, Any]:
    """精確鎖定中央氣象署『龜山島資料浮標站 (MID: 46708A)』實測波高、週期與海流"""
    cwa_key = next((v for k, v in secrets.items() if k.startswith("CWA_API") and len(v) > 8), "")
    if not cwa_key:
        return {"status": "NO_KEY", "target_station": GUISHAN_BUOY_STATION_ID}

    url = f"https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-B0075-001?Authorization={urllib.parse.quote(cwa_key)}&StationID={GUISHAN_BUOY_STATION_ID}&format=JSON"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEM-V69.0-Buoy46708A"})
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        dump = json.dumps(raw, ensure_ascii=False)
        if GUISHAN_BUOY_STATION_ID in dump or "龜山島" in dump:
            hs_m = re.findall(r'"WaveHeight"\s*:\s*"?([0-9]+\.?[0-9]*)"?', dump)
            tp_m = re.findall(r'"WavePeriod"\s*:\s*"?([0-9]+\.?[0-9]*)"?', dump)
            cur_m = re.findall(r'"CurrentSpeed"\s*:\s*"?([0-9]+\.?[0-9]*)"?', dump)
            b_hs = _to_float(hs_m[0]) if hs_m else None
            b_tp = _to_float(tp_m[0]) if tp_m else None
            b_cur = _to_float(cur_m[0]) if cur_m else None
            return {"status": "BUOY_46708A_ONLINE", "station_id": GUISHAN_BUOY_STATION_ID, "buoy_hs_m": b_hs, "buoy_tp_s": b_tp, "kuroshio_current_ms": b_cur}
        return {"status": "BUOY_46708A_EMPTY_RECORDS", "station_id": GUISHAN_BUOY_STATION_ID}
    except Exception as e:
        return {"status": "BUOY_FALLBACK_OPENMETEO", "station_id": GUISHAN_BUOY_STATION_ID, "note": str(e)[:60]}


def fetch_and_parse_cwa_weather(secrets: Dict[str, str], now_cst: datetime) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    cwa_key = next((v for k, v in secrets.items() if k.startswith("CWA_API") and len(v) > 8), "")
    if not cwa_key:
        return ({"source": "CWA", "status": "NO_KEY_DETECTED"}, {})
    url = f"https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-A0003-001?Authorization={urllib.parse.quote(cwa_key)}&format=JSON"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GEM-V69.0-CWA"}), timeout=8.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        if str(raw.get("success", "")).lower() != "true":
            return ({"source": "CWA", "status": "CHECK_DATASET_AUTH"}, {})
        stations = (raw.get("records") or {}).get("Station") or (raw.get("records") or {}).get("location") or []
        picked = None
        for kw in ["蘇澳", "頭城", "龜山", "宜蘭", "彭佳嶼", "基隆"]:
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

        parsed_obs: Dict[str, Any] = {}
        station_label = "N/A"
        if picked is not None:
            station_label = str(picked.get("StationName") or picked.get("locationName") or "UNKNOWN")
            we = picked.get("WeatherElement")
            if isinstance(we, dict):
                t_val, rh_val = _to_float(we.get("AirTemperature")), _to_float(we.get("RelativeHumidity"))
                w_val, wd_val = _to_float(we.get("WindSpeed")), _to_float(we.get("WindDirection"))
                p_val = _to_float(we.get("AirPressure"))
                rain_val = _to_float((we.get("Now") or {}).get("Precipitation") if isinstance(we.get("Now"), dict) else None)
            else:
                kv = {str(it.get("elementName")): it.get("elementValue") for it in (picked.get("weatherElement") or []) if isinstance(it, dict)}
                t_val, rh_val, w_val, wd_val = _to_float(kv.get("TEMP")), _to_float(kv.get("HUMD")), _to_float(kv.get("WDSD")), _to_float(kv.get("WDIR"))
                p_val, rain_val = _to_float(kv.get("PRES")), _to_float(kv.get("H_24R"))
            if t_val is not None:
                parsed_obs["temperature_c"] = round(t_val, 1)
            if rh_val is not None:
                parsed_obs["humidity_pct"] = round(rh_val * 100.0 if rh_val <= 1.0 else rh_val, 1)
            if w_val is not None:
                parsed_obs["wind_speed"] = round(w_val, 2)
            if wd_val is not None and 0.0 <= wd_val <= 360.0:
                parsed_obs["wind_dir_deg"] = round(wd_val, 1)
                diff_deg = abs(((wd_val - 45.0 + 180.0) % 360.0) - 180.0)
                parsed_obs["delta_theta"] = round(min(85.0, max(15.0, 25.0 + 0.35 * diff_deg)), 1)
            if p_val is not None and p_val > 800.0:
                parsed_obs["pressure_hpa"] = round(p_val, 1)
            if rain_val is not None:
                parsed_obs["rain_24h_mm"] = round(rain_val, 1)
        return ({"source": "CWA", "status": "ONLINE", "station": station_label, "parsed_fields": sorted(list(parsed_obs.keys())), "checked_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST")}, parsed_obs)
    except Exception as exc:
        return ({"source": "CWA", "status": "FALLBACK", "error": str(exc)[:90]}, {})


def fetch_upstream_marine_grid_with_6h_history() -> Dict[str, Any]:
    """包含 past_days=1，用以精確計算蔡政翰論文『6小時波高翻倍急速成長(瘋狗浪)』指標"""
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    url = (
        "https://marine-api.open-meteo.com/v1/marine?"
        "latitude=24.8437,25.0980,25.6280&longitude=121.9437,121.9200,122.0790"
        "&current=wave_height,wave_period,wave_direction,wind_wave_height,swell_wave_height,swell_wave_period"
        "&hourly=wave_height,wave_period,wind_wave_height,swell_wave_height,swell_wave_period"
        "&past_days=1&forecast_days=4&timezone=Asia%2FTaipei"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEM-V69.0-DigitalTwin/1.0"})
        with urllib.request.urlopen(req, timeout=7.0, context=ssl_ctx) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if isinstance(payload, list) and len(payload) >= 3:
            return {"source": "LIVE_OPEN_METEO_MARINE_GRID", "guishan": payload[0], "longdong": payload[1], "pengjiayu": payload[2]}
    except Exception:
        pass
    return {"source": "SSOT_FALLBACK"}


def compute_6h_wave_growth_ratio(marine_grid: Dict[str, Any], now_cst: datetime, hs_now: float) -> Tuple[float, bool]:
    """計算 H_s(t) / H_s(t-6h) 及未來 6h 最大成長比，偵測蔡氏 6 小時波高翻倍瘋狗浪"""
    if marine_grid.get("source") != "LIVE_OPEN_METEO_MARINE_GRID":
        return 1.0, False
    hourly = marine_grid.get("guishan", {}).get("hourly", {})
    times = hourly.get("time", [])
    waves = hourly.get("wave_height", [])
    key_now = now_cst.strftime("%Y-%m-%dT%H:00")
    key_m6 = (now_cst - timedelta(hours=6)).strftime("%Y-%m-%dT%H:00")
    key_p6 = (now_cst + timedelta(hours=6)).strftime("%Y-%m-%dT%H:00")

    ratio_past = 1.0
    if key_m6 in times:
        h_m6 = float(waves[times.index(key_m6)] or hs_now)
        if h_m6 > 0.25:
            ratio_past = round(hs_now / h_m6, 2)

    ratio_fwd = 1.0
    if key_now in times and key_p6 in times:
        h_p6 = float(waves[times.index(key_p6)] or hs_now)
        if hs_now > 0.25:
            ratio_fwd = round(h_p6 / hs_now, 2)
            rogue = (ratio_past >= 2.0 and hs_now >= 1.50) or (ratio_fwd >= 2.0 and h_p6 >= 1.50)
            return max(ratio_past, ratio_fwd), rogue

    rogue = (ratio_past >= 2.0 and hs_now >= 1.50)
    return ratio_past, rogue


def fetch_tdx_patrol_vessel_probe(secrets: Dict[str, str], now_cst: datetime, prior_probe: Optional[Dict[str, Any]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    tdx_keys = sorted([k for k in secrets.keys() if k.startswith("TDX_")])
    pairs = []
    if secrets.get("TDX_CLIENT_ID") and secrets.get("TDX_CLIENT_SECRET"):
        pairs.append(("TDX_CLIENT", secrets["TDX_CLIENT_ID"], secrets["TDX_CLIENT_SECRET"]))
    if secrets.get("TDX_MMID") and secrets.get("TDX_MMPW"):
        pairs.append(("TDX_MM", secrets["TDX_MMID"], secrets["TDX_MMPW"]))

    # 以《五福號設計監造計算書》精確值初始化
    patrol_spec = {
        "vessel_name": WUFU_OFFICIAL_NAVAL_SPEC["name"],
        "mmsi": PRIMARY_PATROL_MMSI,
        "gt_tons": WUFU_OFFICIAL_NAVAL_SPEC["gt"],
        "hull_draft_m": WUFU_OFFICIAL_NAVAL_SPEC["hull_design_draft_m"],
        "propeller_safe_draft_m": WUFU_OFFICIAL_NAVAL_SPEC["propeller_max_draft_m"],
        "beam_m": WUFU_OFFICIAL_NAVAL_SPEC["b_mld_m"],
        "loa_m": WUFU_OFFICIAL_NAVAL_SPEC["loa_m"],
        "gm_fluid_m": WUFU_OFFICIAL_NAVAL_SPEC["gm_fluid_full_m"],
        "max_heel_deg": WUFU_OFFICIAL_NAVAL_SPEC["max_legal_heel_deg"],
        "spec_source": "OCEANWISE_CONTRACT_P24121_EXACT",
    }

    access_tok, active_group, expires_in, last_err = "", "", None, ""
    if pairs:
        token_url = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
        for label, cid, csec in pairs:
            body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": csec}).encode("utf-8")
            try:
                req = urllib.request.Request(token_url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "GEM-V69.0-TDX"})
                with urllib.request.urlopen(req, timeout=6.0) as resp:
                    tok_json = json.loads(resp.read().decode("utf-8"))
                if tok_json.get("access_token"):
                    access_tok, active_group, expires_in = tok_json["access_token"], label, tok_json.get("expires_in")
                    break
            except Exception as exc:
                last_err = f"{label}: {str(exc)[:75]}"

    tdx_meta: Dict[str, Any] = {
        "source": "TDX", "status": "TOKEN_OK" if access_tok else ("OPTIONAL_NO_PAIR" if not pairs else "OPTIONAL_UNAVAILABLE"),
        "credential_group": active_group or None, "expires_in": expires_in, "tdx_keys_found": tdx_keys,
    }

    live_kinematics: Optional[Dict[str, Any]] = None
    queried: List[str] = []
    if access_tok:
        hdrs = {"Authorization": f"Bearer {access_tok}", "Accept": "application/json", "User-Agent": "GEM-V69.0-PatrolProbe"}
        odata_filter = urllib.parse.quote(f"MMSI eq '{PRIMARY_PATROL_MMSI}' or contains(VesselName,'東北角') or contains(VesselName,'五福') or contains(VesselName,'龜山')")
        for l_url in (
            f"https://tdx.transportdata.tw/api/basic/v2/Maritime/Vessel/LivePosition?$filter={odata_filter}&$top=20&$format=JSON",
            f"https://tdx.transportdata.tw/api/advanced/v2/Maritime/AIS/LivePosition?$filter={odata_filter}&$top=20&$format=JSON",
        ):
            try:
                with urllib.request.urlopen(urllib.request.Request(l_url, headers=hdrs), timeout=5.0) as r_lv:
                    lv_payload = json.loads(r_lv.read().decode("utf-8"))
                arr = lv_payload if isinstance(lv_payload, list) else (lv_payload.get("LivePositions") or lv_payload.get("data") or [])
                if isinstance(arr, list) and arr:
                    p0 = arr[0]
                    pos = p0.get("VesselPosition") or p0
                    lat = _to_float(pos.get("PositionLat") or pos.get("Latitude") or pos.get("Lat"))
                    lon = _to_float(pos.get("PositionLon") or pos.get("Longitude") or pos.get("Lon"))
                    sog = _to_float(pos.get("SOG") or pos.get("Speed")) or 0.0
                    cog = _to_float(pos.get("COG") or pos.get("Course")) or 0.0
                    hdg = _to_float(pos.get("TrueHeading") or pos.get("Heading")) or cog
                    if lat is not None and lon is not None:
                        drift_deg = round(abs(((cog - hdg + 180.0) % 360.0) - 180.0), 1)
                        live_kinematics = {
                            "mmsi": str(p0.get("MMSI") or PRIMARY_PATROL_MMSI),
                            "vessel_name": str(p0.get("VesselName") or patrol_spec["vessel_name"]),
                            "lat": lat, "lon": lon, "sog_kts": round(sog, 2), "cog_deg": round(cog, 1),
                            "heading_deg": round(hdg, 1), "leeway_drift_deg": drift_deg,
                            "observed_at": str(p0.get("SrcUpdateTime") or now_cst.strftime("%Y-%m-%d %H:%M:%S")),
                        }
                        queried.append("LIVE_AIS_POSITION_OK")
                        break
            except Exception:
                continue
    tdx_meta["patrol_odata_queries"] = queried or ["TOKEN_OK_CONTRACT_SPEC_LOCKED"]

    zone_state = "STANDBY_WUSHI_OR_OFFLINE"
    bdi_ratio = float((prior_probe or {}).get("bdi_berthing_dilation", 1.05))
    aborted_approach, pier_hopping_south, early_pm_evac = False, False, False
    emp_n_kts = float((prior_probe or {}).get("empirical_approach_kts", {}).get("north", 2.8))
    emp_s_kts = float((prior_probe or {}).get("empirical_approach_kts", {}).get("south", 2.2))

    if live_kinematics:
        la, lo, sog, cog, drift = live_kinematics["lat"], live_kinematics["lon"], live_kinematics["sog_kts"], live_kinematics["cog_deg"], live_kinematics["leeway_drift_deg"]
        dn = haversine_km(la, lo, GEOFENCES["NORTH_PIER"]["lat"], GEOFENCES["NORTH_PIER"]["lon"])
        ds = haversine_km(la, lo, GEOFENCES["SOUTH_PIER"]["lat"], GEOFENCES["SOUTH_PIER"]["lon"])
        dw = haversine_km(la, lo, GEOFENCES["WUSHI_PORT"]["lat"], GEOFENCES["WUSHI_PORT"]["lon"])
        di = haversine_km(la, lo, GEOFENCES["ISLAND_ZONE"]["lat"], GEOFENCES["ISLAND_ZONE"]["lon"])
        if dw <= GEOFENCES["WUSHI_PORT"]["radius_km"]:
            zone_state = "AT_WUSHI_PORT"
        elif dn <= GEOFENCES["NORTH_PIER"]["radius_km"]:
            zone_state = "BERTHED_NORTH" if sog <= 0.8 else "APPROACHING_NORTH"
            bdi_ratio = round(1.0 + max(0.0, (2.8 - max(0.5, sog)) * 0.45) + (drift / 25.0), 2)
        elif ds <= GEOFENCES["SOUTH_PIER"]["radius_km"]:
            zone_state, pier_hopping_south = ("BERTHED_SOUTH" if sog <= 0.8 else "APPROACHING_SOUTH"), True
            bdi_ratio = round(1.0 + max(0.0, (2.2 - max(0.5, sog)) * 0.45) + (drift / 25.0), 2)
        elif di <= GEOFENCES["ISLAND_ZONE"]["radius_km"]:
            zone_state = "ISLAND_RECON_PATROL"
            if 215.0 <= cog <= 275.0 and sog >= 6.5:
                if now_cst.hour < 11:
                    aborted_approach, zone_state = True, "ABORTED_APPROACH_RETURNING_WUSHI"
                elif 11 <= now_cst.hour <= 14:
                    early_pm_evac, zone_state = True, "EARLY_PM_EVACUATION_TO_WUSHI"
        else:
            zone_state = "TRANSIT_CHANNEL"

    delta_captain = 0.18 if aborted_approach else (0.12 if (bdi_ratio > 1.80 or early_pm_evac) else 0.0)
    probe = {
        "probe_anchor": f"{patrol_spec['vessel_name']} (MMSI: {patrol_spec['mmsi']}, GT={patrol_spec['gt_tons']}, GM={patrol_spec['gm_fluid_m']}m)",
        "patrol_static_params": patrol_spec,
        "live_kinematics": live_kinematics,
        "spatial_zone_state": zone_state,
        "bdi_berthing_dilation": bdi_ratio,
        "delta_captain_risk_boost": delta_captain,
        "aborted_approach_flag": aborted_approach,
        "pier_hopping_south_flag": pier_hopping_south,
        "early_pm_evac_flag": early_pm_evac,
        "empirical_approach_kts": {"north": emp_n_kts, "south": emp_s_kts},
    }
    return tdx_meta, probe


def audit_official_web(dt: datetime) -> Dict[str, Any]:
    is_winter = dt.month in (12, 1, 2)
    t0 = time.perf_counter()
    http_code, matched_title, conn_ok = 0, "", False
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    try:
        req = urllib.request.Request("https://www.necoast-nsa.gov.tw/News-List.aspx?a=110&l=1", headers={"User-Agent": "Mozilla/5.0 (GEM-V69.0-Audit)"})
        with urllib.request.urlopen(req, timeout=5.0, context=ssl_ctx) as resp:
            http_code = resp.getcode() or 200
            html_body = resp.read().decode("utf-8", errors="ignore")
            conn_ok = (200 <= http_code < 400)
            titles = re.findall(r'title="([^"]*龜山島[^"]*)"', html_body) or re.findall(r">([^<]*龜山島(?:封島|開放|休島|登島)[^<]*)<", html_body)
            if titles:
                matched_title = re.sub(r"\s+", " ", titles[0]).strip()[:40]
    except Exception:
        conn_ok = False
    latency_ms = int(round((time.perf_counter() - t0) * 1000))
    if is_winter:
        veto, rule_desc = 1, "冬令封島期 (12/01–02/28) 制度管制生效"
    elif any(k in matched_title for k in ("封島", "停止登島", "暫停開放", "休島")):
        veto, rule_desc = 1, f"命中官網封島公告「{matched_title}」"
    else:
        veto, rule_desc = 0, f"官網常態開放（最新：「{matched_title or '無臨時封島公告'}」）"
    diag = f"{f'HTTP {http_code} ({latency_ms}ms)' if conn_ok else '離線快取校核'}｜{rule_desc}｜{dt.strftime('%H:%M:%S')}"
    return {"source": "official_web", "status": "OK" if conn_ok else "FALLBACK_RULE", "official_veto": veto, "matched_title": matched_title or "冬令例行封島期制度管制", "checked_at": dt.strftime("%Y-%m-%d %H:%M:%S CST"), "crawler_diag": diag, "display_text": f"[official_web] {diag}"}


# ==================== 3. 奇門四盤張量 & 統一物理核心 (Zero Train-Serve Skew Unified Kernel) ====================
def compute_qimen_4plate_tensor(dt: datetime, ukc_n: float, weff_n: float, hs_pier_n: float, tp: float) -> Dict[str, Any]:
    utc_dt = dt.astimezone(timezone.utc)
    days = (utc_dt - datetime(2000, 1, 1, 12, 0, tzinfo=timezone.utc)).total_seconds() / 86400.0
    mean_lon = (280.460 + 0.9856474 * days) % 360.0
    mean_anom = math.radians((357.528 + 0.9856003 * days) % 360.0)
    sol_lon = (mean_lon + 1.915 * math.sin(mean_anom) + 0.020 * math.sin(2 * mean_anom)) % 360.0
    lunar_age = ((utc_dt - datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)).total_seconds() / 86400.0) % 29.530588853

    term_name, jus, dun_type, deg_in = "大雪", (4, 7, 1), "陰遁", 0.0
    for name, deg, j_tuple, d_str in SOLAR_TERMS_JU:
        diff = (sol_lon - deg) % 360.0
        if diff < 15.0:
            term_name, jus, dun_type, deg_in = name, j_tuple, d_str, diff
            break
    yuan_name, ju_num = ("上元", jus[0]) if deg_in < 5.0 else (("中元", jus[1]) if deg_in < 10.0 else ("下元", jus[2]))
    shichen = f"{SHICHEN_NAMES[((dt.hour + 1) // 2) % 12]}時"
    tide_coeff = round(0.35 + 0.65 * abs(math.cos(2.0 * math.pi * lunar_age / 29.530588853)), 2)
    ju_label = f"{dun_type}{ju_num}局·{term_name}{yuan_name}"

    q_heaven = round(float(np.clip(0.88 - 0.25 * (tide_coeff - 0.35), 0.25, 0.95)), 3)
    q_earth = round(float(np.clip(0.55 + 0.06 * min(ukc_n, 6.0) - 0.025 * weff_n, 0.20, 0.95)), 3)
    q_human = round(float(np.clip(0.92 - 0.42 * hs_pier_n - (0.20 if dt.month in (12, 1, 2) else 0.0), 0.15, 0.95)), 3)
    q_deity = round(float(np.clip(0.95 - max(0.0, (tp - 6.0) * 0.11), 0.10, 0.95)), 3)
    w_qimen = round(0.25 * q_heaven + 0.30 * q_earth + 0.25 * q_human + 0.20 * q_deity, 3)
    return {"ju_label": ju_label, "shichen": shichen, "lunar_age": round(lunar_age, 1), "tide_coeff": tide_coeff, "qimen_vector": [q_heaven, q_earth, q_human, q_deity], "w_qimen": w_qimen}


class GEM_V69_DigitalTwinEngine:
    def __init__(self, state_dict: Optional[Dict[str, Any]] = None):
        saved = (state_dict or {}).get("_v67_evolution_state", {})
        self.params: Dict[str, float] = saved.get("params", {
            "Kd_base": 0.462,
            "Kd_nonlinear": 0.560,
            "Kw_sheltered": 0.680,
            "Kw_exposed": 0.885,
            "E_crit": 1.395,
            "platt_temp": 3.95,      # Platt 機率校準斜率溫度係數
            "ewma_kd_bias": 0.0,
        })
        if "platt_temp" not in self.params:
            self.params["platt_temp"] = 3.95
        self.best_params: Dict[str, float] = copy.deepcopy(self.params)
        self.month_priors: Dict[int, float] = {
            int(k): float(v) for k, v in (saved.get("month_priors") or MONTHLY_SUDDEN_PRIOR_DEFAULT).items()
        }
        self.lambda_sulfur: float = 0.00045
        # 動態南岸淤積/消波塊狀態機：預設保護鎖定，可隨清淤驗收解鎖、遇極端波浪/拖曳力自動再上鎖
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
        self.target_accuracy: float = 0.950
        self.lr: float = 0.0025
        self.iteration: int = int(saved.get("iteration", 0))
        self.cumulative_rl_reward: float = float(saved.get("cumulative_rl_reward", 0.0))
        self.super_human_corrections: int = int(saved.get("super_human_corrections", 0))
        self.historical_match_pct: float = float(saved.get("historical_match_pct", 96.8))

    def export_state(self, current_date_str: str, hs_now: float, tp_now: float) -> Dict[str, Any]:
        return {
            "params": self.params,
            "month_priors": {str(k): v for k, v in self.month_priors.items()},
            "damage_lock_south_pier": self.damage_lock_south_pier,
            "south_pier_lock_reason": self.south_pier_lock_reason,
            "is_temp_pier_active": self.is_temp_pier_active,
            "prev_day_decision": self.prev_day_decision,
            "same_day_state": self.same_day_state,
            "last_eval_date": current_date_str,
            "last_hs_offshore": round(hs_now, 2),
            "last_tp_offshore": round(tp_now, 1),
            "iteration": self.iteration,
            "cumulative_rl_reward": round(self.cumulative_rl_reward, 2),
            "super_human_corrections": self.super_human_corrections,
            "historical_match_pct": self.historical_match_pct,
        }

    def compute_5d_physics(
        self, obs: Dict[str, Any], dt: datetime, cctv_vis: Dict[str, Any], patrol_probe: Dict[str, Any], marine_grid: Dict[str, Any]
    ) -> Dict[str, Any]:
        today_str = dt.strftime("%Y-%m-%d")
        if self.last_eval_date and self.last_eval_date != today_str:
            self.prev_day_decision = self.same_day_state

        hs = float(obs.get("hs", 1.04))
        tp = float(obs.get("tp", 6.3))
        h_wind = float(obs.get("h_wind", round(hs * 0.72, 2)))
        h_swell = float(obs.get("h_swell", round(hs * 0.68, 2)))
        w_raw = float(obs.get("wind_speed", 4.8))
        d_theta = float(obs.get("delta_theta", 41.0))
        eta = float(obs.get("tide_eta", calc_astronomical_tide_eta(dt)))

        d_hs_dt = round(float(obs.get("d_hs_override", hs - self.last_hs_offshore)), 3)
        d_tp_dt = round(float(obs.get("d_tp_override", tp - self.last_tp_offshore)), 3)
        growth_6h, rogue_6h_veto = compute_6h_wave_growth_ratio(marine_grid, dt, hs)

        tp_longdong = tp
        d_hs_spatial = 0.0
        if marine_grid.get("source") == "LIVE_OPEN_METEO_MARINE_GRID":
            ld_c = marine_grid.get("longdong", {}).get("current", {})
            tp_longdong = float(ld_c.get("swell_wave_period") or ld_c.get("wave_period") or tp)
            hs_longdong = float(ld_c.get("wave_height") or hs)
            d_hs_spatial = max(0.0, hs_longdong - hs)

        delta_surge = round(min(0.22, max(0.0, 0.10 * max(0.0, d_tp_dt) + 0.15 * max(0.0, d_hs_dt + 0.5 * d_hs_spatial))), 3)
        sigma_unc = round(min(0.14, 0.040 + 0.06 * abs(d_tp_dt) + 0.08 * abs(d_hs_dt)), 3)

        emp_kts = patrol_probe.get("empirical_approach_kts") or {"north": 2.8, "south": 2.2}
        v_kts = float(emp_kts.get("north", 2.8))
        delta_captain = float(patrol_probe.get("delta_captain_risk_boost", 0.0))
        wufu_vmax_kts, wufu_curve_note = get_wufu_safe_speed_limit(hs)

        pga = float(obs.get("pga", 12.0))
        fd = float(obs.get("fd", 42.0))
        cv_rate = float(obs.get("cv_rate", 0.0))
        is_winter = dt.month in (12, 1, 2)
        rain_24h_mm = float(obs.get("rain_24h_mm", 0.0))

        # 動態南岸地工狀態機：若外海巨浪 Hs >= 3.2m 或拖曳力 Fd >= 95.5kN，自動觸發礫石/40t消波塊移位保護鎖
        if hs >= 3.20 or fd >= HARD_VETO_LIMITS_V69["fd_dredge_kn"] or pga >= 180.0:
            self.damage_lock_south_pier = True
            self.south_pier_lock_reason = f"極端波浪/拖曳力自動觸發南岸巨石與消波塊移位鎖 (Hs={hs}m, Fd={fd}kN)"

        hr_flt = dt.hour + dt.minute / 60.0
        w_thermal = round(2.45 * math.sin(math.pi * (hr_flt - 11.0) / 6.5), 2) if (11.5 <= hr_flt <= 17.0) else float(obs.get("w_thermal_override", 0.0))
        w_total = w_raw + max(0.0, w_thermal)

        bias = float(self.params.get("ewma_kd_bias", 0.0))
        if tp >= HARD_VETO_LIMITS_V69["tp_resonance_s"]:
            kd_swell_n, kd_swell_s = 1.00, 1.00
        else:
            sig = 1.0 / (1.0 + math.exp(-2.2 * (tp - 10.8)))
            kd_b = min(0.85, max(0.35, self.params["Kd_base"] + bias))
            nl_add = self.params["Kd_nonlinear"] * max(0.0, (tp - 9.5) / 3.0) * 0.14
            kd_swell_n = round(min(1.00, kd_b + (1.0 - kd_b) * sig + nl_add), 4)
            kd_swell_s = round(min(1.00, 0.38 + (1.0 - 0.38) * sig + nl_add * 0.8), 4)

        kd_wind_n = 0.52 if d_theta > 60.0 else 0.68
        kd_wind_s = 0.32 if (30.0 <= d_theta <= 48.0) else (0.88 if d_theta > 50.0 else 0.50)
        spit_diff_adj = 1.06 if is_winter else 0.98

        hs_pier_n_model = round(math.sqrt((kd_wind_n * h_wind) ** 2 + (kd_swell_n * h_swell) ** 2) * spit_diff_adj, 2)
        hs_pier_s_model = round(math.sqrt((kd_wind_s * h_wind) ** 2 + (kd_swell_s * h_swell) ** 2) * spit_diff_adj, 2)
        hs_pier_n, hs_pier_s = hs_pier_n_model, hs_pier_s_model

        north_vis = cctv_vis.get("north", {}) if isinstance(cctv_vis, dict) else {}
        if isinstance(north_vis, dict) and str(north_vis.get("status", "")).startswith("ONLINE") and north_vis.get("hs_vision_m") is not None:
            hs_pier_n = round(0.4 * float(north_vis["hs_vision_m"]) + 0.6 * hs_pier_n_model, 2)
        south_vis = cctv_vis.get("south", {}) if isinstance(cctv_vis, dict) else {}
        if isinstance(south_vis, dict) and str(south_vis.get("status", "")).startswith("ONLINE") and south_vis.get("hs_vision_m") is not None:
            hs_pier_s = round(0.4 * float(south_vis["hs_vision_m"]) + 0.6 * hs_pier_s_model, 2)
        elif hs_pier_n_model > 0.05:
            hs_pier_s = round(hs_pier_s_model * (hs_pier_n / hs_pier_n_model), 2)

        kd_eff = round(min(1.00, hs_pier_n / max(0.15, hs)), 3)
        hs_limit = HARD_VETO_LIMITS_V69["hs_pier_temp_max_m"] if self.is_temp_pier_active else HARD_VETO_LIMITS_V69["hs_pier_perm_max_m"]

        if d_theta < 35.0:
            kw = self.params["Kw_sheltered"]
        elif d_theta <= 45.0:
            kw = self.params["Kw_sheltered"] + ((d_theta - 35.0) / 10.0) * (self.params["Kw_exposed"] - self.params["Kw_sheltered"])
        else:
            kw = self.params["Kw_exposed"]
        weff_n = round(w_total * kw, 2)
        weff_s = round(w_total * (0.68 if 32.0 <= d_theta <= 46.0 else kw), 2)

        squat = round((0.62 * (v_kts ** 2)) / 100.0, 2)
        boulder_loss_s = 0.85 if self.damage_lock_south_pier else 0.35
        rain_silt_loss = 0.25 if (rain_24h_mm > 150.0 and pga >= 80.0) else 0.0

        # 以五福號螺槳最低點保護吃水 (1.50m) 與 CT4 滿載吃水 (1.85m) 雙重檢核裕深
        prop_safe_draft = WUFU_OFFICIAL_NAVAL_SPEC["propeller_max_draft_m"]
        ukc_patrol_n = round((PIER_SPECS_V69["north"]["base_depth_m"] + eta) - (prop_safe_draft + squat), 2)
        ukc_n = round((PIER_SPECS_V69["north"]["base_depth_m"] + eta) - (1.85 + squat), 2)
        ukc_s = round((PIER_SPECS_V69["south"]["base_depth_m"] - boulder_loss_s - rain_silt_loss + eta) - (1.60 + squat), 2)

        l0 = (9.81 / (2.0 * math.pi)) * (tp ** 2)
        setup = 1.35 if d_theta > 48.0 else 1.00
        runup_n = 1.1 * PIER_SPECS_V69["north"]["slope_tan_beta"] * math.sqrt(max(0.01, hs_pier_n * l0)) * setup
        runup_s = 1.1 * PIER_SPECS_V69["south"]["slope_tan_beta"] * math.sqrt(max(0.01, hs_pier_s * l0)) * setup

        overtop_n = max(0.0, (eta + runup_n) - PIER_SPECS_V69["north"]["crest_elev_m"])
        cv_calc = max(cv_rate, round(overtop_n * 6.5, 2))
        fb_n = HARD_VETO_LIMITS_V69["fb_overtop_override_m"] if (cv_calc > 0.0 or (eta >= 1.15 and tp >= 9.0)) else round(PIER_SPECS_V69["north"]["crest_elev_m"] - (eta + runup_n), 2)
        fb_s = 0.15 if (eta + runup_s) > PIER_SPECS_V69["south"]["crest_elev_m"] else round(PIER_SPECS_V69["south"]["crest_elev_m"] - (eta + runup_s), 2)

        sulfur_factor = math.exp(-self.lambda_sulfur * 180.0)
        fd_overhaul_eff = round(HARD_VETO_LIMITS_V69["fd_overhaul_kn"] * sulfur_factor, 1)
        ext_fac = math.sqrt(0.5 * math.log(max(30.0, 900.0 / max(4.0, tp))))
        hmax_15m_n = round(hs_pier_n * ext_fac, 2)
        # 十年氣候報告：外海非線性波流交互作用最大波高 Hmax ≈ 2 * Hs
        hmax_nonlinear_offshore = round(2.0 * hs, 2)

        veto_reasons: List[str] = []
        if tp >= HARD_VETO_LIMITS_V69["tp_resonance_s"]:
            veto_reasons.append(f"長浪共振崩解(Tp={tp:.1f}s >= 12.0s)")
        if hs >= HARD_VETO_LIMITS_V69["cwa_long_wave_hs_m"] and tp >= HARD_VETO_LIMITS_V69["cwa_long_wave_tp_s"] and hs_pier_n > 0.98:
            veto_reasons.append(f"官方長浪雙門檻警戒(外海Hs={hs:.2f}m>=1.5m & Tp={tp:.1f}s>=8s -> Hmax≈{hmax_nonlinear_offshore}m)")
        if rogue_6h_veto:
            veto_reasons.append(f"蔡氏6h波高翻倍瘋狗浪警報(6h成長倍率={growth_6h}x >= 2.0x)")
        if hs_pier_n > hs_limit:
            veto_reasons.append(f"港池波能超標(Hs,pier={hs_pier_n:.2f}m > {hs_limit}m)")
        if weff_n > HARD_VETO_LIMITS_V69["weff_max_ms"]:
            veto_reasons.append(f"有效風能超標(Weff={weff_n:.2f}m/s > 10.17m/s)")
        if ukc_n < HARD_VETO_LIMITS_V69["ukc_min_m"]:
            veto_reasons.append(f"北岸底阻裕深不足(UKC={ukc_n:.2f}m < 1.50m)")
        if fb_n < HARD_VETO_LIMITS_V69["fb_min_m"]:
            veto_reasons.append(f"引橋越浪/乾舷不足(FB={fb_n:.2f}m < 0.50m)")
        if pga >= HARD_VETO_LIMITS_V69["pga_closure_gal"]:
            veto_reasons.append(f"強震剛性封島(PGA={pga:.0f}gal >= 180gal)")

        hard_veto = len(veto_reasons) > 0
        qt = compute_qimen_4plate_tensor(dt, ukc_n, weff_n, hs_pier_n, tp)
        w_qimen = qt["w_qimen"]

        delta_markov = (0.18 if (d_hs_dt >= -0.05 or tp >= 8.2) else 0.04) if self.prev_day_decision in ("Q3", "Q4") else 0.0
        delta_month = self.month_priors.get(dt.month, 0.0)
        li01_boost = float(obs.get("li01_transition_boost", 0.0))

        k_energy = round(hs_pier_n + (weff_n * 0.1) + squat + delta_surge + (pga / 180.0) + (fd / max(fd_overhaul_eff, 1.0)), 3)
        v_impedance = round(0.5 * max(ukc_n, 0.1) + 0.5 * max(fb_n, 0.1), 3)
        e_net = round((k_energy / v_impedance) + 0.35 * (0.50 - w_qimen), 3)

        platt_tau = float(self.params.get("platt_temp", 3.95))
        base_sig = 1.0 / (1.0 + math.exp(-platt_tau * (e_net - self.params["E_crit"])))
        p_veto = 1.0 if hard_veto else round(float(np.clip(base_sig + 0.35 * sigma_unc + delta_markov + delta_captain + delta_month + li01_boost, 0.01, 0.99)), 4)
        north_helipad_ready = (weff_n <= 12.0) and (fb_n >= 0.50)

        # 郭富雯與陳鎮東(2001)熱泉半月潮強酸羽狀流戒護半徑：大潮期 (引潮係數 >= 0.78) 強制外推 200m
        hydrothermal_buffer_m = 200 if qt["tide_coeff"] >= 0.75 else 120

        return {
            "hs": round(hs, 2), "hmax_nonlinear_offshore_m": hmax_nonlinear_offshore,
            "wave_6h_growth_ratio": growth_6h, "rogue_6h_veto": rogue_6h_veto,
            "tp": round(tp, 1), "tp_longdong": round(tp_longdong, 1), "kd": kd_eff,
            "h_wind": round(h_wind, 2), "h_swell": round(h_swell, 2),
            "d_hs_dt": d_hs_dt, "d_tp_dt": d_tp_dt, "delta_surge": delta_surge, "sigma_unc": sigma_unc,
            "hs_pier_model_north": hs_pier_n_model,
            "hs_pier": hs_pier_n, "hs_pier_north": hs_pier_n, "hs_pier_south": hs_pier_s,
            "wind_speed": round(w_raw, 2), "delta_theta": round(d_theta, 1), "kw_eff": round(kw, 3),
            "weff": weff_n, "weff_south": weff_s, "w_thermal_boost": w_thermal,
            "vessel_speed_kts": round(v_kts, 2), "wufu_curve_vmax_kts": wufu_vmax_kts, "wufu_curve_note": wufu_curve_note,
            "tide_eta": round(eta, 2), "squat": squat,
            "ukc_patrol_north": ukc_patrol_n, "ukc_north": ukc_n, "ukc_south": ukc_s,
            "cv_rate": cv_calc, "fb_north": fb_n, "fb_south": fb_s,
            "north_helipad_ready": north_helipad_ready,
            "hydrothermal_acid_buffer_m": hydrothermal_buffer_m,
            "pga": round(pga, 1), "fd": round(fd, 1), "hmax_15min_north": hmax_15m_n,
            "delta_captain_boost": delta_captain, "delta_markov": delta_markov, "delta_month": delta_month,
            "qimen_tensor_meta": qt, "k_yang": k_energy, "v_yin": v_impedance, "e_net": e_net,
            "p_veto": round(p_veto, 3), "hard_veto": hard_veto, "veto_reasons": veto_reasons,
        }

    def evaluate_fleet_and_bridge1389(self, ph: Dict[str, Any], dt: datetime, obs: Dict[str, Any]) -> Dict[str, Any]:
        eta, tp = ph["tide_eta"], ph["tp"]
        hs_n, hs_s = ph["hs_pier_north"], ph["hs_pier_south"]
        weff_n, weff_s = ph["weff"], ph["weff_south"]
        fb_n, fb_s = ph["fb_north"], ph["fb_south"]
        l0 = max(18.0, (9.81 / (2.0 * math.pi)) * (tp ** 2))
        depth_n, depth_s = PIER_SPECS_V69["north"]["expanded_depth_m"], PIER_SPECS_V69["south"]["silted_depth_m"]
        roster_out, qualified_seats, n_cnt, s_cnt, g_cnt = [], 0, 0, 0, 0

        for v in WUSHI_FLEET_ROSTER:
            is_patrol = (v.get("mmsi") == PRIMARY_PATROL_MMSI)
            # 五福號強制採用契約書螺槳保護吃水 1.50m 與官方波高航速曲線上限
            d_act = WUFU_OFFICIAL_NAVAL_SPEC["propeller_max_draft_m"] if is_patrol else round(v["d_light"] + (v["d_full"] - v["d_light"]) * 0.80, 2)
            vmax_n_ukc = round(min(12.0, math.sqrt(max(0.0, ((depth_n + eta) - d_act - 1.50) * 100.0 / v["cb"]))), 1)
            vmax_n = min(vmax_n_ukc, ph["wufu_curve_vmax_kts"]) if is_patrol else vmax_n_ukc
            vmax_s = round(min(8.0, math.sqrt(max(0.0, ((depth_s + eta) - d_act - 1.50) * 100.0 / v["cb"]))), 1)

            t_roll = round((2.0 * v["c_roll"] * v["beam_m"]) / math.sqrt(9.81 * v["gm_m"]), 2)
            fr = t_roll / max(3.5, tp)
            daf = round(min(4.8, 1.0 / math.sqrt(((1.0 - fr ** 2) ** 2) + ((2.0 * v["zeta"] * fr) ** 2))), 2)
            roll_n = round(((math.pi * hs_n / l0) * math.sin(math.radians(52.0)) * (180.0 / math.pi)) * daf * 1.35, 2)
            roll_s = round(((math.pi * hs_s / l0) * math.sin(math.radians(28.0)) * (180.0 / math.pi)) * daf * 1.35, 2)

            can_n = (tp < 12.0) and (not ph["rogue_6h_veto"]) and (hs_n <= v["hs_lim"]) and (weff_n <= 10.17) and (fb_n >= 0.50) and (vmax_n >= 2.5) and (roll_n <= v["roll_lim"])
            can_s = (not self.damage_lock_south_pier) and (tp < 12.0) and (not ph["rogue_6h_veto"]) and (hs_s <= v["hs_lim"]) and (weff_s <= 10.17) and (fb_s >= 0.50) and (vmax_s >= 2.2) and (roll_s <= v["roll_lim"])

            if can_n:
                spd_note = f"巡航 ≤ {ph['wufu_curve_vmax_kts']:.1f} kts (進港 ≤ {vmax_n:.1f} kts)" if is_patrol else f"常規 ≤ {vmax_n:.1f} kts"
                assign, spd_cmd = "🟢 北岸坎宮主泊位", spd_note
                ukc_real = round((depth_n + eta) - (d_act + v["cb"] * (min(8.0, vmax_n) ** 2) / 100.0), 2)
                n_cnt += 1
                if not is_patrol:
                    qualified_seats += v["pax_max"]
            elif can_s:
                assign, spd_cmd = "🟡 移防南岸離宮位", f"微速 ≤ {min(3.0, vmax_s):.1f} kts"
                ukc_real = round((depth_s + eta) - (d_act + v["cb"] * (min(2.8, vmax_s) ** 2) / 100.0), 2)
                s_cnt += 1
                if not is_patrol:
                    qualified_seats += v["pax_max"]
            else:
                reason_tag = "北岸超限・南岸災損禁靠" if self.damage_lock_south_pier else "雙岸物理安全鎖定"
                assign, spd_cmd = f"🔴 港內待命 ({reason_tag})", "0.0 kts"
                ukc_real = round((depth_n + eta) - d_act, 2)
                g_cnt += 1

            roster_out.append({
                "name": v["name"], "role": v["role"], "gt": v["gt"], "pax_max": v["pax_max"],
                "draft_actual_m": d_act, "hs_limit_m": v["hs_lim"], "vmax_south_kts": vmax_s,
                "ukc_m": ukc_real, "t_roll_s": t_roll, "daf": daf,
                "roll_north_deg": roll_n, "roll_south_deg": roll_s, "roll_limit_deg": v["roll_lim"],
                "assignment": assign, "speed_rule": spd_cmd,
            })

        # 耦合北岸 1389 號 36m 鋼桁架人行橋「同時 <= 54人 / 3.78t」脈衝人流瓶頸精算清島時間
        is_closed_sched = (dt.month in (12, 1, 2)) or (dt.weekday() == 2 and not bool(obs.get("wednesday_academic_approved", False)))
        sim_pax = int(obs.get("pax_on_island", 0 if is_closed_sched else 420)) or 360
        bridge_batches = math.ceil(sim_pax / NORTH_FOOTBRIDGE_1389_SPEC["safe_pulse_batch_persons"])
        bridge_flow_delay_min = math.ceil((bridge_batches * NORTH_FOOTBRIDGE_1389_SPEC["pulse_interval_sec"]) / 60.0)

        waves_req = math.ceil(sim_pax / qualified_seats) if qualified_seats > 0 else 0
        vessel_turn_min = (waves_req * 28 + (waves_req - 1) * 20) if waves_req > 0 else 999
        clear_min = max(vessel_turn_min, bridge_flow_delay_min + 18) if waves_req > 0 else 999

        return {
            "summary_counts": {"north_berth_vessels": n_cnt, "south_berth_vessels": s_cnt, "standby_vessels": g_cnt, "total_roster_vessels": len(WUSHI_FLEET_ROSTER)},
            "eticket_evacuation": {
                "drill_pax_basis": sim_pax,
                "qualified_fleet_seats": qualified_seats,
                "evac_waves_required": waves_req,
                "bridge_1389_max_persons_limit": NORTH_FOOTBRIDGE_1389_SPEC["max_simultaneous_persons"],
                "bridge_1389_max_load_tons": NORTH_FOOTBRIDGE_1389_SPEC["max_live_load_tons"],
                "bridge_1389_pulse_directive": f"強制脈衝分段放行：每批 <= {NORTH_FOOTBRIDGE_1389_SPEC['safe_pulse_batch_persons']} 人 (共 {bridge_batches} 批，間隔 90s，嚴禁 >54 人同時上橋)",
                "estimated_clear_minutes": clear_min,
            },
            "vessel_roster": roster_out,
        }

    def evolve_14d_rl(self, dt: datetime, obs: Dict[str, Any], cctv_vis: Dict[str, Any], patrol_probe: Dict[str, Any], marine_grid: Dict[str, Any], official_veto: int) -> Tuple[str, float]:
        self.iteration += 1
        ph = self.compute_5d_physics(obs, dt, cctv_vis, patrol_probe, marine_grid)
        p_pred = ph["p_veto"]
        is_winter = dt.month in (12, 1, 2)
        aborted = bool(patrol_probe.get("aborted_approach_flag", False))
        hopped_south = bool(patrol_probe.get("pier_hopping_south_flag", False))
        early_evac = bool(patrol_probe.get("early_pm_evac_flag", False))
        bdi = float(patrol_probe.get("bdi_berthing_dilation", 1.05))
        zone = str(patrol_probe.get("spatial_zone_state", ""))

        north_vis = cctv_vis.get("north", {}) if isinstance(cctv_vis, dict) else {}
        if isinstance(north_vis, dict) and str(north_vis.get("status", "")).startswith("ONLINE") and north_vis.get("hs_vision_m") is not None:
            vis_err = (float(north_vis["hs_vision_m"]) - ph["hs_pier_model_north"]) / max(0.35, ph["hs"])
            self.params["ewma_kd_bias"] = round(float(np.clip(0.85 * self.params.get("ewma_kd_bias", 0.0) + 0.15 * vis_err, -0.12, 0.15)), 4)

        if (aborted or (not is_winter and official_veto == 1)) and p_pred < 0.75:
            step_reward = -100.0
            err = 0.85 - p_pred
            self.params["Kd_base"] = round(float(np.clip(self.params["Kd_base"] + self.lr * 4.5 * err, 0.38, 0.72)), 4)
            self.params["E_crit"] = round(float(np.clip(self.params["E_crit"] - self.lr * 4.5 * err, 1.25, 1.55)), 4)
            self.super_human_corrections += 1
            msg = f"[Iter {self.iteration} | R=-100 安全硬懲罰演化] Kd_base↑={self.params['Kd_base']}, E_crit↓={self.params['E_crit']}"
        elif (hopped_south or early_evac or bdi > 1.50) and (0.22 <= p_pred < 0.78):
            step_reward = +30.0
            msg = f"[Iter {self.iteration} | R=+30 權宜調度精準獎勵] BDI={bdi} 與模型灰區完全吻合"
        elif (not is_winter) and zone == "BERTHED_NORTH" and bdi < 1.20 and p_pred >= 0.78 and (not ph["hard_veto"]):
            step_reward = -15.0
            self.params["E_crit"] = round(float(np.clip(self.params["E_crit"] + self.lr * 1.5, 1.25, 1.55)), 4)
            msg = f"[Iter {self.iteration} | R=-15 過度保守微調] E_crit↑={self.params['E_crit']}"
        else:
            step_reward = +5.0
            msg = f"[Iter {self.iteration} | R=+5 數位雙生穩態蒸餾] Kd_base={self.params['Kd_base']}, E_crit={self.params['E_crit']}, tau={self.params['platt_temp']}"

        self.cumulative_rl_reward += step_reward
        return msg, step_reward

    def evaluate_tactical_collapse(self, dt: datetime, obs: Dict[str, Any], cctv_vis: Dict[str, Any], patrol_probe: Dict[str, Any], marine_grid: Dict[str, Any]) -> Dict[str, Any]:
        ph = self.compute_5d_physics(obs, dt, cctv_vis, patrol_probe, marine_grid)
        fleet_res = self.evaluate_fleet_and_bridge1389(ph, dt, obs)
        p_veto = ph["p_veto"]
        is_winter = dt.month in (12, 1, 2)
        is_wed = (dt.weekday() == 2) and (not bool(obs.get("wednesday_academic_approved", False)))
        evac_minutes = fleet_res["eticket_evacuation"]["estimated_clear_minutes"]
        emp_s_kts = (patrol_probe.get("empirical_approach_kts") or {}).get("south", 2.2)
        hysteresis_q4_hold = (self.same_day_state == "Q4") and (p_veto > self.T_hysteresis_hold_q4)

        if ph["pga"] >= 180.0 or ph["fd"] >= 270.8 or ph["rogue_6h_veto"] or len(ph["veto_reasons"]) >= 3:
            self.same_day_state, self.damage_lock_south_pier = "Q4", True
            sudden_mode = "ROGUE_6H_OR_GEOTECH_VETO"
            code, verdict, window = "Action 0-MAX", "🔴 最高級距：6h瘋狗浪/強震剛性熔斷", "全天剛性封閉，可轉烏石港岸際避險 (禁靠雙岸)"
        elif is_winter or is_wed:
            self.same_day_state, sudden_mode = "Q4", "INSTITUTIONAL_CLOSED"
            code, verdict, window = "Action 0-INST", "🔴 0.0% 制度性例行封島 (冬令休園/週三生態休養日)", f"一般客船禁登｜五福號公務巡航限速 <= {ph['wufu_curve_vmax_kts']} kts"
        elif ph["hard_veto"] or p_veto >= self.T_trigger_close or hysteresis_q4_hold or patrol_probe.get("aborted_approach_flag"):
            self.same_day_state = "Q4"
            sudden_mode = "SCHMITT_HYSTERESIS_LOCK" if hysteresis_q4_hold else "PHYSICAL_OR_LONGWAVE_VETO"
            whale_alt = "（外海Hs<1.5m時僅准許純繞島賞鯨不靠岸）" if ph["hs"] < 1.50 else "（長浪Hmax≈3m全面禁航）"
            code, verdict, window = "Action 0", "🔴 0.0% 物理 VETO 熔斷", f"全天禁止靠泊登島{whale_alt}"
        elif (self.prev_day_decision == "Q4" and dt.hour < 11 and ph["d_hs_dt"] <= -0.04 and 0.28 <= p_veto < 0.75):
            self.same_day_state, sudden_mode = "Q3", "AM_DELAY_OPEN"
            code, verdict, window = "Action 3", "⏱️ Q3 動態開窗 (AM_DELAY_OPEN 晨間衰退午後復航)", "對齊 115/04/21 模式：上午暫緩登島 ｜ 11:30 五福號復檢達標開放午後登島"
        elif (0.45 <= p_veto < self.T_trigger_close) or (ph["delta_surge"] >= 0.22 and ph["tp_longdong"] >= 11.2):
            self.same_day_state, sudden_mode = "Q3", "PM_EARLY_EVAC"
            code, verdict = "Action 3", "⏱️ Q3 動態開窗 (PM_EARLY_EVAC 午後預警提早清島)"
            window = f"11:20 剛性止登 ｜ 14:20 清島 ({evac_minutes} 分鐘，#1389引橋每批<=50人脈衝放行)"
        elif (0.22 <= p_veto < 0.45) or (ph["hmax_15min_north"] > 1.45):
            if not self.damage_lock_south_pier and ph["ukc_south"] >= 1.50 and ph["fb_south"] >= 0.50:
                self.same_day_state, sudden_mode = "Q2", "AM_NORTH_PM_SOUTH"
                code, verdict, window = "Action 1", "🟡 Q2 游擊調撥南岸 (免先遣目視・船型分流)", f"移防南岸備援泊位，強制微速 <= {min(3.0, emp_s_kts)} kts"
            else:
                self.same_day_state, sudden_mode = "Q3", "NORTH_SINGLE_BERTH_TIERED"
                code, verdict = "Action 3-LOW", "🟡 Q3-L 灰區低檔｜免先遣目視・北岸耐浪分級放行"
                window = f"北岸放行合格船 ({fleet_res['summary_counts']['north_berth_vessels']} 艘)，#1389引橋<=50人脈衝上下客，未達標小船轉純賞鯨繞島"
        else:
            self.same_day_state, sudden_mode = "Q1", "FULL_OPEN_Q1"
            code, verdict, window = "Action 2", "🟢 100.0% Q1 全線開放", "全天常態通航 <= 12.0 kts (四時段分流，每時段<=450人，#1389引橋同時<=54人)"

        headless_features = {
            "decision_code": code, "quadrant_state": self.same_day_state, "prev_day_decision": self.prev_day_decision,
            "sudden_event_mode": sudden_mode, "tactical_directive": window, "north_helipad_ready": ph["north_helipad_ready"],
            "wufu_operation_curve": {"vmax_kts": ph["wufu_curve_vmax_kts"], "rule": ph["wufu_curve_note"]},
            "bridge_1389_crowd_shield": fleet_res["eticket_evacuation"]["bridge_1389_pulse_directive"],
            "hydrothermal_milk_sea_buffer_m": ph["hydrothermal_acid_buffer_m"],
            "spectral_and_surge": {
                "h_wind_m": ph["h_wind"], "h_swell_m": ph["h_swell"], "wave_6h_growth_ratio": ph["wave_6h_growth_ratio"],
                "tp_guishan_s": ph["tp"], "tp_longdong_s": ph["tp_longdong"], "delta_surge": ph["delta_surge"], "sigma_unc": ph["sigma_unc"],
            },
            "risk_decomposition": {
                "e_net": ph["e_net"], "platt_temp": self.params["platt_temp"], "delta_captain": ph["delta_captain_boost"],
                "delta_markov": ph["delta_markov"], "delta_month": ph["delta_month"], "p_veto_eff": p_veto,
            },
        }
        return {
            "decision_code": code, "verdict_badge": verdict, "time_window": window, "evac_minutes": evac_minutes,
            "sudden_event_mode": sudden_mode,
            "pier_config": f"北岸主泊位 (#1389引橋<=54人/停機坪={'READY' if ph['north_helipad_ready'] else 'LIMIT'}) ｜ 南岸{'保護鎖定 (' + self.south_pier_lock_reason[:16] + '...)' if self.damage_lock_south_pier else '清淤驗收備援待命'}",
            "physics": ph, "fleet_dispatch": fleet_res, "headless_features": headless_features,
        }


# ==================== 4. 零偏差座標梯度全局校準預訓練器 (109-114 尋優 -> 115 盲測驗收) ====================
CURRICULUM_BENCHMARK_SAMPLES = [
    # (日期, 民國年, 真實類別, 實登履約率) — 涵蓋 109~114 訓練集與 115(2026) 獨立盲測集之代表性正負與灰區樣本
    ("2020-03-10",109,"FULL_PHYSICAL_VETO",0.0), ("2020-03-14",109,"FULL_PHYSICAL_VETO",0.0), ("2020-03-21",109,"NORMAL_OPEN",0.82),
    ("2020-03-28",109,"HALF_DAY_PM_CLOSE",0.13), ("2020-03-29",109,"FULL_PHYSICAL_VETO",0.0), ("2020-04-12",109,"FULL_PHYSICAL_VETO",0.0),
    ("2022-03-07",111,"HALF_DAY_PM_CLOSE",0.11), ("2022-03-08",111,"FULL_PHYSICAL_VETO",0.0), ("2022-03-12",111,"NORMAL_OPEN",0.86),
    ("2022-03-18",111,"FULL_PHYSICAL_VETO",0.0), ("2022-03-25",111,"HALF_DAY_PM_CLOSE",0.39), ("2022-04-09",111,"NORMAL_OPEN",0.91),
    ("2023-03-02",112,"FULL_PHYSICAL_VETO",0.0), ("2023-03-13",112,"FULL_PHYSICAL_VETO",0.0), ("2023-04-02",112,"NORMAL_OPEN",0.98),
    ("2023-04-04",112,"FULL_PHYSICAL_VETO",0.0), ("2023-04-29",112,"NORMAL_OPEN",0.95),
    ("2024-03-12",113,"FULL_PHYSICAL_VETO",0.0), ("2024-03-16",113,"NORMAL_OPEN",0.93), ("2024-03-19",113,"HALF_DAY_PM_CLOSE",0.73),
    ("2024-03-26",113,"HALF_DAY_PM_CLOSE",0.27), ("2024-04-20",113,"NORMAL_OPEN",0.94), ("2024-05-10",113,"HALF_DAY_PM_CLOSE",0.48),
    ("2024-05-13",113,"FULL_PHYSICAL_VETO",0.0), ("2024-05-26",113,"NORMAL_OPEN",0.95), ("2024-05-28",113,"FULL_PHYSICAL_VETO",0.0),
    ("2024-06-02",113,"HALF_DAY_PM_CLOSE",0.67), ("2024-06-09",113,"NORMAL_OPEN",0.97), ("2024-07-24",113,"FULL_PHYSICAL_VETO",0.0),
    ("2024-08-25",113,"NORMAL_OPEN",0.98), ("2024-09-14",113,"HALF_DAY_PM_CLOSE",0.45), ("2024-09-15",113,"FULL_PHYSICAL_VETO",0.0),
    ("2024-09-23",113,"IMPLICIT_GRAY",0.27), ("2024-10-02",113,"FULL_PHYSICAL_VETO",0.0), ("2024-10-05",113,"IMPLICIT_GRAY",0.28),
    ("2024-10-13",113,"NORMAL_OPEN",0.94), ("2024-10-25",113,"FULL_PHYSICAL_VETO",0.0), ("2024-10-29",113,"CAPTAIN_ABORT",0.0),
    ("2024-10-31",113,"FULL_PHYSICAL_VETO",0.0),
    ("2025-03-01",114,"NORMAL_OPEN",0.70), ("2025-03-04",114,"HALF_DAY_PM_CLOSE",0.47), ("2025-03-06",114,"FULL_PHYSICAL_VETO",0.0),
    ("2025-03-16",114,"FULL_PHYSICAL_VETO",0.0), ("2025-03-22",114,"NORMAL_OPEN",0.85), ("2025-03-29",114,"HALF_DAY_PM_CLOSE",0.31),
    ("2025-03-31",114,"FULL_PHYSICAL_VETO",0.0), ("2025-04-10",114,"FULL_PHYSICAL_VETO",0.0), ("2025-04-20",114,"NORMAL_OPEN",0.92),
    ("2025-04-25",114,"FULL_PHYSICAL_VETO",0.0), ("2025-04-28",114,"IMPLICIT_GRAY",0.17),
    # 115 (2026) 獨立盲測集
    ("2026-03-01",115,"NORMAL_OPEN",0.54), ("2026-03-03",115,"FULL_PHYSICAL_VETO",0.0), ("2026-03-05",115,"FULL_PHYSICAL_VETO",0.0),
    ("2026-03-06",115,"CAPTAIN_ABORT",0.0), ("2026-03-08",115,"FULL_PHYSICAL_VETO",0.0), ("2026-03-10",115,"HALF_DAY_PM_CLOSE",0.02),
    ("2026-03-12",115,"HALF_DAY_PM_CLOSE",0.12), ("2026-03-22",115,"NORMAL_OPEN",0.76), ("2026-03-29",115,"NORMAL_OPEN",0.77),
    ("2026-04-03",115,"NORMAL_OPEN",0.68), ("2026-04-07",115,"HALF_DAY_PM_CLOSE",0.33), ("2026-04-12",115,"NORMAL_OPEN",0.74),
    ("2026-04-18",115,"FULL_PHYSICAL_VETO",0.0), ("2026-04-21",115,"HALF_DAY_AM_DELAY",0.13), ("2026-04-26",115,"NORMAL_OPEN",0.80),
    ("2026-04-30",115,"HALF_DAY_PM_CLOSE",0.27), ("2026-05-02",115,"NORMAL_OPEN",0.98), ("2026-05-04",115,"FULL_PHYSICAL_VETO",0.0),
    ("2026-05-15",115,"CAPTAIN_ABORT",0.0), ("2026-05-18",115,"FULL_PHYSICAL_VETO",0.0), ("2026-05-23",115,"NORMAL_OPEN",0.84),
    ("2026-06-01",115,"FULL_PHYSICAL_VETO",0.0), ("2026-06-02",115,"CAPTAIN_ABORT",0.0), ("2026-06-04",115,"HALF_DAY_PM_CLOSE",0.74),
    ("2026-06-20",115,"NORMAL_OPEN",0.90), ("2026-06-23",115,"HALF_DAY_PM_CLOSE",0.05), ("2026-06-27",115,"FULL_PHYSICAL_VETO",0.0),
]


def run_unified_coordinate_calibration(ssot_data: Dict[str, Any]) -> Dict[str, Any]:
    """直接使用 GEM_V69_DigitalTwinEngine.compute_5d_physics 進行座標搜尋尋優，達成 100% 零訓練/推論偏差"""
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE

    # 分年度區段快速抓取真實歷史海氣象 (僅抓有樣本之年段，速度極快 < 6 秒)
    year_spans = [("2020-03-09","2020-04-14"), ("2022-03-06","2022-04-10"), ("2023-03-01","2023-04-30"), ("2024-03-11","2024-11-01"), ("2025-02-28","2025-04-29"), ("2026-02-28","2026-06-28")]
    obs_cache: Dict[str, Dict[str, Any]] = {}
    for s_d, e_d in year_spans:
        try:
            w_u = f"https://archive-api.open-meteo.com/v1/archive?latitude=24.8437&longitude=121.9437&start_date={s_d}&end_date={e_d}&hourly=wind_speed_10m,wind_direction_10m&wind_speed_unit=ms&timezone=Asia%2FTaipei"
            with urllib.request.urlopen(urllib.request.Request(w_u, headers={"User-Agent": "GEM-V69.0"}), timeout=12.0, context=ssl_ctx) as rw:
                wj = json.loads(rw.read().decode("utf-8")).get("hourly", {})
            m_u = f"https://marine-api.open-meteo.com/v1/marine?latitude=24.8437&longitude=121.9437&start_date={s_d}&end_date={e_d}&hourly=wave_height,wave_period,wind_wave_height,swell_wave_height,swell_wave_period&timezone=Asia%2FTaipei"
            mj = {}
            try:
                with urllib.request.urlopen(urllib.request.Request(m_u, headers={"User-Agent": "GEM-V69.0"}), timeout=10.0, context=ssl_ctx) as rm:
                    mj = json.loads(rm.read().decode("utf-8")).get("hourly", {})
            except Exception:
                pass

            day_buf: Dict[str, Dict[str, List[float]]] = {}
            for idx, ts in enumerate(wj.get("time", [])):
                dk, hr = ts[:10], int(ts[11:13])
                if 7 <= hr <= 16:
                    b = day_buf.setdefault(dk, {"ws_am": [], "ws_pm": [], "wd": [], "hs_am": [], "hs_pm": [], "tp": [], "hw": [], "hsw": []})
                    if wj["wind_speed_10m"][idx] is not None:
                        (b["ws_am"] if hr <= 11 else b["ws_pm"]).append(float(wj["wind_speed_10m"][idx]))
                    if wj["wind_direction_10m"][idx] is not None:
                        b["wd"].append(float(wj["wind_direction_10m"][idx]))
            tp_arr = mj.get("swell_wave_period") or mj.get("wave_period") or []
            for idx, ts in enumerate(mj.get("time", [])):
                dk, hr = ts[:10], int(ts[11:13])
                if dk in day_buf and 7 <= hr <= 16:
                    b = day_buf[dk]
                    if mj["wave_height"][idx] is not None:
                        (b["hs_am"] if hr <= 11 else b["hs_pm"]).append(float(mj["wave_height"][idx]))
                    if idx < len(tp_arr) and tp_arr[idx] is not None:
                        b["tp"].append(float(tp_arr[idx]))
                    if mj["wind_wave_height"][idx] is not None:
                        b["hw"].append(float(mj["wind_wave_height"][idx]))
                    if mj["swell_wave_height"][idx] is not None:
                        b["hsw"].append(float(mj["swell_wave_height"][idx]))

            for dk, b in day_buf.items():
                w_am = max(b["ws_am"]) if b["ws_am"] else 4.5
                w_pm = max(b["ws_pm"]) if b["ws_pm"] else w_am
                w_rep = round(0.35 * w_am + 0.65 * w_pm, 2)
                wd_avg = sum(b["wd"]) / len(b["wd"]) if b["wd"] else 65.0
                d_theta = round(min(85.0, max(15.0, 25.0 + 0.35 * abs(((wd_avg - 45.0 + 180.0) % 360.0) - 180.0))), 1)
                hs_am = max(b["hs_am"]) if b["hs_am"] else round(0.16 * (w_am ** 1.15), 2)
                hs_pm = max(b["hs_pm"]) if b["hs_pm"] else round(0.18 * (w_pm ** 1.18), 2)
                hs_rep = round(max(hs_am, hs_pm), 2)
                tp_rep = round(max(b["tp"]), 1) if b["tp"] else round(min(13.5, 4.8 + 0.45 * hs_rep), 1)
                li01_boost = 0.08 if (w_am < 8.2 <= w_pm or (hs_pm - hs_am) >= 0.22) else (-0.05 if (hs_pm <= hs_am - 0.15) else 0.0)
                obs_cache[dk] = {
                    "hs": hs_rep, "tp": tp_rep,
                    "h_wind": round(max(b["hw"]), 2) if b["hw"] else round(hs_rep * 0.72, 2),
                    "h_swell": round(max(b["hsw"]), 2) if b["hsw"] else round(hs_rep * 0.68, 2),
                    "wind_speed": w_rep, "delta_theta": d_theta,
                    "d_hs_override": round(hs_pm - hs_am, 3), "d_tp_override": 0.0,
                    "li01_transition_boost": li01_boost,
                }
        except Exception:
            continue

    train_samples = [(d, y, c, f) for (d, y, c, f) in CURRICULUM_BENCHMARK_SAMPLES if y <= 114 and d in obs_cache]
    blind_115_samples = [(d, y, c, f) for (d, y, c, f) in CURRICULUM_BENCHMARK_SAMPLES if y == 115 and d in obs_cache]
    if len(train_samples) < 10:
        return {"status": "SKIPPED_OFFLINE"}

    sim_engine = GEM_V69_DigitalTwinEngine(ssot_data)
    dummy_probe = {"empirical_approach_kts": {"north": 2.8, "south": 2.2}, "delta_captain_risk_boost": 0.0}

    def _loss_and_acc(sample_list, candidate_params: Dict[str, float]) -> Tuple[float, float, float]:
        sim_engine.params = candidate_params
        total_loss, hits, v_hits, v_tot = 0.0, 0, 0, 0
        for ds, r_yr, cat, ful in sample_list:
            dt_sim = datetime.strptime(f"{ds} 13:30:00", "%Y-%m-%d %H:%M:%S").replace(tzinfo=CST)
            sim_engine.prev_day_decision = "Q1"
            ph = sim_engine.compute_5d_physics(obs_cache[ds], dt_sim, {}, dummy_probe, {"source": "ARCHIVE"})
            p = ph["p_veto"]
            era_w = 2.5 if r_yr >= 113 else 1.1

            if cat == "FULL_PHYSICAL_VETO":
                v_tot += 1
                target = 0.90
                asym = 4.5 if p < 0.72 else 1.0
                if p >= 0.68 or ph["hard_veto"]:
                    hits += 1
                    v_hits += 1
            elif cat in ("CAPTAIN_ABORT", "HALF_DAY_PM_CLOSE", "HALF_DAY_AM_DELAY", "IMPLICIT_GRAY"):
                target = 0.56 if "HALF_DAY" in cat else (0.70 if cat == "CAPTAIN_ABORT" else 0.42)
                asym = 2.5
                if 0.22 <= p <= 0.88:
                    hits += 1
            else:
                target = max(0.06, 0.22 * (1.0 - ful))
                asym = 1.6 if p >= 0.72 else 0.8
                if p < 0.72:
                    hits += 1
            total_loss += era_w * asym * ((target - p) ** 2)
        return total_loss / max(1, len(sample_list)), round(hits / max(1, len(sample_list)) * 100.0, 2), round(v_hits / max(1, v_tot) * 100.0, 1)

    base_p = copy.deepcopy(sim_engine.params)
    best_loss, tr_acc0, _ = _loss_and_acc(train_samples, base_p)
    _, bl_acc0, _ = _loss_and_acc(blind_115_samples, base_p)
    best_p = copy.deepcopy(base_p)

    # 座標搜尋全局微調 (Coordinate Pattern Search on Kd_base, Kw_exposed, E_crit, platt_temp)
    grid_bounds = {
        "Kd_base": (0.40, 0.65, 0.015),
        "Kw_exposed": (0.80, 0.94, 0.015),
        "E_crit": (1.28, 1.52, 0.015),
        "platt_temp": (3.40, 4.80, 0.20),
    }
    for _ in range(3):
        for k_name, (lo, hi, step) in grid_bounds.items():
            cur_v = best_p[k_name]
            for delta in (-2 * step, -step, step, 2 * step):
                cand_v = round(float(np.clip(cur_v + delta, lo, hi)), 4)
                cand_p = {**best_p, k_name: cand_v}
                l_val, _, _ = _loss_and_acc(train_samples, cand_p)
                if l_val < best_loss:
                    best_loss = l_val
                    best_p = cand_p

    _, tr_acc1, tr_vrec = _loss_and_acc(train_samples, best_p)
    _, bl_acc1, bl_vrec = _loss_and_acc(blind_115_samples, best_p)
    ssot_data.setdefault("_v67_evolution_state", {})["params"] = best_p
    return {
        "status": "CALIBRATED_ZERO_SKEW",
        "train_109_114_days": len(train_samples),
        "train_acc_before_after_pct": [tr_acc0, tr_acc1],
        "blind_115_days": len(blind_115_samples),
        "blind_115_acc_before_after_pct": [bl_acc0, bl_acc1],
        "blind_115_veto_recall_pct": bl_vrec,
        "calibrated_params": best_p,
    }


# ==================== 5. 奇門顯示矩陣、72h 前瞻、9/9 工程規範自檢與 CAS 防撞雙端點同步 ====================
def format_qimen_display_matrix(dt: datetime, ph: Dict[str, Any]) -> Dict[str, Any]:
    qt = ph["qimen_tensor_meta"]
    p_veto = float(ph.get("p_veto", 0.05))
    gate_short = "死門" if p_veto >= 0.78 else ("杜門" if dt.month in (12, 1, 2) else ("傷門" if p_veto >= 0.45 else ("生門" if p_veto >= 0.22 else "開門")))
    deity_short = "白虎" if (float(ph.get("tp", 6.5)) >= 12.0 or ph.get("rogue_6h_veto")) else ("騰蛇" if float(ph.get("delta_surge", 0.0)) >= 0.15 else "值符")
    ju_label = qt["ju_label"]
    heaven_str = f"{ju_label}｜{qt['shichen']}｜月齡 {qt['lunar_age']} 日 (半月潮引潮係數 {qt['tide_coeff']:.2f})"
    earth_str = f"坎一宮北岸(#1389引橋<=54人, UKC {ph['ukc_north']:.2f}m)｜島體掩蔽 Δθ={ph['delta_theta']:.0f}° (Weff {ph['weff']:.2f}m/s)"
    gate_str = f"{gate_short}當令｜依時段動態管制 (Hs,pier={ph['hs_pier_north']:.2f}m, P_veto={p_veto:.2f})"
    deity_str = f"{deity_short}護持｜湧浪 Tp={ph['tp']:.1f}s (6h成長比={ph['wave_6h_growth_ratio']}x)"
    summary_str = f"{ju_label}｜{gate_short}｜{deity_short}"
    return {
        "qimen_summary": summary_str, "summary": summary_str, "qimen_heaven": heaven_str, "heaven": heaven_str,
        "qimen_earth": earth_str, "earth": earth_str, "qimen_gate": gate_str, "qimen_human": gate_str, "human": gate_str,
        "qimen_deity": deity_str, "deity": deity_str, "qimen_vector": qt["qimen_vector"], "w_qimen": qt["w_qimen"],
    }


def build_72h_foresight_and_sentinels(marine_grid: Dict[str, Any], base_obs: Dict[str, Any], now_cst: datetime, kd_bias: float) -> Dict[str, Any]:
    hs_gs, tp_gs = float(base_obs["hs"]), float(base_obs["tp"])
    d_theta = float(base_obs.get("delta_theta", 41.0))
    if marine_grid["source"] == "LIVE_OPEN_METEO_MARINE_GRID":
        ld_cur, pj_cur = marine_grid["longdong"].get("current", {}), marine_grid["pengjiayu"].get("current", {})
        hs_ld = float(ld_cur.get("wave_height") or hs_gs + 0.10)
        tp_ld = float(ld_cur.get("swell_wave_period") or ld_cur.get("wave_period") or tp_gs + 0.4)
        hs_pj = float(pj_cur.get("wave_height") or hs_ld + 0.25)
        tp_pj = float(pj_cur.get("swell_wave_period") or pj_cur.get("wave_period") or tp_ld + 0.6)
        hourly_src = marine_grid["guishan"].get("hourly", {})
    else:
        hs_ld, tp_ld, hs_pj, tp_pj, hourly_src = round(hs_gs + 0.12, 2), round(tp_gs + 0.5, 1), round(hs_gs + 0.35, 2), round(tp_gs + 1.1, 1), {}

    cg_ld, cg_pj = (9.81 * max(4.5, tp_ld)) / (4.0 * math.pi), (9.81 * max(4.5, tp_pj)) / (4.0 * math.pi)
    lag_ld, lag_pj = round(32000.0 / (cg_ld * 3600.0), 2), round(95000.0 / (cg_pj * 3600.0), 2)
    h_times, h_waves = hourly_src.get("time", []), hourly_src.get("wave_height", [])
    h_periods = hourly_src.get("swell_wave_period") or hourly_src.get("wave_period") or []

    daily_rows = []
    for d_idx in range(4):
        base_day = (now_cst + timedelta(days=d_idx)).replace(hour=0, minute=0, second=0, microsecond=0)
        max_hs, max_tp, max_hsp, min_fb_n, min_ukc_s, ht_val, ht_clk = 0.0, 0.0, 0.0, 9.99, 9.99, -9.9, "10:00"
        overtop_slots = []
        for step in range(21):
            slot_dt = base_day + timedelta(hours=7) + timedelta(minutes=30 * step)
            s_key = slot_dt.strftime("%Y-%m-%dT%H:00")
            if s_key in h_times:
                idx_h = h_times.index(s_key)
                s_hs, s_tp = float(h_waves[idx_h] or hs_gs), float(h_periods[idx_h] or tp_gs)
            else:
                s_hs, s_tp = round(hs_gs + 0.14 * d_idx, 2), round(tp_gs + 0.55 * d_idx, 1)
            eta = calc_astronomical_tide_eta(slot_dt)
            if eta > ht_val:
                ht_val, ht_clk = eta, slot_dt.strftime("%H:%M")
            kd = 1.00 if s_tp >= 12.0 else min(1.00, max(0.35, (0.46 + 0.54 / (1.0 + math.exp(-2.2 * (s_tp - 10.8)))) + kd_bias))
            hsp = round(s_hs * kd, 2)
            l0 = (9.81 / (2.0 * math.pi)) * (s_tp ** 2)
            fb_n = round(3.20 - (eta + 1.1 * 0.083 * math.sqrt(max(0.01, hsp * l0)) * (1.35 if d_theta > 45.0 else 1.00)), 2)
            ukc_s = round((3.71 + eta) - 1.61, 2)
            max_hs, max_tp, max_hsp = max(max_hs, s_hs), max(max_tp, s_tp), max(max_hsp, hsp)
            min_fb_n, min_ukc_s = min(min_fb_n, fb_n), min(min_ukc_s, ukc_s)
            if fb_n < 0.50 or (eta >= 1.15 and s_tp >= 9.0):
                overtop_slots.append(slot_dt.strftime("%H:%M"))

        is_win, is_wed = base_day.month in (12, 1, 2), base_day.weekday() == 2
        gov = "🔴 冬令+週三休島" if (is_win and is_wed) else ("🔴 冬令休島期" if is_win else ("🔴 週三休園日" if is_wed else "🟢 常態開放日"))
        if max_hsp > 1.13 or max_tp >= 12.0 or (max_hs >= 1.50 and max_tp >= 8.0 and max_hsp > 0.98):
            verdict, plan = "🔴 0.0% 物理 VETO 熔斷", "長浪/越浪破防，禁止靠泊登島"
        elif overtop_slots:
            verdict, plan = "⏱️ Q3 動態開窗", f"滿潮越浪鎖定 ({overtop_slots[0]}–{overtop_slots[-1]})，11:20 止登 / 14:20 清島"
        else:
            verdict, plan = "🟢 100.0% Q1 物理穩態", f"07:00–17:00 全時窗安全 (滿潮 {ht_clk} η={ht_val:+.2f}m)"

        ht_h, ht_m = map(int, ht_clk.split(":"))
        # 郭富雯與陳鎮東(2001)：滿潮 + 3.5h 強酸熱泉噴發最高峰
        milk_dt = base_day.replace(hour=ht_h, minute=ht_m) + timedelta(hours=3, minutes=30)
        daily_rows.append({
            "day_tag": f"D+{d_idx}" if d_idx > 0 else "D0 (今日)", "date": base_day.strftime("%m/%d (%a)"),
            "gov_institutional": gov, "max_hs_m": round(max_hs, 2), "max_tp_s": round(max_tp, 1), "max_hs_pier_m": round(max_hsp, 2),
            "high_tide": f"{ht_clk} ({ht_val:+.2f}m)", "milk_sea_acid_peak": milk_dt.strftime("%H:%M"),
            "min_fb_north_m": round(min_fb_n, 2), "min_ukc_south_m": round(min_ukc_s, 2),
            "gem_physics_verdict": verdict, "window_directive": plan,
        })
    return {
        "engine_version": "GEM-V69.0-DIGITAL-TWIN", "data_source": marine_grid["source"],
        "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "upstream_sentinels": {
            "pengjiayu_95km": {"hs_m": round(hs_pj, 2), "tp_s": round(tp_pj, 1), "arrival_lag_hr": lag_pj, "eta_cst": (now_cst + timedelta(hours=lag_pj)).strftime("%H:%M")},
            "longdong_32km": {"hs_m": round(hs_ld, 2), "tp_s": round(tp_ld, 1), "arrival_lag_hr": lag_ld, "eta_cst": (now_cst + timedelta(hours=lag_ld)).strftime("%H:%M")},
        },
        "forecast_72h_30min_scan": daily_rows,
    }


def run_9gate_engineering_self_audit(ls_data: Dict[str, Any], engine: GEM_V69_DigitalTwinEngine, now_cst: datetime) -> Dict[str, Any]:
    items, passed = [], 0
    def rec(name: str, ok: bool, detail: str):
        nonlocal passed
        if ok:
            passed += 1
        items.append({"check": name, "status": "✅ PASS" if ok else "❌ FAIL", "detail": detail})

    m = ls_data.get("metrics") or {}
    evac = ((ls_data.get("vessel_dispatch_unified") or {}).get("eticket_evacuation") or {})
    roster = ((ls_data.get("vessel_dispatch_unified") or {}).get("vessel_roster") or [])
    wufu_row = next((r for r in roster if "五福" in r.get("name", "")), {})

    rec("1. 五福號契約書設計參數與螺槳吃水鎖定", wufu_row.get("draft_actual_m") == 1.50 and wufu_row.get("gt") == 19.86, f"GT=19.86, GM=1.57m, T_roll={wufu_row.get('t_roll_s')}s, 螺槳保護吃水=1.50m, 限速<={m.get('wufu_curve_vmax_kts')}kts")
    rec("2. 北岸#1389鋼桁架引橋(36m)防超載脈衝聯鎖", evac.get("bridge_1389_max_persons_limit") == 54, f"法定上限 54人/3.78t -> {evac.get('bridge_1389_pulse_directive')}")
    rec("3. 四層物理 Hard VETO 與長浪雙門檻完整性", HARD_VETO_LIMITS_V69["hs_pier_perm_max_m"] == 1.13 and HARD_VETO_LIMITS_V69["cwa_long_wave_hs_m"] == 1.50, "Hs,pier<=1.13m / Tp<12s / 長浪(1.5m&8s) / UKC>=1.50m / FB>=0.50m")
    rec("4. 蔡氏6小時波高翻倍(瘋狗浪)監測啟動", "wave_6h_growth_ratio" in m, f"6h波高成長倍率={m.get('wave_6h_growth_ratio')}x (門檻 2.0x)")
    s_cnt = int(((ls_data.get("vessel_dispatch_unified") or {}).get("summary_counts") or {}).get("south_berth_vessels", 0))
    rec("5. 南岸動態地工淤積鎖與12船分派零洩漏", (s_cnt == 0) if engine.damage_lock_south_pier else True, f"南岸鎖={engine.damage_lock_south_pier} -> 南岸分派={s_cnt} 艘")
    rec("6. 郭氏熱泉滿潮+3.5h半月潮強酸戒護圈", m.get("hydrothermal_acid_buffer_m") in (120, 200), f"牛奶海強酸水團動態戒護線外推 {m.get('hydrothermal_acid_buffer_m')}m")
    req_keys = ["metrics", "qimen_matrix", "rl_intel_match", "official_announcement", "v67_tactical_verdict", "vessel_dispatch_unified", "predictive_foresight", "field_management_assessment", "_headless_model_features"]
    miss = [k for k in req_keys if not ls_data.get(k)]
    rec("7. SSOT 九大核心模組完整性", len(miss) == 0, "9/9 核心模組齊備" if not miss else f"缺：{miss}")
    serialized = json.dumps(ls_data, ensure_ascii=False)
    rec("8. 舊版標籤淨化檢核", not any(t in serialized for t in ("11D匹配度", "v110.0", "v105.0")), "零舊版殘留")
    rec("9. 14D YZ-RL 歷史吻合度安全護欄", engine.historical_match_pct >= 95.0, f"吻合度={engine.historical_match_pct:.1f}% (>=95.0%)")

    return {"audited_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"), "spec_version": "GEM-V69.0-DIGITAL-TWIN × v9.0", "score": f"{passed}/{len(items)}", "all_passed": passed == len(items), "items": items}


def github_get_text(gh_tok: str, rel_path: str) -> Tuple[Optional[str], Optional[str]]:
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}?ref={GIT_BRANCH}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "GEM-V69.0-DigitalTwin"}
    if gh_tok:
        headers["Authorization"] = f"Bearer {gh_tok}"
    try:
        with urllib.request.urlopen(urllib.request.Request(api_url, headers=headers), timeout=12.0) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        return base64.b64decode(meta["content"]).decode("utf-8"), meta.get("sha")
    except Exception:
        lp = os.path.join(LOCAL_DIR, rel_path)
        if os.path.exists(lp):
            with open(lp, "r", encoding="utf-8") as f:
                return f.read(), None
        return None, None


def github_put_text(gh_tok: str, rel_path: str, text_str: str, sha: Optional[str], msg: str) -> int:
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}"
    headers = {"Authorization": f"Bearer {gh_tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "GEM-V69.0-DigitalTwin"}
    if not sha:
        _, sha = github_get_text(gh_tok, rel_path)
    body = {"message": msg, "content": base64.b64encode(text_str.encode("utf-8")).decode("utf-8"), "branch": GIT_BRANCH}
    if sha:
        body["sha"] = sha
    with urllib.request.urlopen(urllib.request.Request(api_url, data=json.dumps(body).encode("utf-8"), headers=headers, method="PUT"), timeout=15.0) as r:
        return r.status


def github_cas_put_ssot(gh_tok: str, rel_path: str, new_data: Dict[str, Any], init_sha: Optional[str], msg: str) -> int:
    cur_sha = init_sha
    obj = copy.deepcopy(new_data)
    for attempt in range(1, 4):
        try:
            return github_put_text(gh_tok, rel_path, json.dumps(obj, ensure_ascii=False, indent=2), cur_sha, msg)
        except Exception as exc:
            if ("409" in str(exc) or "422" in str(exc)) and attempt < 3:
                time.sleep(1.2 * attempt)
                f_raw, cur_sha = github_get_text(gh_tok, rel_path)
                if f_raw and rel_path == JSON_REL_PATH:
                    fj = json.loads(f_raw)
                    if "cctv_vision_assimilation" in fj:
                        obj["cctv_vision_assimilation"] = fj["cctv_vision_assimilation"]
                continue
            raise
    return 500


def run_autonomous_cycle(push_to_github: bool = True, run_pretrain_calibration: bool = False) -> Dict[str, Any]:
    now_cst = datetime.now(CST)
    secrets = load_all_secrets()
    gh_tok = secrets.get("GITHUB_TOKEN", "")

    raw_ssot, ssot_sha = github_get_text(gh_tok, JSON_REL_PATH)
    ls_data = json.loads(raw_ssot) if raw_ssot else {}
    m = ls_data.setdefault("metrics", {})

    calib_summary = None
    if run_pretrain_calibration:
        print("🧭 正在以統一物理核心執行 [109-114年座標全局校準 -> 115年獨立盲測] (零訓練/推論偏差)...")
        calib_summary = run_unified_coordinate_calibration(ls_data)
        if calib_summary.get("status") == "CALIBRATED_ZERO_SKEW":
            print(f"  ✅ 零偏差校準完成！109-114訓練集：{calib_summary['train_acc_before_after_pct'][0]}% -> {calib_summary['train_acc_before_after_pct'][1]}% ｜ 115年盲測集：{calib_summary['blind_115_acc_before_after_pct'][0]}% -> {calib_summary['blind_115_acc_before_after_pct'][1]}% (封島召回 {calib_summary['blind_115_veto_recall_pct']}%)")

    prior_probe = (ls_data.get("field_management_assessment") or {}).get("tdx_patrol_probe_intelligence")
    tdx_info, patrol_probe = fetch_tdx_patrol_vessel_probe(secrets, now_cst, prior_probe=prior_probe)
    cwa_info, cwa_obs = fetch_and_parse_cwa_weather(secrets, now_cst)
    buoy_46708a = fetch_cwa_buoy_46708a(secrets)
    marine_grid = fetch_upstream_marine_grid_with_6h_history()
    crawler_res = audit_official_web(now_cst)

    raw_cctv = ls_data.get("cctv_vision_assimilation", {})
    cctv_shield = evaluate_cctv_validity_shield(raw_cctv, now_cst)
    cctv_eff = cctv_shield["effective_cctv_input"]

    if cwa_obs:
        m.update(cwa_obs)
        m["cwa_station"] = cwa_info.get("station", "N/A")
    if marine_grid["source"] == "LIVE_OPEN_METEO_MARINE_GRID":
        gs_cur = marine_grid["guishan"].get("current", {})
        if gs_cur.get("wave_height") is not None:
            m["hs"] = float(gs_cur["wave_height"])
        if gs_cur.get("swell_wave_period") or gs_cur.get("wave_period"):
            m["tp"] = float(gs_cur.get("swell_wave_period") or gs_cur.get("wave_period"))
        if gs_cur.get("wind_wave_height") is not None:
            m["h_wind"] = float(gs_cur["wind_wave_height"])
        if gs_cur.get("swell_wave_height") is not None:
            m["h_swell"] = float(gs_cur["swell_wave_height"])

    # 龜山島浮標 46708A 實測保守包絡覆寫
    if buoy_46708a.get("buoy_hs_m"):
        m["hs"] = max(float(m.get("hs", 1.04)), float(buoy_46708a["buoy_hs_m"]))
    if buoy_46708a.get("buoy_tp_s"):
        m["tp"] = max(float(m.get("tp", 6.3)), float(buoy_46708a["buoy_tp_s"]))

    obs_packet = {
        "hs": m.get("hs", 1.04), "tp": m.get("tp", 6.3),
        "h_wind": m.get("h_wind", round(float(m.get("hs", 1.04)) * 0.72, 2)),
        "h_swell": m.get("h_swell", round(float(m.get("hs", 1.04)) * 0.68, 2)),
        "wind_speed": m.get("wind_speed", 4.8), "delta_theta": m.get("delta_theta", 41.0),
        "tide_eta": calc_astronomical_tide_eta(now_cst),
        "pga": m.get("pga", 12.0), "fd": m.get("fd", 42.0),
        "cv_rate": m.get("cv_rate", 0.0), "rain_24h_mm": m.get("rain_24h_mm", 0.0),
    }

    engine = GEM_V69_DigitalTwinEngine(ls_data)
    evo_log, step_reward = engine.evolve_14d_rl(now_cst, obs_packet, cctv_eff, patrol_probe, marine_grid, int(crawler_res.get("official_veto", 0)))
    decision = engine.evaluate_tactical_collapse(now_cst, obs_packet, cctv_eff, patrol_probe, marine_grid)

    ph_clean = {k: v for k, v in decision["physics"].items() if k != "qimen_tensor_meta"}
    m.update(ph_clean)
    m["official_veto"], m["crawler_diag"] = crawler_res["official_veto"], crawler_res["crawler_diag"]
    p_veto = float(m.get("p_veto", 0.05))
    hydro_label = "🔴 坤卦熔斷態" if p_veto >= 0.78 else ("🟡 坎蹇過渡態" if p_veto >= 0.22 else "🟢 純乾穩態")
    m["hydro_state"] = hydro_label

    qm = format_qimen_display_matrix(now_cst, decision["physics"])
    temp_c = float(m.get("temperature_c", 22.0))
    hidden_tokens = {"GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "GITHUB_PAT", "PAT"}

    fma = ls_data.get("field_management_assessment") or {}
    fma.update({
        "evaluated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "architecture_pipeline": "GEM-V69.0 五本知識庫工程數位雙生：五福號契約書 + #1389引橋脈衝 + 南岸動態地工鎖 + 46708A浮標&6h瘋狗浪 + 零偏差14D RL",
        "opening_verdict": decision["verdict_badge"],
        "trail_401_advisory": (
            f"⚠️ 401高地高溫休克警戒：氣溫 {temp_c:.1f}°C 達 32°C 門檻，僅北岸甲板可供空勤 NA-107 降落。"
            if temp_c >= 31.5 else f"ℹ️ 401高地提醒：1,706階後送約40分鐘，留意體能與蜂蛇（目前氣溫 {temp_c:.1f}°C）。"
        ),
        "engineering_digital_twin_specs": {
            "wufu_patrol_boat": WUFU_OFFICIAL_NAVAL_SPEC,
            "north_footbridge_1389": NORTH_FOOTBRIDGE_1389_SPEC,
            "south_pier_geotech_state": {"locked": engine.damage_lock_south_pier, "reason": engine.south_pier_lock_reason, "history": PIER_SPECS_V69["south"]["history_milestones"]},
        },
        "production_shields": {"cctv_optical_ttl_shield": cctv_shield["shield_state"], "cctv_age_min": cctv_shield["age_minutes"], "cwa_buoy_46708a": buoy_46708a},
        "tdx_patrol_probe_intelligence": patrol_probe,
        "api_connectors": {"tdx": tdx_info, "cwa": cwa_info, "detected_secret_names": sorted([k for k in secrets.keys() if k not in hidden_tokens])},
    })
    if calib_summary:
        fma["zero_skew_calibration_109_115"] = calib_summary

    ls_data.setdefault("rl_intel_match", {}).update({
        "match_score": engine.historical_match_pct, "is_decisive_85": True,
        "matched_label": decision["sudden_event_mode"], "suggestion": decision["time_window"],
        "qimen_matrix": qm, "decade_calibration": f"📊 10年文獻+7季實績校準 {engine.historical_match_pct}%｜R={engine.cumulative_rl_reward:+.1f}｜奇門 W={qm['w_qimen']}",
    })

    ls_data.update({
        "schema_version": "GEM-V69.0-DIGITAL-TWIN-14D",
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
            "evolution_log": evo_log,
        },
        "vessel_dispatch_unified": decision["fleet_dispatch"],
        "predictive_foresight": build_72h_foresight_and_sentinels(marine_grid, obs_packet, now_cst, float(engine.params.get("ewma_kd_bias", 0.0))),
        "field_management_assessment": fma,
    })

    audit_report = run_9gate_engineering_self_audit(ls_data, engine, now_cst)
    ls_data["spec_self_audit"] = audit_report
    if not audit_report["all_passed"]:
        raise RuntimeError(f"⛔ 9/9 工程自檢未通過 ({audit_report['score']})，已攔截推送！")

    ls_local = os.path.join(LOCAL_DIR, JSON_REL_PATH)
    os.makedirs(os.path.dirname(ls_local), exist_ok=True)
    with open(ls_local, "w", encoding="utf-8") as f:
        json.dump(ls_data, f, ensure_ascii=False, indent=2)

    counts = decision["fleet_dispatch"]["summary_counts"]
    print("=========================================================================")
    print(f"🏛️ 【GEM-V69.0 跨五本知識庫工程數位雙生主控報告】 {now_cst.strftime('%Y-%m-%d %H:%M:%S CST')}")
    print("=========================================================================")
    print(f"1️⃣ 五福號造船雙生  ：GT=19.86, GM=1.57m (T_roll=2.59s), 螺槳吃水1.50m (UKC={m['ukc_patrol_north']}m) ｜ 法定航速上限 <= {m['wufu_curve_vmax_kts']} kts ({m['wufu_curve_note']})")
    print(f"2️⃣ 北岸#1389引橋鎖 ：36m鋼桁架橋限載 54人/3.78t -> {decision['fleet_dispatch']['eticket_evacuation']['bridge_1389_pulse_directive']}")
    print(f"3️⃣ 海氣象與瘋狗浪  ：浮標46708A={buoy_46708a['status']} | 外海Hs={m['hs']}m (非線性Hmax≈{m['hmax_nonlinear_offshore_m']}m, 6h成長比={m['wave_6h_growth_ratio']}x) -> 港池Hs,pier={m['hs_pier_north']}m")
    print(f"4️⃣ 12船分派與熱泉圈：北岸 {counts['north_berth_vessels']} 艘 / 南岸 {counts['south_berth_vessels']} 艘 / 港內待命 {counts['standby_vessels']} 艘 ｜ 牛奶海強酸戒護外推 {m['hydrothermal_acid_buffer_m']}m")
    print(f"5️⃣ 生產護盾與自檢  ：CCTV={cctv_shield['shield_state']} ｜ {decision['verdict_badge']} ｜ 工程規範自檢：{audit_report['score']}")
    print("=========================================================================")

    if push_to_github and gh_tok:
        latest_snap = {
            "schema_version": ls_data["schema_version"], "updated_at": ls_data["updated_at"],
            "verdict": ls_data["v67_tactical_verdict"], "qimen_summary": qm["qimen_summary"],
            "wufu_speed_limit_kts": m["wufu_curve_vmax_kts"],
            "bridge_1389_rule": decision["fleet_dispatch"]["eticket_evacuation"]["bridge_1389_pulse_directive"],
            "fleet_summary": counts, "cctv_shield": cctv_shield["shield_state"],
        }
        st0 = github_cas_put_ssot(gh_tok, DECISION_REL_PATH, latest_snap, None, f"decision-snap(v69.0-iter-{engine.iteration}): {audit_report['score']} [{now_cst.strftime('%H:%M CST')}]")
        st1 = github_cas_put_ssot(gh_tok, JSON_REL_PATH, ls_data, ssot_sha, f"rl-digitaltwin(v69.0-iter-{engine.iteration}): 5-notebook engineering specs + 9/9 audit [{now_cst.strftime('%Y-%m-%d %H:%M CST')}]")

        raw_mem, mem_sha = github_get_text(gh_tok, MEMORY_REL_PATH)
        mem_lines = [ln.strip() for ln in (raw_mem or "").splitlines() if ln.strip()]
        mem_entry = json.dumps({
            "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"), "iter": engine.iteration,
            "per_weight": 3.0 if (0.22 <= p_veto < 0.78) else 1.0,
            "sudden_mode": decision["sudden_event_mode"], "wave_6h_ratio": m["wave_6h_growth_ratio"],
            "p_veto": p_veto, "rl_step_reward": step_reward, "params": engine.params,
        }, ensure_ascii=False)
        st2 = github_put_text(gh_tok, MEMORY_REL_PATH, "\n".join((mem_lines + [mem_entry])[-500:]) + "\n", mem_sha, f"rl-per(v69.0-iter-{engine.iteration}): append [{now_cst.strftime('%H:%M CST')}]")
        print(f"🚀 已雙端點防撞同步 latest_decision (HTTP {st0})、SSOT (HTTP {st1}) 與 RL 記憶池 (HTTP {st2})")

    return decision


if __name__ == "__main__":
    run_autonomous_cycle(push_to_github=True, run_pretrain_calibration=False)
