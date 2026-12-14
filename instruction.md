Barcelona dispatch needs a restartable RFID reconciliation tool. Audit undated weekly stops separately so field tests cannot silently distort operational results.

Deliver /app/output/reconcile.py (self-contained Python 3.12 standard library). Each invocation runs python3 -I -B reconcile.py --input DIR --state DIR --output DIR. Example inputs in /app/data/. Persist the union of delivered rows in state across processes. Each input directory contains run.json and the nine feeds. State starts empty. Batches may overlap, repeat, arrive unordered or be empty. snapshot.csv and weekly_stops.csv repeat unchanged. Replace three UTF-8 CSVs in --output per invocation, any row order, headers below.

run.json supplies inclusive UTC known_at and effective_at, both rewindable. Use YYYY-MM-DDTHH:MM:SSZ. Knowledge starts at published_at (queue.jsonl received_at, receipts.csv recorded_at). Apply simultaneous arrivals together. Replay accumulated knowledge chronologically through known_at. effective_at caps only lifecycle_at and occurred_at for shipment results and weekly evidence. Clerk history uses knowledge alone.

reconciled_shipments.csv
shipment_id,leg_id,status,status_at,evidence_id,needs_update,binding_id,observed_status,observed_capture

Per snapshot shipment with lifecycle_at<=effective_at, highest known effective queue seq above last_seq replaces leg_id,lifecycle,lifecycle_at. Observed fields independently report latest known effective receipt for that shipment by (occurred_at,capture_id), blanks if absent.

Known carrier_episodes.csv episodes claim known label_bindings.csv bindings matching carrier and tracking_code where valid_from<=opened_at<valid_to (blank end unbounded). Reserve known manifest.csv pairs with both endpoints known. Otherwise require one free candidate claimed by no other unconfirmed episode.

carrier.csv scans become visible when both scan and episode are known. The episode supplies carrier. Highest known revision wins, including VOID for identity. Each known carrier_corrections.csv declaration withdraws its own carrier's original even when defective. Check in order:

MISSING_ORIGINAL if absent.
EVIDENCE_MISMATCH for wrong original carrier.
MISSING_REPLACEMENT if named corrective_scan_id absent. Blank means withdrawal only.
EVIDENCE_MISMATCH for replacement carrier mismatch, replaces_scan_id not pointing to original or unequal/blank capture_ids.

Only DISPATCHED accepts unwithdrawn current-leg UPSERTs with occurred_at>=lifecycle_at and a known effective receipt matching shipment_id, capture_id, episode tracking_code, status and occurred_at. Require issue-free declarations along every backlink to root, including withdrawn ancestors. Maximize (occurred_at,carrier_event_seq). Report status,occurred_at,scan_id@revision,binding_id. Otherwise use lifecycle (DISPATCHED becomes IN_TRANSIT),lifecycle_at,event_id or SNAPSHOT, blank binding. needs_update=1 for status differing from reported_status, otherwise 0.

clerk_queue.csv
entity_id,kind,reason,related_ids,opened_at,closed_at

EPISODE at known_at: unresolved episode_id, UNRESOLVED_BINDING, lexically sorted eligible binding IDs including reserved (NO_BINDING if none), blank times.
DECLARATION: declaration_id, issue above, original_scan_id then corrective_scan_id if present.
SCAN: UPSERT scan_id missing its carrier's declaration naming its exact nonblank backlink pair, MISSING_DECLARATION, replaces_scan_id.
Join IDs with |. Track identical issues and references independently of binding.

stop_audit.csv
stop_id,opened_at,closed_at,operations,test,combined,contaminated

Per stop, replay each cohort separately and together. Match known effective DELIVERED/NOT_DELIVERED receipts by tag within 300 seconds inclusive of local_time (HH:MM:00 versus local_at time). NO_TIME if blank, NO_MATCH without candidates. Rank every matching local date across the route by distinct other tags matching their own stops, even dates without this tag. LOW_SUPPORT below two, then TIE for shared lead, OTHER_DAY if winner lacks this stop, otherwise YYYY-MM-DD. contaminated=1 when combined differs from operations, else 0.

For both histories, emit maximal unchanged intervals including closed ones. Open at onset, close at change or disappearance. Leave ongoing ends and initial stop starts blank. Include every stop before its first match.
