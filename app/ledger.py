import os
import time
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, model_validator


def connect():
    return psycopg.connect(
        os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=3
    )


def initialize():
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(942701)")
        db.execute(Path(__file__).with_name("schema.sql").read_text())


class Payment(BaseModel):
    source: str = Field(pattern=r"^[0-9]{4}$")
    destination: str = Field(pattern=r"^[0-9]{4}$")
    cents: int = Field(strict=True, gt=0, le=100_000_000)

    @model_validator(mode="after")
    def distinct(self):
        if self.source == self.destination:
            raise ValueError("Select two different accounts")
        return self


def settle(db, tid, p):
    accounts = db.execute(
        """
        SELECT id,balance FROM accounts WHERE id IN (%s,%s)
        ORDER BY id FOR UPDATE
    """,
        (p.source, p.destination),
    ).fetchall()
    balances = {a["id"]: a["balance"] for a in accounts}
    if len(accounts) != 2:
        return "Unknown account"
    if balances[p.source] < p.cents:
        return "Insufficient funds"
    for account, delta in [(p.source, -p.cents), (p.destination, p.cents)]:
        db.execute(
            "UPDATE accounts SET balance=balance+%s WHERE id=%s", (delta, account)
        )
        db.execute(
            "INSERT INTO entries VALUES (%s,%s,%s,%s)",
            (tid, account, delta, balances[account] + delta),
        )
    return None


def record(db, key, p):
    args = (p.source, p.destination, p.cents)
    row = db.execute(
        """
        INSERT INTO transfers VALUES (%s,%s,%s,%s,%s,'pending',NULL)
        ON CONFLICT (request_key) DO NOTHING RETURNING id
    """,
        (uuid4(), key, *args),
    ).fetchone()
    if row:
        reason = settle(db, row["id"], p)
        outcome = "declined" if reason else "settled"
        transfer = db.execute(
            "UPDATE transfers SET status=%s,reason=%s WHERE id=%s RETURNING *",
            (outcome, reason, row["id"]),
        ).fetchone()
    else:
        transfer = db.execute(
            "SELECT * FROM transfers WHERE request_key=%s", (key,)
        ).fetchone()
        original = tuple(transfer[k] for k in ("source", "destination", "cents"))
        outcome = "replay" if original == args else "conflict"
    db.execute(
        """INSERT INTO audit (transfer_id,outcome,worker,source,destination,cents)
                  VALUES (%s,%s,%s,%s,%s,%s)""",
        (transfer["id"], outcome, os.getpid(), *args),
    )
    return {**transfer, "outcome": outcome}


def process(key, p):
    for attempt in range(3):
        try:
            with connect() as db:
                return record(db, key, p)
        except psycopg.OperationalError:
            if attempt == 2:
                raise
            time.sleep(0.05 * 2**attempt)


def snapshot():
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        accounts = db.execute("""
            SELECT a.*, a.balance = a.opening + COALESCE(sum(e.delta),0) AS reconciled
            FROM accounts a LEFT JOIN entries e ON e.account=a.id
            GROUP BY a.id ORDER BY a.id
        """).fetchall()
        metrics = db.execute("""
            SELECT count(*) FILTER (WHERE outcome='settled') AS settled,
                   count(*) FILTER (WHERE outcome='replay') AS replays,
                   count(*) FILTER (WHERE outcome='declined') AS declined
            FROM audit
        """).fetchone()
        events = db.execute("""
            SELECT a.*, t.request_key,t.reason,t.status FROM audit a
            JOIN transfers t ON t.id=a.transfer_id ORDER BY seq DESC LIMIT 100
        """).fetchall()
        return dict(accounts=accounts, events=events, **metrics)
