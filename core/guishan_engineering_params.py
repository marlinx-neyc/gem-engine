import math
from typing import Dict, Any

GUISHAN_ENG_CONSTANTS: Dict[str, Any] = {
    "island_geo": {
        "center_lat": 24.8425,
        "center_lon": 121.9510,
        "length_km": 3.3,
        "width_km": 1.7,
        "area_km2": 2.85,
        "coastline_km": 10.0,
        "dist_to_wushi_km": 10.8,
        "buoy_guishan": {"station_id": "46708A", "lat": 24.84944, "lon": 121.92556, "depth_m": 22.0},
        "buoy_longdong": {"station_id": "46694A", "lat": 25.09833, "lon": 121.92444, "depth_m": 32.0},
        "gauge_suao": {"lat": 24.62472, "lon": 121.87583}
    },
    "tidal_datum_msl": {
        "HHWL_m": 2.50,
        "MHWL_spring_m": 1.45,
        "MWL_m": 0.93,
        "MLWL_spring_m": 0.00,
        "LWL_wushi_m": 0.38,
        "lowest_astro_tide_m": -0.20,
        "spring_low_tide_2026_min_m": -0.53
    },
    "north_pier": {
        "name": "北岸碼頭 (基樁式鋼構桁架透水碼頭)",
        "lat": 24.843727,
        "lon": 121.943732,
        "built_roc_year": 92,
        "structure_type": "PERMEABLE_STEEL_TRESTLE",
        "seabed_slope": 0.05,
        "design_depth_m": 8.50,
        "seasonal_scour_fluctuation_m": 1.0,
        "hs_berth_ideal_m": 0.50,
        "hs_berth_limit_m": 0.95,
        "weff_limit_ms": 8.50,
        "deck_elevation_m": 3.20,
        "runup_coeff": 0.95
    },
    "south_pier": {
        "name": "南岸碼頭 (重力式實體沉箱碼頭)",
        "lat": 24.840441,
        "lon": 121.939794,
        "built_roc_year": 98,
        "structure_type": "SOLID_GRAVITY_CAISSON",
        "caisson_dim_m": (28.0, 25.0, 7.8),
        "seabed_slope": 0.20,
        "geology_layers": "安山岩質粗礫石層(10-25cm, 偶見50cm~5m/30t巨礫, SPT-N>100)",
        "design_depth_m": 9.80,
        "silted_berth_depth_m": 3.71,
        "channel_shoal_min_m": 2.43,
        "displaced_tetrapod": {
            "weight_tons": 40.0,
            "height_m": 4.0,
            "width_m": 4.3,
            "volume_m3": 17.4,
            "standoff_from_quay_m": 1.50,
            "top_elevation_wl_m": -0.20
        },
        "annual_siltation_m3": 10000.0,
        "annual_dredging_cost_twd_million": (4.0, 6.0),
        "extreme_dredging_cost_twd_million": 10.0,
        "hs_berth_limit_m": 1.13,
        "weff_limit_ms": 10.17,
        "deck_elevation_m": 2.50,
        "runup_coeff": 1.35
    },
    "vessels": {
        "official_wufu": {"name": "東北角五福號", "mmsi": "416017708", "call_sign": "BR5216", "draft_m": 1.20, "c_b": 0.65},
        "tourist_ferry": {"name": "常態賞鯨載客船隊", "draft_m": 2.00, "c_b": 0.68}
    },
    "wave_climate_mike21": {
        "summer_baseline": {"hs_m": 1.05, "tp_s": 7.6, "dir": "ESE"},
        "winter_baseline": {"hs_m": 1.45, "tp_s": 8.1, "dir": "NE"},
        "typhoon_50yr": {"hs_m": 11.19, "tp_s": 13.85},
        "soulik_2013_max_hs_m": 9.72
    }
}

def return_period_typhoon_wave(rp_years: float = 50.0) -> Dict[str, float]:
    hs = 8.69 + 0.05 * float(rp_years)
    tp = 4.14 * math.sqrt(hs)
    return {"rp_years": rp_years, "hs_m": round(hs, 2), "tp_s": round(tp, 2)}
