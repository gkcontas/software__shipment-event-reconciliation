Barcelona dispatch needs a restartable RFID reconciliation tool. Check whether field tests skew weekly stop dates.

Deliver /app/output/reconcile.py (self-contained, Python 3.12 standard library only).

python3 -I -B reconcile.py --input DIR --state DIR --output DIR

Inputs (/app/data/) include run.json and nine feeds. Persist the union of rows across processes. State starts empty. Batches may overlap, repeat, arrive unordered or be empty. snapshot.csv and weekly_stops.csv repeat unchanged. Replace three UTF-8 CSVs in --output each run, any row order.

run.json provides rewindable, inclusive UTC cutoffs known_at and effective_at. Use YYYY-MM-DDTHH:MM:SSZ. Knowledge starts at published_at (queue.jsonl received_at, receipts.csv recorded_at). Replay through known_at, grouping simultaneous arrivals. effective_at caps lifecycle_at and occurred_at for shipments and weekly evidence only.

reconciled_shipments.csv
shipment_id,leg_id,status,status_at,evidence_id,needs_update,binding_id,observed_status,observed_capture

Include only snapshot shipments with lifecycle_at<=effective_at. For each, the highest known effective queue seq above last_seq replaces leg_id,lifecycle,lifecycle_at. Observed fields independently report its latest known effective receipt by (occurred_at,capture_id), blanks if absent.

Known carrier_episodes.csv episodes claim known label_bindings.csv bindings matching carrier and tracking_code where valid_from<=opened_at<valid_to (blank end unbounded). Reserve known manifest.csv pairs with both endpoints known. Count every unreserved eligible binding per unconfirmed episode, including contested bindings. Link only if the count is one and no other unconfirmed episode claims that binding.

carrier.csv scans become visible when both scan and episode are known. Episodes supply carrier. Highest visible revision wins, including VOID for identity. Each known carrier_corrections.csv declaration withdraws its carrier's original even when defective. First applicable issue wins.

MISSING_ORIGINAL if absent.
EVIDENCE_MISMATCH for wrong original carrier.
MISSING_REPLACEMENT if named corrective_scan_id absent. Blank means withdrawal only.
EVIDENCE_MISMATCH for replacement carrier mismatch, replaces_scan_id not pointing to original or unequal/blank capture_ids.

Only DISPATCHED accepts unwithdrawn current-leg UPSERTs with occurred_at>=lifecycle_at and a known effective receipt matching shipment_id, capture_id, episode tracking_code, status and occurred_at. Require issue-free declarations along every backlink to root, including withdrawn ancestors. Maximize (occurred_at,carrier_event_seq). Report status,occurred_at,scan_id@revision,binding_id. Otherwise use lifecycle (DISPATCHED becomes IN_TRANSIT),lifecycle_at,event_id or SNAPSHOT, blank binding. needs_update=1 for status differing from reported_status, otherwise 0.

clerk_queue.csv
entity_id,kind,reason,related_ids,opened_at,closed_at

EPISODE rows cover unresolved episode_ids at known_at. Leave both times blank. Without eligible bindings, use reason=NO_BINDING and leave related_ids blank. Otherwise use reason=UNRESOLVED_BINDING and list all eligible binding IDs in related_ids, including reserved ones, sorted lexically.
DECLARATION rows use declaration_id, issue above, original_scan_id then corrective_scan_id if present.
SCAN rows use UPSERT scan_id missing its carrier's declaration naming its exact nonblank backlink pair, MISSING_DECLARATION, replaces_scan_id.
Join IDs with |. Track identical issues and references independently of binding.

stop_audit.csv
stop_id,opened_at,closed_at,operations,test,combined,contaminated

Per stop, replay each cohort separately and together. Match known effective DELIVERED/NOT_DELIVERED receipts by tag within 300 seconds inclusive of local_time (HH:MM:00 versus local_at time). NO_TIME if blank, NO_MATCH without candidates. Rank all matching local route dates by distinct other tags matching their own stops, including dates without this tag. LOW_SUPPORT below two, then TIE for shared lead, OTHER_DAY if winner lacks this stop, otherwise YYYY-MM-DD. contaminated=1 when combined differs from operations, else 0.

Both histories include closed intervals. Open at onset, close only at change or disappearance. Leave ongoing ends blank. Every stop starts with blank opened_at.
