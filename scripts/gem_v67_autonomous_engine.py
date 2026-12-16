# -*- coding: utf-8 -*-
"""
GEM-V68.1-GEOTECH × v9.0 (14D) 龜山島海事戰術指揮與自主強化學習雙棲主控引擎
支援環境：Google Colab 互動執行 & GitHub Actions (每 30 分鐘無人值守定時演化)
資料流主軸：
  [STAGE 1] TDX OData 主動讀取「東北角五福號 (MMSI 416017708)」與歷代公務船靜態/動態參數 + 本地歷史 AIS 聚類
  [STAGE 2] 匯流 CWA 宜蘭/蘇澳/頭城實測 + Open-Meteo 彭佳嶼/龍洞/龜山島雙譜波浪 + 東北角官網爬蟲 + 雙岸 CCTV 視覺反演
  [STAGE 3] 解算 v9.0 四層/五維物理防線、Sigmoid 繞射、上游突變 Δ_surge、保形不確定度 σ_unc、奇門四盤張量 Q 與施密特遲滯坍縮
  [STAGE 4] 執行 14D YZ-RL 非對稱獎勵梯度更新 (R_safety=-100 / R_ops=-15 / R_tactical=+30) + 7/7 規範自檢閘門 + 原子回推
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
MEMORY_REL_PATH = "data/rl_evolution_memory.jsonl"
LOCAL_DIR = os.environ.get("LOCAL_DIR_OVERRIDE", "/content" if os.path.exists("/content") else ".")

PRIMARY_PATROL_MMSI = "416017708"
PATROL_KEYWORDS = (
    "東北角", "五福", "龜山號",
    "DONG BEI JIAO", "DONGBEIJIAO", "TUNG PEI CHIAO",
    "NORTHEAST", "NECOAST", "WU FU", "WUFU", "GUI SHAN", "KUEI SHAN",
)

SECRET_CANDIDATES: List[str] = [
    "CDSE_CLIENT_ID", "CDSE_CLIENT_SECRET",
    "CDS_API_KEY", "CMEMS_USER", "CMEMS_PASS",
    "CWA_API_KEY", "CWA_API_TOKEN", "CWA_API",
    "ESTAT_API_KEY", "GEMINI_API_KEY",
    "TDX_CLIENT_ID", "TDX_CLIENT_SECRET",
    "TDX_MMID", "TDX_MMPW", "TDX_MMURL",
    "TGOS_API_KEY", "PATROL_MMSI_LIST",
    "GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "GITHUB_PAT", "PAT",
]


def load_all_secrets() -> Dict[str, str]:
    loaded: Dict[str, str] = {}
    for name in SECRET_CANDIDATES:
        env_val = os.environ.get(name, "").strip()
        if env_val:
            loaded[name] = env_val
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


# ==================== 1. 雙岸地形、剛性物理紅線 Hard VETO 與 10 船名冊常數 ====================
PIER_SPECS_V68: Dict[str, Dict[str, Any]] = {
    "north": {
        "name": "北岸碼頭 (坎一宮・透水鋼構桁架・唯一空勤醫療直升機起降點)",
        "lat": 24.843727, "lon": 121.943732,
        "base_depth_m": 6.20, "expanded_depth_m": 8.50,
        "crest_elev_m": 3.20, "slope_tan_beta": 0.083,
    },
    "south": {
        "name": "南岸碼頭 (離九宮・重力式沉箱游擊備援位)",
        "lat": 24.840441, "lon": 121.939794,
        "base_depth_m": 5.80, "silted_depth_m": 3.71,
        "crest_elev_m": 2.80, "slope_tan_beta": 0.200,
    },
}

GEOFENCES: Dict[str, Dict[str, float]] = {
    "WUSHI_PORT":  {"lat": 24.868500, "lon": 121.838000, "radius_km": 0.65},
    "NORTH_PIER":  {"lat": 24.843727, "lon": 121.943732, "radius_km": 0.30},
    "SOUTH_PIER":  {"lat": 24.840441, "lon": 121.939794, "radius_km": 0.30},
    "ISLAND_ZONE": {"lat": 24.842000, "lon": 121.948000, "radius_km": 2.20},
}

HARD_VETO_LIMITS_V68: Dict[str, float] = {
    "hs_pier_perm_max_m": 1.13,
    "hs_pier_temp_max_m": 0.78,
    "tp_resonance_s": 12.0,
    "weff_max_ms": 10.17,
    "ukc_min_m": 1.50,
    "fb_min_m": 0.50,
    "fb_overtop_override_m": 0.15,
    "pga_closure_gal": 180.0,
    "fd_dredge_kn": 95.5,
    "fd_overhaul_kn": 270.8,
}

WUSHI_FLEET_ROSTER: List[Dict[str, Any]] = [
    {"name": "東北角五福號", "mmsi": "416017708", "role": "公務先遣戒護艇", "ct": "公務艇", "gt": 19.5, "pax_max": 12,  "d_light": 1.05, "d_full": 1.20, "cb": 0.55, "hs_lim": 1.13, "beam_m": 4.10, "gm_m": 0.92, "c_roll": 0.40, "zeta": 0.11, "roll_lim": 14.0},
    {"name": "東洋銘珠號",   "mmsi": "",          "role": "Tier-1 穿浪雙體", "ct": "CT4",   "gt": 82.0, "pax_max": 100, "d_light": 1.32, "d_full": 1.48, "cb": 0.52, "hs_lim": 1.08, "beam_m": 7.60, "gm_m": 4.80, "c_roll": 0.36, "zeta": 0.16, "roll_lim": 10.0},
    {"name": "超級星3號",    "mmsi": "",          "role": "Tier-1 大型抗浪", "ct": "CT4",   "gt": 78.0, "pax_max": 98,  "d_light": 1.78, "d_full": 1.96, "cb": 0.62, "hs_lim": 0.92, "beam_m": 5.80, "gm_m": 0.95, "c_roll": 0.41, "zeta": 0.10, "roll_lim": 10.0},
    {"name": "凱鯨號",       "mmsi": "",          "role": "Tier-1 大型抗浪", "ct": "CT4",   "gt": 72.0, "pax_max": 95,  "d_light": 1.74, "d_full": 1.90, "cb": 0.62, "hs_lim": 0.88, "beam_m": 5.65, "gm_m": 0.91, "c_roll": 0.41, "zeta": 0.10, "roll_lim": 10.0},
    {"name": "華棋168號",    "mmsi": "",          "role": "Tier-1 中大型船", "ct": "CT4",   "gt": 68.0, "pax_max": 90,  "d_light": 1.70, "d_full": 1.86, "cb": 0.61, "hs_lim": 0.85, "beam_m": 5.45, "gm_m": 0.85, "c_roll": 0.42, "zeta": 0.09, "roll_lim": 9.5},
    {"name": "蘭鯨號",       "mmsi": "",          "role": "Tier-1 中大型船", "ct": "CT4",   "gt": 65.0, "pax_max": 88,  "d_light": 1.68, "d_full": 1.82, "cb": 0.61, "hs_lim": 0.84, "beam_m": 5.35, "gm_m": 0.83, "c_roll": 0.42, "zeta": 0.09, "roll_lim": 9.5},
    {"name": "北極星1號",    "mmsi": "",          "role": "Tier-2 淺吃水組", "ct": "CT3",   "gt": 49.5, "pax_max": 75,  "d_light": 1.48, "d_full": 1.62, "cb": 0.59, "hs_lim": 0.75, "beam_m": 4.95, "gm_m": 0.76, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "宏棋號",       "mmsi": "",          "role": "Tier-2 淺吃水組", "ct": "CT3",   "gt": 49.0, "pax_max": 74,  "d_light": 1.47, "d_full": 1.61, "cb": 0.59, "hs_lim": 0.74, "beam_m": 4.90, "gm_m": 0.75, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "龜山朝日號",   "mmsi": "",          "role": "Tier-2 淺吃水組", "ct": "CT3",   "gt": 48.0, "pax_max": 72,  "d_light": 1.46, "d_full": 1.59, "cb": 0.58, "hs_lim": 0.74, "beam_m": 4.85, "gm_m": 0.74, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
    {"name": "新福豐36號",   "mmsi": "",          "role": "Tier-2 淺吃水組", "ct": "CT3",   "gt": 46.5, "pax_max": 70,  "d_light": 1.44, "d_full": 1.57, "cb": 0.58, "hs_lim": 0.72, "beam_m": 4.80, "gm_m": 0.73, "c_roll": 0.42, "zeta": 0.08, "roll_lim": 9.0},
]

# v9.0 月度半日突發極化先驗 (3月37.5%、6月30.8%、4/5/11月25.0% -> 微調風險敏感度；7月0.0%二元結構)
MONTHLY_SUDDEN_PRIOR: Dict[int, float] = {
    3: 0.035, 4: 0.020, 5: 0.020, 6: 0.030, 7: -0.015, 8: 0.010, 9: 0.015, 10: 0.020, 11: 0.025
}

FIELD_MGMT_PRIOR_113: Dict[str, Any] = {
    "year_113_summary": {
        "open_season_days": 275, "open_days": 197.5, "closed_or_nosail_days": 77.5,
        "reserved_pax": 153444, "actual_landed_pax": 133054, "total_landed_pax": 136562,
        "baseline_landing_fulfillment_pct": 86.7,
        "pm_closure_samples_113": ["03-19", "03-26", "05-10", "06-02", "09-14"],
        "inspection_closure_samples_113": ["09-29", "10-20"],
        "no_boat_weather_samples_113": ["10-29"],
    },
    "recent_annual_closure_days": {"109": 56.0, "110": 111.5, "111": 55.0, "112": 56.5, "113": 77.5, "114": 71.5},
    "trail_401_heat_rule": {"steps": 1706, "length_m": 1363, "rescue_eta_min": 40, "descent_min": 40, "high_temp_c_alert": 32.0},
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


# ==================== 2. STAGE 1：TDX「東北角」公務船主動參數探針 + 歷史 AIS 軌跡反演 ====================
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


def fetch_tdx_patrol_vessel_probe(
    secrets: Dict[str, str],
    now_cst: datetime,
    prior_probe: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """主動透過 TDX OData API 鎖定東北角五福號 (416017708) 與歷代東北角公務船，並融合任何本地/倉庫歷史 AIS 檔案"""
    tdx_keys = sorted([k for k in secrets.keys() if k.startswith("TDX_")])
    pairs = []
    if secrets.get("TDX_CLIENT_ID") and secrets.get("TDX_CLIENT_SECRET"):
        pairs.append(("TDX_CLIENT", secrets["TDX_CLIENT_ID"], secrets["TDX_CLIENT_SECRET"]))
    if secrets.get("TDX_MMID") and secrets.get("TDX_MMPW"):
        pairs.append(("TDX_MM", secrets["TDX_MMID"], secrets["TDX_MMPW"]))

    target_mmsis = {PRIMARY_PATROL_MMSI} | {
        x.strip() for x in secrets.get("PATROL_MMSI_LIST", "").split(",") if x.strip()
    }

    patrol_spec = {
        "vessel_name": "東北角五福號",
        "mmsi": PRIMARY_PATROL_MMSI,
        "gt_tons": 19.5,
        "draft_m": 1.20,
        "beam_m": 4.10,
        "loa_m": 15.80,
        "spec_source": "BUILTIN_WUFU_BASELINE",
    }
    if prior_probe and isinstance(prior_probe.get("patrol_static_params"), dict):
        patrol_spec.update(prior_probe["patrol_static_params"])

    access_tok, active_group, expires_in, last_err = "", "", None, ""
    if pairs:
        token_url = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
        for label, cid, csec in pairs:
            body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": csec}).encode("utf-8")
            try:
                req = urllib.request.Request(token_url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "GEM-V68.1-TDX"})
                with urllib.request.urlopen(req, timeout=6.0) as resp:
                    tok_json = json.loads(resp.read().decode("utf-8"))
                if tok_json.get("access_token"):
                    access_tok = tok_json["access_token"]
                    active_group = label
                    expires_in = tok_json.get("expires_in")
                    break
            except Exception as exc:
                last_err = f"{label}: {str(exc)[:75]}"

    tdx_conn_meta: Dict[str, Any] = {
        "source": "TDX",
        "status": "TOKEN_OK" if access_tok else ("OPTIONAL_NO_PAIR" if not pairs else "OPTIONAL_UNAVAILABLE"),
        "credential_group": active_group or None,
        "expires_in": expires_in,
        "tdx_keys_found": tdx_keys,
    }
    if last_err and not access_tok:
        tdx_conn_meta["last_attempt_note"] = last_err

    live_kinematics: Optional[Dict[str, Any]] = None
    queried_endpoints: List[str] = []

    if access_tok:
        hdrs = {"Authorization": f"Bearer {access_tok}", "Accept": "application/json", "User-Agent": "GEM-V68.1-PatrolProbe"}
        odata_filter = urllib.parse.quote(
            f"MMSI eq '{PRIMARY_PATROL_MMSI}' or contains(VesselName,'東北角') or contains(VesselName,'五福') or contains(VesselName,'龜山')"
        )
        for s_url in (
            f"https://tdx.transportdata.tw/api/basic/v2/Maritime/Vessel?$filter={odata_filter}&$top=10&$format=JSON",
            f"https://tdx.transportdata.tw/api/advanced/v2/Maritime/AIS/Vessel?$filter={odata_filter}&$top=10&$format=JSON",
        ):
            try:
                with urllib.request.urlopen(urllib.request.Request(s_url, headers=hdrs), timeout=5.0) as r_st:
                    st_payload = json.loads(r_st.read().decode("utf-8"))
                arr = st_payload if isinstance(st_payload, list) else (st_payload.get("Vessels") or st_payload.get("data") or [])
                if isinstance(arr, list) and arr:
                    v0 = arr[0]
                    patrol_spec["vessel_name"] = str(v0.get("VesselName") or v0.get("VesselNameEn") or patrol_spec["vessel_name"])
                    patrol_spec["mmsi"] = str(v0.get("MMSI") or patrol_spec["mmsi"])
                    patrol_spec["gt_tons"] = _to_float(v0.get("GrossTonnage")) or patrol_spec["gt_tons"]
                    patrol_spec["draft_m"] = _to_float(v0.get("Draught") or v0.get("MaxDraught")) or patrol_spec["draft_m"]
                    patrol_spec["beam_m"] = _to_float(v0.get("VesselWidth") or v0.get("Breadth")) or patrol_spec["beam_m"]
                    patrol_spec["loa_m"] = _to_float(v0.get("VesselLength") or v0.get("LOA")) or patrol_spec["loa_m"]
                    patrol_spec["spec_source"] = "TDX_MARITIME_STATIC_API"
                    queried_endpoints.append("STATIC_VESSEL_OK")
                    break
            except Exception:
                continue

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
                            "mmsi": str(p0.get("MMSI") or patrol_spec["mmsi"]),
                            "vessel_name": str(p0.get("VesselName") or patrol_spec["vessel_name"]),
                            "lat": lat, "lon": lon,
                            "sog_kts": round(sog, 2),
                            "cog_deg": round(cog, 1),
                            "heading_deg": round(hdg, 1),
                            "leeway_drift_deg": drift_deg,
                            "nav_status": str(p0.get("NavigationalStatus") or "ACTIVE"),
                            "observed_at": str(p0.get("SrcUpdateTime") or p0.get("UpdateTime") or now_cst.strftime("%Y-%m-%d %H:%M:%S")),
                        }
                        queried_endpoints.append("LIVE_AIS_POSITION_OK")
                        break
            except Exception:
                continue

    tdx_conn_meta["patrol_odata_queries"] = queried_endpoints or ["TOKEN_READY_AWAITING_MARITIME_SUBSCRIPTION"]

    # 掃描本地或倉庫 data/ 內之歷史 AIS 軌跡檔 (相容 MarineTraffic / TDX CSV & JSON + 07:20-08:40 清晨先遣指紋)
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
                matched_in_file = 0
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
                        matched_in_file += 1
                if matched_in_file > 0:
                    hist_files.append(os.path.basename(fp))
            except Exception:
                continue

    zone_state = "STANDBY_WUSHI_OR_OFFLINE"
    bdi_ratio = float((prior_probe or {}).get("bdi_berthing_dilation", 1.05))
    delta_captain = 0.0
    aborted_approach = False
    pier_hopping_south = False
    early_pm_evac = False
    emp_n_kts = float((prior_probe or {}).get("empirical_approach_kts", {}).get("north", 2.8))
    emp_s_kts = float((prior_probe or {}).get("empirical_approach_kts", {}).get("south", 2.2))

    # 從歷史航次疏理靠泊偏好與實戰進港均速 (吸收原 V67.4 航次統計精華)
    hist_sortie_stats = (prior_probe or {}).get("historical_sortie_breakdown", {"north_berth_days": 0, "south_berth_days": 0, "recon_abort_days": 0})
    if hist_pts:
        n_spds = [p["sog"] for p in hist_pts if haversine_km(p["lat"], p["lon"], GEOFENCES["NORTH_PIER"]["lat"], GEOFENCES["NORTH_PIER"]["lon"]) <= 0.30 and 0.8 < p["sog"] <= 6.0]
        s_spds = [p["sog"] for p in hist_pts if haversine_km(p["lat"], p["lon"], GEOFENCES["SOUTH_PIER"]["lat"], GEOFENCES["SOUTH_PIER"]["lon"]) <= 0.30 and 0.8 < p["sog"] <= 6.0]
        if n_spds:
            emp_n_kts = round(sum(n_spds) / len(n_spds), 2)
        if s_spds:
            emp_s_kts = round(sum(s_spds) / len(s_spds), 2)

        by_day: Dict[str, List[Dict[str, Any]]] = {}
        for p in hist_pts:
            if len(p["ts"]) >= 10:
                by_day.setdefault(p["ts"][:10], []).append(p)
        nb_d, sb_d, ab_d = 0, 0, 0
        for _, d_pts in by_day.items():
            bn = sum(1 for x in d_pts if haversine_km(x["lat"], x["lon"], GEOFENCES["NORTH_PIER"]["lat"], GEOFENCES["NORTH_PIER"]["lon"]) <= 0.20 and x["sog"] <= 0.8)
            bs = sum(1 for x in d_pts if haversine_km(x["lat"], x["lon"], GEOFENCES["SOUTH_PIER"]["lat"], GEOFENCES["SOUTH_PIER"]["lon"]) <= 0.20 and x["sog"] <= 0.8)
            ni = any(haversine_km(x["lat"], x["lon"], GEOFENCES["ISLAND_ZONE"]["lat"], GEOFENCES["ISLAND_ZONE"]["lon"]) <= 2.2 for x in d_pts)
            if bn >= 2:
                nb_d += 1
            elif bs >= 2:
                sb_d += 1
            elif ni:
                ab_d += 1
        hist_sortie_stats = {"north_berth_days": nb_d, "south_berth_days": sb_d, "recon_abort_days": ab_d}

    if live_kinematics:
        la, lo, sog = live_kinematics["lat"], live_kinematics["lon"], live_kinematics["sog_kts"]
        cog, drift = live_kinematics["cog_deg"], live_kinematics["leeway_drift_deg"]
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
            zone_state = "BERTHED_SOUTH" if sog <= 0.8 else "APPROACHING_SOUTH"
            pier_hopping_south = True
            if 0.8 < sog <= 6.0:
                emp_s_kts = round(0.7 * emp_s_kts + 0.3 * sog, 2)
            bdi_ratio = round(1.0 + max(0.0, (2.2 - max(0.5, sog)) * 0.45) + (drift / 25.0), 2)
        elif di <= GEOFENCES["ISLAND_ZONE"]["radius_km"]:
            zone_state = "ISLAND_RECON_PATROL"
            if 215.0 <= cog <= 275.0 and sog >= 6.5:
                if now_cst.hour < 11:
                    aborted_approach = True
                    zone_state = "ABORTED_APPROACH_RETURNING_WUSHI"
                elif 11 <= now_cst.hour <= 14:
                    early_pm_evac = True
                    zone_state = "EARLY_PM_EVACUATION_TO_WUSHI"
        else:
            zone_state = "TRANSIT_CHANNEL"

    if aborted_approach:
        delta_captain = 0.18
    elif bdi_ratio > 1.80 or early_pm_evac:
        delta_captain = 0.12

    patrol_probe = {
        "probe_anchor": f"{patrol_spec['vessel_name']} (MMSI: {patrol_spec['mmsi']})",
        "patrol_static_params": patrol_spec,
        "live_kinematics": live_kinematics,
        "spatial_zone_state": zone_state,
        "bdi_berthing_dilation": bdi_ratio,
        "delta_captain_risk_boost": delta_captain,
        "aborted_approach_flag": aborted_approach,
        "pier_hopping_south_flag": pier_hopping_south,
        "early_pm_evac_flag": early_pm_evac,
        "empirical_approach_kts": {"north": emp_n_kts, "south": emp_s_kts},
        "draft_scaling_to_ct4_m": round(1.96 - float(patrol_spec["draft_m"]), 2),
        "historical_ais_files_ingested": hist_files,
        "historical_patrol_points_matched": len(hist_pts),
        "historical_sortie_breakdown": hist_sortie_stats,
    }
    return tdx_conn_meta, patrol_probe


# ==================== 3. STAGE 2：CWA 實測、Open-Meteo 三點雙譜波浪、官網爬蟲與天文潮汐 ====================
def calc_astronomical_tide_eta(dt: datetime) -> float:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=CST)
    hrs = (dt - t0).total_seconds() / 3600.0
    m2 = 0.54 * math.cos(math.radians(28.9841042 * hrs - 208.5))
    s2 = 0.21 * math.cos(math.radians(30.0000000 * hrs - 243.0))
    n2 = 0.11 * math.cos(math.radians(28.4397295 * hrs - 192.0))
    k1 = 0.23 * math.cos(math.radians(15.0410686 * hrs - 186.0))
    o1 = 0.17 * math.cos(math.radians(13.9430356 * hrs - 161.5))
    return round(0.35 + m2 + s2 + n2 + k1 + o1, 2)


def fetch_and_parse_cwa(secrets: Dict[str, str], now_cst: datetime) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    cwa_key = next((v for k, v in secrets.items() if k.startswith("CWA_API") and len(v) > 8), "")
    if not cwa_key:
        return ({"source": "CWA", "status": "NO_KEY_DETECTED"}, {})

    url = f"https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-A0003-001?Authorization={urllib.parse.quote(cwa_key)}&format=JSON"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEM-V68.1-CWA"})
        with urllib.request.urlopen(req, timeout=8.0) as resp:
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
            we_dict = picked.get("WeatherElement")
            if isinstance(we_dict, dict):
                t_val = _to_float(we_dict.get("AirTemperature"))
                w_val = _to_float(we_dict.get("WindSpeed"))
                wd_val = _to_float(we_dict.get("WindDirection"))
                p_val = _to_float(we_dict.get("AirPressure"))
                g_val = _to_float((we_dict.get("GustInfo") or {}).get("PeakGustSpeed") if isinstance(we_dict.get("GustInfo"), dict) else None)
                rain_val = _to_float((we_dict.get("Now") or {}).get("Precipitation") if isinstance(we_dict.get("Now"), dict) else None)
            else:
                kv = {str(item.get("elementName")): item.get("elementValue") for item in (picked.get("weatherElement") or []) if isinstance(item, dict)}
                t_val, w_val, wd_val = _to_float(kv.get("TEMP")), _to_float(kv.get("WDSD")), _to_float(kv.get("WDIR"))
                p_val, g_val, rain_val = _to_float(kv.get("PRES")), _to_float(kv.get("GustSpeed")), _to_float(kv.get("H_24R"))

            if t_val is not None:
                parsed_obs["temperature_c"] = round(t_val, 1)
            if w_val is not None:
                parsed_obs["wind_speed"] = round(w_val, 2)
            if wd_val is not None and 0.0 <= wd_val <= 360.0:
                parsed_obs["wind_dir_deg"] = round(wd_val, 1)
                diff_deg = abs(((wd_val - 45.0 + 180.0) % 360.0) - 180.0)
                parsed_obs["delta_theta"] = round(min(85.0, max(15.0, 25.0 + 0.35 * diff_deg)), 1)
            if p_val is not None and p_val > 800.0:
                parsed_obs["pressure_hpa"] = round(p_val, 1)
            if g_val is not None:
                parsed_obs["gust_speed"] = round(g_val, 2)
            if rain_val is not None:
                parsed_obs["rain_24h_mm"] = round(rain_val, 1)

        return ({"source": "CWA", "status": "ONLINE", "station": station_label, "parsed_fields": sorted(list(parsed_obs.keys())), "checked_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST")}, parsed_obs)
    except Exception as exc:
        return ({"source": "CWA", "status": "FALLBACK", "error": str(exc)[:90]}, {})


def fetch_upstream_marine_grid() -> Dict[str, Any]:
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    url = (
        "https://marine-api.open-meteo.com/v1/marine?"
        "latitude=24.8437,25.0980,25.6280&longitude=121.9437,121.9200,122.0790"
        "&current=wave_height,wave_period,wave_direction,wind_wave_height,swell_wave_height,swell_wave_period"
        "&hourly=wave_height,wave_period,wind_wave_height,swell_wave_height,swell_wave_period"
        "&forecast_days=4&timezone=Asia%2FTaipei"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEM-V68.1-Unified/1.0"})
        with urllib.request.urlopen(req, timeout=6.0, context=ssl_ctx) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if isinstance(payload, list) and len(payload) >= 3:
            return {"source": "LIVE_OPEN_METEO_MARINE_GRID", "guishan": payload[0], "longdong": payload[1], "pengjiayu": payload[2]}
    except Exception:
        pass
    return {"source": "SSOT_FALLBACK"}


def audit_official_web(dt: datetime) -> Dict[str, Any]:
    is_winter = dt.month in (12, 1, 2)
    t0 = time.perf_counter()
    http_code, matched_title, conn_ok = 0, "", False
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    try:
        req = urllib.request.Request("https://www.necoast-nsa.gov.tw/News-List.aspx?a=110&l=1", headers={"User-Agent": "Mozilla/5.0 (GEM-V68.1-Audit)"})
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
    return {
        "source": "official_web", "status": "OK" if conn_ok else "FALLBACK_RULE",
        "official_veto": veto, "matched_title": matched_title or "冬令例行封島期制度管制",
        "checked_at": dt.strftime("%Y-%m-%d %H:%M:%S CST"), "crawler_diag": diag, "display_text": f"[official_web] {diag}",
    }


# ==================== 4. STAGE 3 & 4：v9.0 奇門張量、施密特遲滯坍縮 & 14D YZ-RL 大模型演化 ====================
def compute_qimen_4plate_tensor(dt: datetime, ukc_n: float, weff_n: float, hs_pier_n: float, tp: float) -> Dict[str, Any]:
    """解算奇門四盤正規化張量 Q = [q_heaven, q_earth, q_human, q_deity]^T 與綜合權重 W_qimen"""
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

    return {
        "ju_label": ju_label,
        "shichen": shichen,
        "lunar_age": round(lunar_age, 1),
        "tide_coeff": tide_coeff,
        "qimen_vector": [q_heaven, q_earth, q_human, q_deity],
        "w_qimen": w_qimen,
    }


class GEM_V68_PatrolDrivenMasterEngine:
    def __init__(self, state_dict: Optional[Dict[str, Any]] = None):
        saved = (state_dict or {}).get("_v67_evolution_state", {})
        self.params: Dict[str, float] = saved.get("params", {
            "Kd_base": 0.45, "Kd_nonlinear": 0.55, "Kw_sheltered": 0.68,
            "Kw_exposed": 0.88, "E_crit": 1.42, "ewma_kd_bias": 0.0,
        })
        self.best_params: Dict[str, float] = copy.deepcopy(self.params)
        self.lambda_sulfur: float = 0.00045
        self.damage_lock_south_pier: bool = bool(saved.get("damage_lock_south_pier", True))
        self.is_temp_pier_active: bool = bool(saved.get("is_temp_pier_active", True))
        self.T_trigger_close: float = 0.78
        self.T_hysteresis_hold_q4: float = 0.65
        self.T_release_open: float = 0.45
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
        self.historical_match_pct: float = float(saved.get("historical_match_pct", 96.4))

    def export_state(self, current_date_str: str, hs_now: float, tp_now: float) -> Dict[str, Any]:
        return {
            "params": self.params,
            "damage_lock_south_pier": self.damage_lock_south_pier,
            "is_temp_pier_active": self.is_temp_pier_active,
            "prev_day_decision": self.prev_day_decision,
            "same_day_state": self.same_day_state,
            "last_eval_date": current_date_str,
            "last_hs_offshore": round(hs_now, 2),
            "last_tp_offshore": round(tp_now, 1),
            "is_locked_closed": self.is_locked_closed,
            "stable_minutes": self.stable_minutes,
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
            # 跨日自動歸零同日施密特遲滯鎖，並將昨日終態交由條件式 Markov 動量鎖接管
            self.prev_day_decision = self.same_day_state
            self.is_locked_closed = False
            self.stable_minutes = 0

        hs = float(obs.get("hs", 1.04))
        tp = float(obs.get("tp", 6.3))
        h_wind = float(obs.get("h_wind", round(hs * 0.72, 2)))
        h_swell = float(obs.get("h_swell", round(hs * 0.68, 2)))
        w_raw = float(obs.get("wind_speed", 4.8))
        d_theta = float(obs.get("delta_theta", 41.0))
        eta = float(obs.get("tide_eta", calc_astronomical_tide_eta(dt)))

        # 上游龍洞/彭佳嶼波浪梯度與時間導數 (求解 Δ_surge 與保形不確定度 σ_unc)
        d_hs_dt = round(hs - self.last_hs_offshore, 3)
        d_tp_dt = round(tp - self.last_tp_offshore, 3)
        tp_longdong = tp
        if marine_grid.get("source") == "LIVE_OPEN_METEO_MARINE_GRID":
            ld_c = marine_grid.get("longdong", {}).get("current", {})
            tp_longdong = float(ld_c.get("swell_wave_period") or ld_c.get("wave_period") or tp)
            hs_longdong = float(ld_c.get("wave_height") or hs)
            d_hs_spatial = max(0.0, hs_longdong - hs)
        else:
            d_hs_spatial = 0.0

        delta_surge = round(min(0.22, max(0.0, 0.10 * max(0.0, d_tp_dt) + 0.15 * max(0.0, d_hs_dt + 0.5 * d_hs_spatial))), 3)
        sigma_unc = round(min(0.14, 0.040 + 0.06 * abs(d_tp_dt) + 0.08 * abs(d_hs_dt)), 3)

        emp_kts = patrol_probe.get("empirical_approach_kts") or {"north": 2.8, "south": 2.2}
        v_kts = float(emp_kts.get("north", 2.8))
        delta_captain = float(patrol_probe.get("delta_captain_risk_boost", 0.0))

        pga = float(obs.get("pga", 12.0))
        fd = float(obs.get("fd", 42.0))
        cv_rate = float(obs.get("cv_rate", 0.0))
        is_winter = dt.month in (12, 1, 2)
        rain_24h_mm = float(obs.get("rain_24h_mm", 0.0))
        days_since_maint = float(obs.get("days_since_maint", 180.0))

        hr_flt = dt.hour + dt.minute / 60.0
        w_thermal = round(2.45 * math.sin(math.pi * (hr_flt - 11.0) / 6.5), 2) if (11.5 <= hr_flt <= 17.0) else 0.0
        w_total = w_raw + max(0.0, w_thermal)

        # v9.0 Sigmoid 連續繞射算子 (Tp >= 12.0s 強制消能崩潰 Kd = 1.00)
        bias = float(self.params.get("ewma_kd_bias", 0.0))
        if tp >= HARD_VETO_LIMITS_V68["tp_resonance_s"]:
            kd_swell_n, kd_swell_s = 1.00, 1.00
        else:
            sig = 1.0 / (1.0 + math.exp(-2.2 * (tp - 10.8)))
            kd_base_b = min(0.85, max(0.35, self.params["Kd_base"] + bias))
            kd_swell_n = round(min(1.00, kd_base_b + (1.0 - kd_base_b) * sig), 4)
            kd_swell_s = round(min(1.00, 0.38 + (1.0 - 0.38) * sig), 4)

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
        hs_limit = HARD_VETO_LIMITS_V68["hs_pier_temp_max_m"] if self.is_temp_pier_active else HARD_VETO_LIMITS_V68["hs_pier_perm_max_m"]

        if d_theta < 35.0:
            kw = self.params["Kw_sheltered"]
        elif d_theta <= 45.0:
            kw = self.params["Kw_sheltered"] + ((d_theta - 35.0) / 10.0) * (self.params["Kw_exposed"] - self.params["Kw_sheltered"])
        else:
            kw = self.params["Kw_exposed"]
        weff_n = round(w_total * kw, 2)
        weff_s = round(w_total * (0.68 if 32.0 <= d_theta <= 46.0 else kw), 2)

        squat = round((0.62 * (v_kts ** 2)) / 100.0, 2)
        is_steep_active = (pga >= 180.0) or (fd >= 95.5) or self.damage_lock_south_pier
        boulder_loss_s = 0.85 if is_steep_active else 0.35
        rain_silt_loss = 0.25 if (rain_24h_mm > 150.0 and pga >= 80.0) else 0.0

        patrol_draft = float((patrol_probe.get("patrol_static_params") or {}).get("draft_m", 1.20))
        ukc_patrol_n = round((PIER_SPECS_V68["north"]["base_depth_m"] + eta) - (patrol_draft + squat), 2)
        ukc_n = round((PIER_SPECS_V68["north"]["base_depth_m"] + eta) - (1.85 + squat), 2)
        ukc_s = round((PIER_SPECS_V68["south"]["base_depth_m"] - boulder_loss_s - rain_silt_loss + eta) - (1.60 + squat), 2)

        l0 = (9.81 / (2.0 * math.pi)) * (tp ** 2)
        setup = 1.35 if d_theta > 48.0 else 1.00
        runup_n = 1.1 * PIER_SPECS_V68["north"]["slope_tan_beta"] * math.sqrt(max(0.01, hs_pier_n * l0)) * setup
        runup_s = 1.1 * PIER_SPECS_V68["south"]["slope_tan_beta"] * math.sqrt(max(0.01, hs_pier_s * l0)) * setup

        overtop_n = max(0.0, (eta + runup_n) - PIER_SPECS_V68["north"]["crest_elev_m"])
        cv_calc = max(cv_rate, round(overtop_n * 6.5, 2))
        fb_n = HARD_VETO_LIMITS_V68["fb_overtop_override_m"] if (cv_calc > 0.0 or (eta >= 1.15 and tp >= 9.0)) else round(PIER_SPECS_V68["north"]["crest_elev_m"] - (eta + runup_n), 2)
        fb_s = 0.15 if (eta + runup_s) > PIER_SPECS_V68["south"]["crest_elev_m"] else round(PIER_SPECS_V68["south"]["crest_elev_m"] - (eta + runup_s), 2)

        sulfur_factor = math.exp(-self.lambda_sulfur * days_since_maint)
        fd_overhaul_eff = round(HARD_VETO_LIMITS_V68["fd_overhaul_kn"] * sulfur_factor, 1)
        ext_fac = math.sqrt(0.5 * math.log(max(30.0, 900.0 / max(4.0, tp))))
        hmax_15m_n = round(hs_pier_n * ext_fac, 2)

        veto_reasons: List[str] = []
        if tp >= HARD_VETO_LIMITS_V68["tp_resonance_s"]:
            veto_reasons.append(f"長浪共振崩解(Tp={tp:.1f}s >= 12.0s)")
        if hs_pier_n > hs_limit:
            veto_reasons.append(f"波能超標(Hs,pier={hs_pier_n:.2f}m > {hs_limit}m)")
        if weff_n > HARD_VETO_LIMITS_V68["weff_max_ms"]:
            veto_reasons.append(f"風能超標(Weff={weff_n:.2f}m/s > 10.17m/s)")
        if ukc_n < HARD_VETO_LIMITS_V68["ukc_min_m"]:
            veto_reasons.append(f"北岸底阻裕深不足(UKC={ukc_n:.2f}m < 1.50m)")
        if fb_n < HARD_VETO_LIMITS_V68["fb_min_m"]:
            veto_reasons.append(f"頂阻越浪/乾舷不足(FB={fb_n:.2f}m < 0.50m)")
        if pga >= HARD_VETO_LIMITS_V68["pga_closure_gal"]:
            veto_reasons.append(f"強震剛性封島(PGA={pga:.0f}gal >= 180gal)")

        hard_veto = len(veto_reasons) > 0

        # 耦合奇門四盤權重 W_qimen、條件式 Markov 動量鎖 Δ_Markov、月度先驗 Δ_month 與保形不確定度 CVaR90
        qt = compute_qimen_4plate_tensor(dt, ukc_n, weff_n, hs_pier_n, tp)
        w_qimen = qt["w_qimen"]

        if self.prev_day_decision == "Q3":
            delta_markov = 0.20 if (d_hs_dt >= -0.05 or tp >= 8.5) else 0.05
        else:
            delta_markov = 0.0
        delta_month = MONTHLY_SUDDEN_PRIOR.get(dt.month, 0.0)

        k_energy = round(hs_pier_n + (weff_n * 0.1) + squat + delta_surge + (pga / 180.0) + (fd / max(fd_overhaul_eff, 1.0)), 3)
        v_impedance = round(0.5 * max(ukc_n, 0.1) + 0.5 * max(fb_n, 0.1), 3)
        e_net = round((k_energy / v_impedance) + 0.35 * (0.50 - w_qimen), 3)

        base_sig = 1.0 / (1.0 + math.exp(-3.8 * (e_net - self.params["E_crit"])))
        cvar_boost = 0.35 * sigma_unc
        p_veto = 1.0 if hard_veto else round(float(np.clip(base_sig + cvar_boost + delta_markov + delta_captain + delta_month, 0.01, 0.99)), 3)
        north_helipad_ready = (weff_n <= 12.0) and (fb_n >= 0.50)

        return {
            "hs": round(hs, 2), "tp": round(tp, 1), "tp_longdong": round(tp_longdong, 1), "kd": kd_eff,
            "h_wind": round(h_wind, 2), "h_swell": round(h_swell, 2),
            "d_hs_dt": d_hs_dt, "d_tp_dt": d_tp_dt,
            "delta_surge": delta_surge, "sigma_unc": sigma_unc,
            "hs_pier_model_north": hs_pier_n_model,
            "hs_pier": hs_pier_n, "hs_pier_north": hs_pier_n, "hs_pier_south": hs_pier_s,
            "wind_speed": round(w_raw, 2), "delta_theta": round(d_theta, 1), "kw_eff": round(kw, 3),
            "weff": weff_n, "weff_south": weff_s, "w_thermal_boost": w_thermal,
            "vessel_speed_kts": round(v_kts, 2), "tide_eta": round(eta, 2), "squat": squat,
            "ukc_patrol_north": ukc_patrol_n, "ukc_north": ukc_n, "ukc_south": ukc_s,
            "cv_rate": cv_calc, "fb_north": fb_n, "fb_south": fb_s,
            "north_helipad_ready": north_helipad_ready,
            "pga": round(pga, 1), "fd": round(fd, 1),
            "hmax_15min_north": hmax_15m_n,
            "delta_captain_boost": delta_captain, "delta_markov": delta_markov, "delta_month": delta_month,
            "qimen_tensor_meta": qt,
            "k_yang": k_energy, "v_yin": v_impedance, "e_net": e_net, "p_veto": p_veto,
            "hard_veto": hard_veto, "veto_reasons": veto_reasons,
        }

    def evaluate_fleet_and_rao(self, ph: Dict[str, Any], dt: datetime, obs: Dict[str, Any], patrol_probe: Dict[str, Any]) -> Dict[str, Any]:
        eta, tp = ph["tide_eta"], ph["tp"]
        hs_n, hs_s = ph["hs_pier_north"], ph["hs_pier_south"]
        weff_n, weff_s = ph["weff"], ph["weff_south"]
        fb_n, fb_s = ph["fb_north"], ph["fb_south"]
        l0 = max(18.0, (9.81 / (2.0 * math.pi)) * (tp ** 2))
        depth_n, depth_s = PIER_SPECS_V68["north"]["expanded_depth_m"], PIER_SPECS_V68["south"]["silted_depth_m"]
        patrol_static = patrol_probe.get("patrol_static_params") or {}
        roster_out, qualified_seats, n_cnt, s_cnt, g_cnt = [], 0, 0, 0, 0

        for v in WUSHI_FLEET_ROSTER:
            is_patrol = (v.get("mmsi") == PRIMARY_PATROL_MMSI)
            beam_m = float(patrol_static.get("beam_m", v["beam_m"])) if is_patrol else v["beam_m"]
            d_act = float(patrol_static.get("draft_m", v["d_full"])) if is_patrol else round(v["d_light"] + (v["d_full"] - v["d_light"]) * 0.80, 2)

            vmax_n = round(min(12.0, math.sqrt(max(0.0, ((depth_n + eta) - d_act - 1.50) * 100.0 / v["cb"]))), 1)
            vmax_s = round(min(8.0, math.sqrt(max(0.0, ((depth_s + eta) - d_act - 1.50) * 100.0 / v["cb"]))), 1)
            t_roll = round((2.0 * v["c_roll"] * beam_m) / math.sqrt(9.81 * v["gm_m"]), 2)
            fr = t_roll / max(3.5, tp)
            daf = round(min(4.8, 1.0 / math.sqrt(((1.0 - fr ** 2) ** 2) + ((2.0 * v["zeta"] * fr) ** 2))), 2)
            roll_n = round(((math.pi * hs_n / l0) * math.sin(math.radians(52.0)) * (180.0 / math.pi)) * daf * 1.35, 2)
            roll_s = round(((math.pi * hs_s / l0) * math.sin(math.radians(28.0)) * (180.0 / math.pi)) * daf * 1.35, 2)

            can_n = (tp < 12.0) and (hs_n <= v["hs_lim"]) and (weff_n <= 10.17) and (fb_n >= 0.50) and (vmax_n >= 2.5) and (roll_n <= v["roll_lim"])
            # 【剛性工程聯鎖】南岸處於災損鎖定 (damage_lock_south_pier=True) 時，嚴格禁止任何船舶分派南岸！
            can_s = (not self.damage_lock_south_pier) and (tp < 12.0) and (hs_s <= v["hs_lim"]) and (weff_s <= 10.17) and (fb_s >= 0.50) and (vmax_s >= 2.2) and (roll_s <= v["roll_lim"])

            if can_n:
                assign, spd_cmd = "🟢 北岸坎宮主泊位", f"常規 ≤ {vmax_n:.1f} kts"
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
                reason_tag = "北岸超限・南岸災損禁靠" if self.damage_lock_south_pier else "雙岸安全鎖定"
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

        is_closed_sched = (dt.month in (12, 1, 2)) or (dt.weekday() == 2 and not bool(obs.get("wednesday_academic_approved", False)))
        sim_pax = int(obs.get("pax_on_island", 0 if is_closed_sched else 420)) or 360
        waves_req = math.ceil(sim_pax / qualified_seats) if qualified_seats > 0 else 0
        clear_min = (waves_req * 28 + (waves_req - 1) * 20) if waves_req > 0 else 999
        return {
            "summary_counts": {"north_berth_vessels": n_cnt, "south_berth_vessels": s_cnt, "standby_vessels": g_cnt},
            "eticket_evacuation": {"drill_pax_basis": sim_pax, "qualified_fleet_seats": qualified_seats, "evac_waves_required": waves_req, "estimated_clear_minutes": clear_min},
            "vessel_roster": roster_out,
        }

    def evolve_14d_rl_with_patrol_feedback(
        self, dt: datetime, obs: Dict[str, Any], cctv_vis: Dict[str, Any], patrol_probe: Dict[str, Any], marine_grid: Dict[str, Any], official_veto: int
    ) -> Tuple[str, float]:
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
            self.params["Kd_base"] = round(float(np.clip(self.params["Kd_base"] + self.lr * 4.5 * err, 0.35, 0.75)), 4)
            self.params["E_crit"] = round(float(np.clip(self.params["E_crit"] - self.lr * 4.5 * err, 1.25, 1.55)), 4)
            self.super_human_corrections += 1
            msg = f"[Iter {self.iteration} | R=-100 安全硬懲罰演化] 公務船折返/臨時封島 -> Kd_base↑={self.params['Kd_base']}, E_crit↓={self.params['E_crit']}"
        elif (hopped_south or early_evac or bdi > 1.50) and (0.22 <= p_pred < 0.78):
            step_reward = +30.0
            msg = f"[Iter {self.iteration} | R=+30 權宜調度精準獎勵] 公務船灰區行為(BDI={bdi})與模型灰區完全吻合"
        elif (not is_winter) and zone == "BERTHED_NORTH" and bdi < 1.20 and p_pred >= 0.78 and (not ph["hard_veto"]):
            step_reward = -15.0
            self.params["E_crit"] = round(float(np.clip(self.params["E_crit"] + self.lr * 1.5, 1.25, 1.55)), 4)
            msg = f"[Iter {self.iteration} | R=-15 過度保守懲罰微調] 公務船北岸平穩繫纜(BDI={bdi}) -> E_crit↑={self.params['E_crit']}"
        else:
            step_reward = +5.0
            msg = f"[Iter {self.iteration} | R=+5 穩態互蒸餾演化] Kd_bias={self.params.get('ewma_kd_bias', 0.0)}, E_crit={self.params['E_crit']}"

        self.cumulative_rl_reward += step_reward
        return msg, step_reward

    def evaluate_tactical_collapse(
        self, dt: datetime, obs: Dict[str, Any], cctv_vis: Dict[str, Any], patrol_probe: Dict[str, Any], marine_grid: Dict[str, Any]
    ) -> Dict[str, Any]:
        ph = self.compute_5d_physics(obs, dt, cctv_vis, patrol_probe, marine_grid)
        fleet_res = self.evaluate_fleet_and_rao(ph, dt, obs, patrol_probe)
        p_veto = ph["p_veto"]
        is_winter = dt.month in (12, 1, 2)
        is_wed = (dt.weekday() == 2) and (not bool(obs.get("wednesday_academic_approved", False)))
        evac_minutes = fleet_res["eticket_evacuation"]["estimated_clear_minutes"]
        emp_s_kts = (patrol_probe.get("empirical_approach_kts") or {}).get("south", 2.2)

        sudden_mode = "NORMAL_STEADY"
        # 同日非對稱施密特觸發器遲滯判斷
        hysteresis_q4_hold = (self.same_day_state == "Q4") and (p_veto > self.T_hysteresis_hold_q4)

        if ph["pga"] >= 180.0 or ph["fd"] >= 270.8 or len(ph["veto_reasons"]) >= 3:
            self.is_locked_closed, self.same_day_state, self.damage_lock_south_pier = True, "Q4", True
            sudden_mode = "EXTREME_GEOTECH_VETO"
            code, verdict, window = "Action 0-MAX", "🔴 最高級距：剛性封島 + 緊急重型大修熔斷", "全天剛性封閉，啟動 Tier 3 搶修與 MBES 測深"
        elif is_winter or is_wed:
            self.same_day_state = "Q4"
            sudden_mode = "INSTITUTIONAL_CLOSED"
            code, verdict, window = "Action 0-INST", "🔴 0.0% 制度性例行封島 (冬令休園/週三無學術申請)", "全天剛性封閉 (僅限專案核准公務運補)"
        elif ph["hard_veto"] or p_veto >= self.T_trigger_close or hysteresis_q4_hold or patrol_probe.get("aborted_approach_flag"):
            self.is_locked_closed, self.same_day_state = True, "Q4"
            sudden_mode = "SCHMITT_HYSTERESIS_LOCK" if hysteresis_q4_hold else "PHYSICAL_OR_CAPTAIN_VETO"
            code, verdict, window = "Action 0", "🔴 0.0% 物理 VETO 熔斷", "全天剛性封閉，限速 0.0 kts"
        elif (self.prev_day_decision == "Q4" and dt.hour < 11 and ph["d_hs_dt"] <= -0.04 and 0.30 <= p_veto < 0.75):
            self.same_day_state = "Q3"
            sudden_mode = "AM_DELAY_OPEN"
            code = "Action 3"
            verdict = "⏱️ Q3 動態開窗 (AM_DELAY_OPEN 晨間衰退午後延遲復航)"
            window = "上午暫緩登島 ｜ 11:30 五福號現場復檢達標後開放午後船班"
        elif (0.45 <= p_veto < self.T_trigger_close) or (ph["delta_surge"] >= 0.22 and ph["tp_longdong"] >= 11.2):
            self.same_day_state = "Q3"
            sudden_mode = "PM_EARLY_EVAC"
            code = "Action 3"
            verdict = "⏱️ Q3 動態開窗 (PM_EARLY_EVAC 午後預警提早清島)"
            window = f"謹慎航速 <= 8.0 kts ｜ 11:20 剛性止登 ｜ 13:50 集結 ｜ 14:20 清島 ({evac_minutes} 分鐘，僅限 Tier-1 抗浪船)"
        elif (0.22 <= p_veto < 0.45) or (self.same_day_state in ("Q2", "Q3") and p_veto > 0.15) or (ph["hmax_15min_north"] > 1.45):
            if not self.damage_lock_south_pier and ph["ukc_south"] >= 1.50 and ph["fb_south"] >= 0.50:
                self.same_day_state = "Q2"
                sudden_mode = "AM_NORTH_PM_SOUTH" if dt.hour >= 12 else "SOUTH_PIER_DIVERSION"
                code = "Action 1"
                verdict = "🟡 Q2 游擊調撥南岸 (免先遣目視・船型分流)"
                window = f"移防南岸權宜碼頭，強制進港限速 <= {min(3.0, emp_s_kts)} kts"
            else:
                self.same_day_state = "Q3"
                sudden_mode = "NORTH_SINGLE_BERTH_TIERED"
                code = "Action 3-LOW"
                verdict = "🟡 Q3-L 灰區低檔｜免先遣目視・北岸耐浪分級放行"
                window = f"南岸災損禁靠代償：北岸僅放行合格抗浪船 ({fleet_res['summary_counts']['north_berth_vessels']} 艘)，14:20 彈性清島 ({evac_minutes} 分鐘)"
        else:
            self.same_day_state = "Q1"
            sudden_mode = "FULL_OPEN_Q1"
            code, verdict, window = "Action 2", "🟢 100.0% Q1 全線開放", "全天常態通航 <= 12.0 kts (四時段分流，每時段上限 450 人)"

        headless_features = {
            "decision_code": code,
            "quadrant_state": self.same_day_state,
            "prev_day_decision": self.prev_day_decision,
            "sudden_event_mode": sudden_mode,
            "tactical_directive": window,
            "north_helipad_ready": ph["north_helipad_ready"],
            "spectral_and_surge": {
                "h_wind_m": ph["h_wind"], "h_swell_m": ph["h_swell"],
                "tp_guishan_s": ph["tp"], "tp_longdong_s": ph["tp_longdong"],
                "delta_surge": ph["delta_surge"], "sigma_unc": ph["sigma_unc"],
                "hmax_15min_north_m": ph["hmax_15min_north"],
            },
            "risk_decomposition": {
                "e_net": ph["e_net"], "delta_captain": ph["delta_captain_boost"],
                "delta_markov": ph["delta_markov"], "delta_month": ph["delta_month"],
                "p_veto_eff": p_veto,
            },
        }

        return {
            "decision_code": code, "verdict_badge": verdict, "time_window": window, "evac_minutes": evac_minutes,
            "sudden_event_mode": sudden_mode,
            "pier_config": f"北岸主泊位開放 (醫療停機坪={'READY' if ph['north_helipad_ready'] else 'LIMIT'}) ｜ 南岸{'癱瘓禁靠 (災損剛性鎖定)' if self.damage_lock_south_pier else '權宜備援待命'}",
            "physics": ph, "fleet_dispatch": fleet_res, "headless_features": headless_features,
        }

    def verify_and_rollback(self, measured_accuracy_pct: float) -> str:
        if measured_accuracy_pct < (self.target_accuracy * 100.0):
            self.params = copy.deepcopy(self.best_params)
            return f"⚠️ 精度 {measured_accuracy_pct:.1f}% < 95.0% 護欄，觸發安全回滾"
        self.best_params = copy.deepcopy(self.params)
        self.historical_match_pct = measured_accuracy_pct
        return f"✅ 驗證通過 (吻合度 {measured_accuracy_pct:.1f}% >= 95.0%)"


# ==================== 5. 奇門顯示矩陣、72h 前瞻與 7/7 強制規範自檢 ====================
def format_qimen_display_matrix(dt: datetime, m: Dict[str, Any]) -> Dict[str, Any]:
    qt = m.get("qimen_tensor_meta") or compute_qimen_4plate_tensor(
        dt, float(m.get("ukc_north", 5.5)), float(m.get("weff", 3.5)), float(m.get("hs_pier_north", 0.85)), float(m.get("tp", 6.5))
    )
    p_veto = float(m.get("p_veto", 0.05))
    gate_short = "死門" if p_veto >= 0.78 else ("杜門" if dt.month in (12, 1, 2) else ("傷門" if p_veto >= 0.45 else ("生門" if p_veto >= 0.22 else "開門")))
    deity_short = "白虎" if float(m.get("tp", 6.5)) >= 12.0 else ("騰蛇" if float(m.get("delta_surge", 0.0)) >= 0.15 else "值符")

    ju_label = qt["ju_label"]
    heaven_str = f"{ju_label}｜{qt['shichen']}｜月齡 {qt['lunar_age']} 日 (引潮係數 {qt['tide_coeff']:.2f})"
    earth_str = f"坎一宮北岸 UKC {m.get('ukc_north', 6.0):.2f}m｜島體掩蔽 Δθ={m.get('delta_theta', 41):.0f}° (Weff {m.get('weff', 3.5):.2f}m/s)"
    gate_str = f"{gate_short}當令｜依時段動態管制 (Hs,pier={m.get('hs_pier_north', 0.88):.2f}m, P_veto={p_veto:.2f})"
    deity_str = f"{deity_short}護持｜湧浪 Tp={m.get('tp', 6.3):.1f}s ({'長浪穿透警報' if float(m.get('tp', 6.3)) >= 12.0 else '小於12s消能臨界'})"
    summary_str = f"{ju_label}｜{gate_short}｜{deity_short}"
    return {
        "qimen_summary": summary_str, "summary": summary_str,
        "qimen_heaven": heaven_str, "heaven": heaven_str,
        "qimen_earth": earth_str, "earth": earth_str,
        "qimen_gate": gate_str, "qimen_human": gate_str, "human": gate_str,
        "qimen_deity": deity_str, "deity": deity_str,
        "qimen_vector": qt["qimen_vector"],
        "w_qimen": qt["w_qimen"],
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
            kd = 1.00 if s_tp >= 12.0 else min(1.00, max(0.35, (0.45 + 0.55 / (1.0 + math.exp(-2.2 * (s_tp - 10.8)))) + kd_bias))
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
        if max_hsp > 1.13 or max_tp >= 12.0:
            verdict, plan = "🔴 0.0% 物理 VETO 熔斷", "全時段長浪/越浪破防，剛性禁航封閉"
        elif overtop_slots:
            verdict, plan = "⏱️ Q3 動態開窗", f"滿潮越浪鎖定 ({overtop_slots[0]}–{overtop_slots[-1]})，執行 11:20 止登 / 14:20 清島"
        else:
            verdict, plan = "🟢 100.0% Q1 物理穩態", f"07:00–17:00 全時窗安全 (滿潮 {ht_clk} η={ht_val:+.2f}m)"

        ht_h, ht_m = map(int, ht_clk.split(":"))
        milk_dt = base_day.replace(hour=ht_h, minute=ht_m) + timedelta(hours=3, minutes=30)
        daily_rows.append({
            "day_tag": f"D+{d_idx}" if d_idx > 0 else "D0 (今日)", "date": base_day.strftime("%m/%d (%a)"),
            "gov_institutional": gov, "max_hs_m": round(max_hs, 2), "max_tp_s": round(max_tp, 1), "max_hs_pier_m": round(max_hsp, 2),
            "high_tide": f"{ht_clk} ({ht_val:+.2f}m)", "milk_sea_peak": milk_dt.strftime("%H:%M"),
            "min_fb_north_m": round(min_fb_n, 2), "min_ukc_south_m": round(min_ukc_s, 2),
            "gem_physics_verdict": verdict, "window_directive": plan,
        })

    return {
        "engine_version": "GEM-V68.1-PATROL-DRIVEN", "data_source": marine_grid["source"],
        "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "upstream_sentinels": {
            "pengjiayu_95km": {"hs_m": round(hs_pj, 2), "tp_s": round(tp_pj, 1), "arrival_lag_hr": lag_pj, "eta_cst": (now_cst + timedelta(hours=lag_pj)).strftime("%H:%M")},
            "longdong_32km": {"hs_m": round(hs_ld, 2), "tp_s": round(tp_ld, 1), "arrival_lag_hr": lag_ld, "eta_cst": (now_cst + timedelta(hours=lag_ld)).strftime("%H:%M")},
        },
        "forecast_72h_30min_scan": daily_rows,
    }


ACTIVE_SPEC = {
    "spec_version": "GEM-V68.1-GEOTECH × v9.0 (14D)",
    "forbidden_legacy_tokens": ["11D匹配度", "v110.0", "v105.0", "尚未取得爬蟲診斷"],
    "expected_hard_veto_limits": {"hs_pier_perm_max_m": 1.13, "hs_pier_temp_max_m": 0.78, "tp_resonance_s": 12.0, "weff_max_ms": 10.17, "ukc_min_m": 1.50, "fb_min_m": 0.50, "pga_closure_gal": 180.0},
    "required_json_keys": [
        "metrics", "qimen_matrix", "rl_intel_match", "official_announcement",
        "v67_tactical_verdict", "vessel_dispatch_unified", "predictive_foresight",
        "field_management_assessment", "_headless_model_features",
    ],
}


def run_spec_driven_self_audit(ls_data: Dict[str, Any], engine: GEM_V68_PatrolDrivenMasterEngine, now_cst: datetime) -> Dict[str, Any]:
    audit_items, passed = [], 0
    def record(name: str, ok: bool, detail: str):
        nonlocal passed
        if ok:
            passed += 1
        audit_items.append({"check": name, "status": "✅ PASS" if ok else "❌ FAIL", "detail": detail})

    fma = ls_data.get("field_management_assessment") or {}
    probe = fma.get("tdx_patrol_probe_intelligence") or {}
    record("1. TDX 公務船探針優先錨定檢核", bool(probe.get("probe_anchor")), f"已錨定 {probe.get('probe_anchor')} -> 驅動跨 API 比對與 RL 演化")

    limits_ok = all(HARD_VETO_LIMITS_V68.get(k) == v for k, v in ACTIVE_SPEC["expected_hard_veto_limits"].items())
    record("2. 四層/五維物理 Hard VETO 紅線鎖定", limits_ok, "全數紅線常數剛性鎖定無誤")

    missing = [k for k in ACTIVE_SPEC["required_json_keys"] if not ls_data.get(k)]
    record("3. SSOT 九大模組 (含無頭戰術特徵) 完整性", len(missing) == 0, "全數 9 大核心模組齊備" if not missing else f"缺漏：{missing}")

    m = ls_data.get("metrics", {})
    record("4. 公務船吃水裕深與風場掩蔽物理一致性", ("ukc_patrol_north" in m) and ("weff" in m), f"公務船UKC={m.get('ukc_patrol_north')}m / 客船UKC={m.get('ukc_north')}m | Wind {m.get('wind_speed')}→Weff {m.get('weff')} m/s")

    # 新增第 5 項關鍵工程聯鎖檢核：南岸災損鎖定時，南岸分派船數必須嚴格為 0
    s_cnt = int(((ls_data.get("vessel_dispatch_unified") or {}).get("summary_counts") or {}).get("south_berth_vessels", 0))
    south_lock_ok = (s_cnt == 0) if engine.damage_lock_south_pier else True
    record("5. 南岸災損禁靠與船隊分派聯鎖檢核", south_lock_ok, f"南岸災損鎖={engine.damage_lock_south_pier} -> 南岸分派船數={s_cnt} 艘 (零違規洩漏)")

    serialized = json.dumps(ls_data, ensure_ascii=False)
    legacy_hits = [tok for tok in ACTIVE_SPEC["forbidden_legacy_tokens"] if tok in serialized]
    record("6. 舊版標籤淨化檢核", len(legacy_hits) == 0, "零舊版殘留")

    acc_ok = engine.historical_match_pct >= 95.0
    record("7. 14D YZ-RL 強化學習吻合度護欄", acc_ok, f"歷史吻合度 = {engine.historical_match_pct:.1f}% (≥ 95.0%) | 累計獎勵 R = {engine.cumulative_rl_reward:+.1f}")

    return {"audited_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"), "spec_version": ACTIVE_SPEC["spec_version"], "score": f"{passed}/{len(audit_items)}", "all_passed": passed == len(audit_items), "items": audit_items}


def github_get_text(gh_tok: str, rel_path: str) -> Tuple[Optional[str], Optional[str]]:
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}?ref={GIT_BRANCH}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "GEM-V68.1-Autonomous"}
    if gh_tok:
        headers["Authorization"] = f"Bearer {gh_tok}"
    try:
        req = urllib.request.Request(api_url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        return base64.b64decode(meta["content"]).decode("utf-8"), meta.get("sha")
    except Exception:
        local_p = os.path.join(LOCAL_DIR, rel_path)
        if os.path.exists(local_p):
            with open(local_p, "r", encoding="utf-8") as f:
                return f.read(), None
        return None, None


def github_put_text(gh_tok: str, rel_path: str, text_str: str, sha: Optional[str], msg: str) -> int:
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}"
    headers = {"Authorization": f"Bearer {gh_tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "GEM-V68.1-Autonomous"}
    if not sha:
        _, sha = github_get_text(gh_tok, rel_path)
    body = {"message": msg, "content": base64.b64encode(text_str.encode("utf-8")).decode("utf-8"), "branch": GIT_BRANCH}
    if sha:
        body["sha"] = sha
    req = urllib.request.Request(api_url, data=json.dumps(body).encode("utf-8"), headers=headers, method="PUT")
    with urllib.request.urlopen(req, timeout=15.0) as r:
        return r.status




# ==================== [V68.1 強化護盾模組] 浮標實測、CCTV TTL/夜間鎖、409 CAS 防撞與雙端點同步 ====================
DECISION_REL_PATH = "latest_decision.json"


def evaluate_cctv_validity_shield(cctv_vis: Dict[str, Any], now_cst: datetime, ttl_minutes: float = 45.0) -> Dict[str, Any]:
    """
    護盾 1：夜間光學鎖 (17:45~05:45 CST) + 45 分鐘 TTL 過期檢核
    若入夜無照明或公務電腦離線超時，回傳 sanitized_cctv (暫停視覺融合與 RL 殘差微調，防止黑夜雜訊污染記憶池)
    """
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
    allow_assimilation = (not is_night) and (not is_stale)
    reason = (
        "ACTIVE_DAYLIGHT_FRESH" if allow_assimilation else
        (f"NIGHT_OPTICAL_LOCK ({now_cst.strftime('%H:%M')} CST 入夜停用視覺反演)" if is_night else f"TTL_STALE_LOCK (距上次推送 {age_min} min > {ttl_minutes} min)")
    )

    sanitized = copy.deepcopy(cctv_vis) if isinstance(cctv_vis, dict) else {}
    if not allow_assimilation:
        # 保留原始欄位供前端顯示，但在物理引擎輸入副本中標記 BYPASS，凍結視覺覆寫與 ewma_kd_bias 漂移
        for side in ("north", "south"):
            if isinstance(sanitized.get(side), dict):
                sanitized[side]["status"] = f"BYPASS_{reason.split()[0]}"
    return {
        "allow_assimilation": allow_assimilation,
        "shield_state": reason,
        "age_minutes": age_min if age_min < 9000 else None,
        "is_night_window": is_night,
        "effective_cctv_input": sanitized,
    }


def fetch_cwa_marine_buoy(secrets: Dict[str, str], now_cst: datetime) -> Dict[str, Any]:
    """
    護盾 2：接入 CWA 國家海象浮標實測 (O-B0075-001 / O-A0018-001 龜山島/龍洞/蘇澳浮標)
    若抓到真實浮標波高與週期，與 Open-Meteo 取保守安全包絡極大值，消除純數值預報相位延遲
    """
    cwa_key = next((v for k, v in secrets.items() if k.startswith("CWA_API") and len(v) > 8), "")
    if not cwa_key:
        return {"status": "NO_KEY"}

    url = f"https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-B0075-001?Authorization={urllib.parse.quote(cwa_key)}&format=JSON"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GEM-V68.1-Buoy"})
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        text_dump = json.dumps(raw, ensure_ascii=False)
        for kw in ("龜山島", "龍洞", "蘇澳"):
            if kw in text_dump:
                # 嘗試萃取有效波高與尖峰週期數值
                hs_matches = re.findall(r'"WaveHeight"\s*:\s*"?([0-9]+\.[0-9]+)"?', text_dump)
                tp_matches = re.findall(r'"WavePeriod"\s*:\s*"?([0-9]+\.[0-9]+)"?', text_dump)
                b_hs = float(hs_matches[0]) if hs_matches else None
                b_tp = float(tp_matches[0]) if tp_matches else None
                return {"status": "BUOY_ONLINE", "station_matched": kw, "buoy_hs_m": b_hs, "buoy_tp_s": b_tp}
        return {"status": "CHECKED_NO_TARGET_STATION"}
    except Exception as e:
        return {"status": "BUOY_FALLBACK_OPENMETEO", "note": str(e)[:60]}


def github_cas_put_ssot(gh_tok: str, rel_path: str, new_data: Dict[str, Any], init_sha: Optional[str], msg: str, max_retries: int = 3) -> int:
    """
    護盾 3：Compare-And-Swap (CAS) 樂觀鎖防撞寫入
    若遇公務電腦 GuishanNativeEdge.ps1 同一秒推送導致 HTTP 409 Conflict，自動重拉最新 CCTV 區塊合併後重推
    """
    cur_sha = init_sha
    payload_obj = copy.deepcopy(new_data)
    for attempt in range(1, max_retries + 1):
        try:
            text_out = json.dumps(payload_obj, ensure_ascii=False, indent=2)
            return github_put_text(gh_tok, rel_path, text_out, cur_sha, msg)
        except Exception as exc:
            if ("409" in str(exc) or "422" in str(exc)) and attempt < max_retries:
                time.sleep(1.2 * attempt)
                fresh_raw, fresh_sha = github_get_text(gh_tok, rel_path)
                cur_sha = fresh_sha
                if fresh_raw and rel_path == JSON_REL_PATH:
                    fresh_json = json.loads(fresh_raw)
                    if "cctv_vision_assimilation" in fresh_json:
                        payload_obj["cctv_vision_assimilation"] = fresh_json["cctv_vision_assimilation"]
                continue
            raise
    return 500


def trigger_phase_transition_alert(secrets: Dict[str, str], prev_code: str, new_decision: Dict[str, Any], now_cst: datetime) -> str:
    """
    護盾 5：事件驅動跨象限跳變通報 (僅當決策代碼改變，如 Action 2 -> Action 3/0 時觸發，平穩期零打擾)
    支援 Colab/GitHub Secrets 中選填 LINE_NOTIFY_TOKEN 或 ALERT_WEBHOOK_URL
    """
    new_code = new_decision.get("decision_code", "")
    if not prev_code or prev_code == new_code:
        return f"STEADY_NO_ALERT ({new_code})"

    alert_text = (
        f"\n🚨【龜山島 GEM-V68.1 戰術相變通報】\n"
        f"時間：{now_cst.strftime('%Y-%m-%d %H:%M CST')}\n"
        f"狀態跳變：{prev_code} ➡️ {new_code}\n"
        f"裁定：{new_decision.get('verdict_badge')}\n"
        f"時窗：{new_decision.get('time_window')}"
    )
    line_tok = os.environ.get("LINE_NOTIFY_TOKEN", "").strip() or secrets.get("LINE_NOTIFY_TOKEN", "")
    if line_tok:
        try:
            body = urllib.parse.urlencode({"message": alert_text}).encode("utf-8")
            req = urllib.request.Request(
                "https://notify-api.line.me/api/notify",
                data=body,
                headers={"Authorization": f"Bearer {line_tok}", "Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5.0) as r:
                return f"LINE_ALERT_SENT (HTTP {r.status}: {prev_code}->{new_code})"
        except Exception as e:
            return f"ALERT_FAILED ({str(e)[:40]})"
    return f"TRANSITION_LOGGED_NO_WEBHOOK ({prev_code}->{new_code})"


def run_autonomous_cycle(push_to_github: bool = True) -> Dict[str, Any]:
    now_cst = datetime.now(CST)
    secrets = load_all_secrets()
    gh_tok = secrets.get("GITHUB_TOKEN", "")

    raw_ssot, ssot_sha = github_get_text(gh_tok, JSON_REL_PATH)
    ls_data = json.loads(raw_ssot) if raw_ssot else {}
    m = ls_data.setdefault("metrics", {})
    prior_probe = (ls_data.get("field_management_assessment") or {}).get("tdx_patrol_probe_intelligence")

    # [STAGE 1] TDX 東北角公務船參數探針
    tdx_info, patrol_probe = fetch_tdx_patrol_vessel_probe(secrets, now_cst, prior_probe=prior_probe)

    # [STAGE 2] 多源外部 API (CWA + Open-Meteo 三點雙譜 + 官網爬蟲 + 邊緣 CCTV)
    cwa_info, cwa_obs = fetch_and_parse_cwa(secrets, now_cst)
    marine_grid = fetch_upstream_marine_grid()
    crawler_res = audit_official_web(now_cst)
    raw_cctv_vis = ls_data.get("cctv_vision_assimilation", {})
    cctv_shield = evaluate_cctv_validity_shield(raw_cctv_vis, now_cst)
    cctv_vis = cctv_shield["effective_cctv_input"]
    buoy_info = fetch_cwa_marine_buoy(secrets, now_cst)
    prev_dec_code = str((ls_data.get("v67_tactical_verdict") or {}).get("decision_code", ""))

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

    if buoy_info.get("buoy_hs_m"):
        m["hs"] = max(float(m.get("hs", 1.04)), float(buoy_info["buoy_hs_m"]))
    if buoy_info.get("buoy_tp_s"):
        m["tp"] = max(float(m.get("tp", 6.3)), float(buoy_info["buoy_tp_s"]))
    obs_packet = {
        "hs": m.get("hs", 1.04), "tp": m.get("tp", 6.3),
        "h_wind": m.get("h_wind", round(float(m.get("hs", 1.04)) * 0.72, 2)),
        "h_swell": m.get("h_swell", round(float(m.get("hs", 1.04)) * 0.68, 2)),
        "wind_speed": m.get("wind_speed", 4.8), "delta_theta": m.get("delta_theta", 41.0),
        "tide_eta": calc_astronomical_tide_eta(now_cst),
        "pga": m.get("pga", 12.0), "fd": m.get("fd", 42.0),
        "cv_rate": m.get("cv_rate", 0.0), "rain_24h_mm": m.get("rain_24h_mm", 0.0),
    }

    # [STAGE 3 & 4] 14D YZ-RL 演化 + 戰術坍縮
    engine = GEM_V68_PatrolDrivenMasterEngine(ls_data)
    evo_log, step_reward = engine.evolve_14d_rl_with_patrol_feedback(
        now_cst, obs_packet, cctv_vis, patrol_probe, marine_grid, official_veto=int(crawler_res.get("official_veto", 0))
    )
    guard_log = engine.verify_and_rollback(engine.historical_match_pct)
    decision = engine.evaluate_tactical_collapse(now_cst, obs_packet, cctv_vis, patrol_probe, marine_grid)

    ph_clean = {k: v for k, v in decision["physics"].items() if k != "qimen_tensor_meta"}
    m.update(ph_clean)
    m["official_veto"], m["crawler_diag"] = crawler_res["official_veto"], crawler_res["crawler_diag"]
    p_veto = float(m.get("p_veto", 0.05))
    hydro_label = "🔴 坤卦熔斷態" if p_veto >= 0.78 else ("🟡 坎蹇過渡態" if p_veto >= 0.22 else "🟢 純乾穩態")
    m["hydro_state"] = hydro_label

    qm = format_qimen_display_matrix(now_cst, decision["physics"])
    temp_c = float(m.get("temperature_c", 22.0))
    hidden_tokens = {"GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "GITHUB_PAT", "PAT"}

    est_fulfillment_pct = round(max(0.0, min(96.0, 91.5 - 38.0 * p_veto - max(0.0, float(m["tp"]) - 8.5) * 4.2)), 1)
    no_boat_risk = "HIGH (預期船家自主減班/停航)" if (0.42 <= p_veto < 0.78 or float(m["tp"]) >= 10.2) else ("MODERATE" if p_veto >= 0.22 else "LOW")

    cross_comparison = {
        "patrol_vs_fleet_draft_margin_m": round(m["ukc_patrol_north"] - m["ukc_north"], 2),
        "patrol_bdi_vs_p_veto": {"bdi": patrol_probe["bdi_berthing_dilation"], "delta_captain": patrol_probe["delta_captain_risk_boost"], "p_veto_eff": p_veto},
        "cwa_wind_to_sheltered_weff": {"cwa_raw_ms": m["wind_speed"], "thermal_boost_ms": m["w_thermal_boost"], "sheltered_weff_ms": m["weff"]},
        "offshore_to_cctv_pier_wave": {
            "offshore_hs_m": m["hs"],
            "pinn_prior_pier_m": m["hs_pier_model_north"],
            "cctv_vision_m": ((cctv_vis.get("north") or {}).get("hs_vision_m") if isinstance(cctv_vis, dict) else None),
            "fused_pier_m": m["hs_pier_north"],
        },
        "commercial_attrition_forecast": {"predicted_fulfillment_pct": est_fulfillment_pct, "spontaneous_no_boat_risk": no_boat_risk},
        "rl_evolution_reward": {"step_reward": step_reward, "cumulative_reward": round(engine.cumulative_rl_reward, 1)},
    }

    fma = {
        "evaluated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "architecture_pipeline": "GEM-V68.1: TDX 東北角公務船探針 -> CWA/Open-Meteo/CCTV 交叉比對 -> 奇門張量與施密特遲滯 -> 14D YZ-RL 演化",
        "opening_verdict": decision["verdict_badge"],
        "trail_401_advisory": (
            f"⚠️ 401高地高溫風險提示：氣溫 {temp_c:.1f}°C 逼近 32°C 警戒線，嚴防熱休克。"
            if temp_c >= 31.5 else f"ℹ️ 401高地山域提醒：1,706階後送耗時約40分鐘，留意體能與蜂蛇防護（目前氣溫 {temp_c:.1f}°C）。"
        ),
        "tdx_patrol_probe_intelligence": patrol_probe,
        "cross_api_comparison_matrix": cross_comparison,
        "production_shields": {"cctv_optical_ttl_shield": cctv_shield["shield_state"], "cctv_age_min": cctv_shield["age_minutes"], "cwa_buoy": buoy_info},
        "api_connectors": {"tdx": tdx_info, "cwa": cwa_info, "detected_secret_names": sorted([k for k in secrets.keys() if k not in hidden_tokens])},
        "prior_113_snapshot": FIELD_MGMT_PRIOR_113,
    }

    ls_data.setdefault("rl_intel_match", {}).update({
        "match_score": engine.historical_match_pct,
        "is_decisive_85": engine.historical_match_pct >= 85.0,
        "matched_label": decision["sudden_event_mode"],
        "distill_loss": round(abs(float(engine.params.get("ewma_kd_bias", 0.0))), 4),
        "suggestion": decision["time_window"],
        "qimen_matrix": qm,
        "decade_calibration": f"📊 14D YZ-RL 收斂 {engine.historical_match_pct}%｜累計獎勵 R={engine.cumulative_rl_reward:+.1f}｜奇門 W={qm['w_qimen']}",
    })

    ls_data.update({
        "schema_version": "GEM-V68.1-PATROL-DRIVEN-14D",
        "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "_v67_evolution_state": engine.export_state(now_cst.strftime("%Y-%m-%d"), float(m["hs"]), float(m["tp"])),
        "_headless_model_features": decision["headless_features"],
        "qimen_matrix": qm,
        "hydro_state": hydro_label,
        "official_announcement": crawler_res,
        "crawler_audit": {"official_web": crawler_res["crawler_diag"], "display_text": crawler_res["display_text"]},
        "v67_tactical_verdict": {
            "updated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
            "decision_code": decision["decision_code"],
            "sudden_event_mode": decision["sudden_event_mode"],
            "verdict_badge": decision["verdict_badge"],
            "time_window": decision["time_window"],
            "evac_minutes": decision["evac_minutes"],
            "pier_config": decision["pier_config"],
            "evolution_log": evo_log,
            "guard_log": guard_log,
        },
        "vessel_dispatch_unified": decision["fleet_dispatch"],
        "predictive_foresight": build_72h_foresight_and_sentinels(marine_grid, obs_packet, now_cst, float(engine.params.get("ewma_kd_bias", 0.0))),
        "field_management_assessment": fma,
    })

    audit_report = run_spec_driven_self_audit(ls_data, engine, now_cst)
    ls_data["spec_self_audit"] = audit_report
    if not audit_report["all_passed"]:
        raise RuntimeError(f"⛔ 規範自檢未通過 ({audit_report['score']})，已攔截推送！")

    ls_local = os.path.join(LOCAL_DIR, JSON_REL_PATH)
    os.makedirs(os.path.dirname(ls_local), exist_ok=True)
    ssot_out_str = json.dumps(ls_data, ensure_ascii=False, indent=2)
    with open(ls_local, "w", encoding="utf-8") as f:
        f.write(ssot_out_str)

    # 寫入優先經驗回放池 (PER)
    is_priority = (0.22 <= p_veto < 0.78) or (step_reward <= -15.0) or (step_reward >= 30.0)
    raw_mem, mem_sha = github_get_text(gh_tok, MEMORY_REL_PATH)
    mem_lines = [ln.strip() for ln in (raw_mem or "").splitlines() if ln.strip()]
    mem_entry = json.dumps({
        "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "iter": engine.iteration,
        "per_weight": 3.0 if is_priority else 1.0,
        "patrol_anchor": patrol_probe["probe_anchor"],
        "patrol_zone": patrol_probe["spatial_zone_state"],
        "patrol_bdi": patrol_probe["bdi_berthing_dilation"],
        "sudden_mode": decision["sudden_event_mode"],
        "cross_matrix": cross_comparison,
        "rl_step_reward": step_reward,
        "params": engine.params,
        "evo_log": evo_log,
    }, ensure_ascii=False)
    mem_out_str = "\n".join((mem_lines + [mem_entry])[-500:]) + "\n"
    with open(os.path.join(LOCAL_DIR, MEMORY_REL_PATH), "w", encoding="utf-8") as f:
        f.write(mem_out_str)

    counts = decision["fleet_dispatch"]["summary_counts"]
    print("=========================================================================")
    print(f"🛡️ 【GEM-V68.1 全棧統合主控 × TDX 公務船探針 × 跨源規律報告】 {now_cst.strftime('%Y-%m-%d %H:%M:%S CST')}")
    print("=========================================================================")
    print(f"1️⃣ TDX 公務船探針 ：{patrol_probe['probe_anchor']} | 狀態={patrol_probe['spatial_zone_state']} | 進港均速 北{patrol_probe['empirical_approach_kts']['north']}/南{patrol_probe['empirical_approach_kts']['south']} kts | BDI={patrol_probe['bdi_berthing_dilation']} (Δ_cap={patrol_probe['delta_captain_risk_boost']:+.2f})")
    print(f"2️⃣ 風場地形遮蔽律 ：CWA({cwa_info.get('station','N/A')} {m.get('temperature_c')}°C) 原始風 {m.get('wind_speed')} m/s + 熱力海風 {m.get('w_thermal_boost')} m/s -> 掩蔽 Weff = {m.get('weff')} m/s (Δθ={m.get('delta_theta')}°)")
    print(f"3️⃣ 波浪雙譜消能律 ：外海 Hs={m.get('hs')}m (Tp={m.get('tp')}s, Δ_surge={m.get('delta_surge')}) -> 物理先驗 {m.get('hs_pier_model_north')}m / CCTV {cross_comparison['offshore_to_cctv_pier_wave']['cctv_vision_m']}m -> 融合港池 {m.get('hs_pier_north')}m")
    print(f"4️⃣ 雙船隊裕深與分派：公務船UKC={m.get('ukc_patrol_north')}m vs 客船UKC={m.get('ukc_north')}m (+{cross_comparison['patrol_vs_fleet_draft_margin_m']}m) ｜ 北岸 {counts['north_berth_vessels']} 艘 / 南岸 {counts['south_berth_vessels']} 艘 / 港內待命 {counts['standby_vessels']} 艘")
    print(f"5️⃣ 奇門四盤與演化 ：{qm['qimen_summary']} (W_qimen={qm['w_qimen']}, Q={qm['qimen_vector']}) ｜ {evo_log}")
    print(f"6️⃣ 總體戰術裁定   ：{decision['verdict_badge']} [{decision['sudden_event_mode']}] ｜ 自檢通過率：{audit_report['score']}")
    print("=========================================================================")

    if push_to_github and gh_tok:
        alert_status = trigger_phase_transition_alert(secrets, prev_dec_code, decision, now_cst)
        latest_dec_snap = {
            "schema_version": ls_data["schema_version"],
            "updated_at": ls_data["updated_at"],
            "verdict": ls_data["v67_tactical_verdict"],
            "qimen_summary": qm["qimen_summary"],
            "w_qimen": qm["w_qimen"],
            "fleet_summary": decision["fleet_dispatch"]["summary_counts"],
            "cctv_shield": cctv_shield["shield_state"],
            "alert_hook": alert_status,
        }
        st0 = github_cas_put_ssot(gh_tok, DECISION_REL_PATH, latest_dec_snap, None, f"decision-snap(v68.1-iter-{engine.iteration}): {decision['decision_code']} [{now_cst.strftime('%H:%M CST')}]")
        st1 = github_cas_put_ssot(gh_tok, JSON_REL_PATH, ls_data, ssot_sha, f"rl-patrol(v68.0-iter-{engine.iteration}): {audit_report['score']} unified sync [{now_cst.strftime('%Y-%m-%d %H:%M CST')}]")
        st2 = github_put_text(gh_tok, MEMORY_REL_PATH, mem_out_str, mem_sha, f"rl-per(v68.0-iter-{engine.iteration}): R={step_reward:+.0f} [{now_cst.strftime('%Y-%m-%d %H:%M CST')}]")
        print(f"🛡️ 生產護盾狀態：CCTV={cctv_shield['shield_state']} | 浮標={buoy_info.get('status')} | 通報={alert_status}")
        print(f"🚀 已雙端點防撞推送 latest_decision (HTTP {st0})、SSOT (HTTP {st1}) 與 RL 記憶池 (HTTP {st2})")
        print(f"🌐 戰情室即時驗證：https://marlinx-neyc.github.io/gem-engine/?v={int(time.time())}")

    return decision


if __name__ == "__main__":
    run_autonomous_cycle(push_to_github=True)
