"""RP-4 freeze ablation. Only the live row has a mutable positional cache."""

from incremental import Indexed, _Row
from model import Event, Proof, Query


class _OrderedRow(_Row):
    def __init__(self, query: Query):
        super().__init__(query)
        self._positions = {}
        self._ordered = []

    def put(self, event: Event):
        super().put(event)
        # A new slot invalidates the order. Rebuild once after the entire batch.
        if len(self.slots) == len(self._ordered):
            self._ordered[self._positions[event.slot]] = self.slots[event.slot]

    def freeze(self, q: Query, cutoff: int) -> Proof:
        # v0 withdrawals retain their slot. Thus equal length implies equal keys.
        if len(self.slots) != len(self._ordered):
            keys = sorted(self.slots)
            self._positions = {slot: i for i, slot in enumerate(keys)}
            self._ordered = [self.slots[slot] for slot in keys]
        return Proof(q, cutoff, self._decide(q.complete), tuple(self._ordered))


class Ordered(Indexed):
    _row_type = _OrderedRow
