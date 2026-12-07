#!/usr/bin/env python3
"""Generate linked synthetic exports and derive private expected rows with SQLite."""

import csv
import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from feed_reconstruction import Feed, operational_shipments
from matching_fixture import (
    ASSIGNMENT_FIELDS, BINDING_FIELDS, EPISODE_FIELDS, EXCEPTION_FIELDS, MANIFEST_FIELDS, REVERSAL_FIELDS,
    build_identity_exports, reference_links,
)


TASK_ROOT = Path(__file__).resolve().parents[1]
SEED = 118_231
CUTOFF = datetime(2026, 9, 18, 12, tzinfo=timezone.utc)
SNAPSHOT_AT = -6 * 3600
SHIPMENT_COUNT = 12_000
HOUR = 3600
EXTRACT_AT = 18 * HOUR

SNAPSHOT_FIELDS = "shipment_id leg_id last_seq lifecycle lifecycle_at reported_status".split()
SNAPSHOT_CONTEXT = "origin_facility destination_facility service_level".split()
QUEUE_FIELDS = "shipment_id leg_id seq event_id lifecycle lifecycle_at received_at".split()
SCAN_FIELDS = (
    "shipment_id leg_id scan_id carrier_event_seq revision action status occurred_at published_at "
    "tracking_status status_detail facility_id"
).split()
PROBES = (1001, 1002, 1003, 1004, 1005, 1006, 1007)
REPORT_FIELDS = "shipment_id leg_id status status_at evidence_id needs_update binding_id".split()
def stamp(seconds):
    instant = CUTOFF + timedelta(seconds=seconds)
    return instant.strftime("%Y-%m-%dT%H:%M:%SZ")


def cutoff_examples(feed):
    """Supplement the process history with exact-cutoff and source-order probes."""
    for number in PROBES:
        shipment = f"SH-{number}"
        leg = f"LG-{number}-01"
        feed.shipments[shipment] = {
            "origin_facility": "SEA", "destination_facility": "SEA", "service_level": "express",
        }
        feed.transition(shipment, leg, "READY", -36 * HOUR, received=-36 * HOUR + 15)
        if number == 1001:
            feed.transition(shipment, leg, "DISPATCHED", -HOUR, received=0, retry=90)
            feed.scan(shipment, leg, "in_transit", -30 * 60, published=0, facility="SEA",
                      detail="received_at_origin_facility")
        else:
            feed.transition(shipment, leg, "DISPATCHED", -24 * HOUR, received=-24 * HOUR + 22)
            if number == 1002:
                first = feed.scan(shipment, leg, "in_transit", -8 * HOUR,
                                  published=-8 * HOUR + 100, facility="SEA", detail="arrived_at_facility")
                feed.correct(first, at=-8 * HOUR, published=2, tracking_status="", detail="station_void")
            elif number == 1004:  # A scan stamped in the handoff second still counts.
                feed.scan(shipment, leg, "in_transit", -24 * HOUR, published=-23 * HOUR,
                          facility="SEA", detail="received_at_origin_facility")
            elif number in (1005, 1006):  # A visible void never restores the older revision.
                if number == 1005:
                    feed.scan(shipment, leg, "in_transit", -20 * HOUR, published=-19 * HOUR,
                              facility="SEA", detail="received_at_origin_facility")
                proof = feed.scan(shipment, leg, "delivered", -9 * HOUR, published=-8 * HOUR,
                                  facility="SEA", detail="status_update")
                feed.correct(proof, at=-9 * HOUR, published=-3 * HOUR, tracking_status="",
                             detail="station_void")
            elif number == 1007:  # A correction published after the cutoff is not yet known.
                first = feed.scan(shipment, leg, "in_transit", -7 * HOUR, published=-6 * HOUR,
                                  facility="SEA", detail="arrived_at_destination")
                feed.correct(first, at=-7 * HOUR, published=60, tracking_status="delivered",
                             detail="station_status_correction")
            else:
                feed.scan(shipment, leg, "in_transit", -600, published=-240, scan_id="SC-TIE-Z",
                          facility="SEA", detail="arrived_at_destination")
                feed.scan(shipment, leg, "delivered", -600, published=-120, scan_id="SC-TIE-A",
                          facility="SEA", detail="status_update")


