"""Replay a stale tag index, corrective reissues and isolated adapter fault probes."""

from collections import Counter
from datetime import datetime
from identity_replay import shift, token


# These are supplementary fault injections on the test cohort, not source annotations.
PROBES = {
    "CP-00133": "missing_original",
    "CP-00134": "wrong_authority",
    "CP-00135": "wrong_carrier",
    "CP-00136": "different_capture",
    "CP-00137": "bad_backlink",
    "CP-00138": "missing_replacement",
    "CP-00139": "missing_declaration",
    "CP-00140": "blank_capture",
    "CP-00141": "repaired_capture",
    "CP-00142": "void_replacement",
    "CP-00358": "broken_ancestor",
    "CP-00359": "late_revision",
    "CP-00360": "wrong_status",
    "CP-00009": "test_withdrawal",
    "CP-00010": "duplicate_void",
    "CP-00011": "stale_leg",
    "CP-00012": "expired_label",
}


def replay(events, episodes, cutoff):
    episodes_by_id = {e["episode_id"]: e for e in episodes}
    emissions, declarations = [], []
    daily, hourly = {}, {}
    next_day = shift(cutoff, 86400)
    for event in events:
        tag, capture = event["tracking_code"], event["capture_id"]
        instant = event["occurred_at"]
        recorded = event["recorded_at"]
        episode = token("EP-", event["shipment_id"])
        owner = episodes_by_id[episode]["carrier"]
        if event["status"] == "WAREHOUSE":
            daily.setdefault((tag, instant[:10]), episode)
            hourly.setdefault((tag, instant[:13]), episode)
            continue
        probe = PROBES.get(capture)
        if probe:
            assert event["cohort"] == "test"
        first = daily[tag, instant[:10]]
        candidate = hourly.get((tag, instant[:13]), episode)
        path = [first]
        if first != episode:
            if candidate not in (first, episode):
                path.append(candidate)
            path.append(episode)

        # The scanner and exception desk drain independent minute and 2-minute
        # outboxes. Re-indexing precedes the authoritative shipment-ID repair.
        root = token("SC-", capture + "/0")
        original = dict(episode_id=first, scan_id=root, revision=1, action="UPSERT",
                        status=event["status"], occurred_at=instant, published_at=recorded,
                        capture_id=capture, replaces_scan_id="")
        emissions.append(original)
        if probe == "missing_original":
            original["published_at"] = next_day
        if probe == "broken_ancestor":
            # Only the first link fails. A check of the last pair alone is insufficient.
            original["capture_id"] = "CP-00001"
            # The later publication restores the ancestor, even for a historical query.
            emissions.append(dict(original,revision=2,capture_id=capture,published_at=shift(recorded,900)))
            emissions.append(dict(original,revision=3,published_at=shift(recorded,1200)))
        if probe == "blank_capture":
            # Equal empty IDs still do not establish identity.
            original["capture_id"] = ""
        if probe in ("test_withdrawal", "duplicate_void"):
            # The duplicate carries the same observed load. Only an explicit
            # withdrawal or VOID removes its later event sequence.
            diagnostic = dict(original, scan_id=token("DBG-", capture),
                              published_at=shift(recorded, 1))
            emissions.append(diagnostic)
            if probe == "test_withdrawal":
                declarations.append(dict(declaration_id=token("CD-", diagnostic["scan_id"]), carrier=owner,
                    original_scan_id=diagnostic["scan_id"], corrective_scan_id="", reason="did_not_occur",
                    declared_at=shift(recorded, 2), published_at=shift(recorded, 4)))
            else:
                emissions.append(dict(diagnostic, action="VOID", revision=2, published_at=shift(recorded, 4)))
        parent = root
        for step, target in enumerate(path[1:], 1):
            fix = token("SC-", f"{capture}/{step}")
            declared = shift(recorded, 15 + (step-1)*180)
            epoch = int(datetime.fromisoformat(declared).timestamp())
            desk_time = shift(declared, 120 - epoch % 120)
            scan_time = shift(declared, 60 - epoch % 60 + 15)
            declaration = dict(declaration_id=token("CD-", parent), carrier=owner,
                               original_scan_id=parent, corrective_scan_id=fix, reason="incorrect_data",
                               declared_at=declared, published_at=desk_time)
            revised = dict(original, scan_id=fix, episode_id=target, replaces_scan_id=parent,
                           published_at=scan_time, capture_id=capture)
            if step == 1:
                if probe == "wrong_authority":
                    declaration["carrier"] = "BCN"
                elif probe == "wrong_carrier":
                    revised["episode_id"] = next(e["episode_id"] for e in episodes if e["carrier"] == "BCN")
                elif probe == "different_capture":
                    revised["capture_id"] = "CP-00001"
                elif probe == "bad_backlink":
                    revised["replaces_scan_id"] = token("SC-", "CP-00136/0")
                elif probe == "blank_capture":
                    revised["capture_id"] = ""
                elif probe == "missing_replacement":
                    revised["published_at"] = next_day
                elif probe == "missing_declaration":
                    declaration["published_at"] = next_day
                elif probe in ("repaired_capture", "late_revision"):
                    revised["capture_id"] = ""
                    repaired = next_day if probe == "late_revision" else shift(desk_time, 150)
                    emissions.append(dict(revised, revision=2, capture_id=capture, published_at=repaired))
                    if probe == "repaired_capture":
                        emissions.append(dict(revised,revision=3,published_at=shift(repaired,120)))
                        emissions.append(dict(revised,revision=4,capture_id=capture,published_at=shift(repaired,480)))
                elif probe == "void_replacement":
                    emissions.append(dict(revised, revision=2, action="VOID", published_at=shift(scan_time, 60)))
            if probe == "wrong_status" and target == episode:
                revised["status"] = "DELIVERED"
            declarations.append(declaration)
            emissions.append(revised)
            parent = fix
    counters, positions = Counter(), {}
    for s in sorted(emissions, key=lambda r: (r["published_at"], r["scan_id"])):
        if s["scan_id"] not in positions:
            counters[s["episode_id"]] += 1
            positions[s["scan_id"]] = counters[s["episode_id"]]
        s["carrier_event_seq"] = positions[s["scan_id"]]
    cases = {token("SC-", cp + "/" + str(i)): fault for cp,fault in PROBES.items() for i in range(3)}
    cases.update({token("DBG-", cp): fault for cp,fault in PROBES.items()})
    for row in emissions + declarations:
        row["exercise"] = cases.get(row.get("scan_id", row.get("original_scan_id")), "")
    return emissions, declarations
