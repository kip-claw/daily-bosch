from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).parents[1] / "src/daily_bosch/scripts/derive_themes.py"
SPEC = importlib.util.spec_from_file_location("derive_themes", MODULE_PATH)
assert SPEC and SPEC.loader
derive_themes = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(derive_themes)


STORIES = [
    {"rank": 1, "title": "Court weighs landmark ruling", "readers": 900, "sections": ["legal"]},
    {
        "rank": 2,
        "title": "Leaders clash over border policy",
        "readers": 800,
        "sections": ["world", "politics"],
    },
    {
        "rank": 3,
        "title": "Markets swing on rate fears",
        "readers": 700,
        "sections": ["business", "markets"],
    },
    {"rank": 4, "title": "Title decided in dramatic final", "readers": 600, "sections": ["sports"]},
    {
        "rank": 5,
        "title": "New study maps climate risk",
        "readers": 500,
        "sections": ["science", "climate"],
    },
]


class ValidateThemesTests(unittest.TestCase):
    def test_valid_payload_passes(self) -> None:
        payload = [
            {
                "name": "Law and Judgment",
                "interpretation": "Courts test accountability.",
                "storyRanks": [1],
                "motifs": ["tilted scales"],
            },
            {
                "name": "Contested Power",
                "interpretation": "Leaders maneuver.",
                "storyRanks": [2],
                "motifs": ["masked assembly"],
            },
            {"name": "Markets in Flux", "interpretation": "Capital reacts.", "storyRanks": [3]},
        ]
        themes, motifs = derive_themes.validate_themes(payload, {1, 2, 3, 4, 5})
        self.assertEqual(len(themes), 3)
        self.assertIn("tilted scales", motifs)
        self.assertEqual(themes[0]["storyRanks"], [1])

    def test_unknown_rank_rejected(self) -> None:
        payload = [
            {"name": "A", "interpretation": "x", "storyRanks": [99]},
            {"name": "B", "interpretation": "y", "storyRanks": [1]},
            {"name": "C", "interpretation": "z", "storyRanks": [2]},
        ]
        with self.assertRaises(ValueError):
            derive_themes.validate_themes(payload, {1, 2, 3})

    def test_too_few_themes_rejected(self) -> None:
        payload = [{"name": "A", "interpretation": "x", "storyRanks": [1]}]
        with self.assertRaises(ValueError):
            derive_themes.validate_themes(payload, {1})

    def test_missing_fields_rejected(self) -> None:
        payload = [
            {"name": "", "interpretation": "x", "storyRanks": [1]},
            {"name": "B", "interpretation": "y", "storyRanks": [2]},
            {"name": "C", "interpretation": "z", "storyRanks": [3]},
        ]
        with self.assertRaises(ValueError):
            derive_themes.validate_themes(payload, {1, 2, 3})


class ParseThemesTextTests(unittest.TestCase):
    def test_strips_code_fences(self) -> None:
        text = '```json\n[{"name": "A", "interpretation": "b", "storyRanks": [1]}]\n```'
        data = derive_themes.parse_themes_text(text)
        self.assertEqual(data[0]["name"], "A")

    def test_non_list_rejected(self) -> None:
        with self.assertRaises(ValueError):
            derive_themes.parse_themes_text('{"name": "A"}')


if __name__ == "__main__":
    unittest.main()
