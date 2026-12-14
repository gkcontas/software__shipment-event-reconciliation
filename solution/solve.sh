#!/bin/bash
set -euo pipefail
out="${OUTPUT_DIR:-/app/output}"
mkdir -p "$out"
cat > "$out/reconcile.py" <<'PY'
"""Replay the journal against the requested knowledge and business instants."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

parser=argparse.ArgumentParser()
for name in ("input", "state", "output"):
    parser.add_argument("--"+name, type=Path, required=True)
args=parser.parse_args()
data_dir=args.input
args.state.mkdir(parents=True,exist_ok=True)
destination=args.output/"reconciled_shipments.csv"
journal=args.state/"journal.json"
archive=json.loads(journal.read_text()) if journal.exists() else {}
query=json.loads((data_dir/"run.json").read_text())
cutoff,effective=query["known_at"],query["effective_at"]


def read_csv(name):
    with (data_dir/name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


# Keep even not-yet-visible records. Every invocation may query an earlier cut.
for feed in ("carrier_episodes.csv","label_bindings.csv","manifest.csv","carrier.csv",
             "carrier_corrections.csv","receipts.csv","queue.jsonl"):
    batch=([json.loads(line) for line in (data_dir/feed).read_text().splitlines() if line]
           if feed.endswith("jsonl") else read_csv(feed))
    archive[feed]=list({tuple(sorted(row.items())):row for row in archive.get(feed,[])+batch}.values())
temp=journal.with_suffix(".new")
temp.write_text(json.dumps(archive,separators=(",",":")))
temp.replace(journal)
snapshots={row["shipment_id"]:row for row in read_csv("snapshot.csv") if row["lifecycle_at"]<=effective}
ledger={s:(int(row["last_seq"]),row["leg_id"],row["lifecycle"],row["lifecycle_at"],"SNAPSHOT")
        for s,row in snapshots.items()}
for event in archive["queue.jsonl"]:
    s=event["shipment_id"]
    if (s in ledger and event["received_at"]<=cutoff and event["lifecycle_at"]<=effective
            and int(event["seq"])>ledger[s][0]):
        ledger[s]=(int(event["seq"]),event["leg_id"],event["lifecycle"],event["lifecycle_at"],event["event_id"])


def visible_csv(name):
    return [row for row in archive[name] if row["published_at"]<=cutoff]


episodes = {row["episode_id"]: row for row in visible_csv("carrier_episodes.csv")}
bindings = {row["binding_id"]: row for row in visible_csv("label_bindings.csv")}
labels = defaultdict(list)
for label in bindings.values():
    labels[label["carrier"], label["tracking_code"]].append(label)

resolved = {row["episode_id"]: row["binding_id"] for row in visible_csv("manifest.csv")
            if row["episode_id"] in episodes and row["binding_id"] in bindings}
reserved = set(resolved.values())
eligible = {}
contenders = defaultdict(set)
free_labels = {}
for episode_id, episode in episodes.items():
    if episode_id in resolved:
        continue
    opened_at = episode["opened_at"]
    eligible[episode_id] = {
        label["binding_id"] for label in labels[episode["carrier"], episode["tracking_code"]]
        if label["valid_from"] <= opened_at and (label["valid_to"] == "" or opened_at < label["valid_to"])
    }
    free_labels[episode_id] = eligible[episode_id] - reserved
    for binding_id in free_labels[episode_id]:
        contenders[binding_id].add(episode_id)

clerk = []
for episode_id, options in free_labels.items():
    binding_id = next(iter(options)) if len(options) == 1 else None
    if binding_id and len(contenders[binding_id]) == 1:
        resolved[episode_id] = binding_id
    else:
        allowed = eligible[episode_id]
        reason = "UNRESOLVED_BINDING" if allowed else "NO_BINDING"
        clerk.append((episode_id, "EPISODE", reason, "|".join(sorted(allowed)), "", ""))

# Replay atomic arrival batches. A new revision can close a problem,
# change its reason or reopen it even after the declaration was recorded.
arrivals = defaultdict(list)
for scan in visible_csv("carrier.csv"):
    episode = episodes.get(scan["episode_id"])
    if episode:
        at = max(episode["published_at"], scan["published_at"])
        arrivals[at].append(scan)
for declaration in visible_csv("carrier_corrections.csv"):
    arrivals[declaration["published_at"]].append(declaration)

scans = {}
desk = {}
active = {}
declared = set()
affected_by_scan = defaultdict(set)


def carrier(row):
    return episodes[row["episode_id"]]["carrier"]


def issue(declaration):
    original = scans.get(declaration["original_scan_id"])
    if not original:
        return "MISSING_ORIGINAL"
    if carrier(original) != declaration["carrier"]:
        return "EVIDENCE_MISMATCH"
    target = declaration["corrective_scan_id"]
    if target:
        replacement = scans.get(target)
        if not replacement:
            return "MISSING_REPLACEMENT"
        if (carrier(replacement) != carrier(original)
                or not original["capture_id"]
                or original["capture_id"] != replacement["capture_id"]
                or replacement["replaces_scan_id"] != original["scan_id"]):
            return "EVIDENCE_MISMATCH"
    return ""


def update(entity, kind, reason, references, at):
    old = active.get(entity)
    if old and old[2:4] == (reason, references):
        return
    if old:
        clerk.append((*active.pop(entity), at))
    if reason:
        active[entity] = (entity, kind, reason, references, at)


for at, rows in sorted(arrivals.items()):
    check_scans, check_desk = set(), set()
    for row in rows:
        if "declaration_id" in row:
            key = row["declaration_id"]
            desk[key] = row
            original = row["original_scan_id"]
            fix = row["corrective_scan_id"]
            affected_by_scan[original].add(key)
            if fix:
                affected_by_scan[fix].add(key)
                declared.add((row["carrier"],original,fix))
                check_scans.add(fix)
            check_desk.add(key)
        else:
            key = row["scan_id"]
            if key not in scans or int(row["revision"]) > int(scans[key]["revision"]):
                scans[key] = row
                check_scans.add(key)
                check_desk.update(affected_by_scan[key])
    for key in check_desk:
        row = desk[key]
        ids = (row["original_scan_id"],row["corrective_scan_id"])
        update(key, "DECLARATION", issue(row), "|".join(filter(None, ids)), at)
    for key in check_scans:
        if key in scans:
            row = scans[key]
            parent = row["replaces_scan_id"]
            missing = parent and row["action"] == "UPSERT" and (carrier(row),parent,key) not in declared
            update(key, "SCAN", "MISSING_DECLARATION" if missing else "", parent, at)
clerk.extend((*row,"") for row in active.values())

withdrawn = set()
verified = {}
for row in desk.values():
    original, fix = row["original_scan_id"],row["corrective_scan_id"]
    if original in scans and carrier(scans[original]) == row["carrier"]:
        withdrawn.add(original)
    if fix and not issue(row):
        verified[fix] = original


def grounded(key):
    seen = set()
    while scans[key]["replaces_scan_id"]:
        if key in seen or key not in verified:
            return False
        seen.add(key)
        key = verified[key]
    return True


receipts = {r["capture_id"]:r for r in archive["receipts.csv"]
            if r["recorded_at"]<=cutoff and r["occurred_at"]<=effective}
observed={}
for r in receipts.values():
    s=r["shipment_id"]
    if s not in observed or (r["occurred_at"],r["capture_id"]) > observed[s][:2]:
        observed[s]=(r["occurred_at"],r["capture_id"],r["status"])
winners = {}
for key,row in scans.items():
    episode = row["episode_id"]
    if row["action"] != "UPSERT" or key in withdrawn or episode not in resolved or not grounded(key):
        continue
    receipt = receipts.get(row["capture_id"])
    if not receipt or receipt["tracking_code"] != episodes[episode]["tracking_code"]:
        continue
    if any(row[k] != receipt[k] for k in ("status","occurred_at")):
        continue
    binding = bindings[resolved[episode]]
    shipment = binding["shipment_id"]
    if shipment not in ledger or receipt["shipment_id"]!=shipment:
        continue
    _,leg,lifecycle,start,_ = ledger[shipment]
    if leg != binding["leg_id"] or lifecycle != "DISPATCHED" or row["occurred_at"] < start:
        continue
    order = (row["occurred_at"],int(row["carrier_event_seq"]))
    if shipment not in winners or order > winners[shipment][0]:
        winners[shipment] = order,row,binding["binding_id"]

destination.parent.mkdir(parents=True,exist_ok=True)
with destination.open("w", encoding="utf-8", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(("shipment_id","leg_id","status","status_at","evidence_id","needs_update","binding_id",
                     "observed_status","observed_capture"))
    for shipment, (_,leg,state,at,evidence) in sorted(ledger.items()):
        status = "IN_TRANSIT" if state == "DISPATCHED" else state
        label = ""
        if shipment in winners:
            _,scan,label = winners[shipment]
            status,at = scan["status"],scan["occurred_at"]
            evidence = f"{scan['scan_id']}@{scan['revision']}"
        update_needed = int(status != snapshots[shipment]["reported_status"])
        _,cp,raw=observed.get(shipment,("","",""))
        writer.writerow((shipment,leg,status,at,evidence,update_needed,label,raw,cp))
with destination.with_name("clerk_queue.csv").open("w", encoding="utf-8", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(("entity_id","kind","reason","related_ids","opened_at","closed_at"))
    writer.writerows(sorted(clerk))

# Build the weekly audit directly from source receipts, never from the adapter.
def seconds(hhmmss):
    h,m,s=map(int,hhmmss.split(":"))
    return h*3600+m*60+s


stops=read_csv("weekly_stops.csv")
groups=defaultdict(list)
by_tag=defaultdict(list)
history={}
for stop in stops:
    key,route=stop["stop_id"],stop["route"]
    initial="NO_TIME"
    if stop["local_time"]:
        initial="NO_MATCH"
        tag=stop["tracking_code"]
        groups[route].append((tag,key))
        by_tag[tag].append((route,seconds(stop["local_time"]+":00")))
    history[key]=[("",initial,initial,initial)]
arrivals=defaultdict(list)
for row in receipts.values():
    if row["status"] not in ("DELIVERED","NOT_DELIVERED"):
        continue
    tag=row["tracking_code"]
    day,clock=row["local_at"].split("T")
    for route,time in by_tag[tag]:
        if abs(time-seconds(clock))<=300:
            arrivals[row["recorded_at"]].append((route,tag,day,row["cohort"]))


def verdict(days,tag):
    if not any(tag in tags for tags in days.values()):
        return "NO_MATCH"
    support={day:len(tags-{tag}) for day,tags in days.items()}
    high=max(support.values())
    if high<2:
        return "LOW_SUPPORT"
    leaders=[day for day,count in support.items() if count==high]
    if len(leaders)>1:
        return "TIE"
    day=leaders[0]
    return day if tag in days[day] else "OTHER_DAY"


counts=defaultdict(lambda:defaultdict(set))
for at,batch in sorted(arrivals.items()):
    touched=set()
    for route,tag,day,cohort in batch:
        counts[route,cohort][day].add(tag)
        counts[route,"combined"][day].add(tag)
        touched.add(route)
    for route in touched:
        for tag,key in groups[route]:
            result=tuple(verdict(counts[route,mode],tag) for mode in ("operations","test","combined"))
            if history[key][-1][1:]!=result:
                history[key].append((at,*result))

with destination.with_name("stop_audit.csv").open("w",encoding="utf-8",newline="") as stream:
    writer=csv.writer(stream)
    writer.writerow(("stop_id","opened_at","closed_at","operations","test","combined","contaminated"))
    for key,changes in sorted(history.items()):
        for i,(at,op,trial,both) in enumerate(changes):
            end=changes[i+1][0] if i+1<len(changes) else ""
            writer.writerow((key,at,end,op,trial,both,int(op!=both)))
PY
