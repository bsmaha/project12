"""Trend chart geometry for app/measurements/series.html. Plain Python, no Django."""
import datetime as dt

from .catalog import text

LEFT, RIGHT, TOP, BOTTOM = 50, 322, 24, 150  # inside a 340 x 176 viewBox


def _day(d):
    return f"{d.day} {d:%b %Y}"


def trend(points, unit, paired=False):
    """One line over real time (two for blood pressure), or None with fewer than two points. The scale fits the values
    and says so with its own numbers; it never marks a normal range or a target."""
    if len(points) < 2:
        return None

    def at(p):
        return dt.datetime.combine(p["date"], p["time"] or dt.time()).timestamp()
    t0, t1 = at(points[0]), at(points[-1])
    values = [v for p in points for v in (p["value"], p["value2"]) if v is not None]
    low, high = float(min(values)), float(max(values))
    pad = (high - low) * 0.08 or 1

    def x(p):
        return round(LEFT + (at(p) - t0) / (t1 - t0) * (RIGHT - LEFT), 1) if t1 > t0 else (LEFT + RIGHT) / 2

    def y(v):
        return round(BOTTOM - (float(v) - low + pad) / (high - low + 2 * pad) * (BOTTOM - TOP), 1)

    lines = []
    for key, label in (("value", "Systolic" if paired else ""), ("value2", "Diastolic")):
        dots = [{"x": x(p), "y": y(p[key]), "synced": p["synced"],
                 "title": f"{_day(p['date'])}: {p['text']} {unit}, {p['source']}" + (f", {p['fasting'].lower()}" if p["fasting"] else "")}
                for p in points if p[key] is not None]
        if dots:
            lines.append({"label": label, "dots": dots, "points": " ".join(f"{d['x']},{d['y']}" for d in dots), "dashed": key == "value2",
                          "label_y": min(d["y"] for d in dots) - 10})
    ticks = [min(values)] if low == high else [min(values), max(values)]
    return {"lines": lines, "small": len(points) > 40, "grid": [{"y": y(v), "ty": y(v) + 4, "v": text(v)} for v in ticks],
            "from": _day(points[0]["date"]), "to": _day(points[-1]["date"]), "both_sources": len({p["synced"] for p in points}) > 1}
