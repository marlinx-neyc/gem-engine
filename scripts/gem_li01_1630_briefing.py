# -*- coding: utf-8 -*-
"""
GEM-V70.0 × LI01 作業程序：每日 16:30 次日龜山島開封島法定預判通報單產生器
依據：東北角管理處管理科-大里站《龜山島經營管理作業程序說明表 (LI01)》&《營運聯絡電話三級通報規範》
"""
from __future__ import annotations

import os
import sys
import json
import time
import base64
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Optional, Tuple

CST = timezone(timedelta(hours=8))
GITHUB_REPO = "marlinx-neyc/gem-engine"
GIT_BRANCH = "main"
SSOT_REL_PATH = "data/live_status.json"
BRIEF_JSON_PATH = "data/li01_daily_1630_briefing.json"
BRIEF_MD_PATH = "data/li01_daily_1630_briefing.md"
LOCAL_DIR = os.environ.get("LOCAL_DIR_OVERRIDE", "/content" if os.path.exists("/content") else ".")


def ms_to_beaufort_scale(w_ms: float) -> Tuple[int, str]:
    if w_ms < 3.4:
        return 2, "2級以下 (輕風)"
    if w_ms < 5.5:
        return 3, "3級 (微風)"
    if w_ms < 8.0:
        return 4, "4級 (和風)"
    if w_ms < 10.8:
        return 5, "5級、陣風7-8級 (清風)"
    if w_ms < 13.9:
        return 6, "6級、陣風8-9級 (強風・達LI01封島線)"
    if w_ms < 17.2:
        return 7, "7級、陣風9-10級 (疾風・剛性封島)"
    return 8, "8級以上 (大風/烈風・剛性封島)"


def load_token() -> str:
    for k in ("GITHUB_TOKEN", "GH_TOKEN", "GIT_TOKEN", "PAT"):
        v = os.environ.get(k, "").strip()
        if v:
            return v
    try:
        from google.colab import userdata
        for k in ("GITHUB_TOKEN", "GH_TOKEN", "PAT"):
            try:
                v = (userdata.get(k) or "").strip()
                if v:
                    return v
            except Exception:
                continue
    except Exception:
        pass
    return ""


def gh_read(tok: str, rel_path: str) -> Tuple[Optional[str], Optional[str]]:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}?ref={GIT_BRANCH}"
    hdr = {"Accept": "application/vnd.github+json", "User-Agent": "GEM-V70-LI01Brief"}
    if tok:
        hdr["Authorization"] = f"Bearer {tok}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=12.0) as r:
            m = json.loads(r.read().decode("utf-8"))
            return base64.b64decode(m["content"]).decode("utf-8"), m.get("sha")
    except Exception:
        lp = os.path.join(LOCAL_DIR, rel_path)
        if os.path.exists(lp):
            with open(lp, "r", encoding="utf-8") as f:
                return f.read(), None
        return None, None


def gh_write(tok: str, rel_path: str, content: str, sha: Optional[str], msg: str) -> int:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{rel_path}"
    hdr = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "GEM-V70-LI01Brief"}
    if not sha:
        _, sha = gh_read(tok, rel_path)
    body = {"message": msg, "content": base64.b64encode(content.encode("utf-8")).decode("utf-8"), "branch": GIT_BRANCH}
    if sha:
        body["sha"] = sha
    with urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdr, method="PUT"), timeout=15.0) as r:
        return r.status


