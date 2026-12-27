"""Shared drop families and their native item-filter selectors."""

from collections import defaultdict
from dataclasses import dataclass
import re


GROUPS = ("Currency & crafting", "League rewards", "Maps & progression")
MODES = {"show": "Always show", "hide": "Hide", "stack": "Minimum stack", "tier": "Minimum tier"}
MAX_STACK = 100_000_000
CORE_CURRENCY = ("Chaos Orb", "Divine Orb", "Exalted Orb", "Mirror of Kalandra", "Orb of Alchemy",
                 "Orb of Augmentation", "Orb of Transmutation", "Regal Orb", "Vaal Orb", "Scroll of Wisdom")


@dataclass(frozen=True)
class Family:
    key: str
    title: str
    group: str
    sources: tuple = ()
    names: str = ""
    poe2_classes: tuple = ()
    poe1_classes: tuple = ()
    stack: bool = True
    tier: str = ""
    game: str = ""
    base_contains: tuple = ()

    def classes(self, game):
        return self.poe1_classes if game == "PoE 1" else self.poe2_classes


CRAFT, LEAGUE, MAPS = GROUPS

# Named families are ordered from specific to broad. This assigns an Abyss Omen
# to Omens, a Breach Catalyst to Catalysts, and a league tablet to Tablets.
FAMILIES = (
    Family("omens", "Omens", CRAFT, ("Omen",), r"\bomen\b", ("Omen",)),
    Family("essences", "Essences", CRAFT, ("Essences", "Essence"), r"\bessence\b",
           base_contains=("Essence",)),
    Family("catalysts", "Catalysts", CRAFT, names=r"\bcatalyst\b"),
    Family("sockets", "Socketables", CRAFT, ("Runes", "SoulCores"), r"\b(?:rune|soul core)\b",
           poe2_classes=("Augment",), game="PoE 2"),
    Family("smithing", "Verisium & forgemarks", CRAFT, ("Verisium", "Forgemarks"),
           r"\b(?:verisium|forgemark)\b", game="PoE 2"),
    Family("delve", "Fossils & resonators", CRAFT, ("Fossil", "Resonator"), r"\b(?:fossil|resonator)\b",
           game="PoE 1"),
    Family("oils", "Oils", CRAFT, ("Oil",), r"\boil\b", game="PoE 1"),
    Family("divination", "Divination cards", LEAGUE, ("DivinationCard",), poe1_classes=("Divination Cards",),
           game="PoE 1"),
    Family("scarabs", "Scarabs", MAPS, ("Scarab",), r"\bscarab\b", game="PoE 1"),
    Family("tablets", "Precursor tablets", MAPS, ("UniqueTablets", "PrecursorTablets"), r"\btablet\b",
           ("Tablet",), stack=False, game="PoE 2"),
    Family("gems", "Gems", MAPS, ("LineageSupportGems", "UncutGems"),
           r"^uncut (?:skill|spirit|support) gem$", ("Skill Gems", "Support Gems"),
           ("Skill Gems", "Support Gems"), stack=False),
    Family("waystones", "Waystones", MAPS, names=r"^waystone\b", poe2_classes=("Waystones",),
           stack=False, tier="WaystoneTier", game="PoE 2"),
    Family("maps", "Maps", MAPS, poe1_classes=("Maps",), stack=False, tier="MapTier", game="PoE 1"),
    Family("trials", "Trial keys & relics", MAPS, ("UniqueSanctumRelics",),
           r"\b(?:djinn barya|inscribed ultimatum|trial coin|relic|forbidden tome)\b",
           stack=False),
    Family("idols", "Idols", LEAGUE, ("Idols",), r"\bidol\b", stack=False),
    Family("wombgifts", "Wombgifts", LEAGUE, ("Wombgift",), r"\bwombgift\b",
           ("Wombgifts",), game="PoE 2"),
    Family("heist", "Heist contracts & blueprints", LEAGUE, poe1_classes=("Contracts", "Blueprints"),
           stack=False, game="PoE 1"),
    Family("incubators", "Incubators", LEAGUE, names=r"\bincubator\b", poe1_classes=("Incubators",),
           game="PoE 1"),
    Family("abyss", "Abyss", LEAGUE, ("Abyss",), r"\b(?:abyssal|stygian spire|abyssal bone)\b"),
    Family("breach", "Breach", LEAGUE, ("Breach",), r"\b(?:breach|breachstone|breachlord)\b"),
    Family("delirium", "Delirium", LEAGUE, ("Delirium", "DeliriumOrb"), r"\b(?:distilled|simulacrum|delirium orb)\b"),
    Family("logbooks", "Expedition logbooks", LEAGUE, names=r"\bexpedition logbook\b",
           poe2_classes=("Expedition Logbook",), stack=False),
    Family("expedition", "Expedition materials", LEAGUE, ("Expedition", "Artifact"),
           r"\b(?:artifact|exotic coinage|scrap metal|burial medallion|astragali)\b"),
    Family("ritual", "Ritual rewards", LEAGUE, ("Ritual",), r"\b(?:audience with the king|ritual vessel|ritual splinter)\b"),
    Family("tattoos", "Tattoos & runegrafts", LEAGUE, ("Tattoo", "Runegraft"),
           r"\b(?:tattoo|runegraft)\b", game="PoE 1"),
    Family("fragments", "Boss keys & fragments", MAPS, ("Fragment", "Fragments"),
           r"\b(?:fragment|pinnacle key|vault key)\b", ("Pinnacle Keys", "Vault Keys")),
    Family("currency", "Basic currency", CRAFT, ("Currency",)),
)
FAMILY_BY_KEY = {family.key: family for family in FAMILIES}
# Legacy profiles only. Gold is edited as an individual item.
FAMILY_BY_KEY["gold"] = Family("gold", "Gold", CRAFT)


