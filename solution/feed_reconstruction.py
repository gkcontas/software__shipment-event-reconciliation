"""Minimize the verified URBANE raw workbook. No recipient, location or signature fields."""
import csv
import hashlib
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

DOI = "https://doi.org/10.5281/zenodo.18417198"
WORKBOOK_MD5 = "f0d39397429c5ba532727904fadac5c9"
SOURCE = Path(__file__).with_name("urbane_events.csv")
STATUS = {
    "Order arrived at warehouse": "WAREHOUSE",
    "Order in compartment": "LOADED",
    "Order delivered": "DELIVERED",
    "Order not delivered": "NOT_DELIVERED",
}
FIELDS = "capture_id shipment_id tracking_code status occurred_at recorded_at cohort".split()


def stamp(instant):
    return instant.strftime("%Y-%m-%dT%H:%M:%SZ")


def extract(workbook):
    # Zenodo publishes an MD5 checksum for this exact version of the workbook.
    if hashlib.md5(workbook.read_bytes()).hexdigest() != WORKBOOK_MD5:
        raise ValueError("Expected the raw workbook from " + DOI)
    with ZipFile(workbook) as archive:
        strings = ["".join(e.itertext()) for e in ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    lookups = {key: {} for key in ("SH", "TG", "CP")}

    def alias(prefix, value):
        index = lookups[prefix]
        return index.setdefault(value, f"{prefix}-{len(index)+1:05d}")

    for row in sheet.findall(".//{*}row")[2:]:
        values = {}
        for cell in row:
            column = cell.get("r").rstrip("0123456789")
            if column in {"A","C","D","E","F","G","O"}:
                value = cell.findtext("{*}v")
                values[column] = strings[int(value)] if cell.get("t") == "s" else value
        description = values["E"].strip()
        if values["F"] != "DeliveryApp" or description not in STATUS:
            continue
        oid = re.fullmatch(r'ObjectId\("([a-f0-9]{24})"\)', values["A"])[1]
        occurred = datetime.fromisoformat(values["G"]).replace(tzinfo=timezone.utc)
        recorded = datetime.fromtimestamp(int(oid[:8], 16), timezone.utc)
        if recorded < occurred:
            raise ValueError("Inconsistent timestamp convention")
        yield dict(capture_id=alias("CP", oid), shipment_id=alias("SH", values["D"]),
                   tracking_code=alias("TG", values["C"]), status=STATUS[description],
                   occurred_at=stamp(occurred), recorded_at=stamp(recorded),
                   cohort={"real life operations": "operations", "real life test": "test"}[values["O"]])


if __name__ == "__main__":
    events = list(extract(Path(sys.argv[1])))
    if len(events) != 1419 or len({r["capture_id"] for r in events}) != len(events):
        raise ValueError("Unexpected records in source")
    with SOURCE.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(events)
