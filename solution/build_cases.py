"""Materialize independent keys for repeated, overlapping delivery batches and historical queries."""
import csv
import json
import random
from collections import Counter
from pathlib import Path
from reference_evidence import reference_reports
from weekly_ref import audit


FILES=dict(snapshot="snapshot.csv", episodes="carrier_episodes.csv", bindings="label_bindings.csv",
           manifests="manifest.csv",scans="carrier.csv",declarations="carrier_corrections.csv",
           receipts="receipts.csv",queue="queue.jsonl",stops="weekly_stops.csv")
REPORTS=("reconciled_shipments.csv","clerk_queue.csv","stop_audit.csv")


def build(data,tests,cutoff):
    from generate_fixture import write_csv
    tables={}
    for key,name in FILES.items():
        with (data/name).open(encoding="utf-8",newline="") as stream:
            tables[key]=[json.loads(line) for line in stream] if name.endswith("jsonl") else list(csv.DictReader(stream))
    dimensions={"snapshot","stops"}
    journal=[key for key in tables if key not in dimensions]
    rng=random.Random(77321)
    cases=[]
    gold=tests/"gold"
    gold.mkdir(exist_ok=True)
    def all_rows(key,i,r): return True
    def none(key,i,r): return False
    def batch(mod):
        return lambda key,i,r:i%3==mod
    def run(label,selector,known=cutoff,effective=None,fresh=False,repeat=False):
        if fresh:
            seen.clear()
            seen.update({k:set() for k in journal})
        subset={}
        for key in journal:
            indexes=[i for i,r in enumerate(tables[key]) if selector(key,i,r)]
            seen[key].update(indexes)
            if repeat:
                indexes+=indexes[::7]
            rng.shuffle(indexes)
            subset[key]=indexes
        query=dict(known_at=known,effective_at=effective or known)
        cases.append(dict(label=label,fresh=fresh,rows=subset,query=query))
        entries={k:[tables[k][i] for i in sorted(seen[k])] for k in journal}
        entries["snapshot"]=tables["snapshot"]
        shipments,holds=reference_reports(entries,known,query["effective_at"],tables)
        stops=audit(tables["stops"],entries["receipts"],known,query["effective_at"])
        reports=(shipments,holds,stops)
        for name,report in zip(REPORTS,reports,strict=True):
            if not report:
                assert name=="clerk_queue.csv"
                (gold/(label+"-"+name)).write_text("entity_id,kind,reason,related_ids,opened_at,closed_at\n")
                continue
            write_csv(gold/(label+"-"+name),report)
        print(label,*map(len,reports))
        return reports

    seen={}
    baseline=run("all",all_rows,fresh=True)
    assert len(baseline[0])==677
    dates=Counter(mode for r in baseline[2] if not r["closed_at"]
                  for mode in ("operations","test","combined") if r[mode].startswith("2025-"))
    assert dates=={"operations":60,"test":60,"combined":117},dates
    assert sum(a["stop_id"]==b["stop_id"] and a["combined"].startswith("2025-") and a["combined"]!=b["combined"] for a,b in zip(baseline[2],baseline[2][1:]))==6
    run("partial",batch(2),fresh=True,repeat=True)
    run("overlap",lambda k,i,r:i%3!=0,repeat=True)
    assert run("backfill",batch(0))==baseline
    assert run("redelivery",batch(1),repeat=True)==baseline
    # Same-time duplicates are visible until the declaration and VOID arrive.
    a=run("duplicate",none,"2025-02-28T17:06:07Z")
    b=run("withdrawn",none,"2025-02-28T17:06:08Z")
    c=run("voided",none,"2025-02-28T17:06:11Z")
    def duplicate_evidence(report):
        return {row["shipment_id"] for row in report[0] if row["evidence_id"].startswith("DBG-")}
    assert duplicate_evidence(a)=={"SH-00004"}
    assert duplicate_evidence(b)=={"SH-00005"}
    assert not duplicate_evidence(c)
    # A replacement is repaired, loses its capture, then recovers again.
    for label,time in (("restored","15:40:30"),("reopened","15:42:30"),("before","15:40:29"),
                       ("repaired","15:48:30")):
        run(label,none,"2025-03-04T"+time+"Z","2025-03-04T15:37:09Z")
    a=run("ancestor",none,"2025-03-17T11:20:53Z","2025-03-17T11:05:50Z")
    b=run("retracted",none,"2025-03-17T11:25:53Z","2025-03-17T11:05:50Z")
    assert a[0]!=b[0] and a[2]==b[2]
    run("late",none,"2025-04-16T00:00:00Z",cutoff)
    run("rewind",none,cutoff,"2025-03-21T12:00:00Z")
    run("field",lambda k,i,r:k=="receipts" and r["cohort"]=="test",fresh=True)
    isolated=run("sources",lambda k,i,r:k=="receipts")
    assert isolated[2]==baseline[2]
    early=run("pending",lambda k,i,r:k not in ("receipts","declarations","manifests"))
    assert early[2]==baseline[2] and early[1]!=baseline[1]
    assert run("publish",lambda k,i,r:k in ("declarations","manifests"),repeat=True)==baseline
    # Store one private, deterministic input copy. No answer file enters the agent image.
    payload=dict(files=FILES,tables=tables,cases=cases)
    (tests/"cases.json").write_text(json.dumps(payload,separators=(",",":"))+"\n",encoding="utf-8")
