"""Small, immutable projections. Times are POSIX seconds in UTC."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Packet:
    id: int
    ts: float
    kind: str
    route: str
    rssi: float | None = None
    snr: float | None = None
    duplicate: bool | None = None
    path: tuple[str, ...] | None = None
    channel: str | None = None
    transmitted: bool | None = None


@dataclass(frozen=True, slots=True)
class Node:
    id: str
    name: str
    role: str
    ts: float
    evidence: str
    rssi: float | None = None
    snr: float | None = None


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    ts: float
    channel: str
    sender: str
    text: str
    hops: int | None = None
    path: tuple[str, ...] | None = None
    snr: float | None = None
    evidence: str = "unknown"
