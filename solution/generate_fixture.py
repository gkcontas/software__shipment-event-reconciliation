"""Export only observed records. Batch plans change visibility, never event values."""
from pathlib import Path
from zoneinfo import ZoneInfo
from datetime import datetime
import csv, json, hashlib, random
from collections import Counter
import build_cases

HERE=Path(__file__).resolve().parent
DATA=HERE.parent/"environment/data"

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read(name):
    with (HERE/name).open(newline="") as stream:
        return list(csv.DictReader(stream))

def export(name,rows):
    with (DATA/name).open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

if __name__=="__main__":
    DATA.mkdir(parents=True,exist_ok=True)
    records=read("urbane_events.csv")
    stops=[dict(stop_id=r["sheet"]+"-"+r["row"],route=r["sheet"]+"-"+r["group"].replace(" ",""),
                tracking_code=r["tag"],local_time=r["local_time"]) for r in read("urbane_stops.csv")]
    assert len(records)==len({r["capture_id"] for r in records})==1419
    assert len(stops)==len({(s["route"],s["tracking_code"]) for s in stops})==280
    madrid=ZoneInfo("Europe/Madrid")
    for row in records:
        row["local_at"]=datetime.fromisoformat(row["occurred_at"]).astimezone(madrid).replace(tzinfo=None).isoformat()
    random.Random(13098).shuffle(records)
    export("receipts.csv",records)
    export("weekly_stops.csv",stops)
    cut="2025-04-14T10:58:00Z"
    public=dict(known_at=cut,effective_at=cut)
    (DATA/"run.json").write_text(json.dumps(public)+"\n")
    provenance=dict(source="https://doi.org/10.5281/zenodo.18417198",license="CC BY 4.0",
        attribution="Eduard J. Alvarez-Palau, Universitat Oberta de Catalunya, URBANE Barcelona Living Lab",
        workbook_md5={"URBANE_BCL_LL_Data_(Raw).xlsx":"f0d39397429c5ba532727904fadac5c9",
                      "URBANE_BCL_LL_Data.xlsx":"30c498808666e581104aeb437379f419"},
        extracts_sha256={n:digest(HERE/n) for n in ("urbane_events.csv","urbane_stops.csv")},
        exports_sha256={n:digest(DATA/n) for n in ("receipts.csv","weekly_stops.csv","run.json")},
        cohorts=Counter(r["cohort"] for r in records),stops=len(stops),order_shuffle_seed=13098,
        changes="Minimized, aliased, normalized UTC and Europe/Madrid. recorded_at uses ObjectId seconds as a proxy.")
    (DATA/"provenance.json").write_text(json.dumps(provenance,sort_keys=True,indent=2)+"\n")
    build_cases.generate(records,stops,public)
