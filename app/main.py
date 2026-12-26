import os
import time
from contextlib import asynccontextmanager
from uuid import UUID

import psycopg
from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from redis import Redis, RedisError

from . import ledger

cache = Redis.from_url(
    os.environ["REDIS_URL"], socket_timeout=0.3, socket_connect_timeout=0.3
)


def traffic(increment=False):
    bucket = f"relay:requests:{int(time.time()) // 60}"
    try:
        if increment:
            return cache.pipeline().incr(bucket).expire(bucket, 120).execute()[0]
        return int(cache.get(bucket) or 0)
    except RedisError:
        return None


@asynccontextmanager
async def lifespan(app):
    ledger.initialize()
    yield
    cache.close()


app = FastAPI(title="Relay • Payment simulator", lifespan=lifespan)


@app.exception_handler(psycopg.OperationalError)
async def unavailable(request, exc):
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {"detail": "Database unavailable. Retry with the same key."},
        503,
        headers={"Retry-After": "1"},
    )


@app.post("/api/transfers")
def transfer(
    payment: ledger.Payment,
    response: Response,
    idempotency_key: str = Header(pattern=r"^[a-zA-Z0-9_-]{1,100}$"),
):
    traffic(True)
    result = ledger.process(idempotency_key, payment)
    if result["outcome"] == "conflict":
        raise HTTPException(409, "Key already used for another payment")
    if result["status"] == "declined":
        response.status_code = 422
    return result


@app.get("/api/transfers/{transfer_id}")
def detail(transfer_id: UUID):
    with ledger.connect() as db:
        transfer = db.execute(
            "SELECT * FROM transfers WHERE id=%s", (transfer_id,)
        ).fetchone()
        if not transfer:
            raise HTTPException(404, "Unknown transfer")
        entries = db.execute(
            "SELECT * FROM entries WHERE transfer_id=%s ORDER BY delta", (transfer_id,)
        ).fetchall()
        return {**transfer, "entries": entries}


@app.get("/api/dashboard")
def dashboard():
    return {**ledger.snapshot(), "requests_this_minute": traffic()}


@app.get("/api/accounts")
def accounts():
    return ledger.snapshot()["accounts"]


@app.get("/api/audit")
def audit(before: int | None = None):
    with ledger.connect() as db:
        return db.execute(
            "SELECT * FROM audit WHERE seq < COALESCE(%s,9223372036854775807) ORDER BY seq DESC LIMIT 100",
            (before,),
        ).fetchall()


app.mount("/", StaticFiles(directory="app/static", html=True))
