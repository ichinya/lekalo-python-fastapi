from .schemas import CreateOrder, StrictOrderOut


def create_order(payload: CreateOrder) -> StrictOrderOut:
    """Create an order from a typed Pydantic request body."""
    return StrictOrderOut(id=payload.id, total=payload.qty, paid=payload.is_rush)
