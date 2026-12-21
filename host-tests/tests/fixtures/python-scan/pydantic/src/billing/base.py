from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel as PydanticBase, Field, PrivateAttr, StrictInt


class OrderStatus(StrEnum):
    OPEN = "open"
    PAID = "paid"
    CANCELLED = "cancelled"


class EntityBase(PydanticBase):
    kind_tag: ClassVar[str] = "entity"
    _internal: str = PrivateAttr(default="ignored")
    id: StrictInt = Field(..., ge=1, alias="entityId", description="Stable numeric identifier")
