# Provenance and reproduction

[URBANE Barchelona Living Lab: Last-Mile Delivery Operational and Telemetry Data,
v1](https://doi.org/10.5281/zenodo.18417198) by Eduard J. Alvarez-Palau,
Universitat Oberta de Catalunya, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The source is the public [raw workbook](https://zenodo.org/records/18417198/files/URBANE_BCL_LL_Data_%28Raw%29.xlsx).
Zenodo MD5 is f0d39397429c5ba532727904fadac5c9.

## Observation lineage

Run `python3 -B solution/feed_reconstruction.py /path/to/raw.xlsx` to verify
the source checksum and reproduce `solution/urbane_events.csv`. The workbook
is external. The package includes the minimized extract for offline replay.
The extractor reads worksheet 1 after its title and heading. Of 1,421 rows,
one TEST marker and one robot order receipt fall outside the DeliveryApp
parcel history. All 1,419 warehouse, loading and outcome records are retained,
including 360 operations and 1,059 field-test observations. The raw shipment,
event and document keys become stable order, tag and capture aliases by
first occurrence. Only event type, cohort and times are retained alongside
these keys. Original geographic, recipient and free-text fields are omitted.

There are 677 intakes, 496 loads, 239 deliveries and seven unsuccessful
deliveries. The 86 tags form 317 distinct tag-days. Of these, 156 cover
multiple shipment IDs. Time ordering and within-shipment relationships come
from the workbook. UTC interpretation and the use of the
[ObjectId creation timestamp](https://www.mongodb.com/docs/manual/reference/bson-types/#objectid)
as an arrival proxy are replay conventions. The source lacks collector commit
timestamps. The alias map and external workbook are unnecessary for grading.

## Reconstructed exception workflow

Run `python3 -B solution/generate_fixture.py` in the task root. The only
random operation shuffles presentation order. No carrier correction rates
or scanner offsets are sampled.

1. Each warehouse intake creates an episode, staging state and label. A
   load publishes dispatch and a repeated receipt for reused tags. At reuse,
   previously loaded labels end at the next intake. Otherwise the end waits
   for the next intake's record timestamp. Loads following an unconfirmed
   prior assignment supply manifest evidence. The dashboard cache reflects
   the latest visible first-pass observation before desk repairs.
2. Reproduce a stale index by looking up post-intake observations against
   the first assignment for their tag and UTC day. Compare to the original
   shipment ID. This gives 355 misrouted observations in this reconstruction,
   including 120 from the operations cohort. The count measures this adapter
   on the published history. It is not a measured URBANE error rate.
3. Try the first intake in the same hour, then use the source shipment.
   Ten cases need a second reissue. Each change keeps the same capture,
   names its immediate predecessor and receives a fresh scan ID. See
   [GS1 EPCIS/CBV section 5.9](https://ref.gs1.org/guidelines/epcis-cbv/2.0.0/)
   and [Walmart's declaration examples](https://developer.walmart.com/suppliers/docs/error-declaration).
   The replay adds desk and scanner outboxes with separate flush schedules.
   Reviews start 15 seconds after receipt and subsequent reviews follow
   at three-minute intervals. The desk drains every two minutes and the
   scan adapter publishes 15 seconds after its next minute boundary.
4. The named PROBES in correction_replay.py introduce isolated adapter
   failures on field-test captures. They cover wrong ownership, a misrouted
   replacement, missing messages, inconsistent capture or backlink, a broken
   ancestor, revision repair, VOID, withdrawal, stale leg and expiry. A
   missing message may arrive beyond cutoff. Two supplemental load duplicates
   have later sequence numbers. One is withdrawn and the other becomes VOID.
   The corresponding queries check both sides of each transition. These are supplemental tests,
   not incidents attributed to the data provider.
5. The SQLite reference evaluates revision lifetimes, issue changes and
   recursively supported evidence. The independent Oracle processes arrival
   batches and follows each replacement backward. The verifier compares
   shipment rows by shipment ID and clerk intervals by entity and opening
   time, allowing any CSV row order. A blank opening time identifies a
   cutoff-only label issue.

Use `python3 -B solution/package_verified.py /output/outside/task` to
capture RV evidence, rebuild the exported data and keys using the archive,
and compare the input files with a fresh analyst container.

## Weekly source and persistent replay

[Weekly workbook](https://zenodo.org/records/18417198/files/URBANE_BCL_LL_Data.xlsx),
MD5 30c498808666e581104aeb437379f419, same DOI and license. Run
`python3 -B solution/extract_stops.py raw.xlsx weekly.xlsx` after extracting
the raw source. It verifies both hashes, checks each raw event against the
minimized extract and projects only stop rows with a tag from sheets 1–4.
Column A supplies the DAY headings and tags. Column F gives the time of
day. Unknown tags use a separate alias space. No contact information is
retained. The two minimized CSVs are sufficient for offline regeneration.

Each shipment preserves the latest actual receipt alongside the modeled
status. The separate stop audit uses only weekly records and terminal
receipts. At the public cut, 280 stops across 16 groups yield 60 supported
dates for operations, 60 for tests and 117 when combined. Six previously
supported combined dates are withdrawn. These are results under the stated
audit thresholds, not ground truth for delivery dates. They are computed
from real observations without inserting fault rows into either workbook.

The shipment reference uses SQLite windows and recursive correction links.
The weekly reference derives earliest support times in SQL and enumerates
each stop's observations independently. The Oracle persists a journal,
replays incidents, and updates whole route groups on new evidence.
The verifier supplies separate input and output directories for each call.
It checks fresh states, partial and repeated batches, revised ancestors,
backdated queries, late messages and isolated receipt histories. Its keys
are private. Every row is checked by shipment or by entity/stop and onset.
The clipped event horizon applies to observations and shipment lifecycle
times. Desk issues are reconstructed solely from publication history.
