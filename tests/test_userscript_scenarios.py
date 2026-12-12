"""The live audit must apply the same reviewed exclusions as the shop filter."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_ocado_userscript_scenarios import check_rows  # noqa: E402


class ScenarioTests(unittest.TestCase):
    def test_safety_evidence_beats_all_positive_routes(self):
        card = dict(
            official=True,
            hydration=True,
            explicitName=True,
            muted=True,
            add=True,
            marked=True,
            disabled=False,
            buttonOverflow=False,
            addHit=True,
            filter="grayscale(1) saturate(0)",
            opacity="0.42",
            imageLinkHit=True,
        )
        state = {
            "rows": [
                {"id": None},
                dict(card, id="1", label="Not vegan"),
                dict(card, id="2", label="Unknown vegan"),
                dict(card, id="3", label="Add", muted=False, marked=False, filter="none", opacity="1"),
            ]
        }
        groups = ({"1", "2", "3"}, {"1"}, {"1", "2"})
        rows, counts, issues = check_rows(state, *groups)
        self.assertEqual(len(rows), 3)
        self.assertEqual(counts, {"vegan": 1, "nonvegan": 1, "unknown": 1})
        self.assertEqual(issues, [])
        rows[0].update(label="Add", muted=False)
        rows[1].update(disabled=True)
        rows[2].update(imageLinkHit=False, filter=card["filter"])
        self.assertEqual(
            check_rows(state, *groups)[2],
            [
                {"id": "1", "failures": ["classification", "button appearance"]},
                {"id": "2", "failures": ["disabled Add button"]},
                {"id": "3", "failures": ["muted vegan image", "image link hit target"]},
            ],
        )
