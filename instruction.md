It is necessary to reconcile the shipment status with the data limit present in "run.json" and identify the updates. The input files are in "/app/data/".

You can start with "snapshot.csv", which is the shipment file.

Among the events in "queue.jsonl" for "shipment_id" with "received_at" up to the "cutoff" (inclusive), select the highest "seq" value above "last_seq". The selected event replaces "leg_id", "lifecycle", and "lifecycle_at". Otherwise, maintain the shipment state.

## Carrier Associations

In carrier_episodes.csv, label_bindings.csv, and manifest.csv, use rows with published_at at or before the cutoff. An episode can use a binding with the same carrier and tracking_code. Its opened_at must be at or after valid_from and, when valid_to is set, before valid_to. Keep manifest pairs fixed and reserve their bindings. Match as many remaining episodes as possible, using each episode and binding at most once. A pair is certain if it appears in every maximum matching.

## Shipment Report

Join scans in carrier.csv by episode_id to confirmed or certain bindings to obtain shipment_id and leg_id. Keep scans with published_at at or before the cutoff, then keep the highest revision per scan_id. If that revision is VOID, discard the scan.

Only shipments with reconciled lifecycle "DISPATCHED" can use carrier scans. Consider UPSERT scans for the reconciled "leg_id" with occurred_at at or after "lifecycle_at". Choose the latest "occurred_at". Break ties by the highest "carrier_event_seq".

Generate a UTF-8 CSV file in "/app/output/reconciled_shipments.csv", one line per snapshot shipment, with this exact title:

"shipment_id,leg_id,status,status_at,evidence_id,needs_update,binding_id"

With a qualifying scan, use its status, set status_at to its occurred_at, set evidence_id to scan_id@revision, and include its binding_id. Otherwise, derive status and status_at from the reconciled lifecycle and lifecycle_at, mapping DISPATCHED to IN_TRANSIT. Use the selected queue event_id as evidence, or SNAPSHOT if no queue event was selected. Leave binding_id empty in this case. Set needs_update to 1 if the final status differs from the snapshot's reported_status, or 0 otherwise.

## Exception Report

Generate a UTF-8 CSV to "/app/output/unmatched_episodes.csv", one line per cutoff-visible episode without a confirmed or certain binding, with this exact header.

"episode_id,reason,eligible_binding_ids,possible_binding_ids,can_be_unmatched"

"eligible_binding_ids" lists eligible IDs before manifest reservations. 
"possible_binding_ids" lists IDs paired with the episode in at least one maximum matching. Sort both ID lists lexicographically, join IDs with pipe "|", and leave empty lists blank.

Set "can_be_unmatched" to 1 if at least one maximum matching leaves the episode unmatched, or 0 otherwise.

Set reason to "NO_CANDIDATE" if there are no eligible bindings, "BLOCKED" if eligible bindings exist but no binding is possible in a maximum matching, or "AMBIGUOUS" otherwise.