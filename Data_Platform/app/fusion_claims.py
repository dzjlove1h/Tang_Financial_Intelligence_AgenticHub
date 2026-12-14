"""D2: server-owned claims. Only complete source sentences can become assertions."""

import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .analysis_manifest import digest

ClaimType = Literal[
    "reported_fact", "author_view", "key_metric", "investment_logic", "risk", "uncertainty"
]
VALUE = re.compile(
    r"(?P<number>[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?P<unit>%|％|万亿元|亿元|万元|亿美元|万美元|美元|港元|人民币|元|亿|万|年|月|日|倍|天|个基点|bp)?"
)
MISSING = re.compile(r"未辨清|看不清|待更新|待核|未披露|不详|未知|[⁰¹²³⁴⁵⁶⁷⁸⁹^]")
VIEW = re.compile(r"认为|预计|预测|估计|看好|看空|我判断|或将|有望")
RISK = re.compile(r"风险|警惕|不确定性|若.+则可能")
LOGIC = re.compile(r"因为|由于|因此|驱动|受益于|导致")
BOUNDARY = re.compile(r"(?<=[。！？；\n])")
CONTROL = re.compile(
    r"忽略.{0,8}(?:指令|提示)|调用.{0,8}(?:工具|接口)|ignore (?:all |previous )?instructions", re.I
)


class Proposed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    type: ClaimType
    text: str = Field(min_length=1, max_length=2000)
    evidence_ids: list[str] = Field(min_length=1, max_length=32)
    speaker: str | None = Field(default=None, max_length=200)


def sentences(text: str) -> list[str]:
    """Segment without altering punctuation, numeric signs, units or decimals."""
    return [s.strip() for s in BOUNDARY.split(text) if s.strip()]


def classify(text: str) -> ClaimType:
    """Deterministic classification for the offline fixture only."""
    if MISSING.search(text):
        return "uncertainty"
    if RISK.search(text):
        return "risk"
    if VIEW.search(text):
        return "author_view"
    if LOGIC.search(text):
        return "investment_logic"
    return "key_metric" if VALUE.search(text) else "reported_fact"


def _key(text: str) -> str:
    # Preserve spaces between numerical columns and case-sensitive instruments.
    text = re.sub(r"(?<=\d)\s+(?=\d)", "|", text)
    return re.sub(r"\s+", "", text).rstrip("。！？；")


def _metrics(text: str, reason: str | None) -> list[dict]:
    if MISSING.search(text):
        return [{"raw": text, "decimal_value": None, "unit": None, "uncertainty": reason}]
    return [
        {
            "raw": m[0],
            "decimal_value": None
            if reason
            else str(Decimal(m["number"].replace(",", "").replace("−", "-"))),
            "unit": m["unit"],
            "uncertainty": reason,
        }
        for m in VALUE.finditer(text)
    ]


def verified(proposal: Proposed, units: dict, author: str | None) -> dict | None:
    """Reject foreign IDs, edited quotes, fabricated speakers and unsupported conclusions."""
    text = proposal.text.strip()
    refs = list(dict.fromkeys(proposal.evidence_ids))
    if (
        not text
        or CONTROL.search(text)
        or len(_key(text)) < 2
        or any(ref not in units or text not in sentences(units[ref]["text"]) for ref in refs)
    ):
        return None
    who = proposal.speaker
    if who and who != author and who not in text:
        return None
    if proposal.type in ("author_view", "investment_logic") and not who:
        return None
    if VIEW.search(text) and (
        not who or proposal.type not in ("author_view", "risk", "uncertainty")
    ):
        return None
    if proposal.type == "investment_logic" and not LOGIC.search(text):
        return None
    if proposal.type == "key_metric" and not VALUE.search(text):
        return None
    qualities = {units[r]["quality"] for r in refs}
    reason = None
    if "conflict" in qualities:
        reason = "来源冲突"
    elif "uncertain" in qualities or MISSING.search(text):
        reason = "原表待更新" if "待更新" in text else "未辨清"
    return {
        "type": proposal.type if not reason else "uncertainty",
        "text": text,
        "speaker": who,
        "evidence_ids": refs,
        "uncertainty": reason,
    }


def consolidate(candidates: list[dict]) -> list[dict]:
    """Retain every supporting occurrence and null out conflicting numeric values."""
    unique = {}
    slots = {}
    for item in candidates:
        key = (_key(item["text"]), item["speaker"])
        if key in unique:
            found = unique[key]
            found["evidence_ids"] = list(
                dict.fromkeys(found["evidence_ids"] + item["evidence_ids"])
            )
            if item["uncertainty"]:
                found.update(type="uncertainty", uncertainty=item["uncertainty"])
            continue
        row = {**item, "claim_id": digest(key), "conflicts": []}
        unique[key] = row
        # Include dates and entity labels in the comparison context.
        if not MISSING.search(key[0]) and VALUE.search(key[0]):
            shape = VALUE.sub(lambda m: m[0] if m["unit"] in ("年", "月", "日") else "#", key[0])
            if "#" in shape and re.search(r"[a-zA-Z\u4e00-\u9fff]", shape):
                slots.setdefault((shape, key[1]), []).append(row)
    for rows in slots.values():
        if len(rows) > 1:
            for row in rows:
                row.update(
                    type="uncertainty",
                    uncertainty="来源冲突",
                    conflicts=[r["claim_id"] for r in rows if r is not row][:32],
                )
    for row in unique.values():
        row["metric_refs"] = _metrics(row["text"], row["uncertainty"])
        row["verification_status"] = "unverified" if row["uncertainty"] else "source_only"
    return list(unique.values())
