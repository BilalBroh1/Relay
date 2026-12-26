# Relay

A payment simulator with three FastAPI workers, a PostgreSQL ledger and shared Redis request counters. All balances are fictional USD. No bank connections or API keys are required.

![Relay dashboard and transaction history](dashboard.png)

## Run locally

Install Docker Desktop or Docker Engine with Compose v2. In the project root run

```sh
docker compose up --build -d
```

Open [Relay](http://localhost:3100) or the [interactive API docs](http://localhost:3100/docs). Stop with `docker compose down`. PostgreSQL keeps its data in a named volume. The initial balances are $15,000 in Operating, $6,500 in Payroll and $3,500 in Reserve.

## Try the race

1. Keep Operating → Payroll and $125.00 selected. Click **Run 10 simultaneous requests** once. The browser sends ten HTTP requests with one new key.
2. Expect one settlement, nine replays and $125 moved. The accounts still total $25,000. Click a replay to inspect the original transfer ID, worker and debit and credit entries.
3. Click **Retry** to resubmit the last payment with its existing key. The balances stay unchanged. Send payment and Run 10 each generate a fresh key on every click.
4. Try sending $30,000 from Reserve. The decline is recorded without moving funds.

## API

```sh
curl http://localhost:3100/api/transfers \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: order-482' \
  -d '{"source":"1001","destination":"1002","cents":12500}'
```

Repeat the request to replay the original result. Change the amount with the same key to get HTTP 409. Use a new key for a new intent, including after a decline. Valid amounts range from 1 to 100,000,000 integer cents. A business decline returns 422. Retry a timeout or 503 with the original key and body.

| GET route | Result |
|---|---|
| /api/accounts | Balances and reconciliation flags |
| /api/transfers/{id} | Transfer and posted entries |
| /api/audit | Latest 100 events, optionally pass the lowest seq as `?before=...` for older events |
| /api/dashboard | Consistent PostgreSQL snapshot and Redis activity for the current clock minute |

## Correctness model

PostgreSQL serializes competing inserts on a unique request key. A duplicate waits for the first transaction to finish before reading its result. Each new transfer locks both account rows in ID order, checks funds, updates balances and records equal and opposite ledger entries. The transfer, entries and audit record commit together. A database constraint rejects negative balances. Reconciliation compares each balance with its opening amount plus signed entries.

The service retries operational database failures up to three attempts with exponential backoff. Losing a response after commit can produce another audit event while the original movement remains unique. Redis counts incoming validated requests across workers and expires old buckets. Counter failures degrade the metric while PostgreSQL retains the idempotency records.

## Tests

With the image built, run

```sh
docker compose run --rm api python -m pytest -q -p no:cacheprovider
```

Tests launch a separate three-worker API using a temporary PostgreSQL schema and Redis database 14. GitHub Actions runs the same suite on pushes and pull requests.

| Scenario | Expected result |
|---|---|
| 24 requests with one key | One settlement, 23 replays, one pair of entries |
| 24 distinct keys spending the entire same balance | One success, 23 declines |
| 24 simultaneous opposing transfers | All settle, net change zero |
| Connection loss immediately after commit | Retry retrieves the original result |
| Forced failure during credit posting | Debit and transfer roll back together |

Additional checks cover conflicting payloads, invalid inputs, retry limits and Redis failure handling.

## Scope

This is a local, single-currency sandbox with a shared database and no user authentication. Keep it on loopback. Idempotency depends on clients reusing the same key for the same intent. The audit log covers processed attempts, including replays, declines and conflicts. Schema validation failures never reach the ledger. The simulator does not implement external settlement or multi-region consensus.
