"""CI subset of the golden set: only the checks that need no model (small-talk
templates, the store precheck, the compound gate, date grounding, recurrence
rules, mail/drive/open prechecks). The real-model run is tests/golden/run.py."""
import importlib.util
from datetime import datetime
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("golden_checks", Path(__file__).parent / "golden" / "checks.py")
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)

SPEC = checks.load()
NOW = datetime.fromisoformat(SPEC["now"])
# Known gaps the golden set surfaced (xfail, not hidden): case id -> reason.
KNOWN_GAPS = {
    "date-07": "ground() has no 'last day of the month'",
    "date-03": "to_rrule has no 'every other <weekday>' (INTERVAL=2)",
}
CASES = [c for c in SPEC["cases"] if "det" in c]


def _tz_now():
    from io_assistant.resolve.dates import local_tz
    return NOW.replace(tzinfo=local_tz())


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_deterministic_layer(case):
    if case["id"] in KNOWN_GAPS:
        pytest.xfail(KNOWN_GAPS[case["id"]])
    det = dict(case["det"], _text=case.get("say", ""))
    assert checks.run_det(det, _tz_now()) is None


def test_every_case_is_well_formed():
    ids = [c["id"] for c in SPEC["cases"]]
    assert len(ids) == len(set(ids))
    for c in SPEC["cases"]:
        assert c["cat"] in SPEC["categories"], c["id"]
        assert ("say" in c) != ("turns" in c), c["id"]
        for s in c.get("seed", []):
            assert s in SPEC["seeds"], c["id"]
