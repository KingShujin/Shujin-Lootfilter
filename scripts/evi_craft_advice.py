"""Rules and market evidence for the PoE 2 1.0 resale adviser."""

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from statistics import median

from evi_craft_targets import MIN_SELLERS
from evi_item_pricing import CUT, MARKER, chaos, comparable_query, compare, stats_choices


ARMOUR = frozenset({"boots", "gloves", "helmets", "body armours"})
SHIELDS = frozenset({"tower shields", "bucklers", "targes", "crest shields", "shields"})
JEWELLERY = frozenset({"rings", "amulets", "belts"})
ONE_HAND = frozenset({"one hand swords", "one hand axes", "one hand maces", "spears",
                      "daggers", "claws", "flails"})
TWO_HAND = frozenset({"two hand swords", "two hand axes", "two hand maces", "bows",
                      "crossbows", "quarterstaves", "traps"})
CASTER = frozenset({"wands", "staves", "sceptres", "foci"})
GEAR = ARMOUR | SHIELDS | JEWELLERY | ONE_HAND | TWO_HAND | CASTER | {
    "quivers", "jewels", "flasks", "charms", "sanctified relics", "talismans",
}
CUTTABLE = {"skill gems", "spirit gems", "meta gems", "persistent skill gems"}


@dataclass(frozen=True)
class Craft:
    currency: str
    effect: str
    risk: str
    state: dict | None = None
    added_stat: str | None = None
    units: int = 1


@dataclass(frozen=True)
class CraftAssessment:
    message: str
    confidence: str = "review"
    gain: Decimal | None = None
    target_ask: Decimal | None = None
    resale_ask: Decimal | None = None
    heading: str | None = None


def price(snapshot, currency):
    try:
        value = Decimal(snapshot.get("raw_prices", {}).get(currency, "0"))
        volume = snapshot.get("volumes", {}).get(currency)
        if value.is_finite() and value > 0 and (volume is None or Decimal(volume) >= 1):
            return value
    except (ValueError, TypeError, InvalidOperation):
        pass
    return None


def fresh(snapshot):
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(snapshot["updated"])
        return bool(snapshot.get("league")) and -300 <= age.total_seconds() <= 3600
    except (ValueError, KeyError, TypeError):
        return False


def budget(value, default=Decimal(5)):
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() and 0 <= amount <= 100_000 else default
    except InvalidOperation:
        return default


def supported(item):
    return item.item_class.casefold() in GEAR or item.is_gem or (
        item.unidentified and item.rarity in {"Magic", "Rare", "Unique"})


def locked(item):
    if item.bound:
        return "Account-bound item · no resale"
    if item.mirrored:
        return "Mirrored · sell as-is"
    if item.corrupted:
        return "Corrupted · compare or sell as-is"
    return ""


def identified_cohort(item, base):
    """The sample is of revealed listings, with hidden tier kept out of the query."""
    revealed = replace(item, unidentified=False, unidentified_tier=0)
    return comparable_query(revealed, base, [])


def orb_tiers(item, plain, greater, perfect, effect):
    yield Craft(plain, effect, "Random roll")
    for grade, minimum in (("Greater", greater), ("Perfect", perfect)):
        if item.item_level >= minimum:
            yield Craft(f"{grade} {plain}", f"{effect} · minimum modifier level {minimum}", "Random roll")


