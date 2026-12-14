"""SQL reference for the cutoff-visible carrier and identity evidence."""

import sqlite3



REPORT_EVIDENCE_SQL = """
CREATE TEMP VIEW visible_episodes AS
    SELECT * FROM episodes WHERE published_at <= (SELECT cutoff FROM audit_cutoff);
CREATE TEMP VIEW visible_labels AS
    SELECT * FROM bindings WHERE published_at <= (SELECT cutoff FROM audit_cutoff);
CREATE TEMP VIEW confirmed AS
    SELECT episode_id, binding_id FROM manifests
    WHERE episode_id IN (SELECT episode_id FROM visible_episodes)
      AND binding_id IN (SELECT binding_id FROM visible_labels) AND published_at <= (SELECT cutoff FROM audit_cutoff);
CREATE TEMP VIEW eligible AS
    SELECT e.episode_id, b.binding_id
    FROM visible_episodes e JOIN visible_labels b USING (carrier, tracking_code)
    WHERE e.opened_at >= b.valid_from AND (b.valid_to = '' OR e.opened_at < b.valid_to);
CREATE TEMP VIEW free AS
    SELECT * FROM eligible
    WHERE episode_id NOT IN (SELECT episode_id FROM confirmed)
      AND binding_id NOT IN (SELECT binding_id FROM confirmed);
CREATE TEMP TABLE resolved AS
    SELECT * FROM confirmed
    UNION ALL
    SELECT episode_id, binding_id FROM (
        SELECT *, count(*) OVER (PARTITION BY episode_id) AS labels,
                  count(*) OVER (PARTITION BY binding_id) AS episodes FROM free
    )
    WHERE labels = 1 AND episodes = 1;
CREATE TEMP TABLE versions AS
SELECT s.*, e.carrier, e.tracking_code, max(s.published_at, e.published_at) AS starts,
       lead(max(s.published_at, e.published_at)) OVER
       (PARTITION BY scan_id ORDER BY revision) AS ends
FROM scans s JOIN visible_episodes e USING(episode_id)
WHERE s.published_at <= (SELECT cutoff FROM audit_cutoff);
CREATE INDEX versions_lookup ON versions(scan_id, starts, ends);
CREATE TEMP TABLE desk AS
SELECT * FROM declarations WHERE published_at <= (SELECT cutoff FROM audit_cutoff);
CREATE TEMP TABLE milestones AS
SELECT declaration_id, published_at AS at FROM desk
UNION
SELECT d.declaration_id, s.starts FROM desk d JOIN versions s
ON s.scan_id IN (d.original_scan_id, d.corrective_scan_id) AND s.starts >= d.published_at;
CREATE TEMP TABLE checks AS
SELECT d.*, m.at,
       CASE WHEN o.scan_id IS NULL THEN 'MISSING_ORIGINAL'
            WHEN o.carrier <> d.carrier THEN 'EVIDENCE_MISMATCH'
            WHEN d.corrective_scan_id = '' THEN ''
            WHEN f.scan_id IS NULL THEN 'MISSING_REPLACEMENT'
            WHEN f.carrier <> d.carrier OR f.capture_id = '' OR f.capture_id <> o.capture_id
                 OR f.replaces_scan_id <> o.scan_id THEN 'EVIDENCE_MISMATCH'
            ELSE '' END AS issue
FROM milestones m JOIN desk d USING(declaration_id)
LEFT JOIN versions o ON d.original_scan_id=o.scan_id AND o.starts<=m.at AND (o.ends IS NULL OR o.ends>m.at)
LEFT JOIN versions f ON d.corrective_scan_id=f.scan_id AND f.starts<=m.at AND (f.ends IS NULL OR f.ends>m.at);
CREATE TEMP TABLE latest AS SELECT * FROM versions WHERE ends IS NULL;
CREATE TEMP TABLE accepted AS
WITH RECURSIVE links(scan_id) AS (
    SELECT scan_id FROM latest WHERE replaces_scan_id=''
    UNION
    SELECT c.corrective_scan_id FROM links l JOIN checks c ON c.original_scan_id=l.scan_id
    WHERE c.issue='' AND c.corrective_scan_id<>'' AND c.at=(SELECT max(at) FROM checks x
                                                          WHERE x.declaration_id=c.declaration_id)
)
SELECT s.*,b.shipment_id,b.leg_id,b.binding_id
FROM links JOIN latest s USING(scan_id)
JOIN receipts r ON s.capture_id=r.capture_id AND r.tracking_code=s.tracking_code
  AND r.occurred_at=s.occurred_at AND r.status=s.status AND r.recorded_at<=(SELECT cutoff FROM audit_cutoff)
JOIN resolved m ON m.episode_id=s.episode_id JOIN visible_labels b ON b.binding_id=m.binding_id
WHERE s.action='UPSERT' AND b.shipment_id=r.shipment_id AND NOT EXISTS (
  SELECT 1 FROM desk d WHERE d.original_scan_id=s.scan_id AND d.carrier=s.carrier
);
"""

