"""Frozen stage purposes and shared Job assignment roles for design-code/2."""

def assignment_role(kind):
    return "review" if kind == "design-review" else kind

