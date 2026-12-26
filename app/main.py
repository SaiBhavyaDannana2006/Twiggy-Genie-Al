import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import agent, auth, commerce
from .db import init_db
from .mcp_server import mcp

init_db()
mcp_app = mcp.streamable_http_app()  # serves the /mcp route


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)


@app.exception_handler(commerce.CommerceError)
async def commerce_error(_: Request, e: commerce.CommerceError):
    return JSONResponse({"detail": str(e)}, status_code=409)


@app.exception_handler(ValueError)
async def value_error(_: Request, e: ValueError):
    return JSONResponse({"detail": str(e)}, status_code=422)


def current_user(authorization: str | None = Header(None)) -> int:
    uid = auth.user_from_token(authorization)
    if uid is None:
        raise HTTPException(401, "Missing or invalid bearer token")
    return uid


class Profile(BaseModel):
    diet: str
    allergens: list[str] = []
    city: str
    budget: int = Field(500, gt=0)


class Signup(Profile):
    email: str = Field(min_length=3, pattern=r".+@.+")
    password: str = Field(min_length=8, max_length=72)
    address: str = Field("", max_length=300)
    lat: float | None = None
    lng: float | None = None


class Login(BaseModel):
    email: str
    password: str = Field(max_length=72)


class CartChange(BaseModel):
    dish_id: str
    quantity: int = 1
    mode: str = "add"


class Preview(BaseModel):
    max_total: int | None = None


class Place(BaseModel):
    confirmation_id: str
    user_reconfirmed: bool = False


class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


@app.post("/api/eval/token")
def eval_token(p: Profile):
    return {"token": auth.eval_user(p.diet, p.allergens, p.city, p.budget)}


@app.post("/api/auth/signup")
def signup(p: Signup):
    user = auth.create_user(p.email, p.password, p.city, p.diet, p.allergens, p.budget,
                            p.address, p.lat, p.lng)
    return {"token": auth.make_token(user.id)}


@app.post("/api/auth/login")
def log_in(p: Login):
    user = auth.login(p.email, p.password)
    if not user:
        raise HTTPException(401, "Wrong email or password")
    return {"token": auth.make_token(user.id)}


@app.get("/api/restaurants")
def restaurants(uid: int = Depends(current_user), query: str | None = None,
                cuisine: str | None = None, veg_only: bool = False, max_price: int | None = None,
                min_rating: float | None = None, max_eta_minutes: int | None = None):
    return commerce.search(uid, query, cuisine, veg_only, max_price, min_rating, max_eta_minutes, limit=20)


@app.get("/api/restaurants/{rid}/menu")
def get_menu(rid: str, uid: int = Depends(current_user)):
    return commerce.menu(uid, rid)


@app.get("/api/cart")
def cart(uid: int = Depends(current_user)):
    return commerce.view_cart(uid)


@app.post("/api/cart")
def change_cart(c: CartChange, uid: int = Depends(current_user)):
    return commerce.add_to_cart(uid, c.dish_id, c.quantity, c.mode)


@app.post("/api/orders/preview")
def preview(p: Preview, uid: int = Depends(current_user)):
    return commerce.preview_order(uid, p.max_total)


@app.post("/api/orders")
def place(p: Place, uid: int = Depends(current_user)):
    return commerce.place_order(uid, p.confirmation_id, p.user_reconfirmed)


@app.get("/api/orders/{oid}")
def track(oid: str, uid: int = Depends(current_user)):
    return commerce.track_order(uid, oid)


@app.post("/api/orders/{oid}/cancel")
def cancel(oid: str, uid: int = Depends(current_user)):
    return commerce.cancel_order(uid, oid)


def root_cause(e: BaseException) -> BaseException:
    """The MCP client wraps failures in ExceptionGroup; dig out the real one."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def friendly(e: BaseException) -> str:
    if isinstance(e, httpx.TimeoutException):
        return "The AI model timed out while responding. Please try again in a moment."
    if isinstance(e, httpx.NetworkError):
        return "Could not connect to the AI model. Please check your connection and try again."
    if "LLM error 429" in str(e):
        return "The AI model's rate limit was reached. Wait a minute and try again."
    return f"{type(e).__name__}: {e}"[:300]


def sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


@app.get("/api/orders/{oid}/events")
async def order_events(oid: str, uid: int = Depends(current_user)):
    commerce.track_order(uid, oid)  # ownership check before the stream starts

    async def stream():
        last = None
        while last not in ("DELIVERED", "CANCELLED"):
            status = commerce.track_order(uid, oid)["status"]
            if status != last:
                last = status
                yield sse({"order_id": oid, "status": status})
            await asyncio.sleep(2)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.post("/api/chat")
async def chat(c: Chat, authorization: str = Header(...), uid: int = Depends(current_user)):
    token = authorization.split(" ", 1)[1]

    async def stream():
        try:
            async for event in agent.run_turn(uid, token, c.message):
                yield sse(event)
        except Exception as e:  # show the failure in the chat instead of a dead stream
            agent.session_for(uid)["messages"].clear()
            cause = root_cause(e)
            logging.getLogger("uvicorn.error").error("chat failed", exc_info=cause)
            yield sse({"type": "error", "text": friendly(cause)})

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def home():
    return FileResponse(Path(__file__).resolve().parent.parent / "static" / "index.html")


app.router.routes.extend(mcp_app.routes)
