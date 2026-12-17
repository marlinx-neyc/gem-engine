# -*- coding: utf-8 -*-
"""正統張志春拆補法時家轉盤奇門模組（純參考層，不覆寫 Hard VETO 紅線）"""
import math
from datetime import datetime, date, timezone, timedelta

CST = timezone(timedelta(hours=8))
STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
SANQI_LIUYI = ["戊", "己", "庚", "辛", "壬", "癸", "丁", "丙", "乙"]
ANCHOR_DATE = date(2002, 12, 22)  # 《神奇之門》p.81 甲子日錨點
CW_RING = [1, 8, 3, 4, 9, 2, 7, 6]
STAR_ORDER = ["天蓬", "天任", "天沖", "天輔", "天英", "天芮", "天柱", "天心"]
DOOR_ORDER = ["休門", "生門", "傷門", "杜門", "景門", "死門", "驚門", "開門"]
DEITY_ORDER = ["值符", "螣蛇", "太陰", "六合", "白虎", "玄武", "九地", "九天"]
HOME_STAR = dict(zip(CW_RING, STAR_ORDER)); HOME_STAR[5] = "天禽"
HOME_DOOR = dict(zip(CW_RING, DOOR_ORDER)); HOME_DOOR[5] = "死門"
BRANCH_TO_PALACE = {0: 1, 1: 8, 2: 8, 3: 3, 4: 4, 5: 4, 6: 9, 7: 2, 8: 2, 9: 7, 10: 6, 11: 6}
XUN_TO_YI = {0: "戊", 10: "己", 8: "庚", 6: "辛", 4: "壬", 2: "癸"}
SOLAR_TERMS_TABLE = [
    ("春分", True, (3, 9, 6)), ("清明", True, (4, 1, 7)), ("穀雨", True, (5, 2, 8)),
    ("立夏", True, (4, 1, 7)), ("小滿", True, (5, 2, 8)), ("芒種", True, (6, 3, 9)),
    ("夏至", False, (9, 3, 6)), ("小暑", False, (8, 2, 5)), ("大暑", False, (7, 1, 4)),
    ("立秋", False, (2, 5, 8)), ("處暑", False, (1, 4, 7)), ("白露", False, (9, 3, 6)),
    ("秋分", False, (7, 1, 4)), ("寒露", False, (6, 9, 3)), ("霜降", False, (5, 8, 2)),
    ("立冬", False, (6, 9, 3)), ("小雪", False, (5, 8, 2)), ("大雪", False, (4, 7, 1)),
    ("冬至", True, (1, 7, 4)), ("小寒", True, (2, 8, 5)), ("大寒", True, (3, 9, 6)),
    ("立春", True, (8, 5, 2)), ("雨水", True, (9, 6, 3)), ("驚蟄", True, (1, 7, 4)),
]
DEITY_ACTION_MAP = {
    "值符": "鎮守", "螣蛇": "示警", "太陰": "蔭護", "六合": "協同",
    "白虎": "警戒", "玄武": "變局", "九地": "固守", "九天": "遠揚",
}
W_QIMEN_WEIGHTS = {"q_heaven": 0.25, "q_earth": 0.30, "q_human": 0.25, "q_deity": 0.20}


