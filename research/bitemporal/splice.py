"""Full-proof ablation: reuse individual steps, but scan queries and priority bands."""

from bisect import bisect_left
from operator import attrgetter

from model import Event, Proof
from naive import Panel, _check, _match, _resolve


class Splice(Panel):
    """Retain the naive comparator's condition checks and verdict, no RP-4 imports."""

    def update(self, *changes: Event, rebuild: bool = False):
        if rebuild:
            raise ValueError("this control measures splice updates only")
        log = self.log.append(*changes)
        output = []
        evaluated = 0
        for prior in self.proofs:
            q, steps = prior.query, prior.steps
            for event in changes:
                if not _match(event, q):
                    continue
                new = _check(event, q)
                pos = bisect_left(steps, event.slot, key=attrgetter("rule.slot"))
                occupied = pos < len(steps) and steps[pos].rule.slot == event.slot
                steps = steps[:pos] + (new,) + steps[pos + int(occupied) :]
                evaluated += 1
            status = prior.status if steps is prior.steps else _resolve(q, steps)
            output.append(Proof(q, changes[0].recorded, status, steps))
        return Splice(log, tuple(output)), evaluated
