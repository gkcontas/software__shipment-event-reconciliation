"""Regression tests for the CSV verifier. Run with python3 -B tests/test_verifier.py."""
import csv
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from test_outputs import TESTS, STOP_COLUMNS, CLERK_COLUMNS, SHIPMENT_COLUMNS, compare_reports, materialize

FIRST = "2025-04-14T10:54:00Z"
SECOND = "2025-04-14T10:56:00Z"
SHIPMENT = ("SH-1","operations","TG-1","LOADED",FIRST,"CP-2","CP-1","CP-2","","SH-2")
HOLD = ("SH-1","SHIPMENT","MISSING_LOAD","CP-1",FIRST,SECOND)
CONFLICT = ("SH-1","SHIPMENT","MISSING_OUTCOME","CP-1|CP-2",SECOND,"")


class ReportComparisonTests(unittest.TestCase):
    """Exercise the same comparator as all three reports using temporary CSVs."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.reference = Path(directory.name) / "expected.csv"
        self.submission = Path(directory.name) / "actual.csv"

    def compare(self, columns, expected, actual, header=None):
        # Absolute paths keep these examples independent of the mounted reports.
        with self.reference.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream, lineterminator="\n").writerows([columns, *expected])
        with self.submission.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows(
                [header if header is not None else columns, *actual])
        compare_reports(self.submission, self.reference, columns)

    def test_accepts_reordered_quoted_periods_for_one_entity(self):
        """Quoted CRLF rows in reverse order retain both distinct intervals."""
        self.compare(CLERK_COLUMNS, [HOLD, CONFLICT], [CONFLICT, HOLD])

    def test_rejects_duplicate_shipment(self):
        """Even an identical copy of a shipment is an extra row."""
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.compare(SHIPMENT_COLUMNS, [SHIPMENT], [SHIPMENT, SHIPMENT])

    def test_rejects_duplicate_opening(self):
        """Different reasons cannot reuse a single entity and opening time."""
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.compare(CLERK_COLUMNS, [HOLD, CONFLICT], [HOLD, (*CONFLICT[:4], FIRST, "")])

    def test_rejects_missing_closed_interval(self):
        """Reporting only active work loses the previous hold."""
        with self.assertRaisesRegex(AssertionError, "Missing"):
            self.compare(CLERK_COLUMNS, [HOLD, CONFLICT], [CONFLICT])

    def test_rejects_wrong_closing_time(self):
        """An issue that changed reason must close at the transition."""
        with self.assertRaisesRegex(AssertionError, "differs"):
            self.compare(CLERK_COLUMNS, [HOLD], [(*HOLD[:-1], "")])

    def test_rejects_wrong_capture(self):
        """The correct status cannot compensate for a stale capture."""
        with self.assertRaisesRegex(AssertionError, "differs"):
            self.compare(SHIPMENT_COLUMNS, [SHIPMENT], [(*SHIPMENT[:5], "CP-1", *SHIPMENT[6:])])

    def test_rejects_unknown_shipment(self):
        """Swapping IDs while preserving the row count must fail."""
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            self.compare(SHIPMENT_COLUMNS, [SHIPMENT], [("SH-2", *SHIPMENT[1:])])

    def test_rejects_incorrect_header(self):
        """Column names and order are part of the CSV contract."""
        with self.assertRaisesRegex(ValueError, "header"):
            self.compare(SHIPMENT_COLUMNS, [SHIPMENT], [SHIPMENT], SHIPMENT_COLUMNS[::-1])

    def test_rejects_short_or_long_rows(self):
        """Each shipment row must have exactly the required fields."""
        for row in (SHIPMENT[:-1], (*SHIPMENT, "extra")):
            with self.subTest(width=len(row)), self.assertRaisesRegex(ValueError, "columns"):
                self.compare(SHIPMENT_COLUMNS, [SHIPMENT], [row])


    def test_stop_retraction(self):
        """A terminal decision alone cannot replace a prior date and its retraction."""
        first=("P-1","",FIRST,"NO_MATCH","NO_MATCH","NO_MATCH","0","")
        second=("P-1",FIRST,SECOND,"NO_MATCH","NO_MATCH","2025-03-01","1","")
        last=("P-1",SECOND,"","NO_MATCH","NO_MATCH","TIE","1","")
        self.compare(STOP_COLUMNS,[first,second,last],[last,first,second])
        with self.assertRaisesRegex(AssertionError,"Missing"):
            self.compare(STOP_COLUMNS,[first,second,last],[first,last])

    def test_stop_contamination(self):
        """A mixed result differing from the operational one must be marked."""
        row=("P-1",FIRST,"","NO_MATCH","NO_MATCH","2025-03-01","1","")
        with self.assertRaisesRegex(AssertionError,"differs"):
            self.compare(STOP_COLUMNS,[row],[(*row[:-2],"0","")])

    def test_neighbor(self):
        """A missing successor changes the tag chain."""
        with self.assertRaisesRegex(AssertionError,"differs"):
            self.compare(SHIPMENT_COLUMNS,[SHIPMENT],[(*SHIPMENT[:-1],"")])

    def test_parallel_issue(self):
        """Shipment and reuse may open together."""
        reuse=("SH-1","REUSE","OPEN_PREDECESSORS","CP-0|CP-1",FIRST,"")
        self.compare(CLERK_COLUMNS,[HOLD,reuse],[reuse,HOLD])

    def test_support(self):
        """A date alone loses the evidence for its sensitivity."""
        row=("P-1",FIRST,"","2025-04-10","NO_MATCH","2025-04-10","0","TG-1|TG-4")
        with self.assertRaisesRegex(AssertionError,"differs"):
            self.compare(STOP_COLUMNS,[row],[(*row[:-1],"TG-4")])

    def test_evidence_order(self):
        """Intake order, even when IDs differ, must survive serialization."""
        with self.assertRaisesRegex(AssertionError,"differs"):
            self.compare(CLERK_COLUMNS,[CONFLICT],[(*CONFLICT[:3],"CP-2|CP-1",SECOND,"")])

    def test_header_only(self):
        """An empty clerk ledger at a partial batch is valid."""
        self.compare(CLERK_COLUMNS,[],[])


class StopToleranceTests(unittest.TestCase):
    """Verify the actual input times and the independent expected decisions."""

    @staticmethod
    def rows(path):
        with path.open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_signed_limits(self):
        payload = json.loads((TESTS / "cases.json").read_text())
        cases = [c for c in payload["cases"] if c["label"].startswith("tolerance-")]
        expected = {-301: False, -300: True, -299: True, 299: True, 300: True, 301: False}
        seen = []
        for case in cases:
            label = case["label"]
            with self.subTest(case=label), tempfile.TemporaryDirectory() as folder:
                self.assertTrue(case["fresh"])
                batch = Path(folder) / "input"
                materialize(batch, payload, case)
                stops = self.rows(batch / "weekly_stops.csv")
                target = stops[-1]
                receipt, = [r for r in self.rows(batch / "receipts.csv")
                            if r["tracking_code"] == target["tracking_code"]]
                instant = datetime.fromisoformat(receipt["local_at"])
                planned = datetime.fromisoformat(f"{instant.date()}T{target['local_time']}")
                delta = (instant - planned).total_seconds()
                seen.append(delta)
                matched = expected[delta]
                dates = self.rows(TESTS / "gold" / f"{label}-stop_audit.csv")
                active = {r["stop_id"]: r for r in dates if not r["closed_at"]}
                day = instant.date().isoformat()
                row = active[target["stop_id"]]
                self.assertEqual(row["combined"], day if matched else "NO_MATCH")
                self.assertEqual(row[receipt["cohort"]], row["combined"])
                self.assertEqual(row["opened_at"], receipt["recorded_at"] if matched else "")
                for witness in stops[:-1]:
                    self.assertEqual(active[witness["stop_id"]]["combined"], day if matched else "LOW_SUPPORT")
                if matched and receipt["cohort"] == "operations":
                    tags = sorted(s["tracking_code"] for s in stops[:-1])
                    self.assertEqual(row["critical_tags"], "|".join(tags))
                if abs(delta) == 300:
                    queue = self.rows(TESTS / "gold" / f"{label}-clerk_queue.csv")
                    hold, = [r for r in queue if r["entity_id"] == target["stop_id"] and r["kind"] == "STOP"]
                    self.assertEqual(hold["related_ids"], receipt["capture_id"])
                    self.assertEqual(hold["opened_at"], receipt["recorded_at"])
        self.assertCountEqual(seen, expected.keys())


if __name__ == "__main__":
    unittest.main()
