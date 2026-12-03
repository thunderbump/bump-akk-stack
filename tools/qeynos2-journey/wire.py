"""Wire evidence from the external observer.

Delivery is a client ACK datagram seen on the wire (``evidence: wire_observed``).
The known-traffic control is ``observer.self_check``.
"""

from __future__ import annotations

import observer as obs


class ObserverSource:
    mode = "observer"

    def __init__(self, zone_port: int, character: str):
        self.observer = obs.Observer(zone_port, character)

    @property
    def error(self):
        return self.observer.error

    @property
    def rows(self) -> list[dict]:
        return self.observer.rows

    def correlate(self, selected: list[dict]) -> list[dict]:
        acks = [r for r in self.observer.rows if r["direction"] == "client_to_server" and "ACK" in r]
        proof = obs.correlate({"error": None, "rows": selected + acks})
        for item in proof:
            item["evidence"] = "wire_observed"
        return proof

    def snapshot(self) -> dict:
        return self.observer.stop()
