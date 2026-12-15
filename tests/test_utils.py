import unittest

from giveaway_utils import parse_duration


class DurationTests(unittest.TestCase):
    def test_parses_supported_units(self):
        self.assertEqual(parse_duration("30m"), 1800)
        self.assertEqual(parse_duration("12H"), 43200)
        self.assertEqual(parse_duration("3d"), 259200)

    def test_rejects_invalid_and_out_of_range_durations(self):
        for value in ("1s", "366d", "30w", "tomorrow"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_duration(value)


if __name__ == "__main__":
    unittest.main()
