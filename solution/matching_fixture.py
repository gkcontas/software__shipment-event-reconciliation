"""Materialize label and manifest exports and enumerate their reference matchings."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import blake2s

from general_links import classify_general, enumerate_general, pick_in_order
from optimal_links import classify, enumerate_reference


EPISODE_FIELDS = "episode_id carrier tracking_code opened_at opened_facility published_at".split()
BINDING_FIELDS = "binding_id shipment_id leg_id carrier tracking_code valid_from valid_to published_at".split()
MANIFEST_FIELDS = "manifest_id episode_id binding_id published_at".split()
REVERSAL_FIELDS = "notice_id carrier reason episode_a episode_b published_at".split()
EXCEPTION_FIELDS = (
    "episode_id reason eligible_binding_ids possible_binding_ids possible_reversal_ids can_be_unmatched"
).split()
ASSIGNMENT_FIELDS = "episode_id partner_id".split()


def token(prefix, key):
    return prefix + blake2s(key.encode(), digest_size=6).hexdigest().upper()


def shifted(timestamp, **delta):
    return (datetime.fromisoformat(timestamp) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


POOL_RATE = 1.0
POOL_SHARE = (0.5, 0.7)
POOL_DAYS = 7
ZONE_RATE = 0.5
ZONE_SIZES = ((10, 20, 40, 70, 110), (4, 4, 3, 2, 1))
RING_RATE = 0.03   # void-roll clusters per swept episode
ZONE_SWEEPS = (0.86,)  # share of a carrier's rolls reviewed in one sweep


def build_identity_exports(rng, scans, shipments, extracted, extracted_cutoff, probes=()):
    """Translate source histories into provider IDs and a separately exported label ledger."""
    tracks = {}
    for scan in scans:
        key = scan["shipment_id"], scan["leg_id"]
        if scan["revision"] != 1:
            continue
        if key not in tracks:
            tracks[key] = {"opened_at": scan["occurred_at"], "published_at": scan["published_at"],
                           "opened_facility": scan["facility_id"]}
        else:
            track = tracks[key]
            if scan["occurred_at"] < track["opened_at"]:
                track["opened_at"], track["opened_facility"] = scan["occurred_at"], scan["facility_id"]
            track["published_at"] = min(track["published_at"], scan["published_at"])
    # Labels are allocated in waves. A migrated namespace sometimes exposes the
    # same provider alias for multiple assignments in a wave. The ledger can
    # also retain stale validity windows or miss a registration until later.
    depots = sorted({row["origin_facility"] for row in shipments.values()})
    for track in tracks.values():
        if rng.random() < 0.11:  # A partner station can perform the first scan.
            track["opened_facility"] = rng.choice([d for d in depots if d != track["opened_facility"]])
    waves, consolidated = defaultdict(list), defaultdict(list)
    for (shipment, leg), track in tracks.items():
        facilities = shipments[shipment]
        carrier = "PAX" if facilities["service_level"] == "express" else "RLY"
        day = track["opened_at"][:10]
        if shipment in probes:
            waves[carrier, shipment, day].append((shipment, leg))
        else:
            consolidated[carrier, date.fromisoformat(day).toordinal() // POOL_DAYS].append((shipment, leg))
    # Consolidated pickups put every parcel of the run under one consignment
    # reference. Other parcels keep station label rolls with rare alias reuse.
    groups = []
    for (carrier, day), members in sorted(consolidated.items()):
        pooled = []
        share = rng.uniform(*POOL_SHARE) if len(members) >= 24 and rng.random() < POOL_RATE else 0
        for key in sorted(members):
            if rng.random() < share:
                pooled.append(key)
            else:
                waves[carrier, shipments[key[0]]["origin_facility"], tracks[key]["opened_at"][:10]].append(key)
        if pooled:
            pooled.sort(key=lambda key: (tracks[key]["opened_at"], key))
            groups.append((carrier, "CN-", pooled))
    for (carrier, _, _), wave in sorted(waves.items()):
        wave.sort(key=lambda key: (tracks[key]["opened_at"], key))
        index = 0
        while index < len(wave):
            width = rng.randint(2, 6) if rng.random() < 0.14 else 1
            groups.append((carrier, "TR-", wave[index:index + width]))
            index += width
    # Some station shifts log mistaken episodes together with their reversals.
    # The review desk exports the suspected pairs for a run of label rolls.
    zone_of, zones = {}, []
    shifts = defaultdict(list)
    for index, (carrier, prefix, cluster) in enumerate(groups):
        if prefix == "TR-" and not any(shipment in probes for shipment, _ in cluster):
            shifts[carrier].append(index)
    for key in sorted(shifts):
        rolls = sorted(shifts[key], key=lambda index: tracks[groups[index][2][0]]["opened_at"])
        position = 0
        sweeps = [round(len(rolls) * share) for share in ZONE_SWEEPS]
        while position < len(rolls):
            if not sweeps and rng.random() >= ZONE_RATE:
                position += rng.randint(5, 60)
                continue
            target, size = sweeps.pop(0) if sweeps else rng.choices(*ZONE_SIZES)[0], 0
            zones.append([])
            while position < len(rolls) and size < target:
                zone_of[rolls[position]] = len(zones) - 1
                size += len(groups[rolls[position]][2])
                position += 1
    episodes, bindings, manifests = [], [], []
    track_ids = {}
    for index, (carrier, prefix, cluster) in enumerate(groups):
        zone = zone_of.get(index)
        pool = prefix == "CN-"
        reach, odds = ((0, 1, 2, 3, 4, 6), (3, 5, 4, 3, 2, 1)) if pool else ((0, 1, 2), (4, 5, 2))
        code = token(prefix, str(rng.getrandbits(96)))
        for position, (shipment, leg) in enumerate(cluster):
            track = tracks[shipment, leg]
            episode_id = token("EP-", str(rng.getrandbits(96)))
            binding_id = token("LB-", str(rng.getrandbits(96)))
            track_ids[shipment, leg] = episode_id
            episodes.append({
                "episode_id": episode_id, "carrier": carrier, "tracking_code": code,
                **track,
            })
            if zone is not None:
                zones[zone].append(episodes[-1])
            probe = shipment in probes
            if not probe and rng.random() < (0.07 if zone is not None or len(cluster) > 1 else 0.006):
                continue  # The provider's bulk export can contain an unregistered label.
            left = max(0, position - rng.choices(reach, odds)[0])
            right = min(len(cluster) - 1, position + rng.choices(reach, odds)[0])
            left_open = tracks[cluster[left]]["opened_at"]
            right_open = tracks[cluster[right]]["opened_at"]
            valid_from = shifted(left_open, seconds=-rng.randint(30, 900))
            valid_to = shifted(right_open, seconds=rng.randint(30, 900))
            edge = rng.random()
            if edge < 0.06:
                valid_from = left_open  # Allocation and first scan share a second.
            elif edge < 0.12 and right_open > track["opened_at"]:
                valid_to = right_open   # The roll expired as the next parcel opened.
            if not probe and rng.random() < (0.02 if pool else 0.15 * (right == len(cluster) - 1)):
                valid_to = ""  # The allocation has not expired in this export.
            published = shifted(valid_from, seconds=rng.randint(0, 180))
            if rng.random() < 0.004:
                published = extracted_cutoff
            bindings.append({
                "binding_id": binding_id, "shipment_id": shipment, "leg_id": leg,
                "carrier": carrier, "tracking_code": code, "valid_from": valid_from,
                "valid_to": valid_to, "published_at": published,
            })
            if len(cluster) > 1 and rng.random() < (0.07 if pool else 0.16):
                captured = shifted(max(published, track["published_at"]), minutes=rng.randint(0, 1800))
                if rng.random() < 0.05 and max(published, track["published_at"]) <= extracted_cutoff:
                    captured = extracted_cutoff
                if captured <= extracted:
                    manifests.append({
                        "manifest_id": token("MF-", str(rng.getrandbits(96))), "episode_id": episode_id,
                        "binding_id": binding_id, "published_at": captured,
                    })

    reversals, registered = [], {row["episode_id"] for row in manifests}
    labelled = {track_ids[row["shipment_id"], row["leg_id"]] for row in bindings}
    for members in zones:
        hosts = list(members)
        ghosts = []
        for _ in range(max(1, round(len(hosts) * rng.uniform(0.03, 0.1)))):
            host = rng.choice(hosts)
            ghosts.append({
                "episode_id": token("EP-", str(rng.getrandbits(96))), "carrier": host["carrier"],
                "tracking_code": host["tracking_code"],
                "opened_at": shifted(host["opened_at"], seconds=rng.randint(-40, 40)),
                "opened_facility": host["opened_facility"] if rng.random() < 0.5 else rng.choice(depots),
                "published_at": shifted(host["published_at"], seconds=rng.randint(0, 5400)),
            })
        members.extend(ghosts)
        episodes.extend(ghosts)
        pairs = set()
        for row in members:
            ghost = row in ghosts
            if ghost:
                wanted = rng.choice((2, 3, 3, 4))
            elif row["episode_id"] not in labelled:
                wanted = rng.choice((1, 2, 2, 3))
            else:
                wanted = rng.choice((0, 1, 1, 2, 2))
            for _ in range(wanted):
                other = rng.choice(ghosts if ghosts and rng.random() < 0.3 else members)
                if other is not row:
                    pairs.add(frozenset((row["episode_id"], other["episode_id"])))
        # A void roll: a station keeps scanning a roll that was never registered
        # and reverses the episodes among themselves.  Several such rolls lean
        # on the same few real episodes for their odd one out.
        for _ in range(round(len(hosts) * RING_RATE) if len(hosts) >= 12 else 0):
            needy = ghosts + [row for row in hosts if row["episode_id"] not in labelled]
            anchors = rng.sample(needy, min(len(needy), rng.randint(3, 5)))
            for _ in range(max(1, len(anchors) - rng.randint(0, 1))):
                code = token("TR-", str(rng.getrandbits(96)))
                host = rng.choice(anchors)
                ring = [{
                    "episode_id": token("EP-", str(rng.getrandbits(96))), "carrier": host["carrier"],
                    "tracking_code": code,
                    "opened_at": shifted(host["opened_at"], seconds=rng.randint(-600, 600)),
                    "opened_facility": host["opened_facility"],
                    "published_at": shifted(host["published_at"], seconds=rng.randint(0, 5400)),
                } for _ in range(rng.choice((3, 3, 5)))]
                members.extend(ring)
                episodes.extend(ring)
                for i, row in enumerate(ring):
                    pairs.add(frozenset((row["episode_id"], ring[i - 1]["episode_id"])))
                reach = rng.sample(anchors, min(len(anchors), 3))
                for row, anchor in zip(rng.sample(ring, len(reach)), reach):
                    pairs.add(frozenset((row["episode_id"], anchor["episode_id"])))
        by_id = {row["episode_id"]: row for row in members}
        for pair in sorted(sorted(pair) for pair in pairs):
            if rng.random() < 0.5:
                pair.reverse()
            newest = max(by_id[e]["published_at"] for e in pair)
            published = shifted(newest, minutes=rng.randint(0, 600))
            if rng.random() < 0.03 and newest <= extracted_cutoff:
                published = extracted_cutoff
            if published <= extracted:
                reversals.append({
                    "notice_id": token("VN-", str(rng.getrandbits(96))),
                    "carrier": by_id[pair[0]]["carrier"],
                    "reason": "DUPLICATE_OPEN" if by_id[pair[0]]["opened_facility"] == by_id[pair[1]]["opened_facility"]
                    else "MISROUTE_CORRECTION",
                    "episode_a": pair[0],
                    "episode_b": pair[1], "published_at": published,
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
    return episodes, bindings, manifests, reversals, external_scans


def reference_links(episodes, bindings, manifests, reversals, cutoff, origin_of):
    """Classify links per connected component over all optimal assignments."""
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

    candidates, good, opened_at = {}, set(), {}
    for namespace, observations in scopes.items():
        for episode in observations:
            e = episode["episode_id"]
            opened = opened_at[e] = episode["opened_at"]
            candidates[e] = {
                b["binding_id"] for b in labels[namespace]
                if b["valid_from"] <= opened and (not b["valid_to"] or opened < b["valid_to"])
            }
            good.update(
                (e, b) for b in candidates[e]
                if origin_of[label_rows[b]["shipment_id"]] == episode["opened_facility"]
            )
    for e in candidates.keys() & pinned.keys():
        assert pinned[e] in candidates[e]
    free = {e: candidates[e] - reserved for e in candidates if e not in pinned}
    partners = {e: set() for e in free}
    for row in reversals:
        a, c = row["episode_a"], row["episode_b"]
        if row["published_at"] <= cutoff and a in free and c in free:
            assert a != c
            partners[a].add(c)
            partners[c].add(a)

    # Connected components over shared free bindings and reversal candidates.
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for e in free:
        for other in free[e]:
            parent[find(("B", other))] = find(e)
        for other in partners[e]:
            parent[find(other)] = find(e)
    components = defaultdict(list)
    for e in free:
        components[find(e)].append(e)

    resolved, exceptions, sizes, proposal = dict(pinned), [], [], dict(pinned)
    for members in components.values():
        used = sorted({b for e in members for b in free[e]})
        links = {(e, b): ((e, b) in good, label_rows[b]["valid_from"][:10]) for e in members for b in free[e]}
        cancels = {frozenset((e, other)) for e in members for other in partners[e]}
        if cancels:
            possible, undo, can_skip, picked = classify_general(members, used, links, cancels, choose=True, opened=opened_at)
            sizes.append((len(members), len(used), len(cancels)))
        else:
            adjacency = {e: free[e] for e in members}
            possible, can_skip, (names, pairs, required, mate, stay) = classify(adjacency, links, structure=True)
            undo = {e: set() for e in members}
            if len(members) <= 7:
                assert (possible, can_skip) == enumerate_reference(adjacency, links)
            place = {name: i for i, name in enumerate(names)}
            order = [
                (place["E", e],
                 [place["B", b] for b in sorted(possible[e], key=lambda b: ((e, b) not in good, b))]
                 + [None] * can_skip[e])
                for e in sorted(members, key=lambda e: (opened_at[e], e))
            ]
            chosen = pick_in_order(
                len(names), {None: pairs}, required, mate, [()] * len(names), {}, order,
                {place["E", e]: v for e, v in stay.items()},
            )
            picked = {e: None if chosen[place["E", e]] is None else names[chosen[place["E", e]]][1] for e in members}
            sizes.append((len(members), 0, 0))
        if len(members) <= 9:
            assert (possible, undo, can_skip, picked) == enumerate_general(members, used, links, cancels, opened_at)
        proposal.update(picked)
        for e in members:
            options = possible[e]
            if len(options) == 1 and not undo[e] and not can_skip[e]:
                resolved[e] = next(iter(options))
                continue
            if not candidates[e] and not partners[e]:
                reason = "NO_CANDIDATE"
            elif not options and not undo[e]:
                reason = "BLOCKED"
            elif not options and not can_skip[e]:
                reason = "REVERSED"
            else:
                reason = "AMBIGUOUS"
            exceptions.append({
                "episode_id": e, "reason": reason,
                "eligible_binding_ids": "|".join(sorted(candidates[e])),
                "possible_binding_ids": "|".join(sorted(options)),
                "possible_reversal_ids": "|".join(sorted(undo[e])),
                "can_be_unmatched": int(can_skip[e]),
            })
    assert set(resolved).isdisjoint(row["episode_id"] for row in exceptions)
    assert all(binding_id in label_rows for binding_id in resolved.values())
    assignment = [{"episode_id": e, "partner_id": proposal[e] or ""} for e in sorted(candidates)]
    return resolved, sorted(exceptions, key=lambda row: row["episode_id"]), sizes, assignment
