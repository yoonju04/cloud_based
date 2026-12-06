"""OpenSCENARIO parameter loader for the AEB deceleration scenario.

The built-in kinematic model and the esmini path both read these names from
`scenarios/aeb_deceleration.xosc`, so a parameter edit moves every backend.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path


PLATFORM_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_XOSC = PLATFORM_ROOT / "scenarios" / "aeb_deceleration.xosc"

_PARAM_NAMES = {
    "EgoSpeed": "ego_speed_mps",
    "LeadGap": "lead_gap_m",
    "LeadSpeed": "lead_speed_mps",
    "LeadDecel": "lead_decel_mps2",
    "BrakeTime": "lead_brake_time_s",
    "AebDecel": "aeb_decel_mps2",
}


@dataclass
class ScenarioParams:
    ego_speed_mps: float = 16.67
    lead_gap_m: float = 32.0
    lead_speed_mps: float = 16.67
    lead_decel_mps2: float = 6.5
    lead_brake_time_s: float = 2.0
    aeb_decel_mps2: float = 7.5
    xosc_path: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict) -> "ScenarioParams":
        known = {field: payload[field] for field in cls.__dataclass_fields__ if field in payload}
        return cls(**known)


def parse_xosc(path: Path | None = None) -> ScenarioParams:
    xosc = Path(path) if path else DEFAULT_XOSC
    if not xosc.is_file():
        params = ScenarioParams()
        params.xosc_path = str(xosc)
        return params
    tree = ET.parse(xosc)
    root = tree.getroot()
    values: dict[str, float] = {}
    for node in root.iter():
        tag = node.tag.split("}")[-1]
        if tag != "ParameterDeclaration":
            continue
        name = node.attrib.get("name", "")
        if name not in _PARAM_NAMES:
            continue
        values[_PARAM_NAMES[name]] = float(node.attrib["value"])
    params = ScenarioParams(**values)
    params.xosc_path = str(xosc)
    return params
