import csv
import stat
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


SHIPMENT_COLUMNS = ("shipment_id", "leg_id", "status", "status_at", "evidence_id", "needs_update", "binding_id", "observed_status", "observed_capture")
STOP_COLUMNS = ("stop_id","opened_at","closed_at","operations","test","combined","contaminated")
CLERK_COLUMNS = ("entity_id", "kind", "reason", "related_ids", "opened_at", "closed_at")
TESTS = Path(__file__).parent
OUTPUT = Path("/app/output")


def read_report(path, columns, known_ids=None):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular CSV file")
    with os.fdopen(os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),
                   encoding="utf-8-sig",newline="") as report:
        rows = csv.reader(report, strict=True)
        if tuple(next(rows, [])) != columns:
            raise ValueError("The CSV header differs from the requested columns")
        parsed = {}
        for row in rows:
            if not row:
                continue
            if len(row) != len(columns):
                raise ValueError("A CSV row has the wrong number of columns")
            row_id = (row[0], row[4]) if columns == CLERK_COLUMNS else (row[0], row[1]) if columns == STOP_COLUMNS else row[0]
            if known_ids is not None and row_id not in known_ids:
                raise ValueError("Unexpected row ID")
            if row_id in parsed:
                raise ValueError("Duplicate row ID")
            parsed[row_id] = row[1:]
        return parsed


def compare_reports(submitted_name, expected_name, columns):
    expected = read_report(TESTS / expected_name, columns)
    actual = read_report(OUTPUT / submitted_name, columns, known_ids=expected.keys())
    if actual.keys() != expected.keys():
        raise AssertionError("Missing or unexpected row IDs")
    mismatches = sum(actual[row_id] != fields for row_id, fields in expected.items())
    if mismatches:
        raise AssertionError(f"{submitted_name} differs on {mismatches} row(s)")


def materialize(base, payload, case):
    base.mkdir(mode=0o755)
    (base/"run.json").write_text(json.dumps(case["query"]))
    for key,name in payload["files"].items():
        rows=payload["tables"][key]
        indices=case["rows"].get(key,range(len(rows)))
        with (base/name).open("w",encoding="utf-8",newline="") as stream:
            if name.endswith("jsonl"):
                for index in indices:
                    stream.write(json.dumps(rows[index])+"\n")
            else:
                writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows[i] for i in indices)
    for path in base.iterdir():
        path.chmod(0o444)
    base.chmod(0o755)


def execute(program,batch,state,out):
    # The child has no read access to keys or write access to verifier logs.
    sandbox={"user":65534,"group":65534,"extra_groups":[]} if os.getuid()==0 else {}
    proc=subprocess.Popen([sys.executable,"-I","-B",str(program),"--input",str(batch),
                           "--state",str(state),"--output",str(out)],
                          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          start_new_session=True,cwd=out,env={"PATH":"/usr/local/bin:/usr/bin:/bin","LANG":"C.UTF-8"},
                          **sandbox)
    try:
        status=proc.wait(timeout=60)
    finally:
        try:
            os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
    if status:
        raise AssertionError(f"reconcile.py returned {status}")


def test_persistent_reconciliation(root=OUTPUT):
    """Check every field against independent keys after each restart, rewind, late arrival and duplicate."""
    source=root/"reconcile.py"
    if not source.is_file() or source.is_symlink():
        raise AssertionError("Missing regular reconcile.py")
    if os.getuid()==0 and (TESTS.stat().st_uid!=0 or TESTS.stat().st_mode & 0o077):
        raise RuntimeError("Expected private verifier directory")
    payload=json.loads((TESTS/"cases.json").read_text())
    with tempfile.TemporaryDirectory() as scratch:
        work=Path(scratch)
        work.chmod(0o755)
        program=work/"reconcile.py"
        shutil.copyfile(source,program)
        program.chmod(0o444)
        state=None
        for case in payload["cases"]:
            print("Replaying",case["label"],flush=True)
            if case["fresh"]:
                if state:
                    shutil.rmtree(state)
                state=work/"state"
                state.mkdir()
                if os.getuid()==0:
                    os.chown(state,65534,65534)
            with tempfile.TemporaryDirectory(dir=work) as folder:
                invocation=Path(folder)
                invocation.chmod(0o755)
                batch,out=invocation/"input",invocation/"output"
                materialize(batch,payload,case)
                out.mkdir()
                if os.getuid()==0:
                    os.chown(out,65534,65534)
                execute(program,batch,state,out)
                for name,columns in (("reconciled_shipments.csv",SHIPMENT_COLUMNS),
                                     ("clerk_queue.csv",CLERK_COLUMNS),("stop_audit.csv",STOP_COLUMNS)):
                    compare_reports(out/name, TESTS/"gold"/(case["label"]+"-"+name),columns)
    print("All persistent replay cases passed.",flush=True)


if __name__=="__main__":
    test_persistent_reconciliation()