REFERENCE_SQL = """
WITH ledger AS (
    SELECT shipment_id, leg_id, last_seq AS seq, lifecycle, lifecycle_at,
           'SNAPSHOT' AS evidence_id
    FROM snapshot
    UNION
    SELECT q.shipment_id, q.leg_id, q.seq, q.lifecycle, q.lifecycle_at, q.event_id
    FROM queue q JOIN snapshot s USING (shipment_id)
    WHERE q.received_at <= :queue_cutoff AND q.seq > s.last_seq
), ledger_ranked AS (
    SELECT *, row_number() OVER (PARTITION BY shipment_id ORDER BY seq DESC) AS priority
    FROM ledger
), carrier_visible AS (
    SELECT *, row_number() OVER (PARTITION BY scan_id ORDER BY revision DESC) AS version
    FROM {scan_table} WHERE published_at <= :carrier_cutoff
), eligible AS (
    SELECT c.*, row_number() OVER (
        PARTITION BY c.shipment_id ORDER BY c.occurred_at DESC, c.carrier_event_seq DESC
    ) AS priority
    FROM carrier_visible c JOIN ledger_ranked l USING (shipment_id, leg_id)
    WHERE c.version = 1 AND c.action = 'UPSERT' AND l.priority = 1
      AND l.lifecycle = 'DISPATCHED' AND c.occurred_at >= l.lifecycle_at
), report AS (
    SELECT l.shipment_id, l.leg_id,
           coalesce(e.status, CASE l.lifecycle WHEN 'DISPATCHED' THEN 'IN_TRANSIT' ELSE l.lifecycle END) AS status,
           coalesce(e.occurred_at, l.lifecycle_at) AS status_at,
           coalesce(e.scan_id || '@' || e.revision, l.evidence_id) AS evidence_id,
           coalesce(e.binding_id, '') AS binding_id
    FROM ledger_ranked l LEFT JOIN eligible e ON l.shipment_id = e.shipment_id AND e.priority = 1
    WHERE l.priority = 1
)
SELECT r.*, r.status <> s.reported_status AS needs_update
FROM report r JOIN snapshot s USING (shipment_id) ORDER BY shipment_id
"""


def insert(db, name, columns, records, numbers=()):
    schema = ", ".join(f"{col} {'INTEGER' if col in numbers else 'TEXT'}" for col in columns)
    db.execute(f"CREATE TABLE {name} ({schema})")
    marks = ", ".join("?" for _ in columns)
    db.executemany(
        f"INSERT INTO {name} VALUES ({marks})",
        ([row[col] for col in columns] for row in records),
    )


def validate_feed_behavior(feed, scans, extracted):
    """Check the documented transport and history-order contracts on the exports."""
    committed = {(row["shipment_id"], row["seq"]): row for row in feed.ledger}
    observed = set()
    newest_queue = {}
    inversions = 0
    for row in sorted(feed.queue, key=lambda row: row["received_at"]):
        shipment = row["shipment_id"]
        key = shipment, row["seq"]
        assert all(row[name] == value for name, value in committed[key].items())
        assert row["lifecycle_at"] <= row["received_at"] <= extracted
        inversions += row["seq"] < newest_queue.get(shipment, 0)
        newest_queue[shipment] = max(newest_queue.get(shipment, 0), row["seq"])
        observed.add(key)
    assert len(observed) < len(feed.queue) and inversions > 0
    assert all(key in observed for key, row in committed.items() if row["lifecycle_at"] <= stamp(0))

    newest_position, newest_occurred, identities, versions = {}, {}, {}, {}
    reordered_scans = 0
    for row in scans:
        leg = row["shipment_id"], row["leg_id"]
        scan_id = row["scan_id"]
        position = row["carrier_event_seq"]
        assert identities.setdefault(scan_id, (leg, position)) == (leg, position)
        assert row["revision"] == versions.get(scan_id, 0) + 1
        versions[scan_id] = row["revision"]
        if row["action"] == "UPSERT":
            assert row["occurred_at"] <= row["published_at"] <= extracted
        if row["revision"] == 1:
            assert position == newest_position.get(leg, 0) + 1
            newest_position[leg] = position
            reordered_scans += row["occurred_at"] < newest_occurred.get(leg, "")
            newest_occurred[leg] = max(row["occurred_at"], newest_occurred.get(leg, ""))
    assert reordered_scans > 0


