-- JARVIS initial schema
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT,
    source TEXT DEFAULT 'local',
    summary TEXT DEFAULT '',
    summarized_upto INTEGER DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT,
    agent TEXT,
    origin TEXT,
    meta TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL,
    stage TEXT,
    origin TEXT,
    conversation_id TEXT,
    plan TEXT,
    steps TEXT,
    active_agent TEXT,
    result TEXT,
    error TEXT,
    dedupe_key TEXT,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at);

CREATE TABLE IF NOT EXISTS agent_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    task_id TEXT,
    request_id TEXT,
    kind TEXT,
    summary TEXT,
    detail TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_activity_ts ON agent_activity(created_at);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL,
    project TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    importance INTEGER DEFAULT 3,
    source TEXT DEFAULT 'user',
    pinned INTEGER DEFAULT 0,
    access_count INTEGER DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_accessed REAL,
    expires_at REAL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content, tags, project, content='memories', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, tags, project) VALUES (new.id, new.content, new.tags, new.project);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, tags, project) VALUES ('delete', old.id, old.content, old.tags, old.project);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, tags, project) VALUES ('delete', old.id, old.content, old.tags, old.project);
    INSERT INTO memories_fts(rowid, content, tags, project) VALUES (new.id, new.content, new.tags, new.project);
END;

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    args TEXT,
    risk TEXT,
    reason TEXT,
    summary TEXT,
    agent TEXT,
    task_id TEXT,
    origin TEXT,
    status TEXT NOT NULL,
    decided_by TEXT,
    created_at REAL NOT NULL,
    decided_at REAL
);

CREATE TABLE IF NOT EXISTS permission_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool TEXT NOT NULL,
    scope TEXT NOT NULL,
    scope_id TEXT,
    decision TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT,
    origin TEXT,
    action TEXT NOT NULL,
    target TEXT,
    risk TEXT,
    outcome TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);

CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scopes TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_seen REAL,
    last_ip TEXT,
    user_agent TEXT,
    revoked INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS pairing_codes (
    code_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used INTEGER DEFAULT 0,
    attempts INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    path TEXT NOT NULL UNIQUE,
    kind TEXT,
    description TEXT DEFAULT '',
    tags TEXT DEFAULT '',
    meta TEXT,
    created_at REAL NOT NULL,
    indexed_at REAL
);

CREATE TABLE IF NOT EXISTS project_files (
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    lang TEXT,
    size INTEGER,
    lines INTEGER,
    mtime REAL,
    symbols TEXT,
    imports TEXT,
    PRIMARY KEY (project_id, path)
);

CREATE TABLE IF NOT EXISTS bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    project_path TEXT,
    command TEXT,
    cwd TEXT,
    env_file TEXT,
    systemd_unit TEXT,
    systemd_scope TEXT DEFAULT 'user',
    docker_container TEXT,
    log_path TEXT,
    auto_restart INTEGER DEFAULT 0,
    start_on_launch INTEGER DEFAULT 0,
    health TEXT,
    enabled INTEGER DEFAULT 1,
    meta TEXT,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER REFERENCES bots(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_bot_events ON bot_events(bot_id, ts);

CREATE TABLE IF NOT EXISTS updates (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT,
    diff TEXT,
    files TEXT,
    status TEXT NOT NULL,
    critical INTEGER DEFAULT 0,
    checkpoint TEXT,
    test_output TEXT,
    author TEXT,
    created_at REAL NOT NULL,
    applied_at REAL,
    rolled_back_at REAL
);

CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    source TEXT,
    message TEXT,
    detail TEXT,
    resolved INTEGER DEFAULT 0,
    resolution TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    level TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT,
    category TEXT,
    read INTEGER DEFAULT 0,
    count INTEGER DEFAULT 1,
    meta TEXT
);
CREATE INDEX IF NOT EXISTS idx_notifications_ts ON notifications(ts);

CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    model TEXT,
    agent TEXT,
    conversation_id TEXT,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage(ts);

CREATE TABLE IF NOT EXISTS metrics (
    ts REAL NOT NULL,
    key TEXT NOT NULL,
    value REAL
);
CREATE INDEX IF NOT EXISTS idx_metrics_key_ts ON metrics(key, ts);

CREATE TABLE IF NOT EXISTS cleanup_reports (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    scope TEXT,
    summary TEXT,
    items TEXT,
    status TEXT NOT NULL,
    result TEXT
);

CREATE TABLE IF NOT EXISTS file_backups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    original_path TEXT NOT NULL,
    backup_path TEXT NOT NULL,
    sha256 TEXT,
    task_id TEXT,
    reason TEXT,
    restored_at REAL
);
CREATE INDEX IF NOT EXISTS idx_file_backups_path ON file_backups(original_path, ts);
