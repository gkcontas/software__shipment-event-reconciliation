"""Create independent report keys from subsets of the two unmodified observation feeds."""
import csv
import json
from collections import Counter
from pathlib import Path
import reference_evidence as ref
import weekly_ref as weekly

TESTS=Path(__file__).resolve().parents[1]/"tests"

def generate(records,stops,public):
    dest=TESTS/"gold"
    dest.mkdir(parents=True,exist_ok=True)
    complete=list(range(len(records)))
    end=max(r["recorded_at"] for r in records)
    mid="2025-04-10T14:11:11Z"
    early="2025-03-17T11:55:00Z"
    before="2025-02-01T00:00:00Z"
    cases=[]
    collected={}
    def select(field,*allowed):
        return [i for i,r in enumerate(records) if r[field] in allowed]
    def add(label,indices,k=end,e=end,fresh=False):
        if fresh:
            collected.clear()
        cases.append(dict(label=label,rows={"receipts":indices},fresh=fresh,query=dict(known_at=k,effective_at=e)))
        for i in indices:
            collected[records[i]["capture_id"]]=records[i]
        visible=[r for r in collected.values() if r["recorded_at"]<=k and r["occurred_at"]<=e]
        summary,issues=ref.build(visible)
        periods,flags=weekly.audit(stops,visible)
        queue=issues+flags
        print(label,len(visible),len(summary),len(queue),len(periods))
        if label=="all":
            print(Counter(r[2] for r in queue),Counter(r[1] for r in queue))
            print("Critical intervals",sum(bool(r[7]) for r in periods))
        for name,header,rows in (("reconciled_shipments",ref.SHIP,summary),("clerk_queue",ref.CLERK,queue),
                                 ("stop_audit",weekly.COLUMNS,periods)):
            with (dest/(label+"-"+name+".csv")).open("w",newline="") as out:
                csv.writer(out,lineterminator="\n").writerows([header,*sorted(rows)])
    add("all",complete,public["known_at"],public["effective_at"],True)
    add("rewind",[],early)
    add("business",[],end,mid)
    add("knowledge",[],mid)
    add("both",[],"2025-04-10T14:11:32Z",mid)
    add("earliest",[],before)
    add("restored",[])
    add("empty",[],fresh=True)
    add("terminal",select("status","DELIVERED","NOT_DELIVERED"))
    add("loads",select("status","LOADED"))
    add("late",select("status","WAREHOUSE"))
    add("repeat",complete[::-1]+complete[:150])
    add("operations",select("cohort","operations"),fresh=True)
    add("mixed",select("cohort","test"))
    add("tests",select("cohort","test"),fresh=True)
    add("unseen",complete[::3],before,before,True)
    add("overlap",complete[1::3]+complete[:95])
    add("partial",[],end,early)
    add("joined",complete[2::3],mid)
    add("recovered",[])
    payload=dict(files={"receipts":"receipts.csv","stops":"weekly_stops.csv"},
                 tables={"receipts":records,"stops":stops},cases=cases)
    (TESTS/"cases.json").write_text(json.dumps(payload,separators=(",",":"))+"\n")
