Bring shipment statuses up to date as of the "cutoff" in "run.json". Inputs are in "/app/data/". Outputs are UTF-8 CSVs in "/app/output/" with the exact headers below. Ignore any row with published_at after the cutoff (not visible).

For each "snapshot.csv" shipment, among its events in "queue.jsonl" with received_at up to the cutoff and seq above its last_seq, the highest seq replaces leg_id, lifecycle and lifecycle_at. Otherwise nothing changes.

An episode (carrier_episodes.csv) can use a binding (label_bindings.csv) with the same carrier and tracking_code when its opened_at is at or after valid_from and, if valid_to is set, before valid_to.

manifest.csv pairs are confirmed: fixed, bindings taken.

Two episodes can also cancel each other out (a reversal pair) and need no binding. reversal_candidates.csv lists possible ones. A row counts only if both episodes are visible and neither is in a manifest pair.

An assignment pairs up the rest: episodes with bindings they can use, and reversal pairs from counting rows. Nothing can be in two pairs. A binding pair is facility-consistent when the episode's opened_facility equals the origin_facility of the binding's shipment in snapshot.csv.

An assignment is optimal when it leaves the fewest episodes unpaired and, among those, has the most facility-consistent pairs. A pair is certain when every optimal assignment has it.

Mind the size: groups can reach thousands of episodes.

A scan in carrier.csv gets shipment_id and leg_id from its episode's binding, only when that pair is confirmed or certain. Per scan_id keep the highest revision; if it is VOID, drop the scan.

Only "DISPATCHED" shipments use scans. Among UPSERT scans for the shipment's leg_id with occurred_at at or after lifecycle_at, pick the latest occurred_at, then the highest carrier_event_seq.

"reconciled_shipments.csv", one line per snapshot shipment:

"shipment_id,leg_id,status,status_at,evidence_id,needs_update,binding_id"

With a scan: its status, occurred_at, scan_id@revision and binding_id. Without: status and status_at from lifecycle and lifecycle_at (DISPATCHED becomes IN_TRANSIT), evidence_id is the chosen queue event_id or SNAPSHOT, binding_id empty. needs_update is 1 when status differs from reported_status, else 0.

"unmatched_episodes.csv", one line per visible episode without a confirmed or certain binding pair:

"episode_id,reason,eligible_binding_ids,possible_binding_ids,possible_reversal_ids,can_be_unmatched"

eligible_binding_ids: bindings it can use, including ones the manifest took.

possible_binding_ids, possible_reversal_ids: bindings and episodes it is paired with in some optimal assignment.

can_be_unmatched: 1 if some optimal assignment leaves it unpaired, else 0.

reason: "NO_CANDIDATE" with no eligible bindings and no counting rows; otherwise "BLOCKED" if no optimal assignment pairs it, "REVERSED" if every one puts it in a reversal pair, else "AMBIGUOUS".

Sort ID lists as text, join with "|", leave empty lists blank.

"proposed_assignment.csv", one line per visible episode:

"episode_id,partner_id"

Manifest episodes keep their manifest binding. The rest show one optimal assignment, built in ascending episode_id. An episode already paired by an earlier step keeps that partner. Otherwise it takes its first option that some optimal assignment allows together with every earlier choice. Options are the bindings and episodes it can pair with, sorted by ID as text, then staying unpaired.

partner_id is the partner's ID, or blank.