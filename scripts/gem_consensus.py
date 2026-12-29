# scripts/gem_consensus.py
# GEM Engine v108.3 — 龜山島海事戰術四維矛盾辯證仲裁器（114 年回測校準定案版）
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

CST = timezone(timedelta(hours=8))

# === 1. 全域實證常數（依 113–115 年統計表與 2020–2025 管理日誌校準）===
TARGET_GOV_MMSI = "416017708"        # 東北角五福號公務船
SOUTH_PIER_REPAIR_END = "2027-02-28" # 民國 116/02/28 南岸災損預計完工

# GEM-V210 基礎物理防線 vs. 單岸動態收緊
BASE_LIMITS = {"hs_max": 1.20, "gust_max": 10.80, "ukc_min": 1.50, "fb_min": 0.50, "tp_max": 12.0}
SINGLE_PIER_LIMITS = {"hs_max": 1.00, "gust_max": 9.80, "ukc_min": 1.50, "fb_min": 0.50, "tp_max": 10.5}

# 114 年真實碼頭停留時間 (dwell_min) 基準：IQR 85–100 min，中位數 92 min
DWELL_SHORT_RETREAT_MIN = 60.0   # < 60 分鐘視為「搶靠快撤」異常（僅提醒不直接 Veto）
EARLY_EXIT_HHMM = "13:30"        # 有效營運日末班早於 13:30 視為午後收班
HIDDEN_GRAY_CONV_RATIO = 0.38    # 114 年回測校準：由 0.25 調至 0.38（涵蓋 2025-05-24 與 2025-11-20）
AIS_STALE_SEC = 1200             # > 20 分鐘未回報視為訊號逾時

# 非海象硬隔離白名單（嚴禁寫入 11D/14D 物理例外向量庫）
ADMIN_BLOCK_KEYWORDS = ("修繕", "現勘", "中元", "普渡", "防疫", "無學", "週三例行", "無船班")

# 四維動態加權（僅在第一層 Hard Veto 未觸發時執行）
WEIGHTS = {
    "human_ais": 0.45,   # 人盤：五福號 + 賞鯨船隊 Geofence 實船鐵證
    "sky_meteo": 0.25,   # 天盤：Open-Meteo 即時波高/湧浪/陣風
    "earth_pier": 0.20,  # 地盤：南北岸碼頭幾何可用性與水深耦合
    "admin_doc": 0.10,   # 神盤/行政層：官網與 FB D0/D+1 最新公告
}

# 內建 v108.3 例外／灰區種子特徵（供無外部 JSON 時降級參考）
DEFAULT_EXCEPTION_SEEDS: List[Dict[str, Any]] = [
    {"date": "2022-03-31", "tag": "WIND_SHIFT_ABORT", "note": "4級下午轉6~7陣風10，7班"},
    {"date": "2023-03-12", "tag": "WIND_SHIFT_HIDDEN_GRAY", "note": "4級陣6下轉6-7陣9，9班"},
    {"date": "2022-11-08", "tag": "SOUTH_LOW_CONV_GRAY", "note": "南岸4~5級陣7，轉化率28.4%"},
    {"date": "2022-04-19", "tag": "SOUTH_LOW_CONV_GRAY", "note": "南岸4~5級陣風7，轉化率29.1%"},
    {"date": "2020-10-29", "tag": "SOUTH_LOW_CONV_GRAY", "note": "南岸4~5陣風7，轉化率34.0%"},
    {"date": "2025-03-04", "tag": "EARLY_EXIT_PM_CLOSE", "note": "北岸4-5G8，末離12:55"},
    {"date": "2025-09-21", "tag": "EARLY_EXIT_PM_CLOSE", "note": "北岸4G8，末離12:45"},
    {"date": "2025-05-24", "tag": "SOUTH_LOW_CONV_GRAY", "note": "南岸4-5G8，轉化率35.0%"},
    {"date": "2025-05-25", "tag": "SOUTH_LOW_CONV_GRAY", "note": "南岸5-6G8，轉化率23.0%"},
    {"date": "2025-11-20", "tag": "WIND_LOW_CONV_GRAY", "note": "5-6G8，轉化率37.8%"},
]