def solar_longitude_deg(dt_cst: datetime) -> float:
    u = dt_cst.astimezone(timezone.utc)
    y, m = u.year, u.month
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + (a // 4)
    day_frac = u.day + (u.hour + u.minute / 60.0 + u.second / 3600.0) / 24.0
    jd = int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + day_frac + b - 1524.5
    n = jd - 2451545.0
    l0 = (280.460 + 0.9856474 * n) % 360.0
    g = math.radians((357.528 + 0.9856003 * n) % 360.0)
    return (l0 + 1.915 * math.sin(g) + 0.020 * math.sin(2.0 * g)) % 360.0


def compute_qimen_chaibu_pan(dt_cst: datetime) -> dict:
    dt_cst = dt_cst.replace(tzinfo=CST) if dt_cst.tzinfo is None else dt_cst.astimezone(CST)
    lon = solar_longitude_deg(dt_cst)
    term_name, is_yang, ju_triple = SOLAR_TERMS_TABLE[int((lon % 360.0) // 15.0)]
    y = dt_cst.year - (1 if (dt_cst.month <= 2 and lon < 315.0) else 0)
    y_idx = (y - 1984) % 60
    m_ord = int(((lon - 315.0) % 360.0) // 30.0)
    m_b = (2 + m_ord) % 12
    m_s = (((y_idx % 10) % 5) * 2 + 2 + m_ord) % 10

    eff_date = dt_cst.date() + timedelta(days=1) if dt_cst.hour == 23 else dt_cst.date()
    d_idx = (eff_date - ANCHOR_DATE).days % 60
    d_s, d_b = d_idx % 10, d_idx % 12
    h_b = ((dt_cst.hour + 1) // 2) % 12
    h_s = ((d_s % 5) * 2 + h_b) % 10

    ft_b = (d_b - (d_s % 5)) % 12
    yuan_idx, yuan_name = (0, "上元") if ft_b in (0, 6, 3, 9) else ((1, "中元") if ft_b in (2, 8, 5, 11) else (2, "下元"))
    ju = ju_triple[yuan_idx]
    dun_label = "陽遁" if is_yang else "陰遁"

    earth = {(((ju - 1 + i) % 9) + 1 if is_yang else ((ju - 1 - i) % 9) + 1): g for i, g in enumerate(SANQI_LIUYI)}
    earth_inv = {g: p for p, g in earth.items()}

    xun_b = (h_b - h_s) % 12
    xun_yi = XUN_TO_YI[xun_b]
    xun_p = earth_inv[xun_yi]
    active_xp = 2 if xun_p == 5 else xun_p
    zf_star, zs_door = HOME_STAR[active_xp], HOME_DOOR[active_xp]

    zf_raw = earth_inv[xun_yi if h_s == 0 else STEMS[h_s]]
    zf_t = 2 if zf_raw == 5 else zf_raw
    zf_ri = CW_RING.index(zf_t)
    zf_si = STAR_ORDER.index(zf_star)
    h_stars, h_stems = {}, {}
    for off in range(8):
        p = CW_RING[(zf_ri + off) % 8]
        hp = CW_RING[(zf_si + off) % 8]
        sn = STAR_ORDER[(zf_si + off) % 8]
        h_stars[p] = sn + ("(禽)" if sn == "天芮" else "")
        h_stems[p] = earth[hp] + (f"({earth[5]})" if sn == "天芮" else "")

    steps = (h_b - xun_b) % 12
    zs_raw = ((xun_p - 1 + steps) % 9) + 1 if is_yang else ((xun_p - 1 - steps) % 9) + 1
    zs_t = 2 if zs_raw == 5 else zs_raw
    zs_ri = CW_RING.index(zs_t)
    zs_di = DOOR_ORDER.index(zs_door)
    doors = {CW_RING[(zs_ri + off) % 8]: DOOR_ORDER[(zs_di + off) % 8] for off in range(8)}
    deities = {CW_RING[(zf_ri + off) % 8 if is_yang else (zf_ri - off) % 8]: dn for off, dn in enumerate(DEITY_ORDER)}

    xk = BRANCHES[(xun_b - 2) % 12] + BRANCHES[(xun_b - 1) % 12]
    hm = {8: 2, 0: 2, 4: 2, 2: 8, 6: 8, 10: 8, 5: 11, 9: 11, 1: 11, 11: 5, 3: 5, 7: 5}[h_b]
    palaces = {
        p: {
            "star": h_stars[p],
            "heaven_stem": h_stems[p],
            "earth_stem": earth[p] + (f"({earth[5]})" if p == 2 else ""),
            "door": doors[p],
            "deity": deities[p],
            "deity_label": f"{deities[p]}{DEITY_ACTION_MAP[deities[p]]}",
            "is_zhishi": (p == zs_t),
            "is_zhifu": (p == zf_t),
        }
        for p in CW_RING
    }
    return {
        "method": "CHAI_BU_TURN_PAN",
        "solar_longitude_deg": round(lon, 2),
        "solar_term": term_name,
        "yuan": yuan_name,
        "dun": dun_label,
        "ju": ju,
        "label": f"{dun_label}{ju}局・{term_name}{yuan_name}",
        "ganzhi": {
            "year": STEMS[y_idx % 10] + BRANCHES[y_idx % 12],
            "month": STEMS[m_s] + BRANCHES[m_b],
            "day": STEMS[d_s] + BRANCHES[d_b],
            "hour": STEMS[h_s] + BRANCHES[h_b],
        },
        "zhifu": f"{zf_star}(落{zf_t}宮)",
        "zhishi": f"{zs_door}(落{zs_t}宮)",
        "xunkong": xk,
        "horse": f"{BRANCHES[hm]}(落{BRANCH_TO_PALACE[hm]}宮)",
        "is_fuyin": (zf_t == active_xp and zs_t == active_xp),
        "north_pier_kan1": palaces[1],
        "south_pier_li9": palaces[9],
        "palaces": palaces,
    }


def compute_w_qimen(qh: float, qe: float, qhu: float, qd: float) -> float:
    return round(
        W_QIMEN_WEIGHTS["q_heaven"] * max(0.0, min(1.0, float(qh)))
        + W_QIMEN_WEIGHTS["q_earth"] * max(0.0, min(1.0, float(qe)))
        + W_QIMEN_WEIGHTS["q_human"] * max(0.0, min(1.0, float(qhu)))
        + W_QIMEN_WEIGHTS["q_deity"] * max(0.0, min(1.0, float(qd))),
        3,
    )
