"""Project warehouse intake and compartment captures onto the replay's dispatch feeds."""

from collections import defaultdict
from datetime import datetime, timedelta
from hashlib import blake2s

from feed_reconstruction import stamp


def token(prefix, key):
    return prefix + blake2s((prefix + key).encode(), digest_size=6).hexdigest().upper()


def shift(timestamp, seconds):
    return stamp(datetime.fromisoformat(timestamp) + timedelta(seconds=seconds))


def identity_exports(events):
    parcels = defaultdict(list)
    tag_uses = defaultdict(list)
    for event in events:
        shipment = event["shipment_id"]
        parcels[shipment].append(event)
        if event["status"] == "WAREHOUSE":
            tag_uses[event["tracking_code"]].append(shipment)

    snapshots, queue, episodes, labels, manifests = [], [], [], [], []
    for tag, uses in tag_uses.items():
        for index, sid in enumerate(uses):
            intake, *later = parcels[sid]
            assert intake["status"] == "WAREHOUSE"
            assert all(r["tracking_code"] == tag and r["cohort"] == intake["cohort"] for r in later)
            opened, recorded = intake["occurred_at"], intake["recorded_at"]
            carrier = "BCN" if intake["cohort"] == "operations" else "BCN-TEST"
            episode = token("EP-", sid)
            label = token("LB-", sid)
            leg = token("LG-", sid)
            staging = token("ST-", sid)
            snapshots.append(dict(shipment_id=sid, leg_id=staging, last_seq=1, lifecycle="READY",
                                  lifecycle_at=opened, reported_status="READY"))
            queue.append(dict(shipment_id=sid, leg_id=staging, seq=1, event_id=token("IN-", sid),
                              lifecycle="READY", lifecycle_at=opened, received_at=recorded))
            episodes.append(dict(episode_id=episode, carrier=carrier, tracking_code=tag,
                                 opened_at=opened, published_at=recorded))
            end = ""
            if index+1 < len(uses):
                following = parcels[uses[index+1]][0]
                # A completed handoff can release the label at the next intake.
                # Otherwise the registry waits for confirmation of the new intake.
                end = following["occurred_at" if later else "recorded_at"]
            labels.append(dict(binding_id=label, shipment_id=sid, leg_id=leg, carrier=carrier,
                               tracking_code=tag, valid_from=opened, valid_to=end, published_at=recorded))
            if later:
                load = later[0]
                assert load["status"] == "LOADED"
                handoff = dict(shipment_id=sid, leg_id=leg, seq=2, event_id=token("OUT-", sid),
                               lifecycle="DISPATCHED", lifecycle_at=load["occurred_at"],
                               received_at=load["recorded_at"])
                queue.append(handoff)
                if index and len(parcels[uses[index-1]]) == 1:
                    manifests.append(dict(manifest_id=token("MF-", sid), episode_id=episode,
                                          binding_id=label, published_at=load["recorded_at"]))
                if index:
                    queue.append(dict(handoff, received_at=shift(load["recorded_at"], 60)))
    return snapshots, queue, episodes, labels, manifests
