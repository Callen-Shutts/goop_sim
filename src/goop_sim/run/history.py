"""Undo/redo for plant layout edits (place, move, pipe, unpipe, return to inventory).

Only the layout is restored: which units are placed and where, the pipes, and the inventory
order. Process state (tank contents, flows) is not rewound; a unit that goes back to the
inventory is emptied, as it would be by hand. Money isn't rewound either, so buying or selling a
unit is written into every step (`bought`, `sold`): undo never takes back a purchase or a sale.
"""

from goop_sim.run.state import RunState

LIMIT = 100


class History:
    def __init__(self, run: RunState, limit: int = LIMIT):
        self.run = run
        self.limit = limit
        self.undo_stack: list = []
        self.redo_stack: list = []

    def snapshot(self):
        net = self.run.net
        return ([(eq, eq.pos) for eq in net.equipment], list(net.pipes), list(self.run.inventory))

    def push(self, snap) -> None:
        """Record `snap` (taken just before an edit) as an undo point."""
        self.undo_stack.append(snap)
        del self.undo_stack[: -self.limit]
        self.redo_stack.clear()

    def record(self) -> None:
        self.push(self.snapshot())

    def bought(self, eq) -> None:
        """`eq` was just added to the inventory: every step has it there."""
        for _placed, _pipes, inventory in self.undo_stack + self.redo_stack:
            inventory.append(eq)

    def sold(self, eq) -> None:
        """`eq` is gone for good: no step has it, or a pipe to it."""
        for placed, pipes, inventory in self.undo_stack + self.redo_stack:
            placed[:] = [(e, pos) for e, pos in placed if e is not eq]
            pipes[:] = [p for p in pipes if eq not in (p.out.equipment, p.into.equipment)]
            inventory[:] = [e for e in inventory if e is not eq]

    def undo(self) -> bool:
        if not self.undo_stack:
            return False
        self.redo_stack.append(self.snapshot())
        self._restore(self.undo_stack.pop())
        return True

    def redo(self) -> bool:
        if not self.redo_stack:
            return False
        self.undo_stack.append(self.snapshot())
        self._restore(self.redo_stack.pop())
        return True

    def _restore(self, snap) -> None:
        placed, pipes, inventory = snap
        net = self.run.net
        was_placed = set(net.equipment)
        net.equipment = [eq for eq, _pos in placed]
        for eq, pos in placed:
            eq.pos = pos
        net.pipes = list(pipes)
        self.run.inventory[:] = inventory
        for eq in inventory:
            if eq in was_placed:
                eq.reset()
            eq.pos = None
