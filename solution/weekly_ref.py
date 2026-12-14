"""Independently enumerate each stop's evidence timeline from first matching receipt per day."""
from collections import defaultdict
import sqlite3

COLUMNS = "stop_id opened_at closed_at operations test combined contaminated".split()


def audit(stops, receipts, known, effective):
    # The score of a proposed date excludes the stop under review. A date
    # supported by other tags can defeat every date where this tag was seen.
    routes = defaultdict(list)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE stops(route,tag,tm)")
        db.execute("CREATE TABLE observations(tag,instant,cohort,received)")
        db.executemany("INSERT INTO stops VALUES(?,?,?)",
                       ((s["route"],s["tracking_code"],s["local_time"]) for s in stops))
        db.executemany("INSERT INTO observations VALUES(?,?,?,?)",
                       ((r["tracking_code"],r["local_at"],r["cohort"],r["recorded_at"]) for r in receipts
                        if r["status"] in ("DELIVERED","NOT_DELIVERED") and
                        r["occurred_at"]<=effective and r["recorded_at"]<=known))
        for route,tag,date,mode,first in db.execute("""
             SELECT route,tag,substr(instant,1,10),cohort,min(received)
             FROM observations JOIN stops USING(tag)
             WHERE abs(strftime('%s',instant) - strftime('%s',substr(instant,1,10)||'T'||tm||':00'))<=300
             GROUP BY 1,2,3,4"""):
            routes[route].append((tag,date,mode,first))

    result = []
    for stop in stops:
        events=routes[stop["route"]]
        def decision(at,scope):
            if not stop["local_time"]:
                return "NO_TIME"
            options = set()
            votes = defaultdict(set)
            for tag,day,cohort,onset in events:
                if onset>at or (scope and scope!=cohort):
                    continue
                if tag==stop["tracking_code"]:
                    options.add(day)
                else:
                    votes[day].add(tag)
            if not options:
                return "NO_MATCH"
            most=max(map(len,votes.values()),default=0)
            if most<2:
                return "LOW_SUPPORT"
            winners=[day for day,v in votes.items() if len(v)==most]
            if len(winners)>1:
                return "TIE"
            day=winners[0]
            return day if day in options else "OTHER_DAY"

        previous=None
        for at in sorted({""}|{e[-1] for e in events}):
            new=tuple(decision(at,c) for c in ("operations","test",None))
            if new==previous:
                continue
            if previous:
                result[-1]["closed_at"]=at
            result.append(dict(zip(COLUMNS,(stop["stop_id"],at,"",*new,int(new[0]!=new[2])),strict=True)))
            previous=new
    return result
