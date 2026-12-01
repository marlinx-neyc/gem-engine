from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))

class GemCCTVPatternAgent:
    def process_cctv_frame_features(self, raw_cv_data: dict, dt: datetime = None) -> dict:
        dt_cst = dt or datetime.now(CST)
        tide = float(raw_cv_data.get("tide", 0.93))
        hs = float(raw_cv_data.get("hs", 1.0))
        tp = float(raw_cv_data.get("tp", 8.0))
        kd_n = 1.00 if tp >= 12.0 else 0.883
        kd_s = 1.00 if tp >= 12.0 else 0.72
        hs_n = float(raw_cv_data.get("hs_pier_north", round(hs * kd_n, 2)))
        hs_s = float(raw_cv_data.get("hs_pier_south", round(hs * kd_s, 2)))

        has_real_stream = ("real_cctv_cv" in raw_cv_data and raw_cv_data["real_cctv_cv"] is not None)
        is_daylight = (6 <= dt_cst.hour <= 18)

        base_fb_n = round(3.20 - tide, 2)  # 北岸碼頭高程 +3.20m
        base_fb_s = round(2.50 - tide, 2)  # 南岸碼頭高程 +2.50m

        if has_real_stream and is_daylight:
            cv_rate = float(raw_cv_data["real_cctv_cv"])
            is_overtopping = (cv_rate > 0.0)
            fb_north_eff = 0.15 if is_overtopping else base_fb_n
            fb_south_eff = 0.15 if is_overtopping else base_fb_s
            t_overtop_pct = round(min(100.0, cv_rate * 12.5), 1)
            mode_tag = "REAL_VISION_PINN"
            eye_msg = (
                f"🔴 Vision-PINN 實時影像偵測引橋越浪 (CV={cv_rate} p/min -> 強制壓制 FB=0.15m)"
                if is_overtopping else
                f"🟢 Vision-PINN 實時影像正常 (北/南乾舷 {fb_north_eff}m / {fb_south_eff}m)"
            )
        else:
            # 無真實影像或夜間光學盲區：改採「波浪溯上高度 R_u2% vs 實際乾舷」純物理連續扣減，絕不盲目壓成 0.15m
            runup_n = 0.95 * hs_n
            runup_s = 1.35 * hs_s  # 南岸 1/5 陡坡溯上放大
            overtop_margin_n = max(0.0, runup_n - base_fb_n)
            overtop_margin_s = max(0.0, runup_s - base_fb_s)

            fb_north_eff = round(max(0.10, base_fb_n - 0.55 * overtop_margin_n), 2)
            fb_south_eff = round(max(0.10, base_fb_s - 0.55 * overtop_margin_s), 2)
            cv_rate = round(max(overtop_margin_n, overtop_margin_s) * 2.5, 2)
            is_overtopping = (fb_north_eff < 0.50 and fb_south_eff < 0.50)
            t_overtop_pct = round(min(100.0, cv_rate * 12.5), 1)
            mode_tag = "PHYSICS_RUNUP_PROXY"
            blind_note = "夜間光學盲區" if not is_daylight else "未接串流"
            eye_msg = f"📡 溯上物理推估 ({blind_note}·北/南有效乾舷 {fb_north_eff}m / {fb_south_eff}m)"

        return {
            "cctv_mode": mode_tag,
            "is_real_cctv": bool(has_real_stream and is_daylight),
            "cctv_cv_rate": cv_rate,
            "t_overtop_pct": t_overtop_pct,
            "fb_north_override": fb_north_eff,
            "fb_south_override": fb_south_eff,
            "is_overtopping": is_overtopping,
            "north_cam_status": f"{'🔴' if fb_north_eff < 0.50 else '🟢'} {mode_tag} (FB {fb_north_eff}m)",
            "south_cam_status": f"{'🔴' if fb_south_eff < 0.50 else '🟢'} {mode_tag} (FB {fb_south_eff}m)",
            "visual_eye_status": eye_msg
        }
