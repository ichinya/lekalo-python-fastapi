from typing import Annotated, Literal, Optional, TypeAlias

from pydantic import ConfigDict, Field, StrictBool

from .base import EntityBase, OrderStatus

SkuCode: TypeAlias = Annotated[
    str,
    Field(min_length=3, max_length=16, pattern="^[A-Z0-9-]+$"),
]


class Address(EntityBase):
    city: str = Field(..., min_length=2, max_length=80)
    postal_code: Optional[str] = None


class CreateOrder(EntityBase):
    model_config = ConfigDict(strict=False)
    sku: SkuCode
    qty: int = Field(1, ge=1, le=100, multiple_of=1, validation_alias="orderQty")
    is_rush: StrictBool = False
    active: bool = True
    discount: float = Field(0.0, ge=0.0, lt=1.0)
    note: Optional[str] = None
    channel: Literal["web", "api"] = "web"
    status: OrderStatus = OrderStatus.OPEN
    shipping: Address
    tags: list[str] = []


class StrictOrderOut(EntityBase):
    model_config = ConfigDict(strict=True)
    total: int = Field(..., ge=0, serialization_alias="orderTotal")
    paid: bool
