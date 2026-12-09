Update shipment statuses as of the "cutoff" in "run.json". Inputs are in "/app/data/" (generated data). Outputs are UTF-8 CSVs in "/app/output/" with the headers below. Ignore any row with published_at after the cutoff (not visible).

For each "snapshot.csv" shipment, among its events in "queue.jsonl" with received_at up to the cutoff and seq above its last_seq, the highest seq replaces leg_id, lifecycle and lifecycle_at.

An episode (carrier_episodes.csv) can use a binding (label_bindings.csv) with the same carrier and tracking_code when its opened_at is at or after valid_from and, if valid_to is set, before valid_to.

manifest.csv pairs are confirmed: fixed, bindings taken.

Carriers file a void notice (void_notices.csv: episode_a, episode_b) when two episodes look like a mistaken entry and its correction. Such a reversal pair needs no binding; notices can overlap. A notice counts only if both episodes are visible and neither is in a manifest pair.

An assignment pairs up the rest: episodes with usable bindings, and reversal pairs from counting notices. Nothing can be in two pairs. A binding pair is facility-consistent when the episode's opened_facility equals the origin_facility of the binding's shipment in snapshot.csv.

An assignment is optimal when it leaves the fewest episodes unpaired, then has the most facility-consistent pairs, then the most binding pairs whose valid_from is on the earliest date, then on the next date, and so on. A pair is certain when every optimal assignment has it.

A scan in carrier.csv gets shipment_id and leg_id from its episode's binding, only when that pair is confirmed or certain. Per scan_id keep the highest revision; if VOID, drop the scan.

Only "DISPATCHED" shipments use scans. Among UPSERT scans for its leg_id with occurred_at at or after lifecycle_at, pick the latest occurred_at, then the highest carrier_event_seq.

"reconciled_shipments.csv", one line per snapshot shipment:

"shipment_id,leg_id,status,status_at,evidence_id,needs_update,binding_id"

With a scan: its status, occurred_at, scan_id@revision and binding_id. Without: status and status_at from lifecycle and lifecycle_at (DISPATCHED becomes IN_TRANSIT), evidence_id is the chosen queue event_id or SNAPSHOT, binding_id empty. needs_update is 1 when status differs from reported_status, else 0.

"unmatched_episodes.csv" is the clerks' review queue, one line per visible episode without a confirmed or certain binding pair:

"episode_id,reason,eligible_binding_ids,possible_binding_ids,possible_reversal_ids,can_be_unmatched"

eligible_binding_ids: bindings it can use, including ones the manifest took.

possible_binding_ids, possible_reversal_ids: bindings and episodes it is paired with in some optimal assignment.

can_be_unmatched: 1 if some optimal assignment leaves it unpaired, else 0.

reason: "NO_CANDIDATE" with no eligible bindings and no counting notices; otherwise "BLOCKED" if no optimal assignment pairs it, "REVERSED" if every one puts it in a reversal pair, else "AMBIGUOUS".

ID lists: sorted as text, joined with "|".

"proposed_assignment.csv" is dispatch's provisional allocation, one line per visible episode:

"episode_id,partner_id"

Manifest episodes keep their binding. The rest show one optimal assignment, built oldest opened_at first (ties by episode_id). An episode already paired earlier keeps that partner. Otherwise it takes its first option that some optimal assignment allows given every earlier choice. Options in order: facility-consistent bindings, other bindings, reversal partners, staying unpaired; ties by ID.

partner_id is the partner's ID, or blank.