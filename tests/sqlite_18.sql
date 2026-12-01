-- The SQLite layout of release 1.19 (schema 18), the last one: what `sqlite3 pauta.db .schema`
-- prints for a file made by that release. `pauta import-sqlite` reads files of this layout;
-- tests/unit/test_importer.py builds one from it.
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE account (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, handle TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL DEFAULT '', is_admin INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0, session_gen INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT (datetime('now')), whatsapp TEXT NOT NULL DEFAULT '',
    start TEXT NOT NULL DEFAULT ''
);
CREATE TABLE passkey (
    id TEXT PRIMARY KEY, account INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    public_key BLOB NOT NULL, sign_count INTEGER NOT NULL DEFAULT 0, transports TEXT,
    created TEXT NOT NULL DEFAULT (datetime('now')), last_used TEXT,
    rp_id TEXT NOT NULL DEFAULT '', label TEXT NOT NULL DEFAULT ''
);
CREATE TABLE invite (
    token_hash TEXT PRIMARY KEY, admin INTEGER NOT NULL DEFAULT 0,
    max_uses INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0, expires REAL NOT NULL,
    created_by INTEGER, created TEXT NOT NULL DEFAULT (datetime('now')),
    account INTEGER REFERENCES account(id)
);
CREATE TABLE client (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, segment TEXT NOT NULL DEFAULT '',
    contact TEXT NOT NULL DEFAULT '', whatsapp TEXT NOT NULL DEFAULT '',
    instagram TEXT NOT NULL DEFAULT '', ad_account TEXT NOT NULL DEFAULT '',
    access TEXT NOT NULL DEFAULT 'Pendente', drive_url TEXT NOT NULL DEFAULT '',
    ads_page TEXT NOT NULL DEFAULT '',
    since TEXT, state TEXT NOT NULL DEFAULT 'Ativo', notes TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL DEFAULT (datetime('now')),
    updated TEXT NOT NULL DEFAULT (datetime('now'))
, billed INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX client_name ON client(name COLLATE NOCASE);
CREATE TABLE request (
    id INTEGER PRIMARY KEY, client INTEGER NOT NULL REFERENCES client(id),
    kind TEXT NOT NULL DEFAULT '', what TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '',
    audience TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '', budget REAL,
    balance TEXT NOT NULL DEFAULT '', creatives_url TEXT NOT NULL DEFAULT '', due TEXT,
    priority TEXT NOT NULL DEFAULT 'Média', status TEXT NOT NULL DEFAULT 'todo',
    missing TEXT NOT NULL DEFAULT '', done_on TEXT, campaign_url TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '', assignee INTEGER REFERENCES account(id),
    created_by INTEGER REFERENCES account(id),
    created TEXT NOT NULL DEFAULT (datetime('now')),
    updated TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX request_client ON request(client);
CREATE TABLE event (
    id INTEGER PRIMARY KEY, request INTEGER NOT NULL REFERENCES request(id) ON DELETE CASCADE,
    account INTEGER REFERENCES account(id), at TEXT NOT NULL DEFAULT (datetime('now')),
    kind TEXT NOT NULL, text TEXT NOT NULL DEFAULT ''
);
CREATE INDEX event_request ON event(request);
CREATE TABLE file (
    id INTEGER PRIMARY KEY, request INTEGER NOT NULL REFERENCES request(id) ON DELETE CASCADE,
    item TEXT NOT NULL, folder TEXT NOT NULL DEFAULT '', name TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0, mime TEXT NOT NULL DEFAULT '',
    account INTEGER REFERENCES account(id),
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX file_request ON file(request);
CREATE TABLE option (
    list TEXT NOT NULL, value TEXT NOT NULL, pos INTEGER NOT NULL, PRIMARY KEY (list, value)
);
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE billing (
    id INTEGER PRIMARY KEY, client INTEGER NOT NULL REFERENCES client(id) ON DELETE CASCADE,
    cents INTEGER NOT NULL, currency TEXT NOT NULL DEFAULT 'BRL',
    started TEXT, ended TEXT,
    created_by INTEGER REFERENCES account(id),
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX billing_client ON billing(client, ended);
CREATE TABLE payment (
    id INTEGER PRIMARY KEY, client INTEGER NOT NULL REFERENCES client(id) ON DELETE CASCADE,
    billing INTEGER REFERENCES billing(id) ON DELETE SET NULL,
    paid_on TEXT NOT NULL, cents INTEGER NOT NULL,
    method TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
    recorded_by INTEGER REFERENCES account(id),
    created TEXT NOT NULL DEFAULT (datetime('now')),
    voided_by INTEGER REFERENCES account(id), voided_at TEXT
);
CREATE INDEX payment_client ON payment(client, paid_on);
CREATE TABLE meta_account (
    account_id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'BRL', status INTEGER NOT NULL DEFAULT 0,
    client INTEGER REFERENCES client(id) ON DELETE SET NULL, seen TEXT,
    created TEXT NOT NULL DEFAULT (datetime('now')),
    business_id TEXT NOT NULL DEFAULT '', timezone_name TEXT NOT NULL DEFAULT ''
);
CREATE INDEX meta_account_client ON meta_account(client);
CREATE TABLE campaign (
    id INTEGER PRIMARY KEY, client INTEGER REFERENCES client(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL DEFAULT '', meta_id TEXT UNIQUE,
    name TEXT NOT NULL DEFAULT '', objective TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'active', effective_status TEXT NOT NULL DEFAULT '',
    started TEXT, ended TEXT,
    request INTEGER UNIQUE REFERENCES request(id) ON DELETE SET NULL,
    every_days INTEGER, note TEXT NOT NULL DEFAULT '', last_seen TEXT,
    created_by INTEGER REFERENCES account(id),
    created TEXT NOT NULL DEFAULT (datetime('now')),
    updated TEXT NOT NULL DEFAULT (datetime('now')),
    daily_budget_cents INTEGER, lifetime_budget_cents INTEGER
);
CREATE INDEX campaign_client ON campaign(client);
CREATE INDEX campaign_account ON campaign(account_id);
CREATE TABLE review (
    id INTEGER PRIMARY KEY,
    campaign INTEGER NOT NULL REFERENCES campaign(id) ON DELETE CASCADE,
    "on" TEXT NOT NULL, account INTEGER REFERENCES account(id),
    note TEXT NOT NULL DEFAULT '', snapshot TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX review_campaign ON review(campaign);
CREATE TABLE insight (
    meta_id TEXT NOT NULL, day TEXT NOT NULL,
    spend_cents INTEGER NOT NULL DEFAULT 0, impressions INTEGER NOT NULL DEFAULT 0,
    reach INTEGER NOT NULL DEFAULT 0, link_clicks INTEGER NOT NULL DEFAULT 0,
    actions TEXT NOT NULL DEFAULT '{}', fetched TEXT NOT NULL,
    results INTEGER, result_indicator TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (meta_id, day)
);
CREATE TABLE meta_connection (
    business_id TEXT PRIMARY KEY, business_name TEXT NOT NULL DEFAULT '',
    connected_by INTEGER REFERENCES account(id), connected_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'ok', error TEXT NOT NULL DEFAULT '', last_sync TEXT,
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE meta_log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT (datetime('now')),
    account INTEGER REFERENCES account(id), kind TEXT NOT NULL,
    business_id TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE usage (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, account INTEGER,
    event TEXT NOT NULL, screen TEXT NOT NULL DEFAULT '',
    props TEXT NOT NULL DEFAULT '{}', dev TEXT NOT NULL DEFAULT ''
);
CREATE INDEX usage_at ON usage(at);
CREATE TABLE report_link (
    token TEXT PRIMARY KEY,
    campaign INTEGER NOT NULL REFERENCES campaign(id) ON DELETE CASCADE,
    since TEXT NOT NULL, until TEXT NOT NULL, metrics TEXT NOT NULL DEFAULT '[]',
    reach INTEGER, created TEXT NOT NULL DEFAULT (datetime('now')),
    created_by INTEGER REFERENCES account(id), expires TEXT NOT NULL, revoked TEXT
);
CREATE INDEX report_link_campaign ON report_link(campaign);
CREATE TABLE push_sub (
    id INTEGER PRIMARY KEY,
    account INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL UNIQUE, seen INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE post (
    id INTEGER PRIMARY KEY,
    client INTEGER NOT NULL REFERENCES client(id) ON DELETE CASCADE,
    caption TEXT NOT NULL DEFAULT '', alt_text TEXT NOT NULL DEFAULT '',
    media TEXT NOT NULL, width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'feed', media_type TEXT NOT NULL DEFAULT 'image',
    ig_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft', due TEXT,
    container TEXT NOT NULL DEFAULT '', media_id TEXT NOT NULL DEFAULT '',
    permalink TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
    account INTEGER REFERENCES account(id),
    created TEXT NOT NULL DEFAULT (datetime('now')), updated TEXT, started TEXT,
    published_at TEXT
);
CREATE INDEX post_due ON post(status, due);
CREATE TABLE ig_connection (
    business_id TEXT PRIMARY KEY, business_name TEXT NOT NULL DEFAULT '',
    connected_by INTEGER REFERENCES account(id), connected_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'ok', error TEXT NOT NULL DEFAULT '', expires TEXT
);
CREATE TABLE ig_account (
    ig_id TEXT PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
    business_id TEXT NOT NULL DEFAULT '',
    client INTEGER REFERENCES client(id) ON DELETE SET NULL
);
CREATE INDEX ig_account_client ON ig_account(client);