def essences(item, kind):
    # Listed mod floors are PoE2DB's game data. Only exact, testable effects get a trade target.
    descriptions = " ".join(mod.casefold() for mod in item.mods)
    if not descriptions or any(word in descriptions for word in ("forgemark", "desecrated", "fractured")):
        return
    if kind in ARMOUR | SHIELDS | JEWELLERY | {"foci"}:
        for suffix, element in (("Insulation", "Fire"), ("Thawing", "Cold"), ("Grounding", "Lightning")):
            # Skip hybrids and ambiguous existing resistance groups.
            if item.item_level >= 60 and not any(
                key in descriptions for key in (element.casefold(), "elemental resistance", "all resistance")
            ):
                yield Craft(f"Greater Essence of {suffix}", f"Add 31–35% {element.lower()} resistance",
                            "Guaranteed modifier", {"rarity": "Rare"}, f"+31% to {element} Resistance")
    if kind in (ARMOUR | SHIELDS | {"belts", "amulets"}) and "maximum life" not in descriptions:
        floor = 100 if kind in {"boots", "gloves", "amulets"} else 120
        if item.item_level >= (46 if floor == 100 else 54):
            yield Craft("Greater Essence of the Body", f"Add {floor}+ maximum life",
                        "Guaranteed modifier", {"rarity": "Rare"}, f"+{floor} to maximum Life")
    if kind in (ONE_HAND - {"claws"}) | TWO_HAND and item.item_level >= 60:
        if "physical damage" not in descriptions:
            low, high = (21, 36) if kind in TWO_HAND - {"bows"} else (16, 28)
            yield Craft("Greater Essence of Abrasion", f"Add at least {low}–{high} physical damage",
                        "Guaranteed modifier", {"rarity": "Rare"}, f"Adds {low} to {high} Physical Damage")


def rare_affix_room(item):
    """Return open prefix and suffix counts when a complete copy confirms them."""
    kind = item.item_class.casefold()
    if (item.rarity != "Rare" or kind not in GEAR or kind in {"flasks", "charms", "sanctified relics"}
            or item.unidentified or item.on_ground or item.visible_tooltip_only or not item.affixes):
        return None
    cap = 2 if kind == "jewels" else 3
    prefixes = item.affixes.count("prefix")
    suffixes = item.affixes.count("suffix")
    if prefixes > cap or suffixes > cap or prefixes + suffixes != len(item.affixes):
        return None
    return cap - prefixes, cap - suffixes


def rare_prefix_suffix_advice(item, snapshot, max_cost):
    room = rare_affix_room(item)
    if not room or not sum(room) or locked(item):
        return ""
    sides = "prefix or suffix" if all(room) else "prefix" if room[0] else "suffix"
    orb = price(snapshot, "Exalted Orb") if fresh(snapshot) else None
    label = f"Exalt · {sides}"
    if orb is None:
        return f"{label} · orb price unavailable"
    if orb > max_cost:
        return f"{label} · {chaos(orb)} exceeds budget"
    return f"{label} · {chaos(orb)} per try"


# Natural affix floors checked against the current client mod tables. These
# describe obtainable outcomes. They carry no assumption about roll weights.
EXALT_TARGET_CLASSES = ARMOUR | SHIELDS | JEWELLERY
LIFE_ROLLS = ((24, 40), (33, 60), (38, 80))
MOVEMENT_ROLLS = ((46, 25), (65, 30), (82, 35))
CHAOS_RESIST_ROLLS = ((16, 4), (30, 8), (44, 12), (56, 16), (68, 20), (81, 24))


def exalt_scenarios(item, snapshot, max_cost):
    room = rare_affix_room(item)
    expense = price(snapshot, "Exalted Orb") if fresh(snapshot) else None
    kind = item.item_class.casefold()
    if (not room or not sum(room) or locked(item) or expense is None or expense > max_cost
            or kind not in EXALT_TARGET_CLASSES or not item.mods
            or any("forgemark" in mod.casefold() or "desecrated" in mod.casefold() for mod in item.mods)):
        return ()
    mods = " ".join(item.mods).casefold()
    targets = []
    candidates = (
        ("increased movement speed", MOVEMENT_ROLLS, "prefix", "{roll}% increased Movement Speed",
         "{roll}%+ movement speed", kind == "boots" and room[0]),
        ("to maximum life", LIFE_ROLLS, "prefix", "+{roll} to maximum Life", "{roll}+ life", room[0]),
        ("to chaos resistance", CHAOS_RESIST_ROLLS, "suffix", "+{roll}% to Chaos Resistance",
         "{roll}%+ chaos res", room[1]),
    )
    for family, tiers, side, stat, label, available in candidates:
        if not available or family in mods:
            continue
        eligible = [value for level, value in tiers if item.item_level >= level]
        if eligible:
            roll = eligible[-1]
            targets.append((side, stat.format(roll=roll), label.format(roll=roll)))
    if all(room):
        one_per_side = {side: next(target for target in targets if target[0] == side)
                        for side in ("prefix", "suffix") if any(target[0] == side for target in targets)}
        return tuple(one_per_side.values())
    return tuple(targets[:2])