def build_snapshot_and_report(feed, original_scans, resolved_scans):
    absorbed = {}
    # The database freezes committed state independently of the outbox consumer.
    for event in feed.ledger:
        shipment = event["shipment_id"]
        if event["lifecycle_at"] > stamp(SNAPSHOT_AT):
            continue
        if shipment not in absorbed or event["seq"] > absorbed[shipment]["seq"]:
            absorbed[shipment] = event
    assert len(absorbed) == len(feed.queue_sequence)
    snapshot = [
        {
            "shipment_id": s,
            "leg_id": row["leg_id"],
            "last_seq": row["seq"],
            "lifecycle": row["lifecycle"],
            "lifecycle_at": row["lifecycle_at"],
            "reported_status": "",
            **feed.shipments[s],
        }
        for s, row in absorbed.items()
    ]

    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        insert(db, "snapshot", SNAPSHOT_FIELDS, snapshot, ("last_seq",))
        insert(db, "queue", QUEUE_FIELDS, feed.queue, ("seq",))
        scan_fields = [*SCAN_FIELDS, "binding_id"]
        insert(db, "dashboard_scans", scan_fields,
               (dict(row, binding_id="") for row in original_scans), ("revision", "carrier_event_seq"))
        insert(db, "audit_scans", scan_fields, resolved_scans, ("revision", "carrier_event_seq"))

        # The two consumers of the dashboard cached different feed watermarks.
        # This materializes a real earlier state, independently of the final report.
        dashboard = {
            row["shipment_id"]: row["status"]
            for row in db.execute(
                REFERENCE_SQL.format(scan_table="dashboard_scans"),
                {"queue_cutoff": stamp(-2 * HOUR), "carrier_cutoff": stamp(-12 * HOUR)},
            )
        }
        for row in snapshot:
            row["reported_status"] = dashboard[row["shipment_id"]]
        db.executemany("UPDATE snapshot SET reported_status = ? WHERE shipment_id = ?", (
            (row["reported_status"], row["shipment_id"]) for row in snapshot
        ))
        report = [
            dict(row)
            for row in db.execute(
                REFERENCE_SQL.format(scan_table="audit_scans"),
                {"queue_cutoff": stamp(0), "carrier_cutoff": stamp(0)}
            )
        ]
    return snapshot, report


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    rng = random.Random(SEED)
    feed = Feed(rng, stamp)
    operational_shipments(feed, SHIPMENT_COUNT, SNAPSHOT_AT)
    cutoff_examples(feed)
    # The retrospective exports stop at the next day's extraction watermark.
    extracted = stamp(EXTRACT_AT)
    feed.queue = [row for row in feed.queue if row["received_at"] <= extracted]
    scans = [row for row in feed.carrier_export() if row["published_at"] <= extracted]
    validate_feed_behavior(feed, scans, extracted)
    probes = {f"SH-{number}" for number in PROBES}
    episodes, bindings, manifests, reversals, external = build_identity_exports(
        rng, scans, feed.shipments, extracted, stamp(0), probes,
    )
    origin_of = {s: row["origin_facility"] for s, row in feed.shipments.items()}
    resolved, exceptions, sizes, assignment = reference_links(
        episodes, bindings, manifests, reversals, stamp(0), origin_of)
    probe_bindings = {row["binding_id"] for row in bindings if row["shipment_id"] in probes}
    assert probe_bindings <= set(resolved.values())
    mixed = sorted(size for size in sizes if size[2])
    print("components", len(sizes), "largest", sorted(sizes)[-4:], "with reversals", len(mixed),
          mixed[-8:], "resolved", len(resolved), "exceptions", len(exceptions))
    label_by_id = {row["binding_id"]: row for row in bindings}
    audit_scans = []
    for scan in external:
        key = scan["episode_id"]
        if key in resolved:
            label = label_by_id[resolved[key]]
            audit_scans.append(dict(
                scan, shipment_id=label["shipment_id"], leg_id=label["leg_id"],
                binding_id=label["binding_id"],
            ))
    snapshot, report = build_snapshot_and_report(feed, scans, audit_scans)
    for rows in (snapshot, feed.queue, external, episodes, bindings, manifests, reversals):
        rng.shuffle(rows)

    inputs = TASK_ROOT / "environment" / "data"
    inputs.mkdir(parents=True, exist_ok=True)
    (inputs / "run.json").write_text(json.dumps({"cutoff": stamp(0)}) + "\n", encoding="utf-8")
    write_csv(inputs / "snapshot.csv", SNAPSHOT_FIELDS + SNAPSHOT_CONTEXT, snapshot)
    external_fields = ["episode_id", *(k for k in SCAN_FIELDS if k not in {"shipment_id", "leg_id"})]
    write_csv(inputs / "carrier.csv", external_fields, external)
    write_csv(inputs / "carrier_episodes.csv", EPISODE_FIELDS, episodes)
    write_csv(inputs / "label_bindings.csv", BINDING_FIELDS, bindings)
    write_csv(inputs / "manifest.csv", MANIFEST_FIELDS, manifests)
    write_csv(inputs / "reversal_candidates.csv", REVERSAL_FIELDS, reversals)
    with (inputs / "queue.jsonl").open("w", encoding="utf-8") as stream:
        for event in feed.queue:
            stream.write(json.dumps(event, sort_keys=True) + "\n")
    tests = TASK_ROOT / "tests"
    write_csv(tests / "expected.csv", REPORT_FIELDS, report)
    write_csv(tests / "expected_unmatched.csv", EXCEPTION_FIELDS, exceptions)
    write_csv(tests / "expected_assignment.csv", ASSIGNMENT_FIELDS, assignment)


if __name__ == "__main__":
    main()
