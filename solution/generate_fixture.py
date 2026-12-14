"""Rebuild all exports and answer keys using the minimized URBANE source."""
import csv
import hashlib
import json
import random
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

from correction_replay import PROBES, replay
from feed_reconstruction import SOURCE, DOI, WORKBOOK_MD5
from identity_replay import identity_exports, shift, token
from reference_evidence import reference_reports

ROOT = Path(__file__).resolve().parents[1]
CUTOFF = "2025-04-14T10:58:00Z"
SHUFFLE_SEED = 118231


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate():
    with SOURCE.open(encoding="utf-8") as stream:
        events = sorted(csv.DictReader(stream), key=lambda r: (r["occurred_at"], r["capture_id"]))
    assert Counter(r["cohort"] for r in events) == {"operations": 360, "test": 1059}
    assert len({r["shipment_id"] for r in events}) == 677
    assert all(r["occurred_at"] <= r["recorded_at"] for r in events)
    snapshots, queue, episodes, labels, manifests = identity_exports(events)
    scans, declarations = replay(events, episodes, CUTOFF)
    # The legacy dashboard still shows its first daily tag assignment.
    # This cache is independent of the intake snapshot and desk decisions.
    cached = {}
    for row in scans:
        if row["revision"] == 1 and not row["replaces_scan_id"] and row["published_at"] <= CUTOFF:
            episode = row["episode_id"]
            order = row["occurred_at"], row["carrier_event_seq"]
            if episode not in cached or order > cached[episode][0]:
                cached[episode] = order, row["status"]
    for state in snapshots:
        episode = token("EP-", state["shipment_id"])
        if episode in cached:
            state["reported_status"] = cached[episode][1]
    madrid = ZoneInfo("Europe/Madrid")
    receipt_log = [dict(r,local_at=datetime.fromisoformat(r["occurred_at"]).astimezone(madrid)
                        .strftime("%Y-%m-%dT%H:%M:%S")) for r in events]
    stops_source = SOURCE.with_name("urbane_stops.csv")
    with stops_source.open(newline="", encoding="utf-8") as stream:
        stops = [dict(stop_id=r["sheet"]+"-"+r["row"],route=r["sheet"]+"-"+r["group"].replace(" ",""),
                      tracking_code=r["tag"],local_time=r["local_time"]) for r in csv.DictReader(stream)]
    assert len(stops) == 280 and len({(s["route"],s["tracking_code"]) for s in stops})==280
    assert sum(not s["local_time"] for s in stops)==1
    for row in events:
        probe = PROBES.get(row["capture_id"])
        if probe in ("expired_label", "stale_leg"):
            sid = row["shipment_id"]
            binding = next(b for b in labels if b["shipment_id"] == sid)
            if probe == "expired_label":
                binding["valid_to"] = binding["valid_from"]
                binding["valid_from"] = shift(binding["valid_to"], -60)
            else:
                queue.append(dict(shipment_id=sid, leg_id=token("NEW-", sid), seq=3,
                                  event_id=token("RE-", sid), lifecycle="DISPATCHED",
                                  lifecycle_at=row["occurred_at"], received_at=row["recorded_at"]))
    tables = dict(snapshot=snapshots, queue=queue, episodes=episodes, bindings=labels, manifests=manifests,
                  scans=scans, declarations=declarations, receipts=receipt_log)
    rng = random.Random(SHUFFLE_SEED)
    for rows in tables.values():
        rng.shuffle(rows)
    inputs = ROOT / "environment" / "data"
    inputs.mkdir(parents=True, exist_ok=True)
    files = dict(snapshot="snapshot", episodes="carrier_episodes", bindings="label_bindings",
                 manifests="manifest", scans="carrier", declarations="carrier_corrections", receipts="receipts")
    for key, name in files.items():
        write_csv(inputs / f"{name}.csv", tables[key])
    with (inputs / "queue.jsonl").open("w", encoding="utf-8") as stream:
        for event in queue:
            stream.write(json.dumps(event, sort_keys=True) + "\n")
    write_csv(inputs / "weekly_stops.csv",stops)
    for path in inputs.glob("*.csv"):
        path.chmod(0o644)
    params = dict(known_at=CUTOFF,effective_at=CUTOFF)
    (inputs / "run.json").write_text(json.dumps(params) + "\n", encoding="utf-8")
    details = dict(source=DOI, workbook_md5=WORKBOOK_MD5, minimized_sha256=digest(SOURCE),
                   weekly_md5="30c498808666e581104aeb437379f419", weekly_minimized_sha256=digest(stops_source),
                   weekly_stops=len(stops), exercises=PROBES, processed_events=len(events), shuffle_seed=SHUFFLE_SEED, cutoff=CUTOFF,
                   event_cohorts=dict(Counter(r["cohort"] for r in events)),
                   modeled="Dispatch ledger, label release, legacy routing, corrections and transport",
                   exports={p.name:digest(p) for p in inputs.iterdir() if p.name in {f"{v}.csv" for v in files.values()} | {"queue.jsonl","weekly_stops.csv","run.json"}})
    (inputs / "provenance.json").write_text(json.dumps(details, sort_keys=True, indent=2)+"\n", encoding="utf-8")
    report, clerk = reference_reports(tables, CUTOFF,CUTOFF)
    assert len(report) == len(snapshots)
    active = Counter(row["reason"] for row in clerk if not row["closed_at"])
    assert {"MISSING_ORIGINAL", "MISSING_DECLARATION", "MISSING_REPLACEMENT", "EVIDENCE_MISMATCH"} <= active.keys()
    # Tie the adverse examples to individual, visible desk decisions.
    unresolved = {r["entity_id"]:r["reason"] for r in clerk if not r["closed_at"]}
    for cp, fault in PROBES.items():
        declaration = token("CD-", token("SC-", cp + "/0"))
        if fault in ("wrong_authority", "wrong_carrier", "different_capture", "bad_backlink",
                     "blank_capture", "broken_ancestor", "late_revision"):
            assert unresolved[declaration] == "EVIDENCE_MISMATCH", fault
        elif fault in ("missing_original", "missing_replacement"):
            assert unresolved[declaration] == fault.upper()
        elif fault == "missing_declaration":
            assert unresolved[token("SC-", cp + "/1")] == "MISSING_DECLARATION"
        elif fault == "repaired_capture":
            assert declaration not in unresolved
            assert any(r["entity_id"] == declaration and r["reason"] == "EVIDENCE_MISMATCH"
                       and r["closed_at"] for r in clerk)
    assert all(not r["closed_at"] or r["opened_at"] < r["closed_at"] <= CUTOFF for r in clerk)
    assert len({(r["entity_id"],r["opened_at"]) for r in clerk}) == len(clerk)
    from build_cases import build
    build(inputs,ROOT / "tests",CUTOFF)
    print("Export counts", {key:len(rows) for key,rows in tables.items()})
    print("Report rows",len(report),len(clerk),"Open issues",dict(active))


if __name__ == "__main__":
    generate()
