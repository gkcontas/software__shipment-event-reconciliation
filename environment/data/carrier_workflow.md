# Barcelona RFID reconciliation

## Source and scope

Adapted from Eduard J. Alvarez-Palau, Universitat Oberta de Catalunya,
[URBANE Barchelona Living Lab: Last-Mile Delivery Operational and Telemetry Data,
version 1](https://doi.org/10.5281/zenodo.18417198), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The replay covers 28 February through 14 April 2025. The 360 operational
observations and 1,059 field-test observations are separate cohorts.
The desk covers both. This is an incident reconstruction using published
events. The authors of the source dataset did not report these incidents.

The raw export's shipment ID identifies an order. A tag can appear on
several orders in one day. Each retained DeliveryApp document becomes one
receipt, with a replacement identifier for the document and a stable alias
for the tag. We omit locations, delivery details, signatures and names.
We map the four observations to WAREHOUSE, LOADED, DELIVERED and
NOT_DELIVERED. The replay reads source wall times as UTC and uses the
[ObjectId creation second](https://www.mongodb.com/docs/manual/reference/bson-types/#objectid)
as a proxy for arrival in the receipt archive. The measured gap under this
convention is 1 to 91 seconds. The original database commit time is unknown.

## Incident

The simulated legacy adapter indexed the first warehouse assignment for
each RFID tag each day. It kept using that assignment for later loads and
delivery outcomes. An hourly rebuild could still point at a prior shipment.
The reconstructed exception desk compares the index against the shipment
reference in the source archive. Each change of target is published as an
error declaration and a separate corrective observation. A second repair
may supersede the first. A small set of adapter faults on field-test records
exercises incomplete messages, inconsistent evidence and revisions.

## Evidence available to operations

- The receipt archive retains the original time, status and tag. Its public
  copy omits the source shipment ID. The desk's two publication streams
  carry the linkage evidence that the dashboard actually received.
- BCN and BCN-TEST are replay namespaces for the two cohorts. A confirmed
  compartment load can resolve overlapping label claims by manifest.
  Unresolved claims stay with the clerk. An empty label end is open.
- The dashboard's cached status comes from the legacy adapter. The snapshot
  stores the intake state and the queue carries dispatch by leg. These
  are separate projections of the same history.
- A declaration keeps the original reference. An incorrect_data declaration
  can point to a new observation. A did_not_occur withdrawal needs none.
  The correction pattern follows the [GS1 EPCIS/CBV Implementation Guideline,
  section 5.9](https://ref.gs1.org/guidelines/epcis-cbv/2.0.0/) and
  [Walmart's published EPCIS examples](https://developer.walmart.com/suppliers/docs/error-declaration).
- The export flattens each declaration into a desk row. The backlinks,
  capture checks, transport revisions and hold rules are adapter policy for
  this replay. A scan revision updates its exported representation. A
  corrective event has its own scan ID. Neither feed erases earlier evidence.
  A VOID blocks a status update while keeping identity information.
- Clerks use open periods to find unresolved work and closed periods to
  audit how long a feed was incomplete. A change of reason starts a new
  period. The dashboard may use only a fully linked correction chain.

## Weekly stop reconciliation

The separate weekly workbook is published with the same dataset. We retain
a row reference, a group keyed by sheet and DAY, an aliased tag and a local
minute. One stop has no minute. These groups give no reliable calendar date
for this audit. The order of rows or sheets does not establish one.

For this audit local_at is the receipt occurrence converted to Europe/Madrid.
Compare seconds within the local day, with no wrap at midnight. We accept
five minutes on either side of the listed minute. A tag cannot corroborate
itself. The desk needs at least two independent tags on a unique leading
date, and the stop itself must match that date. This is an audit convention.
The publication does not certify the dates we infer or these thresholds.

Run this comparison for operational receipts alone, field-test receipts
alone and all receipts. A change in the combined decision relative to
operations flags sensitivity to field tests. The flag does not imply a
confirmed error. Revisions to carrier records cannot change source receipts.
The exercise column labels supplemental scanner and declaration faults.
The remaining carrier records are also reconstructed. See provenance.json
for the exercise capture IDs, including the label and leg probes.
