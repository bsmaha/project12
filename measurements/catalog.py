"""What can be recorded, in which units, and how units convert for display. Plain Python, no Django.

A value is stored exactly as entered, in the unit it was entered in; converting happens only when it is shown. The limits
only catch typing mistakes. They are deliberately far wider than any healthy range and say nothing about a result."""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal as D


@dataclass(frozen=True)
class Unit:
    code: str
    factor: D  # value in this unit = value in the first unit of its scale * factor + offset
    places: int  # decimals shown after a conversion; values shown in their own unit are never rounded
    offset: D = D(0)


SCALES = {
    "mass": [Unit("kg", D(1), 1), Unit("lb", D("2.2046226218"), 1)],
    "length": [Unit("cm", D(1), 1), Unit("in", 1 / D("2.54"), 1)],
    "pressure": [Unit("mmHg", D(1), 0)],
    "cholesterol": [Unit("mmol/L", D(1), 2), Unit("mg/dL", D("38.67"), 0)],
    "triglycerides": [Unit("mmol/L", D(1), 2), Unit("mg/dL", D("88.57"), 0)],
    "glucose": [Unit("mmol/L", D(1), 1), Unit("mg/dL", D("18.016"), 0)],
    "hba1c": [Unit("mmol/mol", D(1), 0), Unit("%", D("0.09148"), 1, D("2.152"))],  # IFCC to NGSP master equation
}


@dataclass(frozen=True)
class Metric:
    code: str
    label: str
    group: str
    scale: str
    low: D  # typing limits, in the first unit of the scale
    high: D
    display: str = ""  # metrics that share a member's display unit; empty = the scale's own name

    @property
    def units(self):
        return [u.code for u in SCALES[self.scale]]

    @property
    def unit_key(self):
        return self.display or self.scale


BODY, PRESSURE, LIPIDS, GLUCOSE, HBA1C = "body", "blood-pressure", "cholesterol", "glucose", "hba1c"
GROUPS = {BODY: "Body measurements", PRESSURE: "Blood pressure", LIPIDS: "Cholesterol", GLUCOSE: "Glucose", HBA1C: "HbA1c"}
FASTING_GROUPS = (LIPIDS, GLUCOSE)
METRICS = [
    Metric("weight", "Weight", BODY, "mass", D(20), D(400)),
    Metric("waist", "Waist", BODY, "length", D(20), D(300)),
    Metric("chest", "Chest", BODY, "length", D(20), D(300)),
    Metric("hips", "Hips", BODY, "length", D(20), D(300)),
    Metric("arm_left", "Upper arm, left", BODY, "length", D(5), D(100)),
    Metric("arm_right", "Upper arm, right", BODY, "length", D(5), D(100)),
    Metric("thigh_left", "Thigh, left", BODY, "length", D(10), D(150)),
    Metric("thigh_right", "Thigh, right", BODY, "length", D(10), D(150)),
    Metric("blood_pressure", "Blood pressure", PRESSURE, "pressure", D(20), D(350)),  # systolic, with diastolic beside it
    Metric("cholesterol_total", "Total cholesterol", LIPIDS, "cholesterol", D("0.1"), D(50), "lipids"),
    Metric("cholesterol_ldl", "LDL cholesterol", LIPIDS, "cholesterol", D("0.1"), D(50), "lipids"),
    Metric("cholesterol_hdl", "HDL cholesterol", LIPIDS, "cholesterol", D("0.1"), D(50), "lipids"),
    Metric("triglycerides", "Triglycerides", LIPIDS, "triglycerides", D("0.1"), D(150), "lipids"),
    Metric("glucose", "Glucose", GLUCOSE, "glucose", D("0.3"), D(100)),
    Metric("hba1c", "HbA1c", HBA1C, "hba1c", D(5), D(250)),
]
BY_CODE = {m.code: m for m in METRICS}
UNIT_CHOICES = {m.unit_key: m.units for m in METRICS}


def _unit(metric, code):
    return next(u for u in SCALES[metric.scale] if u.code == code)


def _raw(metric, value, unit, to):
    a, b = _unit(metric, unit), _unit(metric, to)
    return (value - a.offset) / a.factor * b.factor + b.offset


def convert(metric, value, unit, to):
    """`value` for display in unit `to`: untouched when it already is in that unit, else rounded to that unit's decimals."""
    if value is None or unit == to:
        return value
    return _raw(metric, value, unit, to).quantize(D(1).scaleb(-_unit(metric, to).places), ROUND_HALF_UP)


def limits(metric, unit):
    """The typing limits in `unit`."""
    first = metric.units[0]
    return tuple(convert(metric, v, first, unit) for v in (metric.low, metric.high))


def text(value):
    """A number as people write it: 82.5, 80, 0. A value that isn't there is a dash, never 0."""
    if value is None:
        return "–"
    out = f"{value:f}"
    return (out.rstrip("0").rstrip(".") if "." in out else out).replace("-", "−")
