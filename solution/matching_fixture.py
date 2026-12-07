"""Materialize label and manifest exports and enumerate their reference matchings."""

from collections import defaultdict
from datetime import datetime, timedelta
from hashlib import blake2s


EPISODE_FIELDS = "episode_id carrier tracking_code opened_at published_at".split()
BINDING_FIELDS = "binding_id shipment_id leg_id carrier tracking_code valid_from valid_to published_at".split()
MANIFEST_FIELDS = "manifest_id episode_id binding_id published_at".split()
EXCEPTION_FIELDS = "episode_id reason eligible_binding_ids possible_binding_ids can_be_unmatched".split()


def token(prefix, key):
    return prefix + blake2s(key.encode(), digest_size=6).hexdigest().upper()


def shifted(timestamp, **delta):
    return (datetime.fromisoformat(timestamp) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_identity_exports(rng, scans, shipments, extracted):
    """Translate source histories into provider IDs and a separately exported label ledger."""
    tracks = {}
    for scan in scans:
        key = scan["shipment_id"], scan["leg_id"]
        if key not in tracks:
            tracks[key] = {"opened_at": scan["occurred_at"], "published_at": scan["published_at"]}
        elif scan["revision"] == 1:
            track = tracks[key]
            track["opened_at"] = min(track["opened_at"], scan["occurred_at"])
            track["published_at"] = min(track["published_at"], scan["published_at"])
    # Labels are allocated in waves. A migrated namespace sometimes exposes the
    # same provider alias for multiple assignments in a wave. The ledger can
    # also retain stale validity windows or miss a registration until later.
    waves = defaultdict(list)
    for (shipment, leg), track in tracks.items():
        facilities = shipments[shipment]
        carrier = "PAX" if facilities["service_level"] == "express" else "RLY"
        wave = carrier, facilities["origin_facility"], track["opened_at"][:10]
        waves[wave].append((shipment, leg))
    episodes, bindings, manifests = [], [], []
    track_ids = {}
    for (carrier, _, _), wave in sorted(waves.items()):
        wave.sort(key=lambda key: (tracks[key]["opened_at"], key))
        index = 0
        while index < len(wave):
            width = rng.randint(2, 6) if rng.random() < 0.14 else 1
            cluster = wave[index:index + width]
            index += len(cluster)
            code = token("TR-", str(rng.getrandbits(96)))
            for position, (shipment, leg) in enumerate(cluster):
                track = tracks[shipment, leg]
                episode_id = token("EP-", str(rng.getrandbits(96)))
                binding_id = token("LB-", str(rng.getrandbits(96)))
                track_ids[shipment, leg] = episode_id
                episodes.append({
                    "episode_id": episode_id, "carrier": carrier, "tracking_code": code,
                    **track,
                })
                if rng.random() < (0.07 if len(cluster) > 1 else 0.006):
                    continue  # The provider's bulk export can contain an unregistered label.
                left = max(0, position - rng.choices((0, 1, 2), (4, 5, 2))[0])
                right = min(len(cluster) - 1, position + rng.choices((0, 1, 2), (4, 5, 2))[0])
                left_open = tracks[cluster[left]]["opened_at"]
                right_open = tracks[cluster[right]]["opened_at"]
                valid_from = shifted(left_open, seconds=-rng.randint(30, 900))
                valid_to = shifted(right_open, seconds=rng.randint(30, 900))
                if right == len(cluster) - 1 and rng.random() < 0.15:
                    valid_to = ""  # The allocation has not expired in this export.
                published = shifted(valid_from, seconds=rng.randint(0, 180))
                bindings.append({
                    "binding_id": binding_id, "shipment_id": shipment, "leg_id": leg,
                    "carrier": carrier, "tracking_code": code, "valid_from": valid_from,
                    "valid_to": valid_to, "published_at": published,
                })
                if len(cluster) > 1 and rng.random() < 0.16:
                    captured = shifted(max(published, track["published_at"]), minutes=rng.randint(0, 1800))
                    if captured <= extracted:
                        manifests.append({
                            "manifest_id": token("MF-", str(rng.getrandbits(96))), "episode_id": episode_id,
                            "binding_id": binding_id, "published_at": captured,
                        })

    # An old label can still consume a candidate even after the shipment has
    # moved to a replacement leg. Do not leak the source leg in carrier.csv.
    external_scans = [
        {"episode_id": track_ids[row["shipment_id"], row["leg_id"]],
         **{k: v for k, v in row.items() if k not in {"shipment_id", "leg_id"}}}
        for row in scans
    ]
    # Include future observations in the export so publication cutoff matters.
    bindings = [row for row in bindings if row["published_at"] <= extracted]
    return episodes, bindings, manifests, external_scans


def exhaustive_reference(episodes, bindings, manifests, cutoff):
    """Enumerate assignments per carrier-code namespace, including unmatched episodes."""
    scopes = defaultdict(list)
    labels = defaultdict(list)
    label_rows = {row["binding_id"]: row for row in bindings}
    pinned = {
        row["episode_id"]: row["binding_id"]
        for row in manifests if row["published_at"] <= cutoff
    }
    assert len(set(pinned.values())) == len(pinned)
    reserved = set(pinned.values())
    for episode in episodes:
        if episode["published_at"] <= cutoff:
            scopes[episode["carrier"], episode["tracking_code"]].append(episode)
    for binding in bindings:
        if binding["published_at"] <= cutoff:
            labels[binding["carrier"], binding["tracking_code"]].append(binding)

    resolved, exceptions = dict(pinned), []
    for namespace, observations in scopes.items():
        candidates = {}
        for episode in observations:
            e = episode["episode_id"]
            opened = episode["opened_at"]
            candidates[e] = {
                b["binding_id"] for b in labels[namespace]
                if b["valid_from"] <= opened and (not b["valid_to"] or opened < b["valid_to"])
            }
        for e in candidates.keys() & pinned.keys():
            assert pinned[e] in candidates[e]
        free = [e for e in candidates if e not in pinned]
        possibilities = {e: set() for e in free}
        best = -1

        def visit(index, used, selected):
            nonlocal best
            if index == len(free):
                if len(used) < best:
                    return
                if len(used) > best:
                    best = len(used)
                    for values in possibilities.values():
                        values.clear()
                for e, selected_binding in zip(free, selected):
                    possibilities[e].add(selected_binding)
                return
            episode = free[index]
            visit(index + 1, used, [*selected, None])
            for b in candidates[episode] - reserved - used:
                visit(index + 1, used | {b}, [*selected, b])

        visit(0, set(), [])
        for e in free:
            options = possibilities[e] - {None}
            can_skip = None in possibilities[e]
            if len(options) == 1 and not can_skip:
                resolved[e] = next(iter(options))
                continue
            reason = "AMBIGUOUS" if options else ("BLOCKED" if candidates[e] else "NO_CANDIDATE")
            exceptions.append({
                "episode_id": e, "reason": reason,
                "eligible_binding_ids": "|".join(sorted(candidates[e])),
                "possible_binding_ids": "|".join(sorted(options)),
                "can_be_unmatched": int(can_skip),
            })
    assert set(resolved).isdisjoint(row["episode_id"] for row in exceptions)
    assert all(binding_id in label_rows for binding_id in resolved.values())
    return resolved, sorted(exceptions, key=lambda row: row["episode_id"])
