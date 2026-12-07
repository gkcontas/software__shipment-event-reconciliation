import csv
import stat
import unittest
from pathlib import Path


SHIPMENT_COLUMNS = ("shipment_id", "leg_id", "status", "status_at", "evidence_id", "needs_update", "binding_id")
EXCEPTION_COLUMNS = (
    "episode_id", "reason", "eligible_binding_ids", "possible_binding_ids", "possible_reversal_ids",
    "can_be_unmatched",
)
ASSIGNMENT_COLUMNS = ("episode_id", "partner_id")
TESTS = Path(__file__).parent
OUTPUT = Path("/app/output")


def read_report(path, columns, known_ids=None):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular CSV file")
    with path.open(encoding="utf-8-sig", newline="") as report:
        rows = csv.reader(report, strict=True)
        if tuple(next(rows, [])) != columns:
            raise ValueError("The CSV header differs from the requested columns")
        parsed = {}
        for row in rows:
            if not row:
                continue
            if len(row) != len(columns):
                raise ValueError("A CSV row has the wrong number of columns")
            row_id, *values = row
            if known_ids is not None and row_id not in known_ids:
                raise ValueError("Unexpected row ID")
            if row_id in parsed:
                raise ValueError("Duplicate row ID")
            parsed[row_id] = values
        return parsed


def compare_reports(submitted_name, expected_name, columns):
    expected = read_report(TESTS / expected_name, columns)
    actual = read_report(OUTPUT / submitted_name, columns, known_ids=expected.keys())
    assert actual.keys() == expected.keys(), "Missing or unexpected row IDs"
    mismatches = sum(actual[row_id] != fields for row_id, fields in expected.items())
    assert mismatches == 0, f"{submitted_name} differs on {mismatches} row(s)"


def test_reconciled_shipments():
    """Check each shipment status, timestamp and both evidence references."""
    compare_reports("reconciled_shipments.csv", "expected.csv", SHIPMENT_COLUMNS)


def test_unmatched_episodes():
    """Check unresolved episodes and every pair supported by an optimum."""
    compare_reports("unmatched_episodes.csv", "expected_unmatched.csv", EXCEPTION_COLUMNS)


def test_proposed_assignment():
    """Check the one optimal assignment fixed by the stated order of choices."""
    compare_reports("proposed_assignment.csv", "expected_assignment.csv", ASSIGNMENT_COLUMNS)


if __name__ == "__main__":
    tests = (test_reconciled_shipments, test_unmatched_episodes, test_proposed_assignment)
    suite = unittest.TestSuite(unittest.FunctionTestCase(fn) for fn in tests)
    result = unittest.TextTestRunner().run(suite)
    raise SystemExit(not result.wasSuccessful())
