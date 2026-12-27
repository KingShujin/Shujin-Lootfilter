from unittest import TestCase

from evi_rule_editor import ItemRuleDraft


class ItemRuleTests(TestCase):
    def test_regular_visibility_round_trips_with_style(self):
        stored = {"mode": "value", "value": "2.5c", "style": {"font": 36}}
        draft = ItemRuleDraft.from_rule("Chaos Orb", stored)
        self.assertEqual(draft.to_rule("Chaos Orb", stackable=True), stored)
        self.assertEqual(ItemRuleDraft.from_rule("Chaos Orb", {}).to_rule("Chaos Orb", stackable=True), None)
        self.assertEqual(ItemRuleDraft.from_rule("Chaos Orb", {"mode": "auto", "style": {"font": 36}})
                         .to_rule("Chaos Orb", stackable=True), {"mode": "auto", "style": {"font": 36}})

    def test_gold_supports_zero_only_as_stack_size(self):
        zero = ItemRuleDraft("Minimum stack", "0")
        self.assertEqual(zero.to_rule("Gold", stackable=True), {"mode": "stack", "minimum": 0})
        with self.assertRaises(ValueError):
            zero.to_rule("Chaos Orb", stackable=True)
        with self.assertRaisesRegex(ValueError, "Gold uses a pile size"):
            ItemRuleDraft("Minimum value", "1c").to_rule("Gold", stackable=True)

    def test_gear_conditions_round_trip_and_report_the_invalid_field(self):
        source = {"mode": "show", "ilvl": 75, "corrupted": False}
        draft = ItemRuleDraft.from_rule("Gold Ring", source)
        self.assertEqual(draft.to_rule("Gold Ring", stackable=False), source)
        draft.conditions["ilvl"] = "101"
        with self.assertRaisesRegex(ValueError, "Item level"):
            draft.to_rule("Gold Ring", stackable=False)
