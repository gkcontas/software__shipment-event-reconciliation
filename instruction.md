Barcelona dispatch needs a restartable RFID audit. Flag incomplete histories, overlapping tag use and weekly dates affected by field tests. Show which dates would change if one supporting tag were missing.

Deliver /app/output/reconcile.py using Python 3.12 standard library only.

python3 -I -B reconcile.py --input DIR --state DIR --output DIR

Sample input is in /app/data/. Persist the union of receipts.csv by capture_id across processes. State starts empty. Batches may repeat, overlap, arrive unordered or be empty. weekly_stops.csv repeats unchanged. Each tag occurs at most once per route. Retain even currently invisible rows. Replace three UTF-8 CSVs in --output each run, any row order.

run.json gives rewindable inclusive UTC cutoffs. Restrict occurred_at to effective_at throughout, then replay recorded_at through known_at in simultaneous batches. Use UTC YYYY-MM-DDTHH:MM:SSZ for report timestamps. Use blank for absent values. Join lists with |.

reconciled_shipments.csv
shipment_id,cohort,tracking_code,status,status_at,evidence_id,warehouse_id,load_id,previous_shipment_id,next_shipment_id

One row per visible shipment. Each has one cohort and tag (tracking_code), at most one WAREHOUSE intake, LOADED receipt and outcome (DELIVERED or NOT_DELIVERED). Order receipts by (occurred_at,capture_id). Report latest status, its occurred_at as status_at and capture_id as evidence_id. Use intake and loading capture IDs for warehouse_id and load_id. Neighbors are adjacent intakes within cohort and tag. Leave both blank without intake.

stop_audit.csv
stop_id,opened_at,closed_at,operations,test,combined,contaminated,critical_tags

For each stop evaluate operations, test and their union separately. Match outcomes by tag within 300 seconds inclusive of local_time (HH:MM:00 versus local_at time). NO_TIME if blank, NO_MATCH without matching outcomes for this stop. Within this stop's route and evaluated cohort selection only, rank every matching local_at date, including dates without this tag, by distinct other tags matching their own stops. LOW_SUPPORT below two, then TIE for shared lead, OTHER_DAY if winner lacks this stop, otherwise YYYY-MM-DD.

contaminated=1 when combined differs from operations, else 0. For dated operations results list lexically sorted other tags whose individual exclusion across all dates changes that result in critical_tags, otherwise blank. Exclude the tag's votes only within that route.

clerk_queue.csv
entity_id,kind,reason,related_ids,opened_at,closed_at

Track these kinds independently.

SHIPMENT per shipment_id. First applicable reason is MISSING_WAREHOUSE without intake, MISSING_LOAD without loading, MISSING_OUTCOME without outcome, DELIVERY_FAILED for NOT_DELIVERED. Otherwise omit. List all its visible capture IDs in receipt order.

REUSE per shipment_id with intake. Flag OPEN_PREDECESSORS if any earlier intakes within cohort and tag lack an outcome strictly preceding this intake in receipt order. List those earlier intake capture IDs in order followed by this intake's.

STOP per contaminated stop_id. Use COHORT_DISCREPANCY and all matching capture IDs for this stop across both cohorts, sorted lexically.

For clerk_queue.csv use the stated kind and corresponding ID as entity_id, with the listed captures in related_ids. Track one active interval per (entity_id,kind) at a time. Report both histories as of each query, including closed intervals. Open at onset, close on disappearance or any field change and reopen if applicable. Use recorded_at for boundaries. Leave ongoing ends blank. Every stop audit, even without receipts, starts with blank opened_at.
