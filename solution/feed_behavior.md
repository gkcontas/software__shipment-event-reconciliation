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

## Weekly source

[Weekly workbook](https://zenodo.org/records/18417198/files/URBANE_BCL_LL_Data.xlsx),
MD5 30c498808666e581104aeb437379f419, same DOI and license. Run
`python3 -B solution/extract_stops.py raw.xlsx weekly.xlsx` after extracting
the raw source. It verifies both hashes, checks each raw event against the
minimized extract and projects only stop rows with a tag from sheets 1–4.
Column A supplies the DAY headings and tags. Column F gives the time of
day. Unknown tags use a separate alias space. No contact information is
retained. The two minimized CSVs are sufficient for offline regeneration.

## Receipt audit and limitations

Run `python3 -B solution/generate_fixture.py` at the task root to regenerate the
public data and all 78 keys. The two extracts above are the only event and
stop inputs. Row order is shuffled with seed 13098. The public cut is fixed.
Each receipt keeps its source shipment, tag and cohort. The local clock is
the UTC occurrence converted to Europe/Madrid, including the DST transition.
All verdicts use recorded events or the absence of such events within the
requested query. The chronology uses ObjectId seconds as a recording proxy.
A hold measures a gap in the visible data. It cannot establish how long a
clerk actually waited or whether a physical tag was improperly reassigned.

The clerk evidence can be traced to the following records.

* SHIPMENT lists visible captures in occurrence order. Missing stages include
  gaps caused by partial batches. An unsuccessful outcome is a recorded status.
* REUSE lists all earlier intake captures in that cohort for the same tag
  still lacking a preceding outcome at the new intake, followed by its capture.
  No label expiration, manifest or carrier publication is inferred.
* STOP lists matching terminal captures for the weekly stop whenever pooling
  field tests changes its operations result. Weekly votes are restricted to
  the same route. A five-minute tolerance and two supporting tags define a
  local screening policy. Dates and critical tags are inferences. A critical
  tag is identified by omitting its votes from every local date on that route.

The 20 recorded-data replays vary batch membership, order, duplication and
cutoffs. Six additional verifier-only cases each start with empty state and
three recorded outcomes from one route. Two stops retain their original
times. A private copy of the third stop has its scheduled minute adjusted
to put the outcome 299, 300 or 301 seconds before or after it. All receipt
timestamps remain unchanged. These six schedules are controlled tests of
the inclusive window and do not describe field observations.

The verifier uses SQLite as-of joins and independent stop timelines to check
the three reports on all 26 invocations. The Oracle updates affected tag chains and
route totals in recording order. The operational and field-test cohorts are
both from the source. No simulated dispatch, correction, label or fault feed
contributes to any report. The workbook supplies no carrier correction history.

The exported package can be checked offline against a fresh analyst view
with `python3 -B solution/package_verified.py /path/to/staging --session SESSION_ID`
after RV validation. The staging archive retains private authoring records
until the separate evidence export. Only the filtered task is for task upload.
