"""Build replay keys and isolated tolerance checks using unmodified receipts."""
import csv
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
import reference_evidence as ref
import weekly_ref as weekly

TESTS=Path(__file__).resolve().parents[1]/"tests"


def tolerance_cases(records, stops):
    """Use two same-day witnesses and one target per fresh state.

    Only the target's private timetable entry changes. The selected outcomes
    end in :59, :00 and :01 so each offset yields a whole-minute stop time.
    """
    by_capture = {r["capture_id"]: i for i, r in enumerate(records)}
    by_stop = {s["stop_id"]: s for s in stops}
    routes = (
        (("CP-00915", "CP-00916", "CP-00917"), ("P3W2-6", "P3W2-7", "P3W2-8"), (299, -301)),
        (("CP-00871", "CP-00872", "CP-00877"), ("P3W1-28", "P3W1-29", "P3W1-34"), (300, -300)),
        (("CP-01220", "CP-01221", "CP-01225"), ("P3W2-87", "P3W2-88", "P3W2-92"), (301, -299)),
    )
    for captures, stop_ids, offsets in routes:
        indices = [by_capture[c] for c in captures]
        target = datetime.fromisoformat(records[indices[-1]]["local_at"])
        for offset in offsets:
            clock = target - timedelta(seconds=offset)
            if clock.second or clock.date() != target.date():
                raise ValueError("Tolerance case requires a whole minute on the same day")
            sample = [by_stop[s] for s in stop_ids]
            sample[-1] = dict(sample[-1], local_time=clock.strftime("%H:%M"))
            sign = "plus" if offset > 0 else "minus"
            yield f"tolerance-{sign}-{abs(offset)}", indices, sample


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
    def add(label,indices,k=end,e=end,fresh=False,case_stops=None):
        if fresh:
            collected.clear()
        case=dict(label=label,rows={"receipts":indices},fresh=fresh,query=dict(known_at=k,effective_at=e))
        if case_stops is not None:
            case["tables"]={"stops":case_stops}
        cases.append(case)
        for i in indices:
            collected[records[i]["capture_id"]]=records[i]
        visible=[r for r in collected.values() if r["recorded_at"]<=k and r["occurred_at"]<=e]
        summary,issues=ref.build(visible)
        periods,flags=weekly.audit(stops if case_stops is None else case_stops,visible)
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
    for label, indices, sample in tolerance_cases(records, stops):
        add(label, indices, fresh=True, case_stops=sample)
    payload=dict(files={"receipts":"receipts.csv","stops":"weekly_stops.csv"},
                 tables={"receipts":records,"stops":stops},cases=cases)
    (TESTS/"cases.json").write_text(json.dumps(payload,separators=(",",":"))+"\n")
