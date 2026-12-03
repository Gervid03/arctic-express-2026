-- docs/backend-spec.md §5. Money is integer cents; times are UTC ISO strings.
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, api_key_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active', brief TEXT NOT NULL DEFAULT '', category TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), role TEXT NOT NULL,
  channel TEXT NOT NULL, content TEXT NOT NULL, turn_id INTEGER, meta_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS axes (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
  values_json TEXT NOT NULL DEFAULT '[]', state TEXT NOT NULL DEFAULT 'open', note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL, UNIQUE(project_id, name)
);
CREATE TABLE IF NOT EXISTS constraints (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), kind TEXT NOT NULL,
  value_json TEXT NOT NULL, source_message_id INTEGER, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hypotheses (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), statement TEXT NOT NULL,
  confidence REAL NOT NULL, status TEXT NOT NULL DEFAULT 'open', evidence_json TEXT NOT NULL DEFAULT '{}',
  asked_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
  brand TEXT, model TEXT, variant TEXT, image_url TEXT, attributes_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'candidate', status_reason TEXT, round INTEGER NOT NULL DEFAULT 1,
  added_by_turn INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS offers (
  id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id), shop TEXT NOT NULL,
  url TEXT NOT NULL, title TEXT, price_cents INTEGER, currency TEXT NOT NULL DEFAULT 'EUR',
  was_price_cents INTEGER, lowest_30d_cents INTEGER, sizes_json TEXT NOT NULL DEFAULT '[]',
  in_stock INTEGER, status TEXT NOT NULL DEFAULT 'active', monitor_id TEXT, last_checked_at TEXT,
  created_at TEXT NOT NULL, UNIQUE(product_id, url)
);
CREATE TABLE IF NOT EXISTS price_points (
  id INTEGER PRIMARY KEY, offer_id INTEGER NOT NULL REFERENCES offers(id), observed_at TEXT NOT NULL,
  price_cents INTEGER, was_price_cents INTEGER, in_stock INTEGER, sizes_json TEXT NOT NULL DEFAULT '[]',
  source TEXT NOT NULL, capture_at TEXT
);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), product_id INTEGER REFERENCES products(id),
  author TEXT NOT NULL, text TEXT NOT NULL, snapshot_json TEXT NOT NULL DEFAULT '{}', seen_by_turn INTEGER,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), trigger TEXT NOT NULL,
  trigger_ref TEXT, status TEXT NOT NULL DEFAULT 'running', response_json TEXT, tool_log_json TEXT NOT NULL DEFAULT '[]',
  input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
  started_at TEXT NOT NULL, finished_at TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS feed (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), kind TEXT NOT NULL,
  offer_id INTEGER REFERENCES offers(id), text TEXT NOT NULL, created_at TEXT NOT NULL,
  seen_ui_at TEXT, seen_mcp_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, offer_id INTEGER, payload_json TEXT NOT NULL,
  significant INTEGER NOT NULL DEFAULT 0, reason TEXT, received_at TEXT NOT NULL, processed_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), kind TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}', every_minutes INTEGER NOT NULL, next_run_at TEXT NOT NULL,
  last_run_at TEXT, enabled INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_products_project ON products(project_id, status);
CREATE INDEX IF NOT EXISTS ix_offers_product ON offers(product_id);
CREATE INDEX IF NOT EXISTS ix_points_offer ON price_points(offer_id, observed_at);
CREATE INDEX IF NOT EXISTS ix_messages_project ON messages(project_id, id);
CREATE INDEX IF NOT EXISTS ix_feed_project ON feed(project_id, id);
