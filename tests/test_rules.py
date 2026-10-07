import unittest

from tally.cards import Card, display_order, parse_cards, single_power, slot_total, SLOT_WILD
from tally.rules import classify


def kind(text, level="6"):
    c = classify(parse_cards(text), level)
    return (c.kind, c.size) if c else None


class CardTests(unittest.TestCase):
    def test_power_order(self):
        self.assertLess(single_power("A", "6"), single_power("6", "6"))
        self.assertLess(single_power("6", "6"), single_power("SJ", "6"))
        self.assertLess(single_power("SJ", "6"), single_power("BJ", "6"))
        self.assertLess(single_power("5", "6"), single_power("7", "6"))

    def test_wild_and_totals(self):
        self.assertTrue(Card("6", "H").is_wild("6"))
        self.assertFalse(Card("6", "S").is_wild("6"))
        self.assertEqual(Card("6", "H").slot("6"), SLOT_WILD)
        self.assertEqual(slot_total(4, "6"), 6)   # six non-heart 6s
        self.assertEqual(slot_total(5, "6"), 8)
        self.assertEqual(len(display_order("6")), 16)


class ComboTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(kind("3S"), ("single", 1))
        self.assertEqual(kind("BJ BJ"), ("pair", 2))
        self.assertIsNone(kind("BJ SJ"))
        self.assertEqual(kind("9S 9C 9H"), ("triple", 3))
        self.assertEqual(kind("3S 3C 3H 4D 4S"), ("full_house", 5))

    def test_sequences(self):
        self.assertEqual(kind("AS 2C 3H 4D 5S"), ("straight", 5))
        self.assertEqual(kind("10S JC QH KD AS"), ("straight", 5))
        self.assertIsNone(kind("JS QC KH AD 2S"))
        self.assertEqual(kind("7D 8D 9D 10D JD"), ("straight_flush", 5))
        self.assertEqual(kind("AS AC 2H 2D 3S 3C"), ("tube", 6))
        self.assertEqual(kind("3S 3C 3H 4D 4S 4C"), ("plate", 6))

    def test_wildcards(self):
        # 2 2 3 4 4 + heart 6 standing in for a 3 → three consecutive pairs
        self.assertEqual(kind("2D 2S 3S 6H 4H 4D"), ("tube", 6))
        self.assertEqual(kind("5H 5H 5D 5C 6H"), ("bomb", 5))
        self.assertEqual(kind("7C 8S 6H 10S JD"), ("straight", 5))
        self.assertEqual(kind("QS 6H"), ("pair", 2))

    def test_bombs(self):
        self.assertEqual(kind("SJ SJ BJ BJ"), ("four_jokers", 4))
        a = classify(parse_cards("4S 4C 4H 4D"), "6")
        b = classify(parse_cards("3S 3C 3H 3D 3S"), "6")
        sf = classify(parse_cards("7D 8D 9D 10D JD"), "6")
        six = classify(parse_cards("2S 2C 2H 2D 2S 2C"), "6")
        self.assertTrue(b.beats(a))
        self.assertTrue(sf.beats(b))
        self.assertTrue(six.beats(sf))
        self.assertTrue(a.beats(classify(parse_cards("BJ"), "6")))


if __name__ == "__main__":
    unittest.main()
