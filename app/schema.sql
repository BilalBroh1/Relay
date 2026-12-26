CREATE TABLE IF NOT EXISTS accounts (
    id text PRIMARY KEY,
    name text NOT NULL,
    opening bigint NOT NULL CHECK (opening >= 0),
    balance bigint NOT NULL CHECK (balance >= 0)
);
INSERT INTO accounts VALUES
    ('1001','Operating',1500000,1500000),
    ('1002','Payroll',650000,650000),
    ('1003','Reserve',350000,350000)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS transfers (
    id uuid PRIMARY KEY,
    request_key text UNIQUE NOT NULL,
    source text NOT NULL,
    destination text NOT NULL,
    cents bigint NOT NULL CHECK (cents > 0),
    status text NOT NULL CHECK (status IN ('pending','settled','declined')),
    reason text,
    CHECK (source <> destination)
);
CREATE TABLE IF NOT EXISTS entries (
    transfer_id uuid REFERENCES transfers,
    account text REFERENCES accounts,
    delta bigint NOT NULL CHECK (delta <> 0),
    balance_after bigint NOT NULL CHECK (balance_after >= 0),
    PRIMARY KEY (transfer_id, account)
);
CREATE TABLE IF NOT EXISTS audit (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    transfer_id uuid NOT NULL REFERENCES transfers,
    outcome text NOT NULL,
    worker int NOT NULL,
    source text NOT NULL,
    destination text NOT NULL,
    cents bigint NOT NULL
);
