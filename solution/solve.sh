#!/bin/bash
set -euo pipefail

python3 -I - "${DATA_DIR:-/app/data}" "${OUTPUT_FILE:-/app/output/reconciled_shipments.csv}" <<'PY'
import csv
import json
import sys
from collections import defaultdict, deque
from pathlib import Path

data_dir, destination = map(Path, sys.argv[1:])
with (data_dir / "run.json").open(encoding="utf-8") as source:
    cutoff = json.load(source)["cutoff"]

with (data_dir / "snapshot.csv").open(encoding="utf-8", newline="") as source:
    snapshots = {row["shipment_id"]: row for row in csv.DictReader(source)}

ledger = {
    shipment_id: (int(row["last_seq"]), row["leg_id"], row["lifecycle"], row["lifecycle_at"], "SNAPSHOT")
    for shipment_id, row in snapshots.items()
}
with (data_dir / "queue.jsonl").open(encoding="utf-8") as source:
    for line in source:
        event = json.loads(line)
        shipment_id = event["shipment_id"]
        if shipment_id not in ledger or event["received_at"] > cutoff:
            continue
        sequence = int(event["seq"])
        if sequence > ledger[shipment_id][0]:
            ledger[shipment_id] = (
                sequence, event["leg_id"], event["lifecycle"],
                event["lifecycle_at"], event["event_id"],
            )

def read_csv(name):
    with (data_dir / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def maximum_size(graph, excluded_episode=None, excluded_binding=None):
    """Augment until no unmatched episode can reach a free binding."""
    owner, allocation = {}, {}
    for start in graph:
        if start == excluded_episode:
            continue
        queue = deque([start])
        visited_episodes = {start}
        predecessor = {}
        end = None
        while queue and end is None:
            episode = queue.popleft()
            for binding in graph[episode]:
                if binding == excluded_binding or binding in predecessor:
                    continue
                predecessor[binding] = episode
                occupant = owner.get(binding)
                if occupant is None:
                    end = binding
                    break
                if occupant not in visited_episodes:
                    visited_episodes.add(occupant)
                    queue.append(occupant)
        while end is not None:
            episode = predecessor[end]
            previous = allocation.get(episode)
            owner[end] = episode
            allocation[episode] = end
            end = previous
    return len(allocation)


binding_rows = {row["binding_id"]: row for row in read_csv("label_bindings.csv")}
labels_by_code = defaultdict(list)
for binding in binding_rows.values():
    if binding["published_at"] <= cutoff:
        labels_by_code[binding["carrier"], binding["tracking_code"]].append(binding)

visible = defaultdict(list)
for episode in read_csv("carrier_episodes.csv"):
    if episode["published_at"] <= cutoff:
        visible[episode["carrier"], episode["tracking_code"]].append(episode)

confirmed = {
    row["episode_id"]: row["binding_id"]
    for row in read_csv("manifest.csv") if row["published_at"] <= cutoff
}
reserved = set(confirmed.values())
resolved = dict(confirmed)
exceptions = []
for namespace, episodes in visible.items():
    neighbors = {}
    for episode in episodes:
        e = episode["episode_id"]
        if e in confirmed:
            continue
        opened = episode["opened_at"]
        neighbors[e] = {
            b["binding_id"] for b in labels_by_code[namespace]
            if b["valid_from"] <= opened and (not b["valid_to"] or opened < b["valid_to"])
        }
    graph = {e: eligible - reserved for e, eligible in neighbors.items()}
    optimum = maximum_size(graph)
    for e, eligible in neighbors.items():
        # An edge is allowed if forcing it still permits an optimal matching.
        options = {
            b for b in graph[e]
            if 1 + maximum_size(graph, excluded_episode=e, excluded_binding=b) == optimum
        }
        can_omit = maximum_size(graph, excluded_episode=e) == optimum
        if len(options) == 1 and not can_omit:
            resolved[e] = next(iter(options))
            continue
        reason = "AMBIGUOUS" if options else ("BLOCKED" if eligible else "NO_CANDIDATE")
        exceptions.append((
            e, reason, "|".join(sorted(eligible)), "|".join(sorted(options)), int(can_omit),
        ))

revisions = {}
with (data_dir / "carrier.csv").open(encoding="utf-8", newline="") as source:
    for scan in csv.DictReader(source):
        if scan["published_at"] > cutoff or scan["episode_id"] not in resolved:
            continue
        scan_id = scan["scan_id"]
        version = int(scan["revision"])
        previous = revisions.get(scan_id)
        if previous is None or version > previous[0]:
            revisions[scan_id] = (version, scan)

latest_scan = {}
for scan_id, (version, scan) in revisions.items():
    binding_id = resolved[scan["episode_id"]]
    binding = binding_rows[binding_id]
    shipment_id = binding["shipment_id"]
    if scan["action"] != "UPSERT" or shipment_id not in ledger:
        continue
    _, leg_id, lifecycle, lifecycle_at, _ = ledger[shipment_id]
    occurred_at = scan["occurred_at"]
    if lifecycle != "DISPATCHED" or binding["leg_id"] != leg_id or occurred_at < lifecycle_at:
        continue
    key = (occurred_at, int(scan["carrier_event_seq"]))
    if shipment_id not in latest_scan or key > latest_scan[shipment_id][0]:
        latest_scan[shipment_id] = (key, scan["status"], f"{scan_id}@{version}", binding_id)

destination.parent.mkdir(parents=True, exist_ok=True)
with destination.open("w", encoding="utf-8", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(("shipment_id", "leg_id", "status", "status_at", "evidence_id", "needs_update", "binding_id"))
    for shipment_id in sorted(ledger):
        _, leg_id, lifecycle, status_at, evidence = ledger[shipment_id]
        status = "IN_TRANSIT" if lifecycle == "DISPATCHED" else lifecycle
        binding_id = ""
        if shipment_id in latest_scan:
            (status_at, _), status, evidence, binding_id = latest_scan[shipment_id]
        reported = snapshots[shipment_id]["reported_status"]
        writer.writerow((shipment_id, leg_id, status, status_at, evidence, int(status != reported), binding_id))

with destination.with_name("unmatched_episodes.csv").open("w", encoding="utf-8", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(("episode_id", "reason", "eligible_binding_ids", "possible_binding_ids", "can_be_unmatched"))
    writer.writerows(sorted(exceptions))
PY
