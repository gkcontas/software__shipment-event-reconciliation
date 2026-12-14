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


args.output.mkdir(parents=True,exist_ok=True)
for r in read_csv("receipts.csv"):
    archive[r["capture_id"]]=r
journal.write_text(json.dumps(archive))
receipts={k:r for k,r in archive.items() if r["recorded_at"]<=cutoff and r["occurred_at"]<=effective}
timeline=defaultdict(list)
for r in receipts.values():
    timeline[r["recorded_at"]].append(r)

def write(name,header,rows):
    with (args.output/name).open("w",encoding="utf-8",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(header.split())
        writer.writerows(rows)

ledger=[]
active={}
def update(key,at,value):
    if key in active:
        old=active[key]
        if value==tuple(old[2:4]):
            return
        old[-1]=at
        del active[key]
    if value:
        active[key]=[*key,*value,at,""]
        ledger.append(active[key])

def order(r):
    return r["occurred_at"],r["capture_id"]

# Rebuild only the touched tag chains. A late receipt can alter many successors.
chains=defaultdict(lambda:defaultdict(list))
dashboard={}
for at,batch in sorted(timeline.items()):
    touched=set()
    for r in batch:
        group=r["cohort"],r["tracking_code"]
        chains[group][r["shipment_id"]].append(r)
        touched.add(group)
    for group in touched:
        orders=chains[group]
        intakes=[]
        outcomes={}
        for sid,rows in orders.items():
            rows.sort(key=order)
            ids={r["status"]:r["capture_id"] for r in rows}
            latest=rows[-1]
            w=ids.get("WAREHOUSE","")
            load=ids.get("LOADED","")
            if w:
                intakes.append((order(receipts[w]),sid,w))
            if latest["status"] in ("DELIVERED","NOT_DELIVERED"):
                outcomes[sid]=order(latest)
            reason=next((text for flag,text in (
                (not w,"MISSING_WAREHOUSE"),(not load,"MISSING_LOAD"),
                (sid not in outcomes,"MISSING_OUTCOME"),
                (latest["status"]=="NOT_DELIVERED","DELIVERY_FAILED")) if flag),None)
            proof="|".join(r["capture_id"] for r in rows)
            update((sid,"SHIPMENT"),at,(reason,proof) if reason else None)
            dashboard[sid]=[sid,*group,latest["status"],*order(latest),w,load,"",""]
        intakes.sort()
        pending=[]
        for i,(instant,sid,w) in enumerate(intakes):
            if i:
                dashboard[sid][-2]=intakes[i-1][1]
                dashboard[intakes[i-1][1]][-1]=sid
            pending=[(s,c) for s,c in pending if s not in outcomes or outcomes[s]>=instant]
            proof="|".join([c for _,c in pending]+[w])
            update((sid,"REUSE"),at,("OPEN_PREDECESSORS",proof) if pending else None)
            pending.append((sid,w))

write("reconciled_shipments.csv","shipment_id cohort tracking_code status status_at evidence_id warehouse_id load_id previous_shipment_id next_shipment_id",dashboard.values())

def seconds(clock):
    h,m,s=map(int,clock.split(":"))
    return h*3600+m*60+s

def verdict(days,tag,exclude=None):
    if not any(tag in tags for tags in days.values()):
        return "NO_MATCH"
    support={day:len(tags-{tag,exclude}) for day,tags in days.items()}
    high=max(support.values())
    if high<2:
        return "LOW_SUPPORT"
    leaders=[d for d in support if support[d]==high]
    if len(leaders)>1:
        return "TIE"
    return leaders[0] if tag in days[leaders[0]] else "OTHER_DAY"

routes=defaultdict(list)
targets=defaultdict(list)
history={}
periods=[]
def record(key,at,values):
    if key in history:
        if tuple(history[key][3:])==values:
            return
        history[key][2]=at
    history[key]=[key,at,"",*values]
    periods.append(history[key])

for s in read_csv("weekly_stops.csv"):
    key,route,tag=s["stop_id"],s["route"],s["tracking_code"]
    initial="NO_TIME"
    if s["local_time"]:
        initial="NO_MATCH"
        routes[route].append((tag,key))
        targets[tag].append((route,key,seconds(s["local_time"]+":00")))
    record(key,"",(initial,initial,initial,0,""))

votes=defaultdict(lambda:defaultdict(set))
matches=defaultdict(set)
for at,batch in sorted(timeline.items()):
    touched=set()
    for r in batch:
        if r["status"] not in ("DELIVERED","NOT_DELIVERED"):
            continue
        tag=r["tracking_code"]
        day,clock=r["local_at"].split("T")
        for route,key,time in targets[tag]:
            if abs(time-seconds(clock))<=300:
                votes[route,r["cohort"]][day].add(tag)
                votes[route,"combined"][day].add(tag)
                matches[key].add(r["capture_id"])
                touched.add(route)
    for route in touched:
        ops=votes[route,"operations"]
        for tag,key in routes[route]:
            op,test,both=(verdict(votes[route,m],tag) for m in ("operations","test","combined"))
            critical=""
            if op in ops:
                critical="|".join(sorted(t for t in ops[op]-{tag} if verdict(ops,tag,t)!=op))
            record(key,at,(op,test,both,int(op!=both),critical))
            issue=("COHORT_DISCREPANCY","|".join(sorted(matches[key]))) if op!=both else None
            update((key,"STOP"),at,issue)
write("stop_audit.csv","stop_id opened_at closed_at operations test combined contaminated critical_tags",periods)
write("clerk_queue.csv","entity_id kind reason related_ids opened_at closed_at",ledger)
PY
