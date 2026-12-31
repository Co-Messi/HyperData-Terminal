"""How much is close to liquidation, by distance."""
from __future__ import annotations

from hyperdata_terminal.config.settings import LIQ_ZONE_1_PCT, LIQ_ZONE_2_PCT, LIQ_ZONE_5_PCT

ZONES = ((LIQ_ZONE_1_PCT, "bold red"), (LIQ_ZONE_2_PCT, "bold yellow"), (LIQ_ZONE_5_PCT, "bright_yellow"))


def compute_zone_breakdown(positions: list) -> list[dict]:
    """Long and short USD within each distance. Zones are cumulative: the 5%
    zone includes everything in the 1% zone."""
    out = []
    for threshold, style in ZONES:
        inside = [p for p in positions if p.distance_pct <= threshold]
        longs = [p.size_usd for p in inside if p.side == "long"]
        shorts = [p.size_usd for p in inside if p.side != "long"]
        out.append({
            "threshold": threshold, "label": f"<{threshold:g}%", "style": style,
            "long_count": len(longs), "long_value": sum(longs),
            "short_count": len(shorts), "short_value": sum(shorts),
            "total_value": sum(longs) + sum(shorts),
        })
    return out
