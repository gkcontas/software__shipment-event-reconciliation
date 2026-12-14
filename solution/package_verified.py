"""Build a local RV archive, replay it offline and verify all analyst-visible files."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
DATA = Path("environment/data")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_package(archive, work, session=None):
    replay = work / "replay"
    files = {Path("instruction.md"), Path("task.toml")}
    for folder in ("environment", "tests", "solution"):
        files.update(f.relative_to(ROOT) for f in (ROOT / folder).rglob("*")
                     if f.is_file() and "__pycache__" not in f.parts)
    inputs = {path.name: sha((ROOT / path).read_bytes()) for path in files if path.parent == DATA}
    with ZipFile(archive) as z:
        prefix = ROOT.name + "/"
        if z.testzip() is not None:
            raise ValueError("Corrupt archive")
        if session:
            trace = json.loads(z.read(prefix + ".rv/sessions/" + session + ".json"))
            if trace["info"]["id"] != session or not trace["messages"]:
                raise ValueError("Missing current OpenCode session")
        for file in files:
            content = z.read(prefix + file.as_posix())
            if content != (ROOT / file).read_bytes():
                raise ValueError(f"Stale packaged file {file}")
            if file.parts[0] in {"solution", "environment"} or file in {
                Path("tests/test_outputs.py"), Path("tests/test_verifier.py")
            }:
                destination = replay / file
                destination.parent.mkdir(exist_ok=True, parents=True)
                destination.write_bytes(content)
    image_file = work / "image-id"
    subprocess.run(["docker", "build", "-q", "--iidfile", str(image_file), str(replay/"environment")], check=True)
    image = image_file.read_text().strip()
    scan = ("from pathlib import Path\nimport json,hashlib\n"
            "print(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() "
            "for p in Path('/app/data').iterdir() if p.is_file()}))")
    captured = json.loads(subprocess.check_output([
        "docker", "run", "--rm", "--network", "none", "--user", "analyst",
        "--entrypoint", "python3", image, "-I", "-c", scan]))
    if captured != inputs:
        raise ValueError("Pre-agent analyst view differs from ZIP")
    # Remove all exported files before rebuilding. The only retained input
    # is the minimized source under solution/. The guide is static.
    (replay / DATA).rename(work / "captured-data")
    subprocess.run([sys.executable, "-B", "tests/test_verifier.py"], cwd=replay, check=True)
    subprocess.run([sys.executable, "-B", "solution/generate_fixture.py"], cwd=replay, check=True)
    generated = {p.relative_to(replay) for p in (replay / DATA).iterdir()}
    if generated != {DATA / name for name in inputs if name != "receipt_audit.md"}:
        raise ValueError("Unexpected file list on replay")
    generated.add(Path("tests/cases.json"))
    generated.update(p.relative_to(replay) for p in (replay/"tests/gold").glob("*.csv"))
    if {p for p in files if p.parent==Path("tests/gold")}!={p for p in generated if p.parent==Path("tests/gold")}:
        raise ValueError("Unexpected case inventory")
    for path in generated:
        if (ROOT / path).read_bytes() != (replay / path).read_bytes():
            raise ValueError(f"Replay mismatch for {path}")
    receipt = dict(archive_sha256=sha(archive.read_bytes()), image_id=image, network="none",
                   container_user="analyst", captured_at=datetime.now(timezone.utc).isoformat(),
                   pre_agent_sha256=captured, replayed=sorted(str(p) for p in generated),
                   packaged_sha256={str(p):sha((ROOT/p).read_bytes()) for p in sorted(files)},
                   session=session)
    (work / "verification.json").write_text(json.dumps(receipt, sort_keys=True, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--session", help="Require this OpenCode session in the RV archive")
    args = parser.parse_args()
    dest = args.output_directory.resolve()
    if dest.is_relative_to(ROOT):
        parser.error("Use a directory outside the task")
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        work = Path(tmp)
        subprocess.run(["rv", "submit", "--yes", "--parent-dir", str(work)], cwd=ROOT, check=True)
        archive = work / f"{ROOT.name}.zip"
        verify_package(archive, work, args.session)
        # The original RV export is private staging material. Allow only task files.
        clean = work / "task.zip"
        manifest = json.loads((work / "verification.json").read_text())
        with ZipFile(archive) as src, ZipFile(clean, "w") as z:
            for name in manifest["packaged_sha256"]:
                if {".git",".rv"} & set(Path(name).parts):
                    raise ValueError(name)
                member = ROOT.name + "/" + name
                z.writestr(src.getinfo(member), src.read(member))
        with ZipFile(clean) as z:
            assert z.testzip() is None
            for name,digest in manifest["packaged_sha256"].items():
                assert sha(z.read(ROOT.name+"/"+name)) == digest
        manifest["raw_rv_sha256"]=manifest["archive_sha256"]
        manifest["archive_sha256"]=sha(clean.read_bytes())
        (work / "verification.json").write_text(json.dumps(manifest,indent=2,sort_keys=True)+"\n")
        os.replace(archive, dest / "private-rv.zip")
        os.replace(clean, dest / archive.name)
        os.replace(work / "verification.json", dest / "verification.json")
        print(f"Verified package and pre-agent file hashes in {dest}")
