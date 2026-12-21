from fastapi import FastAPI

from .handlers import create_order
from .schemas import StrictOrderOut

app = FastAPI()
app.add_api_route(
    "/orders",
    create_order,
    methods=["POST"],
    response_model=StrictOrderOut,
)
