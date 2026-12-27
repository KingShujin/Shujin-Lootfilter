"""Editable drop rules, shared by the market table and its quick actions."""

from dataclasses import dataclass, field

from evi_loot_policy import money_threshold
from market_currency_settings import ITEM_VISIBILITY_MODES, bounded_integer

CONDITION_FIELDS = {"ilvl": ("Item level", 100), "quality": ("Quality", 100), "sockets": ("Sockets", 6)}


@dataclass
class ItemRuleDraft:
    visibility: str
    minimum: str
    conditions: dict = field(default_factory=dict)
    corruption: str = "Either"
    style: dict = field(default_factory=dict)

    @classmethod
    def from_rule(cls, key, rule):
        corrupted = rule.get("corrupted")
        return cls(
            ITEM_VISIBILITY_MODES.get(rule.get("mode"), "Auto"),
            str(rule.get("value", rule.get("minimum", 0 if key == "Gold" else 1))),
            {name: str(rule.get(name, "")) for name in CONDITION_FIELDS},
            "Either" if corrupted is None else "Corrupted" if corrupted else "Uncorrupted",
            dict(rule.get("style", {})),
        )

    def to_rule(self, key, *, stackable):
        mode = next((mode for mode, label in ITEM_VISIBILITY_MODES.items() if label == self.visibility), "auto")
        if mode in ("stack", "value") and not stackable:
            raise ValueError("This item does not support stack rules.")
        if mode == "value" and key == "Gold":
            raise ValueError("Gold uses a pile size. Choose Minimum stack.")
        if mode == "auto" and not self.style:
            return None
        result = {"mode": mode}
        if mode == "stack":
            result["minimum"] = bounded_integer(self.minimum.strip(), minimum=0 if key == "Gold" else 1)
        elif mode == "value":
            result["value"] = money_threshold(self.minimum.strip())
        if mode != "auto" and not stackable:
            for name, (label, limit) in CONDITION_FIELDS.items():
                value = self.conditions.get(name, "").strip()
                if value:
                    try:
                        result[name] = bounded_integer(value, minimum=1, maximum=limit)
                    except ValueError:
                        raise ValueError(f"{label} must be a whole number from 1 to {limit}.") from None
            if self.corruption != "Either":
                result["corrupted"] = self.corruption == "Corrupted"
        if self.style:
            result["style"] = dict(self.style)
        return result