def assess_exalt(item, base, scenarios, snapshot, definitions, max_cost, margin, compare_market=compare):
    """Price verified one-mod hits. A miss is assumed to resell for the current ask."""
    lead = rare_prefix_suffix_advice(item, snapshot, max_cost)
    expense = price(snapshot, "Exalted Orb") if fresh(snapshot) else None
    if not lead or expense is None or expense > max_cost or not scenarios:
        return CraftAssessment(lead or "No eligible Exalt forecast", heading="Exalt forecast")
    known = stats_choices(item, definitions, tolerance=Decimal(1))
    matched_mods = {text for text, _ in known}
    missing = [mod for mod in item.mods if mod not in matched_mods
               and not mod.casefold().endswith(" (implicit)")]
    if missing or not known:
        return CraftAssessment(f"{lead}\nForecast unavailable · an existing roll lacks a Trade match", heading="Exalt forecast")
    filters = [stat for _, stat in known]
    explicit_rows = sum(MARKER.search(text) is None for text, _ in known)
    if not explicit_rows:
        return CraftAssessment(f"{lead}\nForecast unavailable · no matched explicit rolls", heading="Exalt forecast")

    def matched(stats, count, *, reference=False):
        query = comparable_query(item, base, stats, exact=True)
        item_level = query["query"]["filters"]["type_filters"]["filters"]["ilvl"]
        item_level["max"] = item.item_level + 5 if reference else item.item_level
        return compare_market(snapshot["league"], query, snapshot, count).asks

    targets = []
    for _, stat, label in scenarios:
        match = stats_choices(replace(item, mods=(stat,)), definitions, tolerance=Decimal(1))
        if len(match) == 1 and all(existing["id"] != match[0][1]["id"] for existing in filters):
            targets.append((label, match[0][1]))
    if not targets:
        return CraftAssessment(f"{lead}\nNo verified target match", heading="Exalt forecast")

    before = matched(filters, explicit_rows)
    if len(before) < MIN_SELLERS:
        lines = [lead]
        for label, stat in targets:
            asks = matched([stat], None, reference=True)
            summary = (f"{chaos(asks[len(asks) // 4])} goal ask ({len(asks)} sellers)"
                       if len(asks) >= MIN_SELLERS else f"{len(asks)} goal seller{'s' if len(asks) != 1 else ''}")
            lines.append(f"{label} · {summary}")
        lines.append(f"Same-base goals · no gain estimate ({len(before)}/{MIN_SELLERS} current sellers)")
        return CraftAssessment("\n".join(lines), heading="Exalt forecast")
    baseline = median(before)
    lines = [f"{lead} · as-is {chaos(baseline)} ask"]
    for label, stat in targets:
        after = matched([*filters, stat], explicit_rows + 1)
        if len(after) < MIN_SELLERS:
            lines.append(f"{label} · only {len(after)} target sellers")
            continue
        low_ask = after[len(after) // 4]
        spread = low_ask - baseline
        net = spread - expense
        minimum = (expense + margin) / spread if spread > 0 else None
        hurdle = f"{minimum:.1%} hit rate needed" if minimum is not None and minimum <= 1 else "below your gain target"
        lines.append(f"{label} → {chaos(low_ask)} ask · {net:+.2f}c on hit · {hurdle} ({len(before)}/{len(after)} sellers)")
    if len(lines) == 1:
        lines.append("No verified target match")
    else:
        lines.append("Matched asks · miss valued as-is · actual odds unknown")
    # A conditional hit is never a profit rank or a recommendation to spend.
    return CraftAssessment("\n".join(lines), heading="Exalt forecast")


def actions(item):
    if not supported(item) or item.unidentified or locked(item):
        return
    kind = item.item_class.casefold()
    rarity = item.rarity
    if item.is_gem:
        if CUT.fullmatch(item.base) or kind not in CUTTABLE or not item.level:
            return
        if item.sockets in (2, 3, 4):
            grade = ("Lesser", "Greater", "Perfect")[item.sockets - 2]
            yield Craft(f"{grade} Jeweller's Orb", f"Set {item.sockets + 1} support sockets",
                        "Guaranteed sockets", {"sockets": item.sockets + 1})
        if item.quality < 20:
            yield Craft("Gemcutter's Prism", "Improve gem quality · cost per prism", "Check quality premium")
        yield Craft("Vaal Orb", "Corrupt the gem · check desired outcome and downside", "Irreversible")
        return
    if kind not in GEAR or rarity not in {"Normal", "Magic", "Rare", "Unique"}:
        return
    if kind == "sanctified relics":
        return
    if rarity == "Normal":
        yield from orb_tiers(item, "Orb of Transmutation", 44, 70, "Make Magic with one new modifier")
        yield Craft("Orb of Alchemy", "Make Rare with four random modifiers", "Random roll")
        yield Craft("Orb of Chance", "Verify an eligible unique on this base first", "Can destroy item")
    elif rarity == "Magic":
        yield from essences(item, kind)
        if len(item.affixes) == 1 and kind not in {"flasks", "charms"}:
            yield from orb_tiers(item, "Orb of Augmentation", 44, 70, "Fill the open Magic affix")
        yield from orb_tiers(item, "Regal Orb", 35, 50, "Make Rare and add a modifier")
        yield Craft("Orb of Alchemy", "Reroll as Rare with four random modifiers", "Replaces existing rolls")
    elif rarity == "Rare":
        room = rare_affix_room(item)
        if room and sum(room):
            yield from orb_tiers(item, "Exalted Orb", 35, 50, "Fill an open Rare affix")
        yield from orb_tiers(item, "Chaos Orb", 35, 50, "Remove one modifier and add another")
        yield Craft("Orb of Annulment", "Remove a modifier · use only when the loss is tolerable",
                    "Can remove a valuable modifier")
        yield Craft("Omen of Whittling", "Pair with a Chaos Orb to replace a lowest-level modifier · price both",
                    "Can hit a valuable modifier with the same level")
        if kind in ARMOUR | SHIELDS | JEWELLERY | CASTER | ONE_HAND | TWO_HAND | {"quivers"}:
            yield Craft("Perfect Essence", "Check the class-specific guaranteed mod and the mod sacrificed",
                        "Removes an existing modifier")
            yield Craft("Well of Souls", "Check a class-appropriate desecration currency and reveal options",
                        "A full item may lose an existing modifier")
        if len(item.affixes) >= 4 and not any("fractured" in line.casefold() for line in item.mods):
            yield Craft("Fracturing Orb", "Lock one random eligible modifier", "Verify fracture eligibility and odds")
        if any("forgemark" in line.casefold() for line in item.mods):
            yield Craft("Reforging Bench", "Reveal the existing Forgemark; check whether it upgrades or replaces the mod",
                        "Bench reveal")
    if rarity in {"Magic", "Rare"} and not item.affixes:
        yield Craft("Advanced item copy", "Use Ctrl+Alt+C to check affix groups and open slots", "Needs affix details")
    if rarity in {"Magic", "Rare", "Unique"}:
        yield Craft("Divine Orb", "Reroll numeric values · compare exact tiers and roll ranges first",
                    "Can lower valuable rolls")
    if kind in JEWELLERY:
        yield Craft("Catalysts", "Match a catalyst to valuable jewellery modifiers and compare finished listings",
                    "Verify eligible tags and quality")
    if kind == "amulets":
        yield Craft("Distilled Emotions", "Price the three emotions for the chosen notable",
                    "Verify the premium for that anoint")
    if kind in ARMOUR | ONE_HAND | TWO_HAND:
        sockets = item.sockets or 0
        cap = 2 if kind in TWO_HAND | {"body armours"} else 1
        if sockets < cap:
            yield Craft("Artificer's Orb", "Add one augment socket", "Guaranteed socket", {"sockets": sockets + 1})
    if item.quality < 20:
        currency = ("Armourer's Scrap" if kind in ARMOUR | SHIELDS | {"foci"} else
                    "Blacksmith's Whetstone" if kind in ONE_HAND | TWO_HAND else
                    "Arcanist's Etcher" if kind in (CASTER - {"foci"}) else
                    "Glassblower's Bauble" if kind == "flasks" else None)
        if currency:
            yield Craft(currency, "Improve base quality · cost per use", "Check quality premium")
    yield Craft("Vaal Orb", "Corrupt after finishing the item · price the upside and the bricked outcome",
                "Irreversible")


def cost(craft, snapshot):
    unit = price(snapshot, craft.currency)
    return unit * craft.units if unit is not None else None


def gamble(current, success, failure, expense, margin):
    """Return the minimum success probability for a two-outcome scenario."""
    required = current + expense + margin
    if success <= failure:
        return "Enter a successful outcome worth more than the failed outcome."
    probability = (required - failure) / (success - failure)
    if probability > 1:
        return f"Skip · even the successful outcome falls below the {chaos(required)} target."
    if probability <= 0:
        return f"Both entered outcomes meet the {chaos(required)} target."
    return f"Needs {probability:.1%} success to clear {chaos(required)} · verify actual odds independently."


def preview_crafts(item, snapshot, max_cost):
    options = {option.currency: option for option in actions(item) if option.state}
    order = ("Greater Essence of the Body", "Greater Essence of Abrasion", "Greater Essence of Grounding",
             "Greater Essence of Thawing", "Greater Essence of Insulation", "Lesser Jeweller's Orb",
             "Greater Jeweller's Orb", "Perfect Jeweller's Orb", "Artificer's Orb")
    for currency in order:
        craft = options.get(currency)
        if craft and (amount := cost(craft, snapshot)) is not None and amount <= max_cost:
            yield craft


def preview_craft(item, snapshot, max_cost):
    return next(preview_crafts(item, snapshot, max_cost), None)


def best_preview(item, snapshot, max_cost):
    if not supported(item):
        return ""
    if item.unidentified and not item.bound:
        if item.mirrored:
            return "Mirrored · compare the item as-is"
        identify_cost = price(snapshot, "Scroll of Wisdom") if fresh(snapshot) else None
        method = f"scroll {chaos(identify_cost)} or free at the Hooded One" if identify_cost else "free at the Hooded One"
        return f"Identify first · {method}"
    if reason := locked(item):
        return reason
    if item.is_gem and CUT.fullmatch(item.base):
        return "Sell uncut if crafting for resale · cutting changes the market"
    if not fresh(snapshot):
        return rare_prefix_suffix_advice(item, snapshot, max_cost) or "Hold currency · waiting for fresh exchange prices"
    options = tuple(actions(item))
    if not options:
        return ""
    if item.item_class.casefold() == "boots" and item.rarity in {"Magic", "Rare"}:
        movement = [line for line in item.mods if "increased movement speed" in line.casefold()]
        if not movement or not any(line.split("%", 1)[0].strip("+").isdigit()
                                   and int(line.split("%", 1)[0].strip("+")) >= 25 for line in movement):
            advice = rare_prefix_suffix_advice(item, snapshot, max_cost)
            return f"{advice}\nTarget movement speed" if advice else "Check movement speed before spending"
    affix_advice = rare_prefix_suffix_advice(item, snapshot, max_cost)
    if craft := preview_craft(item, snapshot, max_cost):
        candidate = f"Check {craft.currency} · {chaos(cost(craft, snapshot))} · {craft.effect}"
        return f"{candidate}\n{affix_advice}" if affix_advice else candidate
    if affix_advice:
        return affix_advice
    if any(option.currency == "Reforging Bench" for option in options):
        return "Reforging Bench · compare after revealing the Forgemark"
    if item.rarity == "Rare" and len(item.affixes) >= (4 if item.item_class.casefold() == "jewels" else 6):
        return "Compare as-is · all affixes filled. Replacing a roll needs a priced downside."
    return "Compare as-is · no priced finishing step within the current budget"


def assess_craft(item, base, craft, snapshot, definitions, max_cost, margin, compare_market=compare):
    """Compare closely matched asks using a low target ask and a user-set margin."""
    if not fresh(snapshot):
        return CraftAssessment("Hold currency · prices are missing or older than one hour.")
    expense = cost(craft, snapshot)
    if expense is None:
        return CraftAssessment("Hold currency · no sufficiently liquid exchange quote for this craft.")
    if expense > max_cost:
        return CraftAssessment(f"Skip · {chaos(expense)} exceeds your per-step budget of {chaos(max_cost)}.")
    if craft.state is None:
        return CraftAssessment("Hold currency · compare outcome odds and downside before spending.")
    if item.unidentified or item.on_ground or item.visible_tooltip_only:
        return CraftAssessment("Hold currency · compare the fully identified item first.")
    if reason := locked(item):
        return CraftAssessment(reason)
    if any("forgemark" in mod.casefold() or "desecrated" in mod.casefold() for mod in item.mods):
        return CraftAssessment("Hold currency · reveal and price the unfinished modifiers first.")
    known = stats_choices(item, definitions, tolerance=Decimal(1)) if not item.is_gem else []
    # Reuse every supported revealed stat, and decline the profit verdict if item text is incomplete.
    if not item.is_gem and item.rarity != "Normal":
        unpriced = [mod for mod in item.mods if mod not in {name for name, _ in known}
                    and not (MARKER.search(mod) and "implicit" in mod.casefold() and item.rarity != "Unique")]
        if unpriced or not known:
            return CraftAssessment("Hold currency · some existing modifiers could not be matched to Trade.")
    filters = [stat for _, stat in known]
    target = replace(item, **craft.state)
    if craft.added_stat:
        options = stats_choices(replace(target, mods=(craft.added_stat,)), definitions, tolerance=Decimal(1))
        if len(options) != 1 or any(stat["id"] == options[0][1]["id"] for stat in filters):
            return CraftAssessment("Hold currency · the target modifier could not be isolated on Trade.")
        target_filters = filters + [options[0][1]]
    else:
        target_filters = filters
    explicit_rows = (sum(1 for name, _ in known if MARKER.search(name) is None)
                     if not item.is_gem else None)
    after_rows = explicit_rows + bool(craft.added_stat) if explicit_rows is not None else None
    before = compare_market(snapshot["league"], comparable_query(item, base, filters, exact=True),
                            snapshot, explicit_rows)
    after = compare_market(snapshot["league"], comparable_query(target, base, target_filters, exact=True),
                           snapshot, after_rows)
    if len(before.asks) < MIN_SELLERS or len(after.asks) < MIN_SELLERS:
        indicative_gain = (median(after.asks) - median(before.asks) - expense
                           if before.asks and after.asks else None)
        return CraftAssessment(
            f"Hold currency · thin matched samples ({len(before.asks)} current / {len(after.asks)} target sellers).",
            "potential" if indicative_gain is not None and indicative_gain > 0 and indicative_gain >= margin else "review",
        )
    baseline = median(before.asks)
    target_floor = after.asks[len(after.asks) // 4]
    gain = target_floor - baseline - expense
    profitable = gain > 0 and gain >= margin and target_floor >= 1
    confidence = "high" if profitable else "review"
    worst_sample_margin = min(after.asks) - max(before.asks) - expense
    if profitable and min(len(before.asks), len(after.asks)) >= 8 and worst_sample_margin >= max(2 * margin, expense):
        confidence = "extreme"
    verdict = "Consider crafting" if profitable else "Sell as-is"
    return CraftAssessment(
        f"{verdict} · {craft.currency} · {chaos(baseline)} current → {chaos(target_floor)} low target ask\n"
        f"{chaos(expense)} cost · {gain:+.2f}c modeled margin · "
        f"{len(before.asks)}/{len(after.asks)} distinct sellers · asking prices",
        confidence,
        gain if profitable else None,
        target_floor if profitable else None,
    )


def evaluate(item, base, craft, snapshot, definitions, max_cost, margin, compare_market=compare):
    return assess_craft(item, base, craft, snapshot, definitions, max_cost, margin, compare_market).message
