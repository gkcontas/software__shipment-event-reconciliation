"""Model a logistics window and reconstruct its export streams from source events."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import blake2s


HOUR = 3600
DAY = 24 * HOUR
MINUTE = 60
DEPOTS = ("SEA", "SLC", "DEN", "DFW", "ORD", "ATL")
REGIONS = {
    "SEA": "west", "SLC": "west", "DEN": "central",
    "DFW": "central", "ORD": "east", "ATL": "east",
}
PROFILE = {
    "local": (8, 28, 6),
    "regional": (19, 52, 12),
    "linehaul": (36, 95, 24),
}
TRACKING_STATES = {
    "in_transit": "IN_TRANSIT",
    "out_for_delivery": "IN_TRANSIT",
    "failure": "IN_TRANSIT",
    "delivered": "DELIVERED",
    "return_to_sender": "RETURNED",
}


def next_wave(at, period, offset=0):
    """Close a pickup, sort, or upload wave at its next scheduled time."""
    return ((at - offset + period - 1) // period) * period + offset


@dataclass(frozen=True, slots=True)
class CarrierRecord:
    shipment: str
    leg: str
    scan_id: str
    occurred: int
    published: int
    tracking_status: str
    detail: str
    facility: str


class Feed:
    def __init__(self, rng, stamp):
        self.rng = rng
        self.stamp = stamp
        self.ledger = []
        self.queue = []
        self.carrier_records = []
        self.shipments = {}
        self.queue_sequence = defaultdict(int)

    def transition(self, shipment, leg, lifecycle, at, *, received=None, retry=None):
        """Export a ledger message and zero or more delivery retry observations."""
        self.queue_sequence[shipment] += 1
        seq = self.queue_sequence[shipment]
        origin = self.shipments.get(shipment, {}).get("origin_facility", "SEA")
        explicit = received is not None
        if not explicit:
            received = at + self.rng.randint(3, 150)
            if lifecycle != "READY" and self.rng.random() < 0.035:
                received += self.rng.randint(20 * MINUTE, 9 * HOUR)
            if REGIONS[origin] == "central" and -13 * HOUR <= at <= -3 * HOUR:
                received = max(received, -2 * HOUR + self.rng.randrange(3 * HOUR))
        row = {
            "shipment_id": shipment,
            "leg_id": leg,
            "seq": seq,
            "event_id": f"EV-{shipment.removeprefix('SH-')}-{seq:02d}",
            "lifecycle": lifecycle,
            "lifecycle_at": self.stamp(at),
            "received_at": self.stamp(received),
        }
        self.ledger.append({key: value for key, value in row.items() if key != "received_at"})
        self.queue.append(row)
        if not explicit and retry is None and self.rng.random() < 0.04:
            retry = received + self.rng.randint(45, 7 * HOUR)
        if retry is not None:
            self.queue.append(dict(row, received_at=self.stamp(retry)))

    def scan(self, shipment, leg, tracking_status, at, *, facility, detail,
             published=None, scan_id=None):
        """Capture a provider observation before normalizing its visible history."""
        rng = self.rng
        occurred = at // MINUTE * MINUTE if published is None else at
        if published is None:
            registered = at + rng.randint(15, 6 * MINUTE)
            if rng.random() < 0.06:
                registered += rng.randint(HOUR, 9 * HOUR)
            if facility in ("ORD", "ATL") and -26 * HOUR <= at <= -8 * HOUR:
                registered = max(registered, -7 * HOUR + rng.randrange(5 * HOUR))
            published = next_wave(registered, 10 * MINUTE)
        if scan_id is None:
            source_key = f"{shipment}/{leg}/{len(self.carrier_records)}".encode()
            scan_id = f"SC-{blake2s(source_key, digest_size=6).hexdigest().upper()}"
        record = CarrierRecord(
            shipment, leg, scan_id, occurred, published, tracking_status, detail, facility,
        )
        self.carrier_records.append(record)
        return record

    def correct(self, original, *, at, published, tracking_status, detail):
        self.carrier_records.append(CarrierRecord(
            original.shipment, original.leg, original.scan_id, at, published,
            tracking_status, detail, original.facility,
        ))

    def carrier_export(self):
        """Replay tracking-detail additions in publication order, then flatten."""
        latest_version = {}
        source_sequence = {}
        leg_positions = defaultdict(int)
        # Stable ordering preserves source detail order within one published batch.
        for scan in sorted(self.carrier_records, key=lambda row: row.published):
            revision = latest_version.get(scan.scan_id, 0) + 1
            latest_version[scan.scan_id] = revision
            if revision == 1:
                leg = scan.shipment, scan.leg
                leg_positions[leg] += 1
                source_sequence[scan.scan_id] = leg_positions[leg]
            yield {
                "shipment_id": scan.shipment,
                "leg_id": scan.leg,
                "scan_id": scan.scan_id,
                "carrier_event_seq": source_sequence[scan.scan_id],
                "revision": revision,
                "action": "UPSERT" if scan.tracking_status else "VOID",
                "status": TRACKING_STATES.get(scan.tracking_status, ""),
                "occurred_at": self.stamp(scan.occurred) if scan.tracking_status else "",
                "published_at": self.stamp(scan.published),
                "tracking_status": scan.tracking_status,
                "status_detail": scan.detail,
                "facility_id": scan.facility,
            }


def last_mile(feed, s, leg, destination, arrival, service):
    rng = feed.rng
    day_release = next_wave(arrival + rng.randint(HOUR, 8 * HOUR), DAY, -4 * HOUR)
    release = day_release + rng.randint(5, 90) * MINUTE
    feed.scan(s, leg, "out_for_delivery", release, facility=destination, detail="out_for_delivery")
    stop = release + rng.randint(HOUR, (7 if service == "express" else 11) * HOUR)
    if rng.random() < 0.15:
        detail = rng.choice(("address_correction", "refused", "delivery_exception", "held"))
        feed.scan(s, leg, "failure", stop, facility=destination, detail=detail)
        if detail == "refused" or rng.random() < 0.14:
            returned = next_wave(stop + rng.randint(5, 28) * HOUR, 6 * HOUR)
            feed.scan(s, leg, "in_transit", returned - 50 * MINUTE, facility=destination,
                      detail="received_at_destination_facility")
            feed.scan(s, leg, "return_to_sender", returned, facility=destination, detail="return")
            return
        retry = next_wave(stop + rng.randint(3, 22) * HOUR, DAY, -4 * HOUR)
        feed.scan(s, leg, "out_for_delivery", retry, facility=destination, detail="out_for_delivery")
        stop = retry + rng.randint(HOUR, 9 * HOUR)

    # The handheld can report arrival and proof within one displayed minute.
    # Both are uploaded in one provider batch when they share a stop sync.
    arrival_scan = stop - rng.randint(5, 75)
    if rng.random() < 0.37:
        synced = next_wave(stop + rng.randint(20, 7 * MINUTE), 10 * MINUTE)
        feed.scan(s, leg, "out_for_delivery", arrival_scan // MINUTE * MINUTE,
                  facility=destination, detail="arrived_at_destination", published=synced)
        proof = feed.scan(s, leg, "delivered", stop // MINUTE * MINUTE, facility=destination,
                          detail="status_update", published=synced)
    else:
        proof = feed.scan(s, leg, "delivered", stop, facility=destination, detail="status_update")

    if rng.random() < 0.035:
        reviewed = next_wave(proof.published + rng.randint(HOUR, 20 * HOUR), 3 * HOUR)
        if rng.random() < 0.29:
            feed.correct(proof, at=proof.occurred, published=reviewed, tracking_status="",
                         detail="station_void")
            # A void can reopen the stop for investigation and a later delivery
            # attempt. The follow-up is routed through the normal depot waves.
            reopened = next_wave(reviewed + rng.randint(6 * HOUR, 2 * DAY), DAY, -4 * HOUR)
            feed.scan(s, leg, "in_transit", reopened, facility=destination,
                      detail="awaiting_information")
            feed.scan(s, leg, "delivered", reopened + rng.randint(HOUR, 11 * HOUR),
                      facility=destination, detail="status_update")
        else:
            feed.correct(proof, at=proof.occurred + rng.choice((-120, -60, 60)),
                         published=reviewed, tracking_status="delivered",
                         detail="station_time_correction")


def carrier_journey(feed, s, leg, origin, destination, handoff, service):
    rng = feed.rng
    distance = "local" if origin == destination else (
        "regional" if REGIONS[origin] == REGIONS[destination] else "linehaul"
    )
    min_time, max_time, wave = PROFILE[distance]
    if service == "express":
        max_time = (max_time + min_time) // 2
    picked = handoff + rng.randint(12 * MINUTE, 2 * HOUR)
    feed.scan(s, leg, "in_transit", picked, facility=origin, detail="received_at_origin_facility")
    departed = next_wave(picked + rng.randint(20 * MINUTE, 4 * HOUR), wave * HOUR)
    feed.scan(s, leg, "in_transit", departed, facility=origin, detail="departed_origin_facility")
    eta = handoff + rng.randint(min_time, max_time) * HOUR + rng.randrange(HOUR)
    if distance == "linehaul":
        hub = rng.choice(("SLC", "DEN", "ORD"))
        transfer = next_wave(
            departed + rng.randint(5, 19) * HOUR, 6 * HOUR, (DEPOTS.index(hub) % 3) * HOUR
        )
        feed.scan(s, leg, "in_transit", transfer, facility=hub, detail="arrived_at_facility")
        if hub == "ORD" and -4 * DAY <= transfer <= -2 * DAY:
            delayed = next_wave(transfer + rng.randint(2, 9) * HOUR, 6 * HOUR)
            feed.scan(s, leg, "in_transit", delayed, facility=hub, detail="delayed")
            transfer = delayed
        onward = next_wave(transfer + rng.randint(HOUR, 8 * HOUR), 6 * HOUR)
        feed.scan(s, leg, "in_transit", onward, facility=hub, detail="departed_facility")
        eta = max(eta, onward + rng.randint(4, 16) * HOUR)
    else:
        eta = max(eta, departed + rng.randint(HOUR, 8 * HOUR))
    arrival = next_wave(eta, 3 * HOUR, (DEPOTS.index(destination) % 3) * HOUR)
    feed.scan(s, leg, "in_transit", arrival, facility=destination,
              detail="received_at_destination_facility")
    last_mile(feed, s, leg, destination, arrival, service)


def operational_shipments(feed, count, snapshot_at):
    rng = feed.rng
    ids = rng.sample(range(10_000, 999_999), count)
    for number in ids:
        s = f"SH-{number:06d}"
        leg = f"LG-{number:06d}-01"
        day = rng.choices(range(21), weights=[
            3 if d % 7 in (2, 3) else 8 + d % 5 for d in range(21)
        ])[0]
        created = -day * DAY - rng.randint(8 * HOUR, 29 * HOUR)
        assert created < snapshot_at - HOUR
        origin = rng.choices(DEPOTS, weights=(5, 3, 2, 4, 7, 5))[0]
        destination = rng.choice(DEPOTS) if rng.random() < 0.72 else origin
        service = "express" if rng.random() < 0.18 else "ground"
        feed.shipments[s] = {
            "origin_facility": origin,
            "destination_facility": destination,
            "service_level": service,
        }
        feed.transition(s, leg, "READY", created)
        packed = created + rng.randint(30 * MINUTE, (5 if service == "express" else 20) * HOUR)
        window = (6 if service == "express" else 12) * HOUR
        handoff = next_wave(packed, window, (DEPOTS.index(origin) % 3) * HOUR)
        if rng.random() < 0.045:
            cancelled = rng.randrange(created + 10 * MINUTE, handoff - 5 * MINUTE)
            feed.transition(s, leg, "CANCELLED", cancelled)
            continue
        feed.transition(s, leg, "DISPATCHED", handoff)
        carrier_journey(feed, s, leg, origin, destination, handoff, service)
        if rng.random() < 0.023:
            new_leg = f"LG-{number:06d}-02"
            reissued = handoff + rng.randint(2, 33) * HOUR
            feed.transition(s, new_leg, "READY", reissued)
            second_handoff = next_wave(reissued + rng.randint(HOUR, 5 * HOUR), window)
            feed.transition(s, new_leg, "DISPATCHED", second_handoff)
            carrier_journey(feed, s, new_leg, origin, destination, second_handoff, service)
