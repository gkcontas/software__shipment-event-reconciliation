"""Regression tests for the CSV verifier. Run with python3 -B tests/test_verifier.py."""
import csv
import tempfile
import unittest
from pathlib import Path

from test_outputs import STOP_COLUMNS, CLERK_COLUMNS, SHIPMENT_COLUMNS, compare_reports

FIRST = "2025-04-14T10:54:00Z"
SECOND = "2025-04-14T10:56:00Z"
SHIPMENT = ("SH-1", "LG-1", "DELIVERED", FIRST, "SC-2@2", "1", "LB-1", "DELIVERED", "CP-1")
HOLD = ("CD-1", "DECLARATION", "MISSING_REPLACEMENT", "SC-1|SC-2", FIRST, SECOND)
CONFLICT = ("CD-1", "DECLARATION", "EVIDENCE_MISMATCH", "SC-1|SC-2", SECOND, "")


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

    def test_rejects_wrong_evidence_revision(self):
        """The correct status cannot compensate for a stale scan revision."""
        with self.assertRaisesRegex(AssertionError, "differs"):
            self.compare(SHIPMENT_COLUMNS, [SHIPMENT], [(*SHIPMENT[:4], "SC-2@1", *SHIPMENT[5:])])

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
        first=("P-1","",FIRST,"NO_MATCH","NO_MATCH","NO_MATCH","0")
        second=("P-1",FIRST,SECOND,"NO_MATCH","NO_MATCH","2025-03-01","1")
        last=("P-1",SECOND,"","NO_MATCH","NO_MATCH","TIE","1")
        self.compare(STOP_COLUMNS,[first,second,last],[last,first,second])
        with self.assertRaisesRegex(AssertionError,"Missing"):
            self.compare(STOP_COLUMNS,[first,second,last],[first,last])

    def test_stop_contamination(self):
        """A mixed result differing from the operational one must be marked."""
        row=("P-1",FIRST,"","NO_MATCH","NO_MATCH","2025-03-01","1")
        with self.assertRaisesRegex(AssertionError,"differs"):
            self.compare(STOP_COLUMNS,[row],[(*row[:-1],"0")])

    def test_observed_capture(self):
        """The underlying receipt is independently required even for fallback states."""
        with self.assertRaisesRegex(AssertionError,"differs"):
            self.compare(SHIPMENT_COLUMNS,[SHIPMENT],[(*SHIPMENT[:-1],"")])

    def test_header_only(self):
        """An empty clerk ledger at a partial batch is valid."""
        self.compare(CLERK_COLUMNS,[],[])


if __name__ == "__main__":
    unittest.main()