@dataclass
class ConsensusDecision:
    final_status: str                 # OPEN | CONDITIONAL_OPEN | DELAYED_OPEN | CONFLICT_HOLD | VETO_CLOSED | ADMIN_BLOCKED
    confidence: float                 # 0.0 ~ 1.0
    reason: str
    flags: List[str] = field(default_factory=list)
    allow_rl_feedback: bool = False   # False 時禁止污染 11D/14D 物理向量庫
    weighted_score: Optional[float] = None
    active_limits: Dict[str, float] = field(default_factory=dict)
    evaluated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "final_status": self.final_status,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "flags": self.flags,
            "allow_rl_feedback": self.allow_rl_feedback,
            "weighted_score": round(self.weighted_score, 3) if self.weighted_score is not None else None,
            "active_limits": self.active_limits,
            "evaluated_at": self.evaluated_at,
        }


def is_admin_blocked(notice_text: str) -> bool:
    """檢查是否屬非海象行政封閉（修繕、現勘、普渡、防疫、週三例行無學）"""
    text = (notice_text or "").strip()
    return any(kw in text for kw in ADMIN_BLOCK_KEYWORDS)


def get_active_physics_limits(south_pier_closed: bool, month: int) -> Dict[str, float]:
    """依南岸災損狀態與季節（3–6 月春季/梅雨單岸折減、10–11 月季風）回傳動態門檻"""
    limits = dict(SINGLE_PIER_LIMITS if south_pier_closed else BASE_LIMITS)
    if south_pier_closed and month in (10, 11):
        limits["hs_max"] = round(limits["hs_max"] - 0.05, 2)
    return limits