def send_optional_webhooks(text_msg: str) -> str:
    results = []
    line_tok = os.environ.get("LINE_NOTIFY_TOKEN", "").strip()
    if line_tok:
        try:
            data = urllib.parse.urlencode({"message": "\n" + text_msg}).encode("utf-8")
            req = urllib.request.Request("https://notify-api.line.me/api/notify", data=data, headers={"Authorization": f"Bearer {line_tok}", "Content-Type": "application/x-www-form-urlencoded"}, method="POST")
            with urllib.request.urlopen(req, timeout=6.0) as r:
                results.append(f"LINE_OK({r.status})")
        except Exception as e:
            results.append(f"LINE_ERR({str(e)[:30]})")

    for env_k in ("DISCORD_WEBHOOK_URL", "GCHAT_WEBHOOK_URL", "ALERT_WEBHOOK_URL"):
        wh_url = os.environ.get(env_k, "").strip()
        if wh_url:
            try:
                key_field = "text" if "googleapis" in wh_url else "content"
                payload = json.dumps({key_field: text_msg}).encode("utf-8")
                req = urllib.request.Request(wh_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=6.0) as r:
                    results.append(f"{env_k}_OK({r.status})")
            except Exception as e:
                results.append(f"{env_k}_ERR({str(e)[:30]})")
    return ", ".join(results) if results else "NO_WEBHOOK_CONFIGURED (戰情室網頁一鍵複製已就緒)"


