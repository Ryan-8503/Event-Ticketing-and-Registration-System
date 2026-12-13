CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    account TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN (
        'participant', 'organizer', 'checker', 'reviewer', 'admin'
    )),
    name TEXT NOT NULL,
    student_no TEXT UNIQUE,
    college TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    organizer_id INTEGER NOT NULL REFERENCES users(id),
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    location TEXT NOT NULL,
    location_kind TEXT NOT NULL CHECK (location_kind IN ('inside','outside')),
    state TEXT NOT NULL DEFAULT 'draft'
        CHECK (state IN ('draft','first_review','second_review','published','cancelled')),
    version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    label TEXT NOT NULL,
    starts INTEGER NOT NULL,
    ends INTEGER NOT NULL,
    signup_end INTEGER NOT NULL,
    cancel_end INTEGER NOT NULL,
    offer_end INTEGER NOT NULL,
    UNIQUE (event_id, label),
    CHECK (signup_end <= cancel_end AND cancel_end <= starts AND starts < ends),
    CHECK (offer_end <= starts - 1800)
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    label TEXT NOT NULL,
    UNIQUE (event_id, label)
);
CREATE TABLE IF NOT EXISTS ticket_types (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    label TEXT NOT NULL,
    price INTEGER NOT NULL DEFAULT 0 CHECK (price = 0),
    UNIQUE (event_id, label)
);
CREATE TABLE IF NOT EXISTS pools (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    UNIQUE (session_id, category_id)
);
CREATE TABLE IF NOT EXISTS category_conflicts (
    low_id INTEGER NOT NULL REFERENCES categories(id),
    high_id INTEGER NOT NULL REFERENCES categories(id),
    CHECK (low_id < high_id),
    PRIMARY KEY (low_id, high_id)
);
CREATE TABLE IF NOT EXISTS checkers (
    event_id INTEGER NOT NULL REFERENCES events(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    PRIMARY KEY (event_id, user_id)
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id),
    kind TEXT NOT NULL CHECK (kind IN ('publish','update','cancel')),
    proposed TEXT NOT NULL,
    previous_state TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('first','second','approved','rejected')),
    created_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_review
    ON reviews(event_id) WHERE stage IN ('first','second');
CREATE TABLE IF NOT EXISTS decisions (
    review_id INTEGER NOT NULL REFERENCES reviews(id),
    level INTEGER NOT NULL CHECK (level IN (1,2)),
    reviewer_id INTEGER NOT NULL REFERENCES users(id),
    approved INTEGER NOT NULL CHECK (approved IN (0,1)),
    reason TEXT NOT NULL,
    decided_at INTEGER NOT NULL,
    PRIMARY KEY (review_id, level)
);
CREATE TABLE IF NOT EXISTS event_versions (
    event_id INTEGER NOT NULL REFERENCES events(id),
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    published_at INTEGER NOT NULL,
    PRIMARY KEY (event_id, version)
);
CREATE TABLE IF NOT EXISTS registrations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    pool_id INTEGER NOT NULL REFERENCES pools(id),
    name TEXT NOT NULL,
    student_no TEXT NOT NULL,
    college TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'applying','registered','waiting','offered','failed','cancelled'
    )),
    created_at INTEGER NOT NULL,
    queued_at INTEGER,
    response TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS single_open_registration
    ON registrations(user_id, pool_id)
    WHERE state IN ('applying','registered','waiting','offered');
CREATE INDEX IF NOT EXISTS pool_queue
    ON registrations(pool_id, state, queued_at, id);
CREATE INDEX IF NOT EXISTS registration_owner ON registrations(user_id);
CREATE TABLE IF NOT EXISTS signup_requests (
    user_id INTEGER NOT NULL REFERENCES users(id),
    request_key TEXT NOT NULL,
    pool_id INTEGER NOT NULL REFERENCES pools(id),
    version INTEGER NOT NULL,
    registration_id INTEGER NOT NULL REFERENCES registrations(id),
    PRIMARY KEY (user_id, request_key)
);
CREATE TABLE IF NOT EXISTS offers (
    id INTEGER PRIMARY KEY,
    registration_id INTEGER NOT NULL REFERENCES registrations(id),
    created_at INTEGER NOT NULL,
    deadline INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open','accepted','declined','expired','void')),
    CHECK (created_at < deadline)
);
CREATE UNIQUE INDEX IF NOT EXISTS active_offer
    ON offers(registration_id) WHERE state = 'open';
CREATE TABLE IF NOT EXISTS credentials (
    registration_id INTEGER PRIMARY KEY REFERENCES registrations(id),
    token TEXT NOT NULL UNIQUE,
    valid INTEGER NOT NULL DEFAULT 1 CHECK (valid IN (0,1))
);
CREATE TABLE IF NOT EXISTS attendance (
    registration_id INTEGER PRIMARY KEY REFERENCES registrations(id),
    checker_id INTEGER REFERENCES users(id),
    checked_at INTEGER,
    absent INTEGER NOT NULL DEFAULT 0 CHECK (absent IN (0,1)),
    CHECK (checked_at IS NULL OR absent = 0)
);
CREATE TABLE IF NOT EXISTS penalties (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    administrator_id INTEGER NOT NULL REFERENCES users(id),
    reason TEXT NOT NULL,
    starts INTEGER NOT NULL,
    ends INTEGER,
    revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS appeals (
    id INTEGER PRIMARY KEY,
    penalty_id INTEGER NOT NULL UNIQUE REFERENCES penalties(id),
    body TEXT NOT NULL,
    submitted_at INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending','accepted','rejected')),
    decision TEXT,
    decided_at INTEGER
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    read_at INTEGER
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    event_id INTEGER REFERENCES events(id),
    action TEXT NOT NULL,
    object_id INTEGER,
    details TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_scope ON audit(event_id, created_at);
CREATE INDEX IF NOT EXISTS audit_by_action_object ON audit(action, object_id, id);
