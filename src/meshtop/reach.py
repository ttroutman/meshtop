"""Per-analyzer reach for the previous day. Only the station key leaves this client."""

import http.client
import json
import re
import time
from dataclasses import dataclass

from .mqtt import BROKERS, Broker, _timestamp


@dataclass(frozen=True)
class Reach:
    """Independent final-hop observers, inferred two-way peers and greatest
    reported station-to-observer distance among geolocated direct observers.
    Missing data is unknown. None of these figures measures a coverage radius.
    """

    observers: int | None
    bidirectional: int | None
    farthest_km: float | None


def _key(value):
    if isinstance(value, str) and re.fullmatch("[0-9a-fA-F]{64}", value):
        return value.lower()
    return None


def _summary(data, station):
    node = data.get("node") if isinstance(data, dict) else None
    if not isinstance(node, dict) or _key(node.get("pubkey")) != station:
        raise ValueError("unexpected reach station")
    window = data.get("window")
    if not isinstance(window, dict) or type(window.get("days")) is not int or window["days"] != 1:
        raise ValueError("unexpected reach window")
    since = _timestamp(window.get("since"))
    # CoreScope may serve a cached result for five minutes. Allow clock skew.
    if since is None or not -60 <= time.time() - since - 86400 <= 600:
        raise ValueError("stale reach window")

    observers = bidirectional = farthest = None
    direct = data.get("direct_observers")
    if isinstance(direct, list):
        distances = {}
        for row in direct:
            key = _key(row.get("pubkey")) if isinstance(row, dict) else None
            if not key or key == station or type(row.get("count")) is not int or row["count"] <= 0:
                continue
            km = row.get("distance_km")
            if type(km) not in (int, float) or not 0 <= km <= 20038:
                km = None
            # A repeated identity with contradictory distances is not a
            # reliable distance sample. Count the receiver only once.
            distances[key] = km if key not in distances or distances[key] == km else None
        observers = len(distances)
        farthest = max((float(d) for d in distances.values() if d is not None), default=None)
    links = data.get("links")
    if isinstance(links, list):
        peers = set()
        for row in links:
            key = _key(row.get("pubkey")) if isinstance(row, dict) else None
            if key and key != station and row.get("bidir") is True and all(
                type(row.get(k)) is int and row[k] > 0 for k in ("we_hear", "they_hear")
            ):
                peers.add(key)
        bidirectional = len(peers)
    if observers is None and bidirectional is None:
        raise ValueError("missing reach evidence")
    return Reach(observers, bidirectional, farthest)


def read_reach(broker: Broker, observer_id: str) -> Reach:
    """Fetch only the configured station's aggregate reach, without following redirects."""
    station = _key(observer_id)
    if not station or broker not in BROKERS:
        raise ValueError("invalid reach settings")
    conn = http.client.HTTPSConnection(broker.analyzer, timeout=3)
    try:
        conn.request("GET", f"/api/nodes/{station}/reach?days=1",
                     headers={"Accept": "application/json", "User-Agent": "meshtop"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("reach unavailable")
        body = response.read(262145)
    finally:
        conn.close()
    if len(body) > 262144:
        raise ValueError("oversize reach response")
    return _summary(json.loads(body), station)
