import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import httpx
import pytest
from psycopg import sql

from app import ledger


@pytest.fixture(scope="module")
def api():
    schema = "test_" + uuid4().hex
    with ledger.connect() as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    env = {
        **os.environ,
        "PGOPTIONS": f"-c search_path={schema}",
        "REDIS_URL": os.environ["REDIS_URL"].rsplit("/", 1)[0] + "/14",
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--workers",
            "3",
            "--port",
            "3123",
            "--no-access-log",
        ],
        env=env,
    )
    try:
        with httpx.Client(base_url="http://127.0.0.1:3123/api/", timeout=15) as client:
            for _ in range(100):
                try:
                    if client.get("accounts").is_success:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("API startup failed")
            client.test_schema = schema
            yield client
    finally:
        proc.terminate()
        proc.wait(timeout=15)
        with ledger.connect() as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def send(api, key, cents=1250, source="1001", destination="1002"):
    return api.post(
        "transfers",
        json=dict(source=source, destination=destination, cents=cents),
        headers={"Idempotency-Key": key},
    )


def race(fn, n=24):
    barrier = Barrier(n)

    def task(i):
        barrier.wait(timeout=10)
        return fn(i)

    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(task, range(n)))


def balances(api):
    accounts = api.get("accounts").json()
    assert all(a["balance"] >= 0 and a["reconciled"] for a in accounts)
    assert sum(a["balance"] for a in accounts) == 2500000
    return [a["balance"] for a in accounts]


def test_duplicate_race(api):
    a, b, c = balances(api)
    results = race(lambda i: send(api, "duplicate"))
    assert all(r.status_code == 200 for r in results)
    assert sum(r.json()["outcome"] == "replay" for r in results) == 23
    ids = {r.json()["id"] for r in results}
    assert len(ids) == 1
    tid = ids.pop()
    assert [e["delta"] for e in api.get(f"transfers/{tid}").json()["entries"]] == [
        -1250,
        1250,
    ]
    assert balances(api) == [a - 1250, b + 1250, c]
    events = [e for e in api.get("audit").json() if e["transfer_id"] == tid]
    assert len(events) == 24
    assert api.get("dashboard").json()["requests_this_minute"] is not None


def test_competing_spend(api):
    a, b, c = balances(api)
    results = race(lambda i: send(api, f"spend{i}", c, "1003", "1001"))
    assert sorted(r.status_code for r in results) == [200] + [422] * 23
    assert balances(api) == [a + c, b, 0]
    declined = next(r.json() for r in results if r.status_code == 422)
    assert send(api, "refund", c, "1001", "1003").status_code == 200
    assert send(api, declined["request_key"], c, "1003", "1001").status_code == 422
    assert balances(api) == [a, b, c]


def test_opposing_directions(api):
    before = balances(api)
    results = race(
        lambda i: send(
            api, f"pair{i}", 100, *(("1001", "1002") if i % 2 else ("1002", "1001"))
        )
    )
    assert all(r.status_code == 200 for r in results)
    assert balances(api) == before


def test_conflict_and_invalid(api):
    a, b, c = balances(api)
    assert send(api, "fixed").status_code == 200
    assert send(api, "fixed", 1).status_code == 409
    for value in (0, -1, 1.2, True):
        assert send(api, "invalid", value).status_code == 422
    assert send(api, "same", source="1002").status_code == 422
    assert send(api, "unknown", destination="9999").status_code == 422
    assert balances(api) == [a - 1250, b + 1250, c]


def test_transient_retry(monkeypatch):
    calls = []

    def fail():
        calls.append(1)
        raise ledger.psycopg.OperationalError()

    monkeypatch.setattr(ledger, "connect", fail)
    with pytest.raises(ledger.psycopg.OperationalError):
        ledger.process(
            "retry", ledger.Payment(source="1001", destination="1002", cents=100)
        )
    assert len(calls) == 3


def test_lost_commit_response(api, monkeypatch):
    from contextlib import contextmanager

    monkeypatch.setenv("PGOPTIONS", f"-c search_path={api.test_schema}")
    connect = ledger.connect
    attempts = []

    @contextmanager
    def unreliable():
        with connect() as db:
            yield db
        attempts.append(1)
        if len(attempts) == 1:
            raise ledger.psycopg.OperationalError("connection lost after commit")

    before = balances(api)
    monkeypatch.setattr(ledger, "connect", unreliable)
    payment = ledger.Payment(source="1001", destination="1002", cents=500)
    result = ledger.process("lost", payment)
    assert len(attempts) == 2 and result["outcome"] == "replay"
    assert balances(api) == [before[0] - 500, before[1] + 500, before[2]]


def test_mid_transfer_rollback(api, monkeypatch):
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={api.test_schema}")
    before = balances(api)
    payment = ledger.Payment(source="1001", destination="1002", cents=250)
    with pytest.raises(ledger.psycopg.errors.CheckViolation):
        with ledger.connect() as db:
            db.execute(
                "ALTER TABLE entries ADD CONSTRAINT reject_credit CHECK (delta < 0) NOT VALID"
            )
            ledger.record(db, "rollback", payment)
    assert balances(api) == before
    with ledger.connect() as db:
        assert not db.execute(
            "SELECT id FROM transfers WHERE request_key='rollback'"
        ).fetchone()
    assert send(api, "rollback", 250).json()["outcome"] == "settled"


def test_redis_outage(monkeypatch):
    from app import main

    def offline(*args):
        raise main.RedisError()

    monkeypatch.setattr(main.cache, "get", offline)
    monkeypatch.setattr(main.cache, "pipeline", offline)
    assert main.traffic() is None
    assert main.traffic(True) is None
