"""Static native category routes. No matching against the title or body."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

_routes = json.loads(Path(__file__).with_name("routes.json").read_text(encoding="utf-8"))
CLASSES: dict[str, str] = _routes["classes"]
JIN10: dict[str, str] = _routes["jin10"]
EQN = {
    "pricechange": ("价格异动", "价格异动"),
    "oi": ("OI价格异动", "OI异动"),
    "major": ("加密重大行情", "重大行情"),
}
_topics = {
    (topic_id, name): codes for codes, pairs in _routes["cls"].items() for topic_id, name in pairs
}


class NativeCategory(BaseModel):
    """A visible topic ID and name, or a Jin10 tab name without a synthetic ID."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    id: str | None = Field(None, pattern=r"^[0-9]{1,24}$")
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00]+$")


def route(platform: str, labels: list[NativeCategory]) -> list[str]:
    """Return unique categories in display order. Unsupported or unknown labels add nothing."""
    if platform == "eqn":
        names = {label.name for label in labels if label.id is None}
        return [category for name, category in EQN.values() if name in names]
    codes = set()
    for label in labels:
        if platform == "cls":
            codes.update(_topics.get((label.id, label.name), ""))
        elif platform == "jin10" and label.id is None:
            codes.update(JIN10.get(label.name, ""))
    return [name for code, name in CLASSES.items() if code in codes]
