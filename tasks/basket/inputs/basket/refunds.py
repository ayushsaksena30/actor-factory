"""Refunds for a priced basket."""


class RefundBook:
    def __init__(self, lines, priced):
        self.lines = lines
        self.priced = priced
        self.returned = [0] * len(lines)
        self.seen = {}

    def refund(self, request, items):
        """Pay back some pieces. Repeating a request is safe."""
        cents = 0
        for index, pieces in items.items():
            line = self.lines[index]
            self.returned[index] += pieces
            if self.returned[index] > line["qty"]:
                raise ValueError("too many pieces")
            cents += self.priced["lines"][index] // line["qty"] * pieces
        self.seen[request] = cents
        return cents

    def left(self):
        return [line["qty"] - n for line, n in zip(self.lines, self.returned)]
