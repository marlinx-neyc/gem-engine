import json
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional

CST = timezone(timedelta(hours=8))

class GemHistoricalDataMiner:
    def __init__(self, db_path: str = "data/calibrated_intel_db.json"):
        self.db_path = db_path

    def _seed_baseline_cases(self) -> List[Dict[str, Any]]:
        return [
            {
                "case_id": "HIST_2013_SOULIK",
                "time": "2013-07-13 12:00",
                "category": "ROUTINE_CLOSURE",
                "label": "十年極值基準（102年蘇力颱風浮標實測Hs=9.72m全線封島）",
                "hs": 9.72, "tp": 13.9, "weff": 28.0, "pressure_3h": -4.5,
                "tide": 1.45, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.40, "wave_energy_flux": 52.5, "pre_opening_flag": 0,
                "q_heaven_tide": 0.90, "q_earth_berth": 0.10, "q_human_gate": 0.10, "q_deity_anomaly": 0.95,
                "qimen_summary": "陰遁·小暑中元｜全島沖毀｜死門｜白虎",
                "veto": 1, "weight": 1.25,
                "action": "🔴 極端颱風巨浪剛性封島"
            },
            {
                "case_id": "HIST_2014_WINTER_MIKE21",
                "time": "2014-11-15 09:00",
                "category": "ROUTINE_CLOSURE",
                "label": "水動力率定基準（103年MIKE-21冬季NE季風Hs=1.45m北岸越限）",
                "hs": 1.45, "tp": 8.1, "weff": 10.5, "pressure_3h": -0.8,
                "tide": 0.60, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.85, "wave_energy_flux": 0.68, "pre_opening_flag": 0,
                "q_heaven_tide": 0.75, "q_earth_berth": 0.15, "q_human_gate": 0.12, "q_deity_anomaly": 0.75,
                "qimen_summary": "陰遁·立冬中元｜艮宮沖坎｜死門｜白虎",
                "veto": 1, "weight": 1.15,
                "action": "🔴 冬季東北季風超限封島"
            },
            {
                "case_id": "HIST_2014_SUMMER_MIKE21",
                "time": "2014-08-10 09:00",
                "category": "GRAY_ZONE_OPEN",
                "label": "水動力率定基準（103年MIKE-21夏季ESE湧浪Hs=1.05m雙岸通航）",
                "hs": 1.05, "tp": 7.6, "weff": 4.2, "pressure_3h": 0.1,
                "tide": 0.93, "south_closed": 0, "wufu_abnormal_detained": 0,
                "ukc_margin_ratio": 1.65, "wave_energy_flux": 0.34, "pre_opening_flag": 0,
                "q_heaven_tide": 0.35, "q_earth_berth": 0.92, "q_human_gate": 0.95, "q_deity_anomaly": 0.15,
                "qimen_summary": "陰遁·立秋上元｜坎離雙全｜開門｜值符",
                "veto": 0, "weight": 1.15,
                "action": "🟢 夏季ESE穩定海象雙泊位通航"
            },
            {
                "case_id": "HIST_2021_KOMPASU_COOP",
                "time": "2021-10-12 08:00",
                "category": "ROUTINE_CLOSURE",
                "label": "共伴效應基準（110年圓規颱風外圍＋東北季風長湧浪封島）",
                "hs": 3.40, "tp": 12.8, "weff": 16.5, "pressure_3h": -2.1,
                "tide": 1.20, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.60, "wave_energy_flux": 5.92, "pre_opening_flag": 0,
                "q_heaven_tide": 0.85, "q_earth_berth": 0.12, "q_human_gate": 0.12, "q_deity_anomaly": 0.92,
                "qimen_summary": "陰遁·寒露中元｜共伴湧浪｜死門｜白虎",
                "veto": 1, "weight": 1.20,
                "action": "🔴 秋颱共伴長湧浪剛性封島"
            },
            {
                "case_id": "HIST_2024_KONGREY_SILT",
                "time": "2024-10-31 08:00",
                "category": "ROUTINE_CLOSURE",
                "label": "巨石暴淤基準（113年康芮強颱致南岸消波塊移位與航道淤塞）",
                "hs": 6.80, "tp": 13.5, "weff": 22.0, "pressure_3h": -3.8,
                "tide": 1.35, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.35, "wave_energy_flux": 24.97, "pre_opening_flag": 0,
                "q_heaven_tide": 0.88, "q_earth_berth": 0.10, "q_human_gate": 0.10, "q_deity_anomaly": 0.95,
                "qimen_summary": "陰遁·霜降下元｜巨石填港｜死門｜白虎",
                "veto": 1, "weight": 1.30,
                "action": "🔴 強颱巨石暴淤與消波塊移位封島"
            },
            {
                "case_id": "HIST_2025_FUNGWONG_TETRAPOD",
                "time": "2025-11-12 08:00",
                "category": "ROUTINE_CLOSURE",
                "label": "結構災損基準（114年11月鳳凰颱風推擠40噸消波塊嵌於南岸碼頭）",
                "hs": 4.50, "tp": 13.0, "weff": 18.2, "pressure_3h": -2.6,
                "tide": 1.15, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.25, "wave_energy_flux": 10.53, "pre_opening_flag": 0,
                "q_heaven_tide": 0.86, "q_earth_berth": 0.10, "q_human_gate": 0.10, "q_deity_anomaly": 0.92,
                "qimen_summary": "陰遁·立冬中元｜40t消波塊嵌岸｜死門｜白虎",
                "veto": 1, "weight": 1.35,
                "action": "🔴 40噸消波塊嵌岸＋南岸永久災損封閉"
            },
            {
                "case_id": "PREOPEN_2026_02_DREDGE",
                "time": "2026-02-17 14:10",
                "category": "PRE_OPENING_PREP",
                "label": "開島前整備期（115年2月封島清淤期＋年度最低大潮-0.53m航道檢核）",
                "hs": 1.38, "tp": 8.8, "weff": 8.9, "pressure_3h": -0.5,
                "tide": -0.45, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.55, "wave_energy_flux": 0.67, "pre_opening_flag": 1,
                "q_heaven_tide": 0.80, "q_earth_berth": 0.15, "q_human_gate": 0.15, "q_deity_anomaly": 0.70,
                "qimen_summary": "陽遁·立春下元｜開島前清淤低潮｜死門｜太陰",
                "veto": 1, "weight": 1.25,
                "action": "🔴 2月開島前清淤整備與大潮低水位禁航期"
            },
            {
                "case_id": "PREOPEN_2026_0301_OPEN",
                "time": "2026-03-01 07:30",
                "category": "GRAY_ZONE_OPEN",
                "label": "開島首日基準（115年3/1觀光開放＋五福號晨間進近確認北岸單泊位）",
                "hs": 0.78, "tp": 7.8, "weff": 4.0, "pressure_3h": 0.2,
                "tide": 0.35, "south_closed": 1, "wufu_abnormal_detained": 0,
                "ukc_margin_ratio": 1.35, "wave_energy_flux": 0.19, "pre_opening_flag": 1,
                "q_heaven_tide": 0.45, "q_earth_berth": 0.62, "q_human_gate": 0.95, "q_deity_anomaly": 0.15,
                "qimen_summary": "陽遁·雨水下元｜五福號進近駐北岸｜開門｜值符",
                "veto": 0, "weight": 1.30,
                "action": "🟢 3/1開島北岸單泊位安全通航（南岸持續封閉）"
            },
            {
                "case_id": "SPRING_LOW_TIDE_2026_0319",
                "time": "2026-03-19 14:25",
                "category": "GRAY_ZONE_OPEN",
                "label": "春季大潮低潮調度（3/19低潮-0.52m，北岸降速防蹲沉、南岸嚴禁碰觸40t消波塊）",
                "hs": 0.85, "tp": 8.0, "weff": 4.5, "pressure_3h": 0.1,
                "tide": -0.52, "south_closed": 1, "wufu_abnormal_detained": 0,
                "ukc_margin_ratio": 0.82, "wave_energy_flux": 0.23, "pre_opening_flag": 1,
                "q_heaven_tide": 0.78, "q_earth_berth": 0.62, "q_human_gate": 0.84, "q_deity_anomaly": 0.25,
                "qimen_summary": "陽遁·驚蟄下元｜大潮低水降速靠北｜生門｜太陰",
                "veto": 0, "weight": 1.25,
                "action": "🟡 大潮低潮期北岸限速靠泊（嚴禁南岸靠近消波塊）"
            },
            {
                "case_id": "SEED_ROUTINE_01",
                "time": "2026-11-05 07:30",
                "category": "ROUTINE_CLOSURE",
                "label": "例行性封島（霜降末東北季風巨浪＋死門白虎）",
                "hs": 2.35, "tp": 12.1, "weff": 12.8, "pressure_3h": -1.2,
                "tide": 0.62, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 0.95, "wave_energy_flux": 2.67, "pre_opening_flag": 0,
                "q_heaven_tide": 0.85, "q_earth_berth": 0.15, "q_human_gate": 0.10, "q_deity_anomaly": 0.85,
                "qimen_summary": "陰遁·霜降下元｜艮宮受沖｜死門｜白虎",
                "veto": 1, "weight": 1.15,
                "action": "🔴 浪潮蓋頂剛性封島"
            },
            {
                "case_id": "SEED_EXCEPTION_01",
                "time": "2026-11-15 11:17",
                "category": "EXCEPTION_CLOSURE",
                "label": "例外封島（立冬中元盤中長湧浪湧升＋五福號返航早退）",
                "hs": 1.55, "tp": 12.6, "weff": 7.5, "pressure_3h": -1.5,
                "tide": 0.85, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 1.10, "wave_energy_flux": 1.21, "pre_opening_flag": 0,
                "q_heaven_tide": 0.65, "q_earth_berth": 0.25, "q_human_gate": 0.30, "q_deity_anomaly": 0.90,
                "qimen_summary": "陰遁·立冬中元｜艮宮湧浪｜傷門｜騰蛇",
                "veto": 1, "weight": 1.20,
                "action": "🔴 盤中長湧浪湧升，五福號返航執行臨時封島"
            },
            {
                "case_id": "SEED_EXCEPTION_02",
                "time": "2026-11-21 09:00",
                "category": "EXCEPTION_CLOSURE",
                "label": "例外封島（立冬下元鋒面氣壓驟降＋南岸災損＋驚門玄武）",
                "hs": 1.14, "tp": 6.0, "weff": 2.5, "pressure_3h": -1.6,
                "tide": 1.20, "south_closed": 1, "wufu_abnormal_detained": 1,
                "ukc_margin_ratio": 1.30, "wave_energy_flux": 0.31, "pre_opening_flag": 0,
                "q_heaven_tide": 0.52, "q_earth_berth": 0.20, "q_human_gate": 0.20, "q_deity_anomaly": 0.88,
                "qimen_summary": "陰遁·立冬下元｜離宮災損艮宮壓線｜驚門｜玄武",
                "veto": 1, "weight": 1.30,
                "action": "🔴 鋒面低壓長湧浪＋南岸災損，宣布例外封島"
            },
            {
                "case_id": "SEED_GRAY_OPEN_01",
                "time": "2026-11-06 07:30",
                "category": "GRAY_ZONE_OPEN",
                "label": "灰色地帶開島（微浪低風＋開門值符駐島戒護）",
                "hs": 0.82, "tp": 8.2, "weff": 3.5, "pressure_3h": 0.2,
                "tide": 1.05, "south_closed": 1, "wufu_abnormal_detained": 0,
                "ukc_margin_ratio": 1.50, "wave_energy_flux": 0.22, "pre_opening_flag": 0,
                "q_heaven_tide": 0.35, "q_earth_berth": 0.62, "q_human_gate": 0.95, "q_deity_anomaly": 0.15,
                "qimen_summary": "陰遁·霜降下元｜坎北平穩｜開門｜值符",
                "veto": 0, "weight": 1.15,
                "action": "🟢 北岸單泊位安全開窗（五福號駐島）"
            }
        ]

    def generate_calibrated_intel_db(self) -> Dict[str, Any]:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        existing_cases = []
        if os.path.exists(self.db_path):
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    old_db = json.load(f)
                    existing_cases = old_db.get("historical_cases", [])
            except Exception:
                existing_cases = []

        by_id = {c["case_id"]: c for c in self._seed_baseline_cases() if "case_id" in c}
        for c in existing_cases:
            cid = c.get("case_id")
            if cid and not str(cid).startswith(("SEED_", "HIST_", "PREOPEN_", "SPRING_")):
                by_id[cid] = c

        intel_db = {
            "metadata": {
                "updated_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S CST"),
                "spec": "GEM-ENG-SPEC-2026-V66.5-DEEMPIRICAL-14D-RL-V116",
                "rl_decisive_match_pct": 85.0,
                "total_cases": len(by_id)
            },
            "historical_cases": list(by_id.values())
        }
        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(intel_db, f, ensure_ascii=False, indent=2)
        return intel_db

    def record_rl_feedback(
        self,
        telemetry: Dict[str, Any],
        physics_metrics: Dict[str, Any],
        final_veto: int,
        reason_label: str,
        qimen_matrix: Optional[Dict[str, Any]] = None,
        is_manual_or_official: bool = False,
        matched_prototype_id: Optional[str] = None
    ) -> Dict[str, Any]:
        db = self.generate_calibrated_intel_db()
        cases = db.get("historical_cases", [])
        now_cst = datetime.now(CST)
        today_key = now_cst.strftime("RL_%Y%m%d")

        hs = float(physics_metrics.get("hs", telemetry.get("hs", 1.0)))
        tp = float(physics_metrics.get("tp", telemetry.get("tp", 8.0)))
        weff = float(physics_metrics.get("weff", 4.0))
        p3h = float(physics_metrics.get("pressure_3h", telemetry.get("pressure_3h", 0.0)))
        tide = float(physics_metrics.get("tide", telemetry.get("tide", 0.9)))
        south_closed = 1 if telemetry.get("official_announcement", {}).get("south_pier_closed_damage", True) else 0
        in_hours = (7 * 60 <= now_cst.hour * 60 + now_cst.minute <= 16 * 60 + 30)
        wufu_detained = 1 if (in_hours and final_veto == 1) else 0
        ukc_active = float(physics_metrics.get("ukc_north", 2.5))
        ukc_ratio = round(ukc_active / 1.50, 2)
        energy_flux_norm = round((hs ** 2 * tp) / 25.0, 2)
        pre_open_flag = 1 if now_cst.month in [2, 3] else 0

        qimen_matrix = qimen_matrix or {}
        qv = qimen_matrix.get("qimen_vector", {})

        if final_veto == 1:
            if hs <= 1.65 and weff <= 8.5:
                cat = "EXCEPTION_CLOSURE"
                cat_name = f"例外封島（{reason_label[:26]}）"
            else:
                cat = "ROUTINE_CLOSURE"
                cat_name = f"例行性封島（{reason_label[:26]}）"
        else:
            cat = "GRAY_ZONE_OPEN"
            cat_name = f"實證開島（{reason_label[:26]}）"

        new_entry = {
            "case_id": today_key,
            "time": now_cst.strftime("%Y-%m-%d %H:%M"),
            "category": cat,
            "label": cat_name,
            "hs": round(hs, 2),
            "tp": round(tp, 1),
            "weff": round(weff, 2),
            "pressure_3h": round(p3h, 2),
            "tide": round(tide, 2),
            "south_closed": south_closed,
            "wufu_abnormal_detained": wufu_detained,
            "ukc_margin_ratio": ukc_ratio,
            "wave_energy_flux": energy_flux_norm,
            "pre_opening_flag": pre_open_flag,
            "q_heaven_tide": float(qv.get("q_heaven_tide", 0.5)),
            "q_earth_berth": float(qv.get("q_earth_berth", 0.5)),
            "q_human_gate": float(qv.get("q_human_gate", 0.5)),
            "q_deity_anomaly": float(qv.get("q_deity_anomaly", 0.5)),
            "qimen_summary": qimen_matrix.get("qimen_summary", ""),
            "veto": int(final_veto),
            "weight": 1.35 if is_manual_or_official else 1.15,
            "action": reason_label
        }

        if matched_prototype_id:
            for c in cases:
                if c.get("case_id") == matched_prototype_id:
                    if int(c.get("veto", 0)) == int(final_veto):
                        c["weight"] = round(min(1.50, float(c.get("weight", 1.15)) + 0.03), 3)
                    else:
                        c["weight"] = round(max(0.85, float(c.get("weight", 1.15)) - 0.08), 3)

        updated = False
        for idx, c in enumerate(cases):
            if c.get("case_id") == today_key:
                if is_manual_or_official or c.get("weight", 1.0) <= new_entry["weight"]:
                    cases[idx] = new_entry
                updated = True
                break
        if not updated:
            cases.append(new_entry)

        anchors = [c for c in cases if str(c.get("case_id", "")).startswith(("SEED_", "HIST_", "PREOPEN_", "SPRING_"))]
        learned = [c for c in cases if not str(c.get("case_id", "")).startswith(("SEED_", "HIST_", "PREOPEN_", "SPRING_"))][-80:]
        db["historical_cases"] = anchors + learned
        db["metadata"]["updated_at"] = now_cst.strftime("%Y-%m-%d %H:%M:%S CST")
        db["metadata"]["total_cases"] = len(db["historical_cases"])

        with open(self.db_path, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
        return new_entry
