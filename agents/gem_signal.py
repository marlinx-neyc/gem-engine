from datetime import datetime, timedelta, timezone
from core.guishan_engineering_params import GUISHAN_ENG_CONSTANTS

CST = timezone(timedelta(hours=8))

class GemSignalAgent:
    def package_live_status(
        self, physics_res: dict, consensus_res: dict, announcement: dict,
        vessel_res: dict, swell_res: dict = None, cctv_res: dict = None, telemetry: dict = None
    ) -> dict:
        telemetry = telemetry or {}
        now_str = datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S CST")
        off_v = vessel_res.get("official_wufu", {})
        win = consensus_res["current_window"]
        m = physics_res.get("metrics", {})
        pm_fc = telemetry.get("pm_forecast", {})

        official_title = consensus_res.get("effective_official_title") or announcement.get("title", "")
        vessel_msg = consensus_res.get("dock_desc", "")
        vector_msg = consensus_res.get("vector_desc", "")
        final_action = consensus_res.get("final_action", "")
        pm_tag = f" ｜ {pm_fc['risk_label']}" if pm_fc.get("afternoon_risk") else ""

        marquee_str = (
            f"📢 實質判定：{official_title} ｜ "
            f"🚢 五福號：{vessel_msg} ({vector_msg}) ｜ "
            f"🏗️ 工程裕深：北UKC={m.get('ukc_north')}m / 南有效UKC={m.get('ukc_south')}m ｜ "
            f"🤖 裁決：{final_action} (Hs:{m.get('hs')}m, Tp:{m.get('tp')}s){pm_tag} ｜ "
            f"⏱️ {now_str}"
        )

        return {
            "updated_at": now_str, "decision": final_action,
            "consensus_status": consensus_res["consensus_status"],
            "trust_score": consensus_res["trust_score"], "p_veto": physics_res["p_veto"],
            "web_official_veto": consensus_res.get("web_official_veto", 0),
            "announcement_scope": consensus_res.get("announcement_scope", "FULL_DAY"),
            "official_veto": consensus_res.get("effective_official_veto", 0),
            "tomorrow_veto": announcement.get("tomorrow_veto", 0),
            "manual_override": consensus_res.get("manual_override", {"active": False}),
            "four_way_summary": consensus_res.get("four_way_summary", {}),
            "effective_official_label": consensus_res.get("effective_official_label", ""),
            "official_title": official_title,
            "official_body": announcement.get("body", ""),
            "announcement_source": announcement.get("source", "official_web"),
            "scraper_diagnostics": announcement.get("scraper_diagnostics", {}),
            "official_wufu_lat": off_v.get("lat", 24.86872),
            "official_wufu_lon": off_v.get("lon", 121.84154),
            "official_wufu_position": off_v.get("coord_str", "24.86872° N, 121.84154° E"),
            "official_wufu_status": vessel_msg, "official_wufu_vector": vector_msg,
            "official_wufu_is_real_ais": off_v.get("is_real_ais", False),
            "ais_diagnostics": off_v.get("ais_diagnostics", []),
            "official_wufu_dist_wushi": f"{off_v.get('dist_wushi_m', 0.0) / 1000.0:.1f} km",
            "official_wufu_dist_piers": f"{off_v.get('dist_north_m', 10678.6)}m / {off_v.get('dist_south_m', 10400.2)}m",
            "current_window_name": win["name"],
            "wushi_port_flux_ships_hr": vessel_res.get("wushi_port_fleet_flux", {}).get("v_flux_ships_per_hour", 0.0),
            "cctv_status": cctv_res or {},
            "engineering_profile": GUISHAN_ENG_CONSTANTS,
            "typhoon_info": telemetry.get("typhoon_info", {}),
            "blue_highway": telemetry.get("blue_highway", {}),
            "daily_forecast": telemetry.get("daily_forecast", []), "pm_forecast": pm_fc,
            "swell_forecast": swell_res or {}, "metrics": m, "marquee_msg": marquee_str
        }