def basic_currency_names(snapshot):
    return (set(CORE_CURRENCY) | {"Gold"} | set(snapshot.get("currencies", ())) |
            {name for name, category in snapshot.get("exchange_categories", {}).items() if category == "Currency"})


def families(game):
    return tuple(family for family in FAMILIES if not family.game or family.game == game)


def drop_visibility(rules):
    raw = rules.get("drop_visibility", {})
    if not isinstance(raw, dict):
        raise ValueError("Drop family settings must be an object.")
    normalized = {}
    for key, rule in raw.items():
        family = FAMILY_BY_KEY.get(key)
        if not family or not isinstance(rule, dict):
            raise ValueError("Unknown drop family.")
        mode = rule.get("mode")
        if mode in ("show", "hide") and set(rule) == {"mode"}:
            normalized[key] = {"mode": mode}
        elif (mode in ("tier", "stack") and set(rule) == {"mode", "minimum"} and
              type(rule["minimum"]) is int and (
                  mode == "tier" and family.tier and 1 <= rule["minimum"] <= 20 or
                  mode == "stack" and family.stack and 1 <= rule["minimum"] <= MAX_STACK)):
            normalized[key] = {"mode": mode, "minimum": rule["minimum"]}
        else:
            raise ValueError(f"Invalid drop rule for {family.title}.")
    return normalized


def classify(name, source, is_currency, definitions):
    for family in definitions:
        if (family.names and re.search(family.names, name, re.IGNORECASE) or
                source and source in family.sources or family.key == "currency" and is_currency):
            return family.key
    return None


def family_catalog(snapshot, game):
    """Build exact base groups from exchange identities and the saved local catalog."""
    groups = defaultdict(list)
    definitions = families(game)
    raw_sources = snapshot.get("exchange_categories", {})
    currency = basic_currency_names(snapshot) - {"Gold"}
    names = set(snapshot.get("prices", {})) | set(snapshot.get("loot_names", ())) | set(raw_sources) | currency
    source_by_name = {entry["base"]: entry["category"] for entry in snapshot.get("item_catalog", ())
                      if entry.get("category") in ("UniqueSanctumRelics", "UniqueTablets", "PrecursorTablets")}
    names.update(source_by_name)
    names.discard("Gold")
    if game == "PoE 2":
        names.update(("Uncut Skill Gem", "Uncut Support Gem", "Uncut Spirit Gem", "Djinn Barya",
                      "Inscribed Ultimatum", "Expedition Logbook", "Broken Circle Artifact",
                      "Black Scythe Artifact", "Order Artifact", "Sun Artifact"))
    else:
        names.update(("Forbidden Tome", "Expedition Logbook"))
    for name in sorted(names):
        if not isinstance(name, str) or not name or not name.isprintable() or '"' in name:
            continue
        # Prefer a family-specific name across the whole catalog before a broad source label.
        source = source_by_name.get(name) or raw_sources.get(name)
        if key := classify(name, source, name in currency, definitions):
            groups[key].append(name)
    return groups


def drop_selectors(family, names, game):
    """Yield native selectors using supported classes and exact known bases."""
    if classes := family.classes(game):
        yield "Class == " + " ".join(f'"{value}"' for value in classes)
    if family.base_contains:
        yield "BaseType " + " ".join(f'"{value}"' for value in family.base_contains)
        names = [name for name in names if not any(value.casefold() in name.casefold() for value in family.base_contains)]
    for start in range(0, len(names), 20):
        yield "BaseType == " + " ".join(f'"{name}"' for name in names[start:start + 20])
