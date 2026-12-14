"""Enumerate per-stop evidence snapshots using the local date of each receipt."""
from collections import defaultdict
import sqlite3

COLUMNS = "stop_id opened_at closed_at operations test combined contaminated critical_tags".split()

def audit(stops, receipts):
    routes=defaultdict(list)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE stops(route,tag,tm)")
        db.execute("CREATE TABLE observations(tag,instant,cohort,received,cp)")
        db.executemany("INSERT INTO stops VALUES(?,?,?)",
                       ((s["route"],s["tracking_code"],s["local_time"]) for s in stops))
        db.executemany("INSERT INTO observations VALUES(?,?,?,?,?)",
                       ((r["tracking_code"],r["local_at"],r["cohort"],r["recorded_at"],r["capture_id"])
                        for r in receipts if r["status"] in ("DELIVERED","NOT_DELIVERED")))
        for route,*row in db.execute("""
             SELECT route,tag,substr(instant,1,10),cohort,received,cp
             FROM observations JOIN stops USING(tag)
             WHERE abs(strftime('%s',instant) - strftime('%s',substr(instant,1,10)||'T'||tm||':00'))<=300
             ORDER BY received"""):
            routes[route].append(row)

    periods=[]
    issues=[]
    for s in stops:
        events=routes[s["route"]]
        key,tag=s["stop_id"],s["tracking_code"]
        def decision(scope,skip=None):
            if not s["local_time"]:
                return "NO_TIME"
            options=set()
            votes=defaultdict(set)
            for other,day,mode,seen,cp in events:
                if seen>at or other==skip or (scope and scope!=mode):
                    continue
                if other==tag:
                    options.add(day)
                else:
                    votes[day].add(other)
            if not options:
                return "NO_MATCH"
            most=max(map(len,votes.values()),default=0)
            if most<2:
                return "LOW_SUPPORT"
            winners=[day for day,v in votes.items() if len(v)==most]
            if len(winners)>1:
                return "TIE"
            return winners[0] if winners[0] in options else "OTHER_DAY"

        previous=proof=None
        for at in sorted({""}|{e[3] for e in events}):
            op,test,both=(decision(scope) for scope in ("operations","test",None))
            critical=[]
            if op[:1].isdigit():
                for other in sorted({e[0] for e in events}-{tag}):
                    if decision("operations",other)!=op:
                        critical.append(other)
            new=(op,test,both,int(op!=both),"|".join(critical))
            if new!=previous:
                if previous:
                    periods[-1][2]=at
                periods.append([key,at,"",*new])
                previous=new
            ids=None
            if op!=both:
                ids="|".join(sorted(e[4] for e in events if e[0]==tag and e[3]<=at))
                assert ids
            if ids!=proof:
                if proof:
                    issues[-1][-1]=at
                if ids:
                    issues.append([key,"STOP","COHORT_DISCREPANCY",ids,at,""])
                proof=ids
    return periods,issues
