"""The endpoint and persistence records printed at Rust server startup."""
import re
from dataclasses import dataclass

ENDPOINT_RE = re.compile(
    r"login=127\.0\.0\.1:(\d+) world=127\.0\.0\.1:(\d+) zone=127\.0\.0\.1:(\d+) zone_id=(\d+)"
)


@dataclass(frozen=True)
class Endpoints:
    login: int
    world: int
    zone: int
    zone_id: int
    raw: str


@dataclass(frozen=True)
class Load:
    raw: str
    outcome: str
    character: str
    zone: int
    xyz: tuple[float, float, float]
    heading: int


def startup(text: str) -> tuple[Endpoints, Load] | None:
    lines = text.split("\n")
    if len(lines) < 3:
        return None
    endpoint = ENDPOINT_RE.fullmatch(lines[0])
    load = re.fullmatch(
        r"persistence attempt=none stage=load outcome=(seeded|ok) character=(\S+) zone=(\d+) "
        r"x=(-?[\d.]+) y=(-?[\d.]+) z=(-?[\d.]+) heading=(\d+)", lines[1])
    if not endpoint or not load:
        raise ValueError(f"unexpected server startup records: {lines[:2]}")
    return (Endpoints(*map(int, endpoint.groups()), raw=lines[0]),
            Load(lines[1], load[1], load[2], int(load[3]), tuple(map(float, load.groups()[3:6])), int(load[7])))