SHIPMENTS = """
WITH states AS (
  SELECT shipment_id,leg_id,last_seq AS seq,lifecycle,lifecycle_at,'SNAPSHOT' AS evidence FROM snapshot WHERE lifecycle_at<=:effective
  UNION SELECT q.shipment_id,q.leg_id,q.seq,q.lifecycle,q.lifecycle_at,q.event_id
  FROM queue q JOIN snapshot s USING(shipment_id)
  WHERE q.received_at<=:cutoff AND q.seq>s.last_seq AND q.lifecycle_at<=:effective AND s.lifecycle_at<=:effective
), ledger AS (
  SELECT *,row_number() OVER(PARTITION BY shipment_id ORDER BY seq DESC) AS pos FROM states
), ranked AS (
  SELECT l.shipment_id,l.leg_id,
    coalesce(a.status,CASE WHEN l.lifecycle='DISPATCHED' THEN 'IN_TRANSIT' ELSE l.lifecycle END) AS status,
    coalesce(a.occurred_at,l.lifecycle_at) AS status_at,
    coalesce(a.scan_id||'@'||a.revision,l.evidence) AS evidence_id,coalesce(a.binding_id,'') AS binding_id,
    row_number() OVER(PARTITION BY l.shipment_id ORDER BY a.occurred_at DESC,a.carrier_event_seq DESC) AS choice
  FROM ledger l LEFT JOIN accepted a ON l.shipment_id=a.shipment_id AND l.leg_id=a.leg_id
    AND l.lifecycle='DISPATCHED' AND a.occurred_at>=l.lifecycle_at AND a.occurred_at<=:effective
  WHERE l.pos=1
), observed AS (
  SELECT shipment_id,status,capture_id,row_number() OVER
     (PARTITION BY shipment_id ORDER BY occurred_at DESC,capture_id DESC) AS rank
  FROM receipts WHERE recorded_at<=:cutoff AND occurred_at<=:effective
)
SELECT r.shipment_id,r.leg_id,r.status,r.status_at,r.evidence_id,r.status<>s.reported_status AS needs_update,r.binding_id,
   coalesce(o.status,'') AS observed_status,coalesce(o.capture_id,'') AS observed_capture
FROM ranked r JOIN snapshot s USING(shipment_id)
LEFT JOIN observed o ON r.shipment_id=o.shipment_id AND o.rank=1 WHERE choice=1 ORDER BY r.shipment_id
"""

CLERK = """
WITH changes AS (
    SELECT *, lag(issue) OVER(PARTITION BY declaration_id ORDER BY at) AS previous FROM checks
), periods AS (
    SELECT *, lead(at,1,'') OVER(PARTITION BY declaration_id ORDER BY at) AS until_at
    FROM changes WHERE issue IS NOT previous
), orphan AS (
    SELECT s.scan_id,s.replaces_scan_id,s.starts,
           min(coalesce(s.ends,'9999'),coalesce(d.published_at,'9999')) AS until_at
    FROM versions s LEFT JOIN desk d ON s.carrier=d.carrier AND s.scan_id=d.corrective_scan_id
      AND s.replaces_scan_id=d.original_scan_id
    WHERE s.replaces_scan_id<>'' AND s.action='UPSERT'
), orphan_changes AS (
    SELECT *, CASE WHEN lag(until_at) OVER (
      PARTITION BY scan_id,replaces_scan_id ORDER BY starts)=starts THEN 0 ELSE 1 END AS changed
    FROM orphan WHERE starts<until_at
), orphan_groups AS (
    SELECT *,sum(changed) OVER (PARTITION BY scan_id,replaces_scan_id ORDER BY starts) AS batch
    FROM orphan_changes
), unresolved AS (
    SELECT e.episode_id,coalesce((SELECT group_concat(binding_id,'|') FROM (
      SELECT binding_id FROM eligible WHERE episode_id=e.episode_id ORDER BY binding_id
    )),'') AS ids
    FROM visible_episodes e WHERE NOT EXISTS (SELECT 1 FROM resolved r WHERE r.episode_id=e.episode_id)
)
SELECT declaration_id AS entity_id,'DECLARATION' AS kind,issue AS reason,
       rtrim(original_scan_id||'|'||corrective_scan_id,'|') AS related_ids,at AS opened_at,until_at AS closed_at
FROM periods WHERE issue<>''
UNION ALL
SELECT scan_id,'SCAN','MISSING_DECLARATION',replaces_scan_id,min(starts),
       CASE WHEN max(until_at)='9999' THEN '' ELSE max(until_at) END
FROM orphan_groups GROUP BY scan_id,replaces_scan_id,batch
UNION ALL
SELECT episode_id,'EPISODE',CASE WHEN ids='' THEN 'NO_BINDING' ELSE 'UNRESOLVED_BINDING' END,ids,'',''
FROM unresolved ORDER BY 1,5
"""


def reference_reports(tables, cutoff, effective, schema=None):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        for name, rows in tables.items():
            sample = rows[0] if rows else schema[name][0]
            keys = list(sample)
            columns = [key + (" INTEGER" if key in {"seq","last_seq","revision","carrier_event_seq"} else " TEXT") for key in keys]
            db.execute(f"CREATE TABLE {name} ({','.join(columns)})")
            marks = ",".join("?" for _ in keys)
            db.executemany(f"INSERT INTO {name} VALUES ({marks})", ([r[k] for k in keys] for r in rows))
        db.execute("CREATE TABLE audit_cutoff(cutoff TEXT)")
        db.execute("INSERT INTO audit_cutoff VALUES (?)",(cutoff,))
        db.executescript(REPORT_EVIDENCE_SQL)
        shipments = [dict(r) for r in db.execute(SHIPMENTS, {"cutoff":cutoff,"effective":effective})]
        queue = [dict(r) for r in db.execute(CLERK)]
        return shipments, queue
