"""Build keys by reconstructing a complete as-of snapshot per tag and receipt time."""
import sqlite3
from itertools import groupby

SHIP="shipment_id cohort tracking_code status status_at evidence_id warehouse_id load_id previous_shipment_id next_shipment_id".split()
CLERK="entity_id kind reason related_ids opened_at closed_at".split()

# No mutable frontier. Each as-of time sees all earlier receipts for that tag.
SNAPSHOTS="""
WITH ticks AS (
 SELECT DISTINCT cohort,tag,seen AS t FROM events
), versions AS (
 SELECT t,cohort,tag,ship,
   max(stamp) AS last_stamp,
   max(stamp) FILTER(WHERE status='WAREHOUSE') AS intake,
   max(cp) FILTER(WHERE status='LOADED') AS load,
   max(stamp) FILTER(WHERE status IN ('DELIVERED','NOT_DELIVERED')) AS outcome
 FROM ticks JOIN events USING(cohort,tag) WHERE seen<=t
 GROUP BY cohort,tag,t,ship
), neighbors AS (
 SELECT *,lag(ship) OVER chain AS prev,lead(ship) OVER chain AS nxt
 FROM versions
 WINDOW chain AS (PARTITION BY cohort,tag,t,intake IS NULL ORDER BY intake)
)
SELECT v.*,e.status,e.ts,e.cp,
 (SELECT group_concat(cp,'|') FROM
   (SELECT cp FROM events z WHERE z.ship=v.ship AND z.seen<=v.t ORDER BY stamp)) AS evidence
FROM neighbors v JOIN events e ON e.stamp=v.last_stamp
ORDER BY v.cohort,v.tag,v.t,v.intake,v.ship
"""

def build(receipts):
    with sqlite3.connect(":memory:") as db:
        db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE events(cohort,tag,ship,status,cp,ts,seen,stamp PRIMARY KEY)")
        db.execute("CREATE INDEX by_ship ON events(ship,seen)")
        db.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
            ((r["cohort"],r["tracking_code"],r["shipment_id"],r["status"],r["capture_id"],
              r["occurred_at"],r["recorded_at"],r["occurred_at"]+r["capture_id"]) for r in receipts))
        latest={}
        issues=[]
        active={}
        for (_,_,at),snapshot in groupby(db.execute(SNAPSHOTS),lambda x:(x['cohort'],x['tag'],x['t'])):
            rows=list(snapshot)
            for r in rows:
                sid=r["ship"]
                w=r["intake"]
                latest[sid]=(sid,r["cohort"],r["tag"],r["status"],r["ts"],r["cp"],
                             w[20:] if w else "",r["load"] or "",(r["prev"] or "") if w else "",
                             (r["nxt"] or "") if w else "")
                reason=None
                if not w:
                    reason="MISSING_WAREHOUSE"
                elif not r["load"]:
                    reason="MISSING_LOAD"
                elif not r["outcome"]:
                    reason="MISSING_OUTCOME"
                elif r["status"]=="NOT_DELIVERED":
                    reason="DELIVERY_FAILED"
                prior=[p["intake"][20:] for p in rows if w and p["intake"] and p["intake"]<w
                       and (not p["outcome"] or p["outcome"]>=w)]
                overlap="|".join(prior+[w[20:]]) if prior else ""
                for kind,why,ids in (("SHIPMENT",reason,r["evidence"]),
                                     ("REUSE","OPEN_PREDECESSORS" if prior else None,overlap)):
                    key=sid,kind
                    if key in active and tuple(active[key][2:4])!=(why,ids):
                        active.pop(key)[5]=at
                    if why and key not in active:
                        active[key]=[sid,kind,why,ids,at,""]
                        issues.append(active[key])
        return sorted(latest.values()),issues