def generate_li01_1630_briefing(push_github: bool = True, auto_window_notify: bool = False) -> Dict[str, Any]:
    now_cst = datetime.now(CST)
    tmr_cst = now_cst + timedelta(days=1)
    tok = load_token()

    ssot_raw, _ = gh_read(tok, SSOT_REL_PATH)
    ssot = json.loads(ssot_raw) if ssot_raw else {}
    m = ssot.get("metrics") or {}
    fore_rows = ((ssot.get("predictive_foresight") or {}).get("forecast_72h_30min_scan") or [])
    d0_row = fore_rows[0] if len(fore_rows) >= 1 else {}
    d1_row = fore_rows[1] if len(fore_rows) >= 2 else d0_row

    prev_brief_raw, brief_sha = gh_read(tok, BRIEF_JSON_PATH)
    prev_brief = json.loads(prev_brief_raw) if prev_brief_raw else {}
    last_pushed_date = str(prev_brief.get("notified_date_lock", ""))

    # 推估今日與次日代表風速與蒲福風級
    w_d0 = float(m.get("wind_speed", 4.8))
    hs_d0 = float(d0_row.get("max_hs_m", m.get("hs", 1.0)))
    hs_d1 = float(d1_row.get("max_hs_m", hs_d0))
    tp_d1 = float(d1_row.get("max_tp_s", m.get("tp", 6.5)))
    hsp_d1 = float(d1_row.get("max_hs_pier_m", m.get("hs_pier_north", 0.85)))
    ds_d1 = float(d1_row.get("sato_max_ds_m", m.get("sato_ds_m", 1.2)))

    # 依波高成長比例推算次日蘇澳/龜山島沿海預報等效風速
    w_d1 = round(w_d0 * ((max(0.4, hs_d1) / max(0.4, hs_d0)) ** 0.75), 2)
    bf_d0, bf_d0_str = ms_to_beaufort_scale(w_d0)
    bf_d1, bf_d1_str = ms_to_beaufort_scale(w_d1)

    is_tmr_winter = tmr_cst.month in (12, 1, 2)
    is_tmr_wed = (tmr_cst.weekday() == 2)

    # LI01 法定判別樹
    if is_tmr_winter:
        li01_verdict = "🔴 次日例行封島（冬令休園期 12/01–02/28）"
        li01_rule_hit = "固定封島標準：冬令東北季風休園期（僅限核准公務運補，五福號依曲線限速出勤）"
        notify_tier = "TIER_0_SEASONAL_CLOSED"
        notify_targets = ["例行冬令封島期間免重複發送遊客停航通知；若有公務船運補請通知東北角五福號船長與龜山島安檢所"]
    elif is_tmr_wed:
        li01_verdict = "🟡 次日週三生態休養日（一般遊客停登・專案學術團依海象核放）"
        li01_rule_hit = "固定封島標準：每週三例行休園（須核對明日有無專案核准之學術研習或公務登島名冊）"
        notify_tier = "TIER_2_WEDNESDAY_CHECK"
        notify_targets = ["管理站服務台(核對學術團名冊)", "東北角五福號船長", "龜山島安檢所"]
    elif bf_d1 >= 6 or hsp_d1 > 1.13 or tp_d1 >= 12.0 or (hs_d1 >= 1.50 and tp_d1 >= 8.0 and hsp_d1 > 0.98):
        li01_verdict = "🔴 次日預警封島（達 LI01 6級風/長浪剛性封島標準）"
        li01_rule_hit = f"觸發 LI01 第一條剛性封島：預估風力 {bf_d1_str} ({w_d1} m/s)、外海浪高 {hs_d1}m (Tp={tp_d1}s)、港池折算 {hsp_d1}m"
        notify_tier = "TIER_1_FULL_CLOSURE_NOTICE"
        notify_targets = [
            "大里管理站服務台 (03-9780727#101)",
            "福隆遊客中心－發布官網封島公告 (02-24991115#221)",
            "賞鯨協會 / 頭城區漁會船班彙整對口",
            "龜山島便利商店、當日值勤人員、清潔員×2",
            "東北角五福號船長、龜山島安檢所、救生員×2",
        ]
    elif (bf_d0 == 5 and bf_d1 >= 5 and hs_d1 > hs_d0 + 0.18) or ("動態開窗" in str(d1_row.get("gem_physics_verdict", ""))):
        li01_verdict = "⏱️ 次日過渡風力動態開窗（PM_EARLY_EVAC：11:20止登／14:20清島）"
        li01_rule_hit = f"命中 LI01 過渡風力條款（5,6-8轉強或高潮越浪鎖定）：GEM-V70.0 數位雙生取代隔日盲測，建議開放上午場、11:20止登、14:20清島"
        notify_tier = "TIER_2_TIME_SHIFT_NOTICE"
        notify_targets = [
            "【時間異動預警通知】當日值勤人員、值班志工、龜山島便利商店",
            "清潔員×2、東北角五福號船長、龜山島安檢所、救生員×2",
            "賞鯨協會與三大報班船家群組（預告午後可能提早收班與#1389引橋50人脈衝管制）",
        ]
    elif bf_d0 >= 6 and bf_d1 <= 5 and hs_d1 <= 1.25:
        li01_verdict = "⏱️ 次日衰退復航觀察（AM_DELAY_OPEN：上午暫緩／11:30復檢開放午後登島）"
        li01_rule_hit = f"命中 LI01 過渡風力衰退條款（6,7-9轉5,6-8級，對齊115/04/21模式）：建議11:30由五福號復檢達標後開放午後船班"
        notify_tier = "TIER_2_TIME_SHIFT_NOTICE"
        notify_targets = [
            "【延遲開島時間異動通知】大里管理站服務台、福隆遊客中心(#221)",
            "當日值勤人員、便利商店、值班志工、清潔員×2、五福號船長、安檢所、救生員",
        ]
    else:
        li01_verdict = "🟢 次日常態開島（四時段分流・08:00烏石港公務船準時出航）"
        li01_rule_hit = f"未達 6 級風且無長浪越浪破防（預估 {bf_d1_str}、外海 {hs_d1}m、港池 {hsp_d1}m）：依 LI01 第三條常態開放"
        notify_tier = "TIER_3_NORMAL_OPEN_SILENT"
        notify_targets = ["依 SOP『正常開島不另發異動通知』：登島管理人員於明日 08:00 烏石港巡邏艇集合清點人數出航"]

    target_date_str = tmr_cst.strftime("%Y-%m-%d (%a)")
    copy_slip_text = (
        f"【東北角大里站 LI01 16:30 次日龜山島開封島預判箋】\n"
        f"● 預判基準時點：{now_cst.strftime('%Y-%m-%d %H:%M CST')} (GEM-V70.0 對算)\n"
        f"● 目標營運日期：{target_date_str}\n"
        f"● 綜合預判裁定：{li01_verdict}\n"
        f"● 海象量化依據：預估風力 {bf_d1_str} ({w_d1}m/s)｜外海波高 {hs_d1}m (Tp={tp_d1}s)｜北岸港池 {hsp_d1}m｜Sato漂砂水深 ds={ds_d1}m\n"
        f"● 高潮與牛奶海：明日高潮 {d1_row.get('high_tide_cd', '依潮汐表')}｜熱泉強酸峰值 {d1_row.get('milk_sea_acid_peak', '滿潮+3.5h')}\n"
        f"● 法定通報動作：{notify_tier}\n"
        f"● 應通知對象 ：{'；'.join(notify_targets)}"
    )

    # 判斷是否在每日 16:10~16:55 CST 法定視窗內發送單次主動 Webhook
    today_key = now_cst.strftime("%Y-%m-%d")
    in_1630_window = (now_cst.hour == 16 and 10 <= now_cst.minute <= 55)
    webhook_log = "SKIPPED_OUTSIDE_1630_WINDOW"
    if auto_window_notify and in_1630_window and (last_pushed_date != today_key):
        if notify_tier in ("TIER_1_FULL_CLOSURE_NOTICE", "TIER_2_TIME_SHIFT_NOTICE", "TIER_2_WEDNESDAY_CHECK"):
            webhook_log = send_optional_webhooks(copy_slip_text)
        else:
            webhook_log = "NORMAL_OPEN_NO_DISTURB_SOP"
        last_pushed_date = today_key

    brief_obj = {
        "schema": "GEM-V70.0-LI01-1630-BRIEFING",
        "generated_at": now_cst.strftime("%Y-%m-%d %H:%M:%S CST"),
        "target_date": target_date_str,
        "li01_verdict": li01_verdict,
        "li01_rule_hit": li01_rule_hit,
        "forecast_metrics_d1": {
            "wind_est_ms": w_d1,
            "beaufort_scale": bf_d1,
            "beaufort_label": bf_d1_str,
            "max_hs_offshore_m": hs_d1,
            "max_tp_s": tp_d1,
            "max_hs_pier_north_m": hsp_d1,
            "sato_max_ds_m": ds_d1,
            "high_tide_cd": d1_row.get("high_tide_cd", "N/A"),
            "milk_sea_acid_peak": d1_row.get("milk_sea_acid_peak", "N/A"),
        },
        "notification_tier": notify_tier,
        "notification_targets": notify_targets,
        "ready_to_copy_slip": copy_slip_text,
        "notified_date_lock": last_pushed_date,
        "webhook_dispatch_log": webhook_log,
    }

    os.makedirs(os.path.join(LOCAL_DIR, "data"), exist_ok=True)
    with open(os.path.join(LOCAL_DIR, BRIEF_JSON_PATH), "w", encoding="utf-8") as f:
        json.dump(brief_obj, f, ensure_ascii=False, indent=2)
    with open(os.path.join(LOCAL_DIR, BRIEF_MD_PATH), "w", encoding="utf-8") as f:
        f.write("```text\n" + copy_slip_text + "\n```\n")

    if push_github and tok:
        st_j = gh_write(tok, BRIEF_JSON_PATH, json.dumps(brief_obj, ensure_ascii=False, indent=2), brief_sha, f"brief(li01-1630): D+1 {target_date_str} pre-ruling [{now_cst.strftime('%H:%M CST')}]")
        _, md_sha = gh_read(tok, BRIEF_MD_PATH)
        st_m = gh_write(tok, BRIEF_MD_PATH, "# 龜山島 LI01 每日 16:30 次日開封島法定預判通報單\n\n```text\n" + copy_slip_text + "\n```\n", md_sha, f"docs(li01-md): update 16:30 slip [{now_cst.strftime('%H:%M CST')}]")
        print(f"📋 [LI01 16:30 次日預判單已同步] 目標日={target_date_str} | {li01_verdict} (HTTP {st_j}/{st_m})")

    return brief_obj


if __name__ == "__main__":
    auto_win = ("--auto-window" in sys.argv)
    generate_li01_1630_briefing(push_github=True, auto_window_notify=auto_win)