def arbitrate_consensus(
    phys_state: Dict[str, Any],
    vessel_truth: Dict[str, Any],
    notice: Dict[str, Any],
    sim_score: float = 0.0,
    matched_case: Optional[str] = None,
    now_cst: Optional[datetime] = None,
    south_pier_closed: bool = True,
) -> Dict[str, Any]:
    """GEM v108.3 雙層漏斗式矛盾辯證仲裁器"""
    now = now_cst or datetime.now(CST)
    month = now.month
    is_wednesday = (now.weekday() == 2)
    hhmm = now.strftime("%H:%M")
    in_ops_window = ("08:30" <= hhmm <= "15:30")

    flags: List[str] = []
    limits = get_active_physics_limits(south_pier_closed=south_pier_closed, month=month)
    notice_status = str(notice.get("status", "UNKNOWN")).upper()
    notice_text = str(notice.get("text", ""))

    # --- 0. 非海象行政封閉硬隔離（禁止污染 11D/14D 物理向量庫）---
    if notice_status == "CLOSED" and is_admin_blocked(notice_text):
        flags.append("ADMIN_BLOCK_LIST")
        return ConsensusDecision(
            final_status="ADMIN_BLOCKED",
            confidence=0.98,
            reason=f"命中非海象行政封閉（{notice_text[:30]}），已隔離不寫入物理例外向量庫。",
            flags=flags,
            allow_rl_feedback=False,
            active_limits=limits,
            evaluated_at=now.isoformat(),
        ).to_dict()

    # 提取物理指標
    hs = float(phys_state.get("hs", 0.0) or 0.0)
    gust = float(phys_state.get("gust", 0.0) or 0.0)
    tp = float(phys_state.get("tp", 0.0) or 0.0)
    ukc = float(phys_state.get("ukc", 9.9) if phys_state.get("ukc") is not None else 9.9)
    fb = float(phys_state.get("fb", 9.9) if phys_state.get("fb") is not None else 9.9)

    # 提取實船指標
    ais_age = float(vessel_truth.get("gov_ais_age_sec", 0) or 0)
    ais_stale = ais_age > AIS_STALE_SEC
    abort_vturn = bool(vessel_truth.get("abort_vturn", False))
    berthed = int(vessel_truth.get("berthed_count", 0) or 0)
    cruise_only = int(vessel_truth.get("cruise_only_count", 0) or 0)
    gov_in_port = bool(vessel_truth.get("gov_in_port", False))
    min_dwell = vessel_truth.get("min_dwell_min")
    last_exit = vessel_truth.get("last_exit_hhmm")
    mins_open = float(vessel_truth.get("minutes_since_scheduled_open", 0) or 0)
    reserved_pax = float(vessel_truth.get("reserved_pax", 0) or 0)
    actual_pax = float(vessel_truth.get("actual_pax", 0) or 0)

    if ais_stale:
        flags.append("AIS_STALE")
    if is_wednesday:
        flags.append("WEDNESDAY_EXEMPT")

    # =========================================================================
    # 第一層：Hard Veto 一票否決（絕不參與加權平均）
    # =========================================================================
    veto_reasons: List[str] = []

    if hs > limits["hs_max"]:
        veto_reasons.append(f"L1 波高超標 ({hs:.2f}m > {limits['hs_max']:.2f}m)")
        flags.append("L1_HS_VETO")
    if gust > limits["gust_max"]:
        veto_reasons.append(f"L1 陣風超標 ({gust:.1f}m/s > {limits['gust_max']:.1f}m/s)")
        flags.append("L1_GUST_VETO")
    if ukc < limits["ukc_min"]:
        veto_reasons.append(f"L2 裕深不足 (UKC {ukc:.2f}m < {limits['ukc_min']:.2f}m)")
        flags.append("L2_UKC_VETO")
    if fb < limits["fb_min"]:
        veto_reasons.append(f"L3 乾舷不足 (FB {fb:.2f}m < {limits['fb_min']:.2f}m)")
        flags.append("L3_FB_VETO")
    if tp > limits["tp_max"]:
        veto_reasons.append(f"L4 長浪共振 (Tp {tp:.1f}s > {limits['tp_max']:.1f}s)")
        flags.append("L4_TP_VETO")

    if abort_vturn:
        veto_reasons.append("偵測到實船半途 V-Turn 折返 (ABORT_VTURN)")
        flags.append("ABORT_VTURN")

    if sim_score >= 0.80:
        case_txt = matched_case or "歷史例外封島樣本"
        veto_reasons.append(f"11D 奇門四盤相似度 {sim_score:.2f} >= 0.80（命中 {case_txt}）")
        flags.append("RL_SIM_COLLAPSE")

    if veto_reasons:
        return ConsensusDecision(
            final_status="VETO_CLOSED",
            confidence=0.95,
            reason="硬約束一票否決：" + "；".join(veto_reasons),
            flags=flags,
            allow_rl_feedback=True,
            active_limits=limits,
            evaluated_at=now.isoformat(),
        ).to_dict()

    # =========================================================================
    # 實證異常旗標偵測（114 年 dwell_min 與 113–115 轉化率規則）
    # =========================================================================
    if min_dwell is not None and 0 < float(min_dwell) < DWELL_SHORT_RETREAT_MIN:
        flags.append("QUICK_RETREAT_ALERT")

    if last_exit and in_ops_window and str(last_exit) < EARLY_EXIT_HHMM:
        flags.append("EARLY_EXIT_ALERT")

    conv_ratio: Optional[float] = (actual_pax / reserved_pax) if reserved_pax > 0 else None
    if conv_ratio is not None and not is_wednesday and conv_ratio < HIDDEN_GRAY_CONV_RATIO:
        flags.append("HIDDEN_GRAY_DAY")

    # 官網未封，但開航逾 90 分鐘內 250m Geofence 靠泊船數為 0
    if in_ops_window and notice_status == "OPEN" and mins_open >= 90 and berthed == 0 and not ais_stale:
        flags.append("NO_BERTH_UNCLOSED")
        return ConsensusDecision(
            final_status="CONFLICT_HOLD",
            confidence=0.88,
            reason="行政層未封島，但開航逾 90 分鐘無任何實船完成靠泊（NO_BERTH_UNCLOSED），建議按兵不動。",
            flags=flags,
            allow_rl_feedback=True,
            active_limits=limits,
            evaluated_at=now.isoformat(),
        ).to_dict()

    # =========================================================================
    # 第二層：四維動態加權仲裁
    # =========================================================================
    hs_margin = max(0.0, 1.0 - hs / limits["hs_max"])
    tp_margin = max(0.0, 1.0 - tp / limits["tp_max"])
    sky_score = min(1.0, 0.5 + 0.3 * hs_margin + 0.2 * tp_margin)
    earth_score = 0.65 if south_pier_closed else 0.95

    if ais_stale:
        human_score = 0.50
    elif berthed >= (1 if is_wednesday else 2):
        human_score = 1.0
    elif berthed == 1:
        human_score = 0.78
    elif cruise_only > 0:
        flags.append("CRUISE_ONLY")
        human_score = 0.20
    elif in_ops_window and gov_in_port:
        human_score = 0.25
    else:
        human_score = 0.60

    admin_score = 1.0 if notice_status == "OPEN" else (0.1 if notice_status == "CLOSED" else 0.5)

    total_score = (
        WEIGHTS["human_ais"] * human_score
        + WEIGHTS["sky_meteo"] * sky_score
        + WEIGHTS["earth_pier"] * earth_score
        + WEIGHTS["admin_doc"] * admin_score
    )

    if notice_status == "OPEN" and ("CRUISE_ONLY" in flags or (in_ops_window and gov_in_port and not ais_stale)):
        return ConsensusDecision(
            final_status="CONFLICT_HOLD",
            confidence=0.85,
            reason="矛盾警告：官網顯示開放，但實船滯留港內或僅繞島未靠泊。",
            flags=flags,
            allow_rl_feedback=True,
            weighted_score=total_score,
            active_limits=limits,
            evaluated_at=now.isoformat(),
        ).to_dict()

    if month in (3, 4) and "06:30" <= hhmm <= "08:30" and hs >= 0.85 * limits["hs_max"]:
        flags.append("DELAYED_OPEN_WATCH")
        return ConsensusDecision(
            final_status="DELAYED_OPEN",
            confidence=0.72,
            reason="春季鋒面過渡期且波高壓線，暫列延遲登島觀察中（DELAYED_OPEN）。",
            flags=flags,
            allow_rl_feedback=False,
            weighted_score=total_score,
            active_limits=limits,
            evaluated_at=now.isoformat(),
        ).to_dict()

    in_gray_band = (hs >= 0.80 * limits["hs_max"]) or (tp >= 0.85 * limits["tp_max"]) or ("QUICK_RETREAT_ALERT" in flags)
    if total_score >= 0.72 and not in_gray_band and "HIDDEN_GRAY_DAY" not in flags:
        status, conf, rsn = "OPEN", 0.90, "物理、實船與行政層一致安全，維持正常開島。"
    elif total_score >= 0.58 and berthed >= 1:
        status, conf, rsn = "CONDITIONAL_OPEN", 0.78, "處於邊緣灰區，但已有實船成功靠泊，維持有條件開放監控。"
    else:
        status, conf, rsn = "CONFLICT_HOLD", 0.80, "綜合分數偏低或落入灰區異常帶，建議保守按兵不動。"

    return ConsensusDecision(
        final_status=status,
        confidence=conf,
        reason=rsn,
        flags=flags,
        allow_rl_feedback=(in_gray_band or "HIDDEN_GRAY_DAY" in flags or "QUICK_RETREAT_ALERT" in flags),
        weighted_score=total_score,
        active_limits=limits,
        evaluated_at=now.isoformat(),
    ).to_dict()
