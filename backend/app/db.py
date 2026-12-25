"""SQLite storage.

The whole app (bot + API) runs in one asyncio process. All DB calls are
synchronous and never await inside a transaction, so each service function
runs atomically with respect to other coroutines. `transaction()` adds
BEGIN IMMEDIATE so the file stays consistent even if a second process
(e.g. a backup script) touches it.
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id     INTEGER NOT NULL UNIQUE,
    username        TEXT,
    first_name      TEXT NOT NULL,
    last_name       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','approved','rejected')),
    work_status     TEXT NOT NULL DEFAULT 'not_working'
                    CHECK (work_status IN ('working','not_working')),
    role            TEXT NOT NULL DEFAULT 'employee'
                    CHECK (role IN ('employee','admin')),
    created_at      TEXT NOT NULL,
    decided_at      TEXT,
    decided_by      INTEGER,
    welcome_sent    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS shifts (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id              INTEGER NOT NULL REFERENCES users(id),
    shift_date           TEXT NOT NULL,
    start_time           TEXT,
    end_time             TEXT,
    volume               INTEGER CHECK (volume IS NULL OR volume > 0),
    location             TEXT,
    status               TEXT NOT NULL CHECK (status IN (
                            'active','cancelled','restored','finally_cancelled',
                            'awaiting_approval','rejected_by_admin','pre_declared_off')),
    edit_count           INTEGER NOT NULL DEFAULT 0,
    admin_locked         INTEGER NOT NULL DEFAULT 0,
    penalty_amount       INTEGER,
    penalty_set_by       INTEGER,
    penalty_set_at       TEXT,
    is_urgent            INTEGER NOT NULL DEFAULT 0,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    cancelled_at         TEXT,
    restored_at          TEXT,
    finally_cancelled_at TEXT,
    UNIQUE (user_id, shift_date)
);
CREATE INDEX IF NOT EXISTS ix_shifts_date_status ON shifts (shift_date, status);

CREATE TABLE IF NOT EXISTS event_logs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id         INTEGER REFERENCES shifts(id) ON DELETE SET NULL,
    user_id          INTEGER NOT NULL REFERENCES users(id),
    actor_id         INTEGER NOT NULL,
    event_type       TEXT NOT NULL,
    old_value        TEXT,
    new_value        TEXT,
    idempotency_key  TEXT NOT NULL UNIQUE,
    description      TEXT,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_event_logs_user ON event_logs (user_id, created_at);
"""


# Incremental migrations, applied in order and tracked with PRAGMA user_version.
MIGRATIONS = [
    # 1: fact volume, reminders, points, settings, scheduled jobs, broadcasts
    """
    ALTER TABLE shifts ADD COLUMN fact_volume INTEGER CHECK (fact_volume IS NULL OR fact_volume >= 0);
    ALTER TABLE shifts ADD COLUMN fact_set_at TEXT;
    ALTER TABLE shifts ADD COLUMN fact_set_by INTEGER;
    ALTER TABLE shifts ADD COLUMN reminded_at TEXT;
    ALTER TABLE shifts ADD COLUMN fact_asked_at TEXT;
    ALTER TABLE users ADD COLUMN notify_reminders INTEGER NOT NULL DEFAULT 1;

    CREATE TABLE IF NOT EXISTS points (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
        capacity   INTEGER CHECK (capacity IS NULL OR capacity > 0),
        active     INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS app_settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS job_runs (
        job      TEXT NOT NULL,
        run_date TEXT NOT NULL,
        ran_at   TEXT NOT NULL,
        PRIMARY KEY (job, run_date)
    );

    CREATE TABLE IF NOT EXISTS broadcasts (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        author_id  INTEGER NOT NULL,
        audience   TEXT NOT NULL,
        text       TEXT NOT NULL,
        recipients INTEGER NOT NULL DEFAULT 0,
        delivered  INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    """,
    # 2: formatted broadcasts
    """
    ALTER TABLE broadcasts ADD COLUMN html TEXT;
    ALTER TABLE broadcasts ADD COLUMN signed INTEGER NOT NULL DEFAULT 1;
    """,
    # 3: plan/fact shortfall decisions and fines
    """
    ALTER TABLE shifts ADD COLUMN shortfall_status TEXT CHECK (shortfall_status IS NULL OR shortfall_status IN ('fined','waived'));
    ALTER TABLE shifts ADD COLUMN shortfall_penalty INTEGER;
    ALTER TABLE shifts ADD COLUMN shortfall_decided_by INTEGER;
    ALTER TABLE shifts ADD COLUMN shortfall_decided_at TEXT;
    """,
]


def _run_script(conn: sqlite3.Connection, script: str) -> None:
    """Run statements one by one inside the caller's transaction (executescript would commit it)."""
    lines = [ln for ln in script.splitlines() if not ln.strip().startswith("--")]
    for statement in filter(None, (s.strip() for s in "\n".join(lines).split(";"))):
        conn.execute(statement)


def _rebuild_users_and_shifts(conn: sqlite3.Connection) -> None:
    """Migration 4: four roles, account state (active/paused/blocked), network, and soft-deleted shifts.

    SQLite can't change CHECK/UNIQUE constraints in place, so both tables are rebuilt
    (the standard create-copy-drop-rename procedure) with every row kept.
    """
    _run_script(conn, """
    CREATE TABLE users_new (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id      INTEGER NOT NULL UNIQUE,
        username         TEXT,
        first_name       TEXT NOT NULL,
        last_name        TEXT NOT NULL,
        status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
        work_status      TEXT NOT NULL DEFAULT 'not_working' CHECK (work_status IN ('working','not_working')),
        role             TEXT NOT NULL DEFAULT 'employee' CHECK (role IN ('employee','trainer','admin')),
        created_at       TEXT NOT NULL,
        decided_at       TEXT,
        decided_by       INTEGER,
        welcome_sent     INTEGER NOT NULL DEFAULT 0,
        notify_reminders INTEGER NOT NULL DEFAULT 1,
        account_state    TEXT NOT NULL DEFAULT 'active' CHECK (account_state IN ('active','paused','blocked')),
        state_reason     TEXT,
        state_changed_at TEXT,
        state_changed_by INTEGER,
        network_id       INTEGER,
        work_status_at   TEXT
    );
    INSERT INTO users_new (id, telegram_id, username, first_name, last_name, status, work_status, role, created_at,
                           decided_at, decided_by, welcome_sent, notify_reminders)
        SELECT id, telegram_id, username, first_name, last_name, status, work_status, role, created_at,
               decided_at, decided_by, welcome_sent, notify_reminders FROM users;
    DROP TABLE users;
    ALTER TABLE users_new RENAME TO users;

    CREATE TABLE shifts_new (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id              INTEGER NOT NULL REFERENCES users(id),
        shift_date           TEXT NOT NULL,
        start_time           TEXT,
        end_time             TEXT,
        volume               INTEGER CHECK (volume IS NULL OR volume > 0),
        location             TEXT,
        status               TEXT NOT NULL CHECK (status IN (
                                'active','cancelled','restored','finally_cancelled','awaiting_approval',
                                'rejected_by_admin','pre_declared_off','withdrawn','removed')),
        edit_count           INTEGER NOT NULL DEFAULT 0,
        admin_locked         INTEGER NOT NULL DEFAULT 0,
        penalty_amount       INTEGER,
        penalty_set_by       INTEGER,
        penalty_set_at       TEXT,
        is_urgent            INTEGER NOT NULL DEFAULT 0,
        created_at           TEXT NOT NULL,
        updated_at           TEXT NOT NULL,
        cancelled_at         TEXT,
        restored_at          TEXT,
        finally_cancelled_at TEXT,
        fact_volume          INTEGER CHECK (fact_volume IS NULL OR fact_volume >= 0),
        fact_set_at          TEXT,
        fact_set_by          INTEGER,
        reminded_at          TEXT,
        fact_asked_at        TEXT,
        shortfall_status     TEXT CHECK (shortfall_status IS NULL OR shortfall_status IN ('fined','waived')),
        shortfall_penalty    INTEGER,
        shortfall_decided_by INTEGER,
        shortfall_decided_at TEXT
    );
    INSERT INTO shifts_new SELECT id, user_id, shift_date, start_time, end_time, volume, location, status, edit_count,
        admin_locked, penalty_amount, penalty_set_by, penalty_set_at, is_urgent, created_at, updated_at, cancelled_at,
        restored_at, finally_cancelled_at, fact_volume, fact_set_at, fact_set_by, reminded_at, fact_asked_at,
        shortfall_status, shortfall_penalty, shortfall_decided_by, shortfall_decided_at FROM shifts;
    DROP TABLE shifts;
    ALTER TABLE shifts_new RENAME TO shifts;
    CREATE INDEX ix_shifts_date_status ON shifts (shift_date, status);
    -- one live record per person per day; withdrawn/removed rows stay as history
    CREATE UNIQUE INDEX ux_shifts_live ON shifts (user_id, shift_date) WHERE status NOT IN ('withdrawn','removed');
    """)
    # people whose access was closed (not declined applications) become blocked accounts
    closed = conn.execute(
        """SELECT u.id FROM users u WHERE u.status = 'rejected' AND EXISTS (
               SELECT 1 FROM event_logs e WHERE e.user_id = u.id AND e.event_type = 'ACCESS_CLOSED')"""
    ).fetchall()
    for (uid,) in closed:
        conn.execute("UPDATE users SET status = 'approved', account_state = 'blocked' WHERE id = ?", (uid,))


MIGRATIONS.append(_rebuild_users_and_shifts)
# 5: archive group, Telegram files
MIGRATIONS.append("""
CREATE TABLE IF NOT EXISTS archive_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tags       TEXT NOT NULL,
    text       TEXT NOT NULL,
    sent       INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    created_at TEXT NOT NULL
);
""")



def _reports(conn: sqlite3.Connection) -> None:
    """6: shift reports (fact + screenshot), review and no-shows (ТЗ 3.2–3.4)."""
    _run_script(conn, """
    CREATE TABLE reports (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        shift_id       INTEGER NOT NULL REFERENCES shifts(id),
        user_id        INTEGER NOT NULL REFERENCES users(id),
        attempt        INTEGER NOT NULL,
        fact_volume    INTEGER NOT NULL CHECK (fact_volume >= 0),
        photo_file_id  TEXT,
        source         TEXT NOT NULL CHECK (source IN ('app','bot','admin','legacy')),
        status         TEXT NOT NULL CHECK (status IN (
                           'pending_review','approved','auto_approved','rejected_penalty','rejected_retry')),
        submitted_by   INTEGER NOT NULL,
        submitted_at   TEXT NOT NULL,
        reviewed_by    INTEGER,
        reviewed_at    TEXT,
        review_comment TEXT,
        penalty_amount INTEGER,
        UNIQUE (shift_id, attempt)
    );
    CREATE INDEX ix_reports_status ON reports (status, submitted_at);
    ALTER TABLE shifts ADD COLUMN report_state TEXT CHECK (report_state IS NULL OR report_state IN (
        'pending_review','approved','needs_fix','rejected','no_show'));
    ALTER TABLE shifts ADD COLUMN report_reminded_at TEXT;
    ALTER TABLE shifts ADD COLUMN no_show_at TEXT;
    ALTER TABLE shifts ADD COLUMN report_note TEXT;
    """)
    # facts entered before reports existed become legacy reports with the decision already made
    rows = conn.execute(
        """SELECT * FROM shifts WHERE fact_volume IS NOT NULL AND status IN ('active','restored')"""
    ).fetchall()
    for s in rows:
        under = s["volume"] is not None and s["fact_volume"] < s["volume"]
        if s["shortfall_status"] == "fined":
            status, state = "rejected_penalty", "rejected"
        elif under and s["shortfall_status"] is None:
            status, state = "pending_review", "pending_review"
        else:
            status, state = "approved", "approved"
        conn.execute(
            """INSERT INTO reports (shift_id, user_id, attempt, fact_volume, source, status, submitted_by, submitted_at,
                                    reviewed_by, reviewed_at, penalty_amount)
               VALUES (?, ?, 1, ?, 'legacy', ?, ?, ?, ?, ?, ?)""",
            (s["id"], s["user_id"], s["fact_volume"], status, s["fact_set_by"] or 0, s["fact_set_at"] or s["updated_at"],
             s["shortfall_decided_by"], s["shortfall_decided_at"], s["shortfall_penalty"]),
        )
        conn.execute("UPDATE shifts SET report_state = ? WHERE id = ?", (state, s["id"]))


MIGRATIONS.append(_reports)



def _day_actuals(conn: sqlite3.Connection) -> None:
    """7: the day's global actual output (ТЗ 3.5) and a report status for «approved: the team met the plan»."""
    _run_script(conn, """
    CREATE TABLE reports_new (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        shift_id       INTEGER NOT NULL REFERENCES shifts(id),
        user_id        INTEGER NOT NULL REFERENCES users(id),
        attempt        INTEGER NOT NULL,
        fact_volume    INTEGER NOT NULL CHECK (fact_volume >= 0),
        photo_file_id  TEXT,
        source         TEXT NOT NULL CHECK (source IN ('app','bot','admin','legacy')),
        status         TEXT NOT NULL CHECK (status IN (
                           'pending_review','approved','auto_approved','approved_team',
                           'rejected_penalty','rejected_retry')),
        submitted_by   INTEGER NOT NULL,
        submitted_at   TEXT NOT NULL,
        reviewed_by    INTEGER,
        reviewed_at    TEXT,
        review_comment TEXT,
        penalty_amount INTEGER,
        UNIQUE (shift_id, attempt)
    );
    INSERT INTO reports_new SELECT * FROM reports;
    DROP TABLE reports;
    ALTER TABLE reports_new RENAME TO reports;
    CREATE INDEX ix_reports_status ON reports (status, submitted_at);

    CREATE TABLE day_actuals (
        day     TEXT PRIMARY KEY,
        actual  INTEGER NOT NULL CHECK (actual >= 0),
        plan    INTEGER NOT NULL,
        met     INTEGER NOT NULL,
        set_by  INTEGER NOT NULL,
        set_at  TEXT NOT NULL
    );
    -- every change of the global actual (ТЗ 3.5 step 4, admin_actions_log)
    CREATE TABLE day_actual_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        day        TEXT NOT NULL,
        old_value  INTEGER,
        new_value  INTEGER NOT NULL,
        plan       INTEGER NOT NULL,
        actor      INTEGER NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX ix_day_actual_log_day ON day_actual_log (day, id);
    """)


MIGRATIONS.append(_day_actuals)



def _finance(conn: sqlite3.Connection) -> None:
    """8: money ledger (ТЗ модуль 4). Existing fines move here and it becomes the source of truth."""
    _run_script(conn, """
    CREATE TABLE financial_transactions (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id         INTEGER NOT NULL REFERENCES users(id),
        type            TEXT NOT NULL CHECK (type IN ('fine','bonus','deduction','payout_offset')),
        amount          INTEGER CHECK (amount IS NULL OR amount > 0),
        status          TEXT NOT NULL CHECK (status IN (
                            'draft','pending_admin_approval','active','paid','cancelled','offset','rejected')),
        reason          TEXT NOT NULL,
        media_file_id   TEXT,
        source          TEXT NOT NULL DEFAULT 'manual'
                        CHECK (source IN ('manual','final_cancel','report','no_show','payout')),
        shift_id        INTEGER REFERENCES shifts(id),
        payout_id       INTEGER,
        event_date      TEXT NOT NULL,
        created_by      INTEGER NOT NULL,
        created_at      TEXT NOT NULL,
        decided_by      INTEGER,
        decided_at      TEXT,
        decision_comment TEXT,
        CHECK (amount IS NOT NULL OR status IN ('draft','cancelled'))
    );
    CREATE INDEX ix_fin_user_status ON financial_transactions (user_id, status);
    CREATE INDEX ix_fin_event_date ON financial_transactions (event_date);
    -- one live fine per shift and reason
    CREATE UNIQUE INDEX ux_fin_shift_source ON financial_transactions (shift_id, source)
        WHERE shift_id IS NOT NULL AND status NOT IN ('cancelled','rejected');
    """)
    for s in conn.execute("SELECT * FROM shifts WHERE status = 'finally_cancelled'").fetchall():
        amount = s["penalty_amount"] or None
        conn.execute(
            """INSERT INTO financial_transactions (user_id, type, amount, status, reason, source, shift_id, event_date,
                                                   created_by, created_at, decided_by, decided_at)
               VALUES (?, 'fine', ?, ?, 'Окончательная отмена смены', 'final_cancel', ?, ?, ?, ?, ?, ?)""",
            (s["user_id"], amount, "active" if amount else "draft", s["id"], s["shift_date"], s["penalty_set_by"] or 0,
             s["penalty_set_at"] or s["finally_cancelled_at"] or s["updated_at"], s["penalty_set_by"], s["penalty_set_at"]),
        )
    for s in conn.execute("SELECT * FROM shifts WHERE shortfall_status = 'fined' AND shortfall_penalty > 0").fetchall():
        no_show = s["report_state"] == "no_show"
        reason = "Неявка: отчёт не сдан" if no_show else f"Не выполнена норма: план {s['volume']}, факт {s['fact_volume']} шт."
        if s["report_note"]:
            reason += f". {s['report_note']}"
        conn.execute(
            """INSERT INTO financial_transactions (user_id, type, amount, status, reason, source, shift_id, event_date,
                                                   created_by, created_at, decided_by, decided_at)
               VALUES (?, 'fine', ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (s["user_id"], s["shortfall_penalty"], reason, "no_show" if no_show else "report", s["id"], s["shift_date"],
             s["shortfall_decided_by"] or 0, s["shortfall_decided_at"] or s["updated_at"], s["shortfall_decided_by"],
             s["shortfall_decided_at"]),
        )


MIGRATIONS.append(_finance)


def _networks(conn: sqlite3.Connection) -> None:
    """9: networks (ТЗ модуль 8). users.network_id already exists; one trainer per network.
    Network ids already given to people get a network row, and their trainer becomes its trainer."""
    _run_script(conn, """
    CREATE TABLE networks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        name        TEXT NOT NULL,
        trainer_id  INTEGER REFERENCES users(id),
        status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
        created_by  INTEGER NOT NULL,
        created_at  TEXT NOT NULL
    );
    CREATE UNIQUE INDEX ux_networks_trainer ON networks (trainer_id) WHERE trainer_id IS NOT NULL AND status = 'active';
    """)
    for (nid,) in conn.execute("SELECT DISTINCT network_id FROM users WHERE network_id IS NOT NULL").fetchall():
        trainer = conn.execute("SELECT id FROM users WHERE network_id = ? AND role = 'trainer' ORDER BY id LIMIT 1",
                               (nid,)).fetchone()
        conn.execute("INSERT INTO networks (id, name, trainer_id, created_by, created_at) VALUES (?, ?, ?, 0, datetime('now'))",
                     (nid, f"Сеть {nid}", trainer[0] if trainer else None))


MIGRATIONS.append(_networks)


# 10: SBP payment profile with an audit trail, payout registry (ТЗ модули 9–10)
MIGRATIONS.append("""
CREATE TABLE payment_profiles (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id),
    phone       TEXT NOT NULL,
    bank        TEXT NOT NULL,
    recipient   TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    updated_by  INTEGER NOT NULL
);
CREATE TABLE payment_profile_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    old_value   TEXT,
    new_value   TEXT NOT NULL,
    actor       INTEGER NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE payout_batches (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL,
    period_from         TEXT NOT NULL,
    period_to           TEXT NOT NULL,
    network_id          INTEGER,
    rates               TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'processed' CHECK (status IN ('processed')),
    proof_media         TEXT NOT NULL DEFAULT '[]',
    deduction_media     TEXT NOT NULL DEFAULT '[]',
    total               INTEGER NOT NULL,
    created_by          INTEGER NOT NULL,
    created_at          TEXT NOT NULL
);
CREATE TABLE payout_items (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id         INTEGER NOT NULL REFERENCES payout_batches(id),
    user_id          INTEGER NOT NULL REFERENCES users(id),
    role             TEXT NOT NULL,
    network          TEXT,
    phone            TEXT,
    bank             TEXT,
    recipient        TEXT,
    personal_volume  INTEGER NOT NULL,
    team_volume      INTEGER NOT NULL,
    base_calc        INTEGER NOT NULL,
    base             INTEGER NOT NULL,
    bonuses          INTEGER NOT NULL,
    fines            INTEGER NOT NULL,
    deductions       INTEGER NOT NULL,
    total            INTEGER NOT NULL,
    carried_debt     INTEGER NOT NULL
);
CREATE INDEX ix_payout_items_batch ON payout_items (batch_id);
""")


# 11: broadcasts with media, audiences by network / people, read receipts (ТЗ модуль 6)
MIGRATIONS.append("""
ALTER TABLE broadcasts ADD COLUMN media_file_id TEXT;
ALTER TABLE broadcasts ADD COLUMN require_ack INTEGER NOT NULL DEFAULT 0;
ALTER TABLE broadcasts ADD COLUMN network_id INTEGER;
ALTER TABLE broadcasts ADD COLUMN people TEXT;
CREATE TABLE broadcast_deliveries (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    broadcast_id   INTEGER NOT NULL REFERENCES broadcasts(id),
    user_id        INTEGER NOT NULL REFERENCES users(id),
    message_id     INTEGER,
    delivered      INTEGER NOT NULL DEFAULT 0,
    sent_at        TEXT NOT NULL,
    read_at        TEXT,
    reminded_at    TEXT,
    reminders      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (broadcast_id, user_id)
);
""")


# 12: goals (ТЗ модуль 5)
MIGRATIONS.append("""
CREATE TABLE goals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    description  TEXT,
    kind         TEXT NOT NULL CHECK (kind IN ('personal','team','network')),
    mode         TEXT NOT NULL DEFAULT 'shared' CHECK (mode IN ('shared','each')),
    target       INTEGER NOT NULL CHECK (target > 0),
    date_from    TEXT NOT NULL,
    date_to      TEXT NOT NULL,
    user_id      INTEGER REFERENCES users(id),
    network_id   INTEGER REFERENCES networks(id),
    status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','completed','archived')),
    created_by   INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE goal_participants (
    goal_id      INTEGER NOT NULL REFERENCES goals(id),
    user_id      INTEGER NOT NULL REFERENCES users(id),
    joined_at    TEXT NOT NULL,
    completed_at TEXT,
    PRIMARY KEY (goal_id, user_id)
);
""")


# 13: live events with a leaderboard (ТЗ модуль 7)
MIGRATIONS.append("""
CREATE TABLE events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    description   TEXT,
    prize         TEXT,
    mode          TEXT NOT NULL CHECK (mode IN ('first_to_reach','accumulative')),
    target        INTEGER,
    max_winners   INTEGER NOT NULL DEFAULT 1 CHECK (max_winners > 0),
    max_attempts  INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts > 0),
    starts_at     TEXT NOT NULL,
    ends_at       TEXT NOT NULL,
    buffer_min    INTEGER NOT NULL DEFAULT 15,
    network_id    INTEGER REFERENCES networks(id),
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','finished','cancelled')),
    created_by    INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    finished_at   TEXT
);
CREATE TABLE event_entries (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       INTEGER NOT NULL REFERENCES events(id),
    user_id        INTEGER NOT NULL REFERENCES users(id),
    attempt        INTEGER NOT NULL,
    value          INTEGER NOT NULL CHECK (value > 0),
    photo_file_id  TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending_review' CHECK (status IN ('pending_review','confirmed','rejected')),
    reason         TEXT,
    submitted_at   TEXT NOT NULL,
    reviewed_by    INTEGER,
    reviewed_at    TEXT
);
CREATE INDEX ix_event_entries_event ON event_entries (event_id, status);
""")


def _attendance(conn: sqlite3.Connection) -> None:
    """14: schedule violations (ТЗ 12.4). The ledger is rebuilt only to allow source = 'attendance'
    (SQLite can't change a CHECK in place); ids, data and the id counter stay as they were."""
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'financial_transactions'").fetchone()
    _run_script(conn, """
    CREATE TABLE financial_transactions_new (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id         INTEGER NOT NULL REFERENCES users(id),
        type            TEXT NOT NULL CHECK (type IN ('fine','bonus','deduction','payout_offset')),
        amount          INTEGER CHECK (amount IS NULL OR amount > 0),
        status          TEXT NOT NULL CHECK (status IN (
                            'draft','pending_admin_approval','active','paid','cancelled','offset','rejected')),
        reason          TEXT NOT NULL,
        media_file_id   TEXT,
        source          TEXT NOT NULL DEFAULT 'manual'
                        CHECK (source IN ('manual','final_cancel','report','no_show','payout','attendance')),
        shift_id        INTEGER REFERENCES shifts(id),
        payout_id       INTEGER,
        event_date      TEXT NOT NULL,
        created_by      INTEGER NOT NULL,
        created_at      TEXT NOT NULL,
        decided_by      INTEGER,
        decided_at      TEXT,
        decision_comment TEXT,
        CHECK (amount IS NOT NULL OR status IN ('draft','cancelled'))
    );
    INSERT INTO financial_transactions_new SELECT id, user_id, type, amount, status, reason, media_file_id, source,
        shift_id, payout_id, event_date, created_by, created_at, decided_by, decided_at, decision_comment
        FROM financial_transactions;
    DROP TABLE financial_transactions;
    ALTER TABLE financial_transactions_new RENAME TO financial_transactions;
    CREATE INDEX ix_fin_user_status ON financial_transactions (user_id, status);
    CREATE INDEX ix_fin_event_date ON financial_transactions (event_date);
    CREATE UNIQUE INDEX ux_fin_shift_source ON financial_transactions (shift_id, source)
        WHERE shift_id IS NOT NULL AND status NOT IN ('cancelled','rejected');
    CREATE TABLE attendance_violations (
        id                          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id                     INTEGER NOT NULL REFERENCES users(id),
        week_start_date             TEXT NOT NULL,
        week_end_date               TEXT NOT NULL,
        required_days               INTEGER NOT NULL CHECK (required_days > 0),
        actual_days                 INTEGER NOT NULL CHECK (actual_days >= 0),
        absent_dates                TEXT NOT NULL DEFAULT '[]',
        status                      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','penalized','waived')),
        resolution_admin_id         INTEGER REFERENCES users(id),
        resolution_comment          TEXT,
        resolution_media_ids        TEXT,
        linked_fine_transaction_id  INTEGER REFERENCES financial_transactions(id),
        resolved_at                 TEXT,
        created_at                  TEXT NOT NULL,
        UNIQUE (user_id, week_start_date),
        CHECK (status = 'pending' OR (resolution_admin_id IS NOT NULL AND resolution_comment IS NOT NULL
                                      AND resolved_at IS NOT NULL)),
        CHECK ((status = 'penalized') = (linked_fine_transaction_id IS NOT NULL))
    );
    CREATE INDEX ix_violations_status ON attendance_violations (status, week_start_date);
    """)
    if seq:
        conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'financial_transactions'", (seq[0],))


MIGRATIONS.append(_attendance)


# 15: a personal norm of work days a week (ТЗ 12.4); NULL = the common norm, 0 = no norm for this person
MIGRATIONS.append("""
ALTER TABLE users ADD COLUMN min_weekly_shifts INTEGER CHECK (min_weekly_shifts IS NULL OR min_weekly_shifts BETWEEN 0 AND 7);
""")


# 16: flexible rates (customer round B): personal rate and «no lazy tax» per person, a base rate and the
# trainer's ladder per network, deductions in pieces (with the trainer's part linked), the owner's
# earnings kept with each payout. An owner may lead several networks: one-trainer-one-network moves to code.
MIGRATIONS.append("""
ALTER TABLE users ADD COLUMN personal_rate INTEGER CHECK (personal_rate IS NULL OR personal_rate >= 0);
ALTER TABLE users ADD COLUMN lazy_exempt INTEGER NOT NULL DEFAULT 0;
ALTER TABLE networks ADD COLUMN rate_base INTEGER CHECK (rate_base IS NULL OR rate_base >= 0);
ALTER TABLE networks ADD COLUMN ladder TEXT;
ALTER TABLE networks ADD COLUMN ladder_period TEXT NOT NULL DEFAULT 'day' CHECK (ladder_period IN ('day','week'));
ALTER TABLE networks ADD COLUMN ladder_counts_trainer INTEGER NOT NULL DEFAULT 0;
ALTER TABLE financial_transactions ADD COLUMN pieces INTEGER CHECK (pieces IS NULL OR pieces > 0);
ALTER TABLE financial_transactions ADD COLUMN rate INTEGER;
ALTER TABLE financial_transactions ADD COLUMN linked_tx_id INTEGER REFERENCES financial_transactions(id);
ALTER TABLE payout_batches ADD COLUMN summary TEXT;
ALTER TABLE payout_items ADD COLUMN pieces_pay INTEGER NOT NULL DEFAULT 0;
ALTER TABLE payout_items ADD COLUMN commission INTEGER NOT NULL DEFAULT 0;
DROP INDEX IF EXISTS ux_networks_trainer;
""")

# ТЗ №20 + №22: live editing (optimistic version), prize type + photo, visibility in the feed
# (auto — hidden N days after the end; shown/hidden — set by hand), soft delete; annulled results.
# Old «archived» goals become hidden ones: they stay out of the feed and show up in «Архив».
MIGRATIONS.append("""
ALTER TABLE events ADD COLUMN prize_type TEXT;
ALTER TABLE events ADD COLUMN prize_photo TEXT;
ALTER TABLE events ADD COLUMN version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE events ADD COLUMN visibility TEXT NOT NULL DEFAULT 'auto' CHECK (visibility IN ('auto','shown','hidden'));
ALTER TABLE events ADD COLUMN hidden_at TEXT;
ALTER TABLE events ADD COLUMN deleted_at TEXT;
ALTER TABLE events ADD COLUMN updated_at TEXT;
ALTER TABLE goals ADD COLUMN prize TEXT;
ALTER TABLE goals ADD COLUMN prize_type TEXT;
ALTER TABLE goals ADD COLUMN prize_photo TEXT;
ALTER TABLE goals ADD COLUMN version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE goals ADD COLUMN visibility TEXT NOT NULL DEFAULT 'auto' CHECK (visibility IN ('auto','shown','hidden'));
ALTER TABLE goals ADD COLUMN hidden_at TEXT;
ALTER TABLE goals ADD COLUMN deleted_at TEXT;
ALTER TABLE goals ADD COLUMN updated_at TEXT;
ALTER TABLE goal_participants ADD COLUMN annulled_at TEXT;
ALTER TABLE goal_participants ADD COLUMN annul_reason TEXT;
ALTER TABLE event_entries ADD COLUMN annulled_at TEXT;
UPDATE goals SET visibility = 'hidden', hidden_at = COALESCE(completed_at, created_at),
                 status = CASE WHEN completed_at IS NOT NULL THEN 'completed' ELSE 'active' END
 WHERE status = 'archived';
""")

# the customer: «Не работаю» = no reminders; how long a person has had their status is shown everywhere
MIGRATIONS.append("""
UPDATE users SET notify_reminders = 0 WHERE work_status = 'not_working';
UPDATE users SET work_status_at = COALESCE(decided_at, created_at) WHERE work_status_at IS NULL;
""")

# broadcasts: a video instead of a photo, «Ответить» (replies go to the author), saved templates
MIGRATIONS.append("""
ALTER TABLE broadcasts ADD COLUMN media_kind TEXT NOT NULL DEFAULT 'photo' CHECK (media_kind IN ('photo','video'));
ALTER TABLE broadcasts ADD COLUMN allow_reply INTEGER NOT NULL DEFAULT 0;
CREATE TABLE broadcast_replies (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    broadcast_id  INTEGER NOT NULL REFERENCES broadcasts(id),
    user_id       INTEGER NOT NULL REFERENCES users(id),
    text          TEXT,
    media         TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX ix_broadcast_replies ON broadcast_replies (broadcast_id, user_id);
CREATE TABLE broadcast_templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    html        TEXT NOT NULL,
    created_by  INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT,
    deleted_at  TEXT
);
""")


def _unmarked_days(conn: sqlite3.Connection) -> None:
    """The customer's module 1: «не отметил график на завтра» is a violation too. The table gets a kind
    (weekly — the norm of work days, unmarked — one day nobody marked); a rebuild, since SQLite can't change
    a UNIQUE in place. Ids and the counter stay."""
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'attendance_violations'").fetchone()
    _run_script(conn, """
    CREATE TABLE attendance_violations_new (
        id                          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id                     INTEGER NOT NULL REFERENCES users(id),
        kind                        TEXT NOT NULL DEFAULT 'weekly' CHECK (kind IN ('weekly','unmarked')),
        week_start_date             TEXT NOT NULL,
        week_end_date               TEXT NOT NULL,
        required_days               INTEGER NOT NULL CHECK (required_days > 0),
        actual_days                 INTEGER NOT NULL CHECK (actual_days >= 0),
        absent_dates                TEXT NOT NULL DEFAULT '[]',
        status                      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','penalized','waived')),
        resolution_admin_id         INTEGER REFERENCES users(id),
        resolution_comment          TEXT,
        resolution_media_ids        TEXT,
        linked_fine_transaction_id  INTEGER REFERENCES financial_transactions(id),
        resolved_at                 TEXT,
        created_at                  TEXT NOT NULL,
        UNIQUE (user_id, kind, week_start_date),
        CHECK (status = 'pending' OR (resolution_admin_id IS NOT NULL AND resolution_comment IS NOT NULL
                                      AND resolved_at IS NOT NULL)),
        CHECK ((status = 'penalized') = (linked_fine_transaction_id IS NOT NULL))
    );
    INSERT INTO attendance_violations_new (id, user_id, week_start_date, week_end_date, required_days, actual_days,
        absent_dates, status, resolution_admin_id, resolution_comment, resolution_media_ids, linked_fine_transaction_id,
        resolved_at, created_at)
    SELECT id, user_id, week_start_date, week_end_date, required_days, actual_days, absent_dates, status,
           resolution_admin_id, resolution_comment, resolution_media_ids, linked_fine_transaction_id, resolved_at, created_at
      FROM attendance_violations;
    DROP TABLE attendance_violations;
    ALTER TABLE attendance_violations_new RENAME TO attendance_violations;
    CREATE INDEX ix_violations_status ON attendance_violations (status, week_start_date);
    """)
    if seq:
        conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'attendance_violations'", (seq[0],))


MIGRATIONS.append(_unmarked_days)


def _goal_kinds(conn: sqlite3.Connection) -> None:
    """Goals for a hand-picked group (`group`) and a point's daily norm (`point`: the location, when the day
    resets). A rebuild — SQLite can't change a CHECK in place; ids and the counter stay."""
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'goals'").fetchone()
    cols = ("id, title, description, kind, mode, target, date_from, date_to, user_id, network_id, status, created_by, "
            "created_at, completed_at, prize, prize_type, prize_photo, version, visibility, hidden_at, deleted_at, updated_at")
    _run_script(conn, f"""
    CREATE TABLE goals_new (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        title        TEXT NOT NULL,
        description  TEXT,
        kind         TEXT NOT NULL CHECK (kind IN ('personal','team','network','group','point')),
        mode         TEXT NOT NULL DEFAULT 'shared' CHECK (mode IN ('shared','each')),
        target       INTEGER NOT NULL CHECK (target > 0),
        date_from    TEXT NOT NULL,
        date_to      TEXT NOT NULL,
        user_id      INTEGER REFERENCES users(id),
        network_id   INTEGER REFERENCES networks(id),
        status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','completed','archived')),
        created_by   INTEGER NOT NULL,
        created_at   TEXT NOT NULL,
        completed_at TEXT,
        prize        TEXT,
        prize_type   TEXT,
        prize_photo  TEXT,
        version      INTEGER NOT NULL DEFAULT 1,
        visibility   TEXT NOT NULL DEFAULT 'auto' CHECK (visibility IN ('auto','shown','hidden')),
        hidden_at    TEXT,
        deleted_at   TEXT,
        updated_at   TEXT,
        location     TEXT,
        reset_time   TEXT,
        CHECK ((kind = 'point') = (location IS NOT NULL))
    );
    INSERT INTO goals_new ({cols}) SELECT {cols} FROM goals;
    DROP TABLE goals;
    ALTER TABLE goals_new RENAME TO goals;
    -- a point goal is met day by day: one row per goal-day it was reached
    CREATE TABLE goal_days (
        goal_id      INTEGER NOT NULL REFERENCES goals(id),
        day          TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        PRIMARY KEY (goal_id, day)
    );
    """)
    if seq:
        conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'goals'", (seq[0],))


MIGRATIONS.append(_goal_kinds)

# the customer's module 3 — recruiting: referral links, the questionnaire in the Mini App, onboarding
# (training → internship of N unpaid units → the referrer's bonuses), training shifts kept out of pay
MIGRATIONS.append("""
ALTER TABLE users ADD COLUMN ref_code TEXT;
CREATE UNIQUE INDEX ux_users_ref_code ON users (ref_code) WHERE ref_code IS NOT NULL;
ALTER TABLE users ADD COLUMN referrer_id INTEGER REFERENCES users(id);
ALTER TABLE users ADD COLUMN trainee_since TEXT;
ALTER TABLE users ADD COLUMN trainee_done_at TEXT;
ALTER TABLE shifts ADD COLUMN training INTEGER NOT NULL DEFAULT 0;
CREATE TABLE referral_hits (
    telegram_id  INTEGER PRIMARY KEY,
    referrer_id  INTEGER NOT NULL REFERENCES users(id),
    created_at   TEXT NOT NULL
);
CREATE TABLE applications (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id                INTEGER NOT NULL REFERENCES users(id),
    status                 TEXT NOT NULL DEFAULT 'new'
                           CHECK (status IN ('new','scheduled','internship','done','rejected','returned')),
    full_name              TEXT NOT NULL,
    age                    INTEGER NOT NULL,
    metro                  TEXT NOT NULL,
    min_days               INTEGER NOT NULL,
    training_days          TEXT NOT NULL,
    communication          INTEGER NOT NULL,
    referrer_id            INTEGER REFERENCES users(id),
    consent_at             TEXT NOT NULL,
    created_at             TEXT NOT NULL,
    reject_reason          TEXT,
    decided_by             INTEGER,
    decided_at             TEXT,
    training_date          TEXT,
    training_time          TEXT,
    training_location      TEXT,
    trainer_id             INTEGER REFERENCES users(id),
    training_set_by        INTEGER,
    training_set_at        TEXT,
    training_confirmed_at  TEXT,
    reminded_eve           TEXT,
    reminded_morning       TEXT,
    contact_manager        TEXT,
    contacted_at           TEXT,
    contact_answer         TEXT CHECK (contact_answer IS NULL OR contact_answer IN ('wrote','cant_write')),
    contact_answer_at      TEXT,
    stage1_counted         INTEGER,
    stage1_bonus_tx        INTEGER REFERENCES financial_transactions(id),
    stage1_at              TEXT,
    stage2_counted         INTEGER,
    stage2_bonus_tx        INTEGER REFERENCES financial_transactions(id),
    stage2_at              TEXT
);
CREATE INDEX ix_applications_status ON applications (status, created_at);
CREATE INDEX ix_applications_user ON applications (user_id);
""")


# 23: an event's description with formatting (Telegram HTML; `description` keeps the plain text) and a video prize
MIGRATIONS.append("""
ALTER TABLE events ADD COLUMN description_html TEXT;
ALTER TABLE events ADD COLUMN prize_media_kind TEXT NOT NULL DEFAULT 'photo' CHECK (prize_media_kind IN ('photo','video'));
""")


# 24: change requests for a shift (replaced on 27.10 by the 22:00 deadline; the table stays as history)
MIGRATIONS.append("""
CREATE TABLE shift_change_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id        INTEGER NOT NULL REFERENCES shifts(id),
    user_id         INTEGER NOT NULL REFERENCES users(id),
    start_time      TEXT NOT NULL,
    end_time        TEXT NOT NULL,
    location        TEXT NOT NULL,
    old_start_time  TEXT,
    old_end_time    TEXT,
    old_location    TEXT,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','approved','rejected','withdrawn','expired')),
    created_at      TEXT NOT NULL,
    decided_by      INTEGER,
    decided_at      TEXT,
    comment         TEXT
);
CREATE UNIQUE INDEX ux_change_requests_pending ON shift_change_requests (shift_id) WHERE status = 'pending';
-- an admin changed the shift by hand: the employee's free editing window is over
ALTER TABLE shifts ADD COLUMN edit_window_closed INTEGER NOT NULL DEFAULT 0;
""")


# 25: «Налог на лень» as a pool (ТЗ 27.10 §20–21): what each payout took from it.
# lazy_before IS NULL — a payout from before the pool: those days were already paid at the lazy rate.
MIGRATIONS.append("""
ALTER TABLE payout_items ADD COLUMN lazy_units INTEGER NOT NULL DEFAULT 0;
ALTER TABLE payout_items ADD COLUMN lazy_before INTEGER;
ALTER TABLE payout_items ADD COLUMN rate_base INTEGER;
ALTER TABLE payout_items ADD COLUMN rate_lazy INTEGER;
""")


# 26: access (ТЗ 27.10 §5–9): managed invitation links that expire and rotate, their uses, attempts of strangers
MIGRATIONS.append("""
CREATE TABLE invite_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('ref','owner')),  -- an employee's referral link / an owner's invitation
    token       TEXT NOT NULL UNIQUE,
    user_id     INTEGER REFERENCES users(id),                   -- ref: the referrer, owner: who created it
    label       TEXT,
    max_uses    INTEGER,                                        -- NULL — any number of people
    uses        INTEGER NOT NULL DEFAULT 0,
    ttl_minutes INTEGER NOT NULL,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT,
    revoked_by  INTEGER,
    replaced_by INTEGER REFERENCES invite_links(id),
    created_at  TEXT NOT NULL
);
CREATE INDEX ix_invite_links_owner ON invite_links (kind, user_id, id);
CREATE TABLE invite_uses (
    link_id     INTEGER NOT NULL REFERENCES invite_links(id),
    telegram_id INTEGER NOT NULL,
    used_at     TEXT NOT NULL,
    user_id     INTEGER REFERENCES users(id),
    PRIMARY KEY (link_id, telegram_id)
);
CREATE TABLE access_attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    kind        TEXT NOT NULL,          -- no_link / bad_link / app_no_link
    param       TEXT NOT NULL DEFAULT '',
    username    TEXT,
    first_name  TEXT,
    last_name   TEXT,
    first_at    TEXT NOT NULL,
    last_at     TEXT NOT NULL,
    count       INTEGER NOT NULL DEFAULT 1,
    answered    INTEGER NOT NULL DEFAULT 0,   -- «ссылка неактуальна» was sent (only once)
    UNIQUE (telegram_id, kind, param)
);
CREATE INDEX ix_access_attempts_last ON access_attempts (last_at);
ALTER TABLE referral_hits ADD COLUMN link_id INTEGER REFERENCES invite_links(id);
""")


def _instructors(conn: sqlite3.Connection) -> None:
    """Migration 27 (ТЗ 27.10 §22–25): the «instructor» role, people assigned to an instructor, an individual rate
    for trainers and instructors, the instructors' ladder of a network.

    The role's CHECK can't change in place: users is rebuilt from its own current definition (create-copy-drop-rename),
    every row and index kept."""
    import re

    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()[0]
    new = sql.replace("CHECK (role IN ('employee','trainer','admin'))",
                      "CHECK (role IN ('employee','trainer','instructor','admin'))")
    if new == sql:
        raise RuntimeError("migration 27: the users.role check was not found")
    new = re.sub(r'^CREATE TABLE\s+"?users"?', "CREATE TABLE users_new", new, count=1)
    indexes = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = 'users' AND sql IS NOT NULL")]
    cols = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(users)"))
    conn.execute(new)
    conn.execute(f"INSERT INTO users_new ({cols}) SELECT {cols} FROM users")
    conn.execute("DROP TABLE users")
    conn.execute("ALTER TABLE users_new RENAME TO users")
    for index in indexes:
        conn.execute(index)
    _run_script(conn, """
    ALTER TABLE users ADD COLUMN instructor_id INTEGER REFERENCES users(id);
    ALTER TABLE users ADD COLUMN personal_commission INTEGER;
    ALTER TABLE networks ADD COLUMN instructor_ladder TEXT;
    ALTER TABLE networks ADD COLUMN instructor_ladder_period TEXT NOT NULL DEFAULT 'day'
        CHECK (instructor_ladder_period IN ('day','week'));
    CREATE INDEX ix_users_instructor ON users (instructor_id) WHERE instructor_id IS NOT NULL;
    """)


MIGRATIONS.append(_instructors)


# 28: groups by work days (ТЗ 27.10 §26–27): what Telegram said about membership, and personal invitations
MIGRATIONS.append("""
CREATE TABLE group_members (
    user_id     INTEGER NOT NULL REFERENCES users(id),
    kind        TEXT NOT NULL CHECK (kind IN ('pre','main')),
    state       TEXT NOT NULL CHECK (state IN ('member','out','unknown')),
    checked_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, kind)
);
CREATE TABLE group_invites (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    kind        TEXT NOT NULL CHECK (kind IN ('pre','main')),
    link        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT,
    revoked_at  TEXT,
    auto        INTEGER NOT NULL DEFAULT 0,
    created_by  INTEGER
);
CREATE INDEX ix_group_invites_user ON group_invites (user_id, kind);
CREATE INDEX ix_group_invites_link ON group_invites (link);
""")


# 29: «Работа» and «Яндекс Алиса» (ТЗ 27.10 §28–44): access to products, QR codes, executions with three photo
# stages kept in a Telegram forum group, moderation, the payout by Yandex's report; goals and events per product
MIGRATIONS.append("""
CREATE TABLE product_access (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    product     TEXT NOT NULL,
    granted_at  TEXT NOT NULL,
    granted_by  INTEGER NOT NULL,
    revoked_at  TEXT,
    revoked_by  INTEGER
);
CREATE UNIQUE INDEX ux_product_access_live ON product_access (user_id, product) WHERE revoked_at IS NULL;
CREATE TABLE alice_qr (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    number      TEXT,
    image       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    created_by  INTEGER NOT NULL,
    archived_at TEXT
);
CREATE TABLE alice_qr_assign (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    qr_id       INTEGER NOT NULL REFERENCES alice_qr(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    assigned_at TEXT NOT NULL,
    assigned_by INTEGER NOT NULL,
    removed_at  TEXT,
    removed_by  INTEGER
);
CREATE UNIQUE INDEX ux_alice_qr_assign_live ON alice_qr_assign (qr_id, user_id) WHERE removed_at IS NULL;
CREATE TABLE alice_queries (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    text    TEXT NOT NULL UNIQUE,
    active  INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE alice_tasks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id),
    qr_id          INTEGER NOT NULL REFERENCES alice_qr(id),
    qr_number      TEXT,
    query          TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'in_progress'
                   CHECK (status IN ('in_progress','sending','send_failed','moderation','rejected','accepted','paid','abandoned')),
    step           INTEGER NOT NULL DEFAULT 0,          -- 0 the QR on screen, 1..3 the photo stage, 4 all three fixed
    started_at     TEXT NOT NULL,
    scanned_at     TEXT,
    stage1_at      TEXT,
    stage2_at      TEXT,
    stage3_at      TEXT,
    completed_at   TEXT,
    send_error     TEXT,
    send_attempts  INTEGER NOT NULL DEFAULT 0,
    chat_id        INTEGER,
    thread_id      INTEGER,
    message_ids    TEXT,
    moderated_by   INTEGER,
    moderated_at   TEXT,
    reject_reason  TEXT,
    payout_id      INTEGER REFERENCES payout_batches(id),
    paid_at        TEXT
);
CREATE UNIQUE INDEX ux_alice_tasks_active ON alice_tasks (user_id) WHERE status = 'in_progress';
CREATE INDEX ix_alice_tasks_status ON alice_tasks (status, completed_at);
CREATE INDEX ix_alice_tasks_qr ON alice_tasks (qr_id, status, completed_at);
CREATE TABLE alice_photos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     INTEGER NOT NULL REFERENCES alice_tasks(id),
    stage       INTEGER NOT NULL CHECK (stage IN (1,2,3)),
    temp_path   TEXT,                 -- until it is in Telegram, removed after a successful send
    file_id     TEXT,                 -- the photo in the forum group
    message_id  INTEGER,
    sha256      TEXT NOT NULL,
    size        INTEGER NOT NULL,
    uploaded_at TEXT NOT NULL,
    replaced_at TEXT
);
CREATE UNIQUE INDEX ux_alice_photos_live ON alice_photos (task_id, stage) WHERE replaced_at IS NULL;
CREATE INDEX ix_alice_photos_hash ON alice_photos (sha256);
CREATE TABLE alice_topics (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id),
    chat_id     INTEGER NOT NULL,
    thread_id   INTEGER NOT NULL,
    created_at  TEXT NOT NULL
);
ALTER TABLE payout_batches ADD COLUMN product TEXT;
ALTER TABLE goals ADD COLUMN product TEXT;
ALTER TABLE events ADD COLUMN product TEXT;
""")

# 30 — ТЗ 28.10 §13: the broadcast header is decided on the server by the author's real role and kept as sent
# («Сообщение от тренера» + a link to the trainer), so reminders repeat it word for word
MIGRATIONS.append("""
ALTER TABLE broadcasts ADD COLUMN signature TEXT;
""")


def _templates(conn: sqlite3.Connection) -> None:
    """Migration 31 — ТЗ 28.10 §2 (В1, В2): editable reason templates (seeded with the presets that lived in the
    code) and editable bot texts (a row only for a text someone changed)."""
    conn.execute("""CREATE TABLE reason_templates (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        kind        TEXT NOT NULL,
        text        TEXT NOT NULL,
        position    INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL,
        created_by  INTEGER,
        deleted_at  TEXT)""")
    conn.execute("CREATE INDEX ix_reason_templates_kind ON reason_templates (kind, position)")
    conn.execute("""CREATE TABLE message_texts (
        key         TEXT PRIMARY KEY,
        text        TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        updated_by  INTEGER)""")
    from .templates import seed_reasons

    seed_reasons(conn)


MIGRATIONS.append(_templates)


def _training(conn: sqlite3.Connection) -> None:
    """Migration 32 — ТЗ 28.10 §2–§6: the trainer of a candidate as a step of its own, the 48-hour timer, the
    trainer's confirmation, «Обучение начато», requests that wait for an admin, cancellations counted, personal
    access to «Обучение». The application statuses stay as they were (no table rebuild): the finer stage is
    derived from these columns."""
    import json

    for column in ("trainer_assigned_at TEXT", "contact_timer_at TEXT", "trainer_confirmed_at TEXT",
                   "training_started_at TEXT", "finish_requested_at TEXT", "cancel_ack INTEGER NOT NULL DEFAULT 0",
                   "version INTEGER NOT NULL DEFAULT 1", "pre_invited_at TEXT", "team_invited_at TEXT"):
        conn.execute(f"ALTER TABLE applications ADD COLUMN {column}")
    # trainings set before: the admin set the trainer and the date together — the trainer's part counts as agreed
    conn.execute("UPDATE applications SET trainer_assigned_at = training_set_at WHERE trainer_id IS NOT NULL")
    conn.execute("""UPDATE applications SET trainer_confirmed_at = training_set_at
                    WHERE trainer_id IS NOT NULL AND training_date IS NOT NULL""")
    conn.execute("""CREATE TABLE training_requests (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id  INTEGER NOT NULL REFERENCES applications(id),
        kind            TEXT NOT NULL CHECK (kind IN ('start','refuse','cancel','change','internship')),
        initiator_id    INTEGER REFERENCES users(id),
        initiator_role  TEXT NOT NULL CHECK (initiator_role IN ('trainer','candidate')),
        reason          TEXT,
        payload         TEXT,
        old             TEXT,
        status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','stale')),
        app_version     INTEGER NOT NULL,
        created_at      TEXT NOT NULL,
        decided_by      INTEGER,
        decided_at      TEXT,
        decision_reason TEXT)""")
    conn.execute("""CREATE UNIQUE INDEX ux_training_requests_pending ON training_requests (application_id, kind)
                    WHERE status = 'pending'""")
    conn.execute("""CREATE TABLE request_messages (
        request_id  INTEGER NOT NULL REFERENCES training_requests(id),
        chat_id     INTEGER NOT NULL,
        message_id  INTEGER NOT NULL)""")
    conn.execute("""CREATE TABLE training_cancellations (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id  INTEGER NOT NULL REFERENCES applications(id),
        kind            TEXT NOT NULL CHECK (kind IN ('cancel','no_show')),
        at              TEXT NOT NULL,
        initiator_id    INTEGER,
        initiator_role  TEXT,
        reason          TEXT,
        legacy          INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE candidate_messages (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id  INTEGER NOT NULL REFERENCES applications(id),
        kind            TEXT NOT NULL,
        sent_at         TEXT NOT NULL,
        sent_by         INTEGER,
        delivered       INTEGER NOT NULL DEFAULT 1)""")
    conn.execute("""CREATE TABLE training_access (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL REFERENCES users(id),
        granted_at  TEXT NOT NULL,
        granted_by  INTEGER,
        revoked_at  TEXT,
        revoked_by  INTEGER,
        auto        INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("CREATE UNIQUE INDEX ux_training_access_live ON training_access (user_id) WHERE revoked_at IS NULL")
    # cancellations made before: counted too, marked «до 28.10» (В8)
    for row in conn.execute("SELECT * FROM event_logs WHERE event_type = 'TRAINING_CANCELLED' ORDER BY id").fetchall():
        try:
            app_id = json.loads(row["new_value"] or "{}").get("application")
        except ValueError:
            app_id = None
        if app_id and conn.execute("SELECT 1 FROM applications WHERE id = ?", (app_id,)).fetchone():
            conn.execute("""INSERT INTO training_cancellations (application_id, kind, at, initiator_id, initiator_role, legacy)
                            VALUES (?, 'cancel', ?, ?, 'admin', 1)""", (app_id, row["created_at"], row["actor_id"]))
    # trainers already assigned get «Обучение» automatically
    for (user_id,) in conn.execute("""SELECT DISTINCT trainer_id FROM applications WHERE trainer_id IS NOT NULL
                                      AND status IN ('scheduled', 'internship')""").fetchall():
        conn.execute("INSERT INTO training_access (user_id, granted_at, auto) VALUES (?, datetime('now'), 1)", (user_id,))


MIGRATIONS.append(_training)

# 33 — ТЗ 28.10 §15: who must be in which group is up to the admin per person (both groups are fine for some),
# and «Не новичок — подтвердить» counts a person as experienced without touching their role
MIGRATIONS.append("""
ALTER TABLE users ADD COLUMN group_mode TEXT;
ALTER TABLE users ADD COLUMN not_newbie_at TEXT;
ALTER TABLE users ADD COLUMN not_newbie_by INTEGER;
""")


def _profiles(conn: sqlite3.Connection) -> None:
    """Migration 34 — ТЗ 28.10 §7: the employee's profile (surname, name, patronymic, age, metro, work days) goes
    through the admin's review; payment details changes too (the old ones are used until approved). The
    patronymic, which used to be glued to the first name, is split off for people who came with a questionnaire."""
    for column in ("middle_name TEXT", "age INTEGER", "metro TEXT", "min_days INTEGER", "work_days TEXT",
                   "profile_approved_at TEXT"):
        conn.execute(f"ALTER TABLE users ADD COLUMN {column}")
    conn.execute("ALTER TABLE payment_profiles ADD COLUMN bank_name TEXT")
    conn.execute("""CREATE TABLE profile_requests (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL REFERENCES users(id),
        kind        TEXT NOT NULL CHECK (kind IN ('profile','payment')),
        data        TEXT NOT NULL,
        old         TEXT,
        status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','stale')),
        created_at  TEXT NOT NULL,
        decided_by  INTEGER,
        decided_at  TEXT,
        reason      TEXT)""")
    conn.execute("CREATE UNIQUE INDEX ux_profile_requests_pending ON profile_requests (user_id, kind) WHERE status = 'pending'")
    rows = conn.execute("""SELECT u.id, u.first_name, u.last_name, a.full_name FROM users u JOIN applications a ON a.id = (
                               SELECT MAX(b.id) FROM applications b WHERE b.user_id = u.id)""").fetchall()
    for user_id, first, last, full in rows:
        parts = (full or "").split()
        if len(parts) >= 3 and last == parts[0] and first == " ".join(parts[1:]):
            conn.execute("UPDATE users SET first_name = ?, middle_name = ? WHERE id = ?",
                         (parts[1], " ".join(parts[2:]), user_id))


MIGRATIONS.append(_profiles)

# 35 — ТЗ 28.10 §12: manuals in «Обучение» — sections, versions, pictures kept on the server, per-person access
# and per-section reading progress (a section edited since — unread again)
MIGRATIONS.append("""
CREATE TABLE manuals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    version     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    created_by  INTEGER NOT NULL,
    deleted_at  TEXT
);
CREATE TABLE manual_sections (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    manual_id   INTEGER NOT NULL REFERENCES manuals(id),
    position    INTEGER NOT NULL,
    title       TEXT NOT NULL,
    html        TEXT NOT NULL,
    hash        TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    deleted_at  TEXT
);
CREATE TABLE manual_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    manual_id   INTEGER NOT NULL REFERENCES manuals(id),
    version     INTEGER NOT NULL,
    snapshot    TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    created_by  INTEGER,
    note        TEXT
);
CREATE TABLE manual_images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    manual_id   INTEGER NOT NULL REFERENCES manuals(id),
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE manual_access (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    manual_id   INTEGER NOT NULL REFERENCES manuals(id),
    user_id     INTEGER NOT NULL REFERENCES users(id),
    granted_at  TEXT NOT NULL,
    granted_by  INTEGER,
    revoked_at  TEXT,
    revoked_by  INTEGER
);
CREATE UNIQUE INDEX ux_manual_access_live ON manual_access (manual_id, user_id) WHERE revoked_at IS NULL;
CREATE TABLE manual_progress (
    user_id     INTEGER NOT NULL REFERENCES users(id),
    section_id  INTEGER NOT NULL REFERENCES manual_sections(id),
    hash        TEXT NOT NULL,
    read_at     TEXT NOT NULL,
    PRIMARY KEY (user_id, section_id)
);
""")

# 36 — ТЗ 28.10 §19: one sender per «Алиса» album at a time (no double send by «Завершить» and the retry job)
MIGRATIONS.append("""
ALTER TABLE alice_tasks ADD COLUMN send_claimed_at TEXT;
""")


def _widen_check(conn: sqlite3.Connection, table: str, old: str, new: str) -> None:
    """Rebuild a table whose CHECK must allow more values: its own SQL with the list widened, the rows copied,
    the indexes recreated (SQLite can't change a CHECK in place). Foreign keys are off during migrations.
    The AUTOINCREMENT counter is carried over, so a gap in ids survives the rebuild."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
    if old not in sql:
        raise RuntimeError(f"{table}: CHECK {old} not found")
    indexes = [r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL", (table,))]
    columns = ", ".join(r[1] for r in conn.execute(f"PRAGMA table_info({table})"))
    seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
    conn.execute(sql.replace(old, new, 1).replace(f"CREATE TABLE {table}", f"CREATE TABLE {table}__new", 1)
                 .replace(f'CREATE TABLE "{table}"', f"CREATE TABLE {table}__new", 1))
    conn.execute(f"INSERT INTO {table}__new ({columns}) SELECT {columns} FROM {table}")
    conn.execute(f"DROP TABLE {table}")
    conn.execute(f"ALTER TABLE {table}__new RENAME TO {table}")
    if seq is not None:
        conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (seq[0], table))
    for index in indexes:
        conn.execute(index)


def _alice_money(conn: sqlite3.Connection) -> None:
    """Migration 37 — ТЗ 28.10 §23–§25: «Алиса» tasks may be «Отклонено Яндексом» or deleted (softly, with the
    archive and the group cleanup tracked); payouts may be edited (versions) and annulled (kept, voided);
    a fine may be tied to «Алиса» and a task; settling a fine no longer overwrites who approved it."""
    _widen_check(conn, "alice_tasks", "'abandoned'", "'abandoned','yandex_rejected','deleted'")
    for column in ("deleted_at TEXT", "deleted_by INTEGER", "delete_reason TEXT", "archive_state TEXT",
                   "archive_message_ids TEXT", "unpublish_state TEXT", "status_message_id INTEGER"):
        conn.execute(f"ALTER TABLE alice_tasks ADD COLUMN {column}")
    _widen_check(conn, "payout_batches", "IN ('processed')", "IN ('processed','annulled')")
    for column in ("annulled_at TEXT", "annulled_by INTEGER", "annul_reason TEXT", "money_sent INTEGER",
                   "version INTEGER NOT NULL DEFAULT 1", "updated_at TEXT", "updated_by INTEGER"):
        conn.execute(f"ALTER TABLE payout_batches ADD COLUMN {column}")
    conn.execute("ALTER TABLE payout_items ADD COLUMN voided INTEGER NOT NULL DEFAULT 0")  # 1 — an older version, 2 — annulled
    conn.execute("""CREATE TABLE payout_versions (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id    INTEGER NOT NULL REFERENCES payout_batches(id),
        version     INTEGER NOT NULL,
        snapshot    TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        created_by  INTEGER,
        note        TEXT)""")
    for column in ("product TEXT", "alice_task_id INTEGER", "settled_at TEXT", "settled_by INTEGER"):
        conn.execute(f"ALTER TABLE financial_transactions ADD COLUMN {column}")


MIGRATIONS.append(_alice_money)

# ТЗ 29.10 §3: a manual keeps the look of its page — its cleaned style sheet and the body's class (versions keep the
# sheet too)
MIGRATIONS.append("""
ALTER TABLE manuals ADD COLUMN css TEXT;
ALTER TABLE manuals ADD COLUMN body_class TEXT;
ALTER TABLE manual_versions ADD COLUMN css TEXT
""")


def _yandex_plus(conn: sqlite3.Connection) -> None:
    """Migration 39 — ТЗ «Яндекс Плюс»: the second product of «Работа» lives in the «Алиса» tables with its own
    `product`: its own QR codes, executions (one photo), topics in its own photo-report group. Old rows are «Алиса».
    One execution going per person and product; a topic per person and product (the groups are separate)."""
    conn.execute("ALTER TABLE alice_qr ADD COLUMN product TEXT NOT NULL DEFAULT 'alice'")
    conn.execute("ALTER TABLE alice_tasks ADD COLUMN product TEXT NOT NULL DEFAULT 'alice'")
    conn.execute("DROP INDEX IF EXISTS ux_alice_tasks_active")
    conn.execute("CREATE UNIQUE INDEX ux_alice_tasks_active ON alice_tasks (user_id, product) WHERE status = 'in_progress'")
    conn.execute("CREATE INDEX ix_alice_tasks_product ON alice_tasks (product, status, completed_at)")
    conn.execute("CREATE INDEX ix_alice_qr_product ON alice_qr (product, archived_at)")
    conn.execute("""CREATE TABLE alice_topics__new (
        user_id     INTEGER NOT NULL REFERENCES users(id),
        product     TEXT NOT NULL DEFAULT 'alice',
        chat_id     INTEGER NOT NULL,
        thread_id   INTEGER NOT NULL,
        created_at  TEXT NOT NULL,
        PRIMARY KEY (user_id, product))""")
    conn.execute("""INSERT INTO alice_topics__new (user_id, product, chat_id, thread_id, created_at)
                    SELECT user_id, 'alice', chat_id, thread_id, created_at FROM alice_topics""")
    conn.execute("DROP TABLE alice_topics")
    conn.execute("ALTER TABLE alice_topics__new RENAME TO alice_topics")
    from .templates import REASON_KINDS

    if conn.execute("SELECT 1 FROM reason_templates WHERE kind = 'plus_reject'").fetchone():
        return  # a fresh database got them from migration 31 (it seeds every kind of today's code)
    for i, text in enumerate(REASON_KINDS["plus_reject"][1]):
        conn.execute("INSERT INTO reason_templates (kind, text, position, created_at) VALUES ('plus_reject', ?, ?, datetime('now'))",
                     (text, i + 1))


MIGRATIONS.append(_yandex_plus)

# 40 — «Яндекс Плюс» gets its own rate (plus_rate). It starts equal to the «Алиса» rate already set, so nothing
# changes until the owner sets it apart
MIGRATIONS.append("""
INSERT OR IGNORE INTO app_settings (key, value) SELECT 'plus_rate', value FROM app_settings WHERE key = 'alice_rate'
""")


def _tz3010(conn: sqlite3.Connection) -> None:
    """Migration 41 — ТЗ 30.10.

    §5: a cancelled training is a finished attempt. training_cancellations (one row per cancellation, already the
    counter) keeps what the attempt was: the trainer, the date, time and place, both confirmations, when the trainer
    was assigned and the training started. The candidate goes back to «Ожидают рассмотрения» (status `new`, no
    trainer); the next assignment is a new attempt, the old one stays in this row. Rows made before are filled
    from the event log where it has the data. Candidates waiting for a new date after a cancellation (1/3 and more)
    go back to «Ожидают рассмотрения» right away; refused ones stay where they are.

    §3: «Разрешить доступ» from «Попытки доступа» — who allowed it, when and with what result."""
    import json

    for column in ("trainer_id INTEGER", "training_date TEXT", "training_time TEXT", "training_location TEXT",
                   "candidate_confirmed_at TEXT", "trainer_confirmed_at TEXT", "attempt_started_at TEXT",
                   "training_started_at TEXT"):
        conn.execute(f"ALTER TABLE training_cancellations ADD COLUMN {column}")
    for column in ("restored_at TEXT", "restored_by INTEGER", "restore_result TEXT"):
        conn.execute(f"ALTER TABLE access_attempts ADD COLUMN {column}")
    # the attempt behind each earlier cancellation: the event written in the same transaction has the old values
    for row in conn.execute("SELECT id, application_id, at FROM training_cancellations").fetchall():
        for event in conn.execute("""SELECT old_value, new_value FROM event_logs WHERE event_type = 'TRAINING_CANCELLED'
                                     AND created_at = ? ORDER BY id""", (row["at"],)).fetchall():
            try:
                new, old = json.loads(event["new_value"] or "{}"), json.loads(event["old_value"] or "{}")
            except ValueError:
                continue
            if new.get("application") == row["application_id"]:
                conn.execute("""UPDATE training_cancellations SET trainer_id = ?, training_date = ?, training_time = ?,
                                training_location = ? WHERE id = ?""",
                             (old.get("trainer_id"), old.get("training_date"), old.get("training_time"),
                              old.get("training_location"), row["id"]))
                break
    # waiting for a new date after a cancellation → «Ожидают рассмотрения»; the trainer's part of the attempt ends
    from .timeutil import now_iso

    stamp = now_iso()
    waiting = conn.execute("""SELECT * FROM applications a WHERE status = 'scheduled' AND training_date IS NULL
                              AND training_started_at IS NULL
                              AND EXISTS (SELECT 1 FROM training_cancellations t WHERE t.application_id = a.id)""").fetchall()
    for app in waiting:
        conn.execute("""UPDATE training_cancellations SET trainer_id = COALESCE(trainer_id, ?),
                        attempt_started_at = COALESCE(attempt_started_at, ?)
                        WHERE id = (SELECT MAX(id) FROM training_cancellations WHERE application_id = ?)""",
                     (app["trainer_id"], app["trainer_assigned_at"], app["id"]))
        conn.execute("""UPDATE applications SET status = 'new', trainer_id = NULL, trainer_assigned_at = NULL,
                        trainer_confirmed_at = NULL, training_confirmed_at = NULL, training_set_by = NULL,
                        training_set_at = NULL, contact_timer_at = NULL, contact_answer = NULL, contact_answer_at = NULL,
                        reminded_eve = NULL, reminded_morning = NULL, version = version + 1 WHERE id = ?""", (app["id"],))
        conn.execute("""UPDATE training_requests SET status = 'stale', decided_at = ? WHERE application_id = ?
                        AND status = 'pending'""", (stamp, app["id"]))
        conn.execute("""INSERT INTO event_logs (user_id, actor_id, event_type, old_value, new_value, idempotency_key,
                        description, created_at) VALUES (?, 0, 'TRAINING_BACK_TO_REVIEW', ?, ?, ?, ?, ?)""",
                     (app["user_id"], json.dumps({"trainer_id": app["trainer_id"]}),
                      json.dumps({"application": app["id"]}), f"migration41:{app['id']}",
                      "ТЗ 30.10 §5: после отмены — в «Ожидают рассмотрения»", stamp))


MIGRATIONS.append(_tz3010)

# 30.10, события: заявка проверяется в приложении, карточки в боте у всех проверяющих помечаются решением
MIGRATIONS.append("""
CREATE TABLE event_entry_messages (
    entry_id    INTEGER NOT NULL REFERENCES event_entries(id),
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    photo       INTEGER NOT NULL DEFAULT 0
)
""")

# 18.11: личные разрешения из «Команды» — рассылка всем (тренеру — вне своей сети) и онбординг без админа
MIGRATIONS.append("""
ALTER TABLE users ADD COLUMN can_broadcast_all INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN can_onboard INTEGER NOT NULL DEFAULT 0
""")

# 18.11, выплаты: ручная сумма от бухгалтера и штуки, пересчитанные из неё (NULL — считалось из смен, как раньше)
MIGRATIONS.append("""
ALTER TABLE payout_items ADD COLUMN entered_amount INTEGER;
ALTER TABLE payout_items ADD COLUMN entered_units REAL
""")


def _internship_paid_units(conn: sqlite3.Connection) -> None:
    """Migration 45 — 18.11: стажировка идёт по оплаченному. `payout_items.internship_units` — сколько штук
    этой выплаты пошло в зачёт стажировки; `applications.internship_manual_units` — ручная правка владельца
    поверх выплат. Раз зачёт теперь по выплатам, у действующих стажёров засчитываются только первые
    `internship_units` штук: со смен сверх цели флаг training снимается (раньше помечались целиком)."""
    conn.execute("ALTER TABLE applications ADD COLUMN internship_manual_units REAL NOT NULL DEFAULT 0")
    conn.execute("ALTER TABLE payout_items ADD COLUMN internship_units REAL")
    row = conn.execute("SELECT value FROM app_settings WHERE key = 'internship_units'").fetchone()
    target = int(row[0]) if row and str(row[0]).strip().isdigit() else 20
    for app in conn.execute("SELECT id, user_id FROM applications WHERE status = 'internship' ORDER BY id").fetchall():
        seen = 0
        for shift in conn.execute(
                """SELECT id, fact_volume FROM shifts WHERE user_id = ? AND training = 1 AND fact_volume IS NOT NULL
                   AND status IN ('active', 'restored') ORDER BY shift_date, id""", (app["user_id"],)).fetchall():
            seen += shift["fact_volume"] or 0
            if seen > target:
                conn.execute("UPDATE shifts SET training = 0 WHERE id = ?", (shift["id"],))


MIGRATIONS.append(_internship_paid_units)


def _broadcast_ack_fine(conn: sqlite3.Connection) -> None:
    """Migration 46 — 19.11: a read deadline for broadcasts («✅ Я ознакомился» до ДД.ММ ЧЧ:ММ) and the automatic
    fine in units for missing it (ack_deadline_*; fined_at marks the deliveries already fined, ack_fines_done
    makes the pass once per broadcast). The ledger's source CHECK is widened: the auto-fine carries
    source = 'broadcast' (SQLite can't change a CHECK in place)."""
    _widen_check(conn, "financial_transactions",
                 "IN ('manual','final_cancel','report','no_show','payout','attendance')",
                 "IN ('manual','final_cancel','report','no_show','payout','attendance','broadcast')")
    for column in ("ack_deadline_min INTEGER", "ack_fine_units INTEGER", "ack_deadline_at TEXT",
                   "ack_fines_done INTEGER NOT NULL DEFAULT 0"):
        conn.execute(f"ALTER TABLE broadcasts ADD COLUMN {column}")
    conn.execute("ALTER TABLE broadcast_deliveries ADD COLUMN fined_at TEXT")


MIGRATIONS.append(_broadcast_ack_fine)


def _notify_queue(conn: sqlite3.Connection) -> None:
    """Migration 47 — 19.11: the queue behind the grouped staff notifications («Сводка»). Service notices
    («встал в график», «взял выходной»…) may be collected here instead of pinging managers at once; the
    scheduler flushes each chat's notices as one digest by its interval, outside the quiet hours."""
    _run_script(conn, """
    CREATE TABLE notify_queue (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id    INTEGER NOT NULL,
        category   TEXT NOT NULL,
        text       TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_notify_queue_chat ON notify_queue (chat_id, id);
    """)


MIGRATIONS.append(_notify_queue)


def _application_priority(conn: sqlite3.Connection) -> None:
    """Migration 48 — 19.11: the questionnaire's «приоритетное обучение». The candidate may mark their own
    application (the toggle at the end of the questionnaire, with a warning about the responsibility), or the
    staff may switch it on any application. `priority_by` — "candidate" or the staff's telegram_id; the mark
    is shown to staff on the onboarding cards, in «Обучение» and in the bot's messages."""
    _run_script(conn, """
    ALTER TABLE applications ADD COLUMN priority INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE applications ADD COLUMN priority_by TEXT;
    ALTER TABLE applications ADD COLUMN priority_at TEXT;
    """)


MIGRATIONS.append(_application_priority)


def _fines_exempt(conn: sqlite3.Connection) -> None:
    """Migration 49 — 19.11: the per-person «без штрафов» toggle in «Команда». The automatic fines are not
    applied to this person at all: the discipline checks (weekly norm, unmarked day) don't create violations,
    the broadcast read-deadline fine is skipped, and a no-show shift is excused instead of waiting for a
    decision — so the staff don't waive the same person's fines every day. Manual fines stay as they are."""
    _run_script(conn, "ALTER TABLE users ADD COLUMN fines_exempt INTEGER NOT NULL DEFAULT 0;")


MIGRATIONS.append(_fines_exempt)


def _app_hidden(conn: sqlite3.Connection) -> None:
    """Migration 50 — 19.11: a finished questionnaire can be hidden from «Завершённые» («Скрыть» on the card,
    the hidden ones sit under «Скрытые» below the list). A person who was blocked after being hired isn't shown
    there at all — no flag needed, the listing joins users and skips blocked ones."""
    _run_script(conn, "ALTER TABLE applications ADD COLUMN hidden_at TEXT; "
                      "ALTER TABLE applications ADD COLUMN hidden_by INTEGER;")


MIGRATIONS.append(_app_hidden)


def _ref_hidden(conn: sqlite3.Connection) -> None:
    """Migration 51 — 19.11: the referrer hides their own referral from «Мои рефералы» («Скрыть» on the card,
    the hidden ones sit under «Скрытые»). The staff's `hidden_at` on a finished questionnaire is a different
    thing — this one belongs to the person who invited."""
    _run_script(conn, "ALTER TABLE applications ADD COLUMN ref_hidden_at TEXT;")


MIGRATIONS.append(_ref_hidden)


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for number, step in enumerate(MIGRATIONS[version:], start=version + 1):
        # table rebuilds need foreign keys off; it can only be switched outside a transaction
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            if callable(step):
                step(conn)
            else:
                _run_script(conn, step)
            broken = conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError(f"migration {number} broke foreign keys: {broken[:3]}")
            conn.execute(f"PRAGMA user_version = {number}")
        except BaseException:
            conn.execute("ROLLBACK")
            conn.execute("PRAGMA foreign_keys = ON")
            raise
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys = ON")


def connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def _member_hidden(conn: sqlite3.Connection) -> None:
    """Migration 52 — 19.11: a blocked member can be hidden from the team lists («Скрыть» in «Команда»,
    the hidden ones sit under «Скрытые»). Unblock brings the person back to the lists by itself."""
    _run_script(conn, "ALTER TABLE users ADD COLUMN hidden_at TEXT; "
                      "ALTER TABLE users ADD COLUMN hidden_by INTEGER;")


MIGRATIONS.append(_member_hidden)


def _point_allowance(conn: sqlite3.Connection) -> None:
    """Migration 53 — 24.11: «Надбавка за точку» + «Распределение по точкам». points.bonus — the allowance
    (steps «от N оплаченных штук → R ₽ за день» + the weekdays it acts on, JSON); users.can_assign_points —
    the personal grant «Распределение по всем точкам» (any role, set by owner/admin); the ledger's source
    CHECK learns 'location_bonus' — the auto-bonus when a report is approved; broadcast_templates.kind —
    «Распределение» templates next to the broadcast ones (a default one is seeded)."""
    from .timeutil import now_iso  # local: db.py is below timeutil's users

    _run_script(conn, "ALTER TABLE points ADD COLUMN bonus TEXT; "
                      "ALTER TABLE users ADD COLUMN can_assign_points INTEGER NOT NULL DEFAULT 0; "
                      "ALTER TABLE broadcast_templates ADD COLUMN kind TEXT NOT NULL DEFAULT 'broadcast';")
    _widen_check(conn, "financial_transactions",
                 "IN ('manual','final_cancel','report','no_show','payout','attendance','broadcast')",
                 "IN ('manual','final_cancel','report','no_show','payout','attendance','broadcast','location_bonus')")
    # the stamp is the app's own (Moscow time with the offset), the same as every saved template's
    conn.execute(
        """INSERT INTO broadcast_templates (title, html, created_by, created_at, kind)
           VALUES ('График на день',
                   '<p>Привет, {имя}!</p><p>График на {дата}.</p><p>Твоя точка: <b>{точка}</b></p>'
                   || '<p>Коллеги рядом:</p><p>{коллеги}</p><p>{надбавка}</p>',
                   0, ?, 'assign')""", (now_iso(),))


MIGRATIONS.append(_point_allowance)


def _granular_grants(conn: sqlite3.Connection) -> None:
    """Migration 54 — 30.11: granular personal permissions. user_grants replaces the three users.can_*
    columns: any capability except roles/grants can be granted from «Команда» and acts on the whole team
    like an admin's. The existing toggles are carried over, the old columns are dropped."""
    from .timeutil import now_iso  # local: db.py is below timeutil's users

    _run_script(conn, """
        CREATE TABLE user_grants (
            user_id INTEGER NOT NULL REFERENCES users(id),
            capability TEXT NOT NULL,
            granted_at TEXT NOT NULL,
            granted_by INTEGER,
            PRIMARY KEY (user_id, capability)
        );
        CREATE INDEX idx_user_grants_capability ON user_grants (capability);
    """)
    stamp = now_iso()
    for column, capability in (("can_broadcast_all", "broadcast_all"), ("can_onboard", "registrations"),
                               ("can_assign_points", "assign_points")):
        conn.execute(f"INSERT INTO user_grants (user_id, capability, granted_at) "
                     f"SELECT id, ?, ? FROM users WHERE {column} = 1", (capability, stamp))
    _run_script(conn, "ALTER TABLE users DROP COLUMN can_broadcast_all; "
                      "ALTER TABLE users DROP COLUMN can_onboard; "
                      "ALTER TABLE users DROP COLUMN can_assign_points;")


MIGRATIONS.append(_granular_grants)


def _schedule_exempt(conn: sqlite3.Connection) -> None:
    """Migration 55 — 01.12: the per-person «не требовать график» toggle in «Команда». The schedule-marking
    system leaves this person alone: no unmarked highlighting in «День», no mark reminders, no unmarked or
    weekly-norm violations. Shifts they actually book keep their usual reminders and no-show rules."""
    _run_script(conn, "ALTER TABLE users ADD COLUMN schedule_exempt INTEGER NOT NULL DEFAULT 0;")


MIGRATIONS.append(_schedule_exempt)


def _assign_roster_default(conn: sqlite3.Connection) -> None:
    """Migration 56 — 01.12: the default «Отправить график» text becomes the point roster
    («📍 Распределение по точкам на {дата}» + {распределение}). Only the system default (created_by 0)
    is rewritten; personal templates stay. The title is kept so the default stays first in the
    title-sorted list the composer auto-picks."""
    from .timeutil import now_iso  # local: db.py is below timeutil's users

    conn.execute(
        "UPDATE broadcast_templates SET html = ?, updated_at = ? WHERE created_by = 0 AND kind = 'assign'",
        ('<p>📍 Распределение по точкам на {дата}</p><p>{распределение}</p>'
         '<p>❗️ВАЖНО: Каждый сотрудник работает строго на назначенной ему точке. '
         'Самостоятельная смена локации повлечет за собой штраф.</p>', now_iso()))


MIGRATIONS.append(_assign_roster_default)


def _team_limits(conn: sqlite3.Connection) -> None:
    """Migration 57 — 01.12: team daily volume limits. limit_requests — individual «выйти сверх лимита»
    requests: one pending per (user, date) (the partial unique index), an approval is one-time
    (used_at/used_shift_id) and expires at the end of its date (expires_at)."""
    _run_script(conn, """
CREATE TABLE limit_requests (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    shift_date TEXT NOT NULL,
    volume INTEGER NOT NULL,
    comment TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','cancelled','expired')),
    created_at TEXT NOT NULL,
    decided_by INTEGER,
    decided_at TEXT,
    decision_reason TEXT,
    expires_at TEXT,
    used_at TEXT,
    used_shift_id INTEGER REFERENCES shifts(id)
);
CREATE UNIQUE INDEX ux_limit_requests_pending ON limit_requests(user_id, shift_date) WHERE status = 'pending';
CREATE INDEX ix_limit_requests_date ON limit_requests(shift_date, status);
""")


MIGRATIONS.append(_team_limits)


def _ladder(conn: sqlite3.Connection) -> None:
    """Migration 58 — 01.12: LADDER (docs/tz-ladder.md). Career statuses BROKE…PRIME on users, the LP ledger
    (lp_transactions) with its owner-editable templates, the weekly evaluation cache (ladder_weeks), status
    history, promotion/demotion recommendations, per-week exceptions, the achievements catalog with versions
    and one-time confirmed claims, and the weekly leaderboard rank snapshots. Existing people start BROKE / 0 LP;
    every account gets a stable random anonymous number for the protected leaderboard."""
    import random

    from .timeutil import now_iso  # local: db.py is below timeutil's users

    _run_script(conn, """
ALTER TABLE users ADD COLUMN ladder_status TEXT NOT NULL DEFAULT 'BROKE'
    CHECK (ladder_status IN ('BROKE','GRINDER','CHAMP','HUSTLER','PRIME'));
ALTER TABLE users ADD COLUMN lp_total INTEGER NOT NULL DEFAULT 0 CHECK (lp_total >= 0);
ALTER TABLE users ADD COLUMN ladder_anon_no INTEGER;
CREATE UNIQUE INDEX ux_users_ladder_anon ON users(ladder_anon_no);
CREATE TABLE ladder_weeks (
    user_id INTEGER NOT NULL REFERENCES users(id),
    week_start TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    rejected INTEGER NOT NULL DEFAULT 0,
    plan INTEGER NOT NULL DEFAULT 0,
    pct REAL,
    fulfillment REAL,
    flags TEXT NOT NULL DEFAULT '',
    neutral_kind TEXT,
    neutral_reason TEXT,
    neutral_by INTEGER,
    neutral_at TEXT,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, week_start)
);
CREATE TABLE ladder_status_history (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    old_status TEXT,
    new_status TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('promotion','demotion','manual','initial')),
    reason TEXT,
    basis TEXT,
    changed_by INTEGER NOT NULL,
    changed_at TEXT NOT NULL,
    recommendation_id INTEGER,
    hidden_from_employee INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_ladder_history_user ON ladder_status_history(user_id, id);
CREATE TABLE ladder_recommendations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL CHECK (kind IN ('promote','demote')),
    target_status TEXT NOT NULL,
    weeks TEXT NOT NULL,
    lp_at_creation INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','rejected')),
    created_at TEXT NOT NULL,
    decided_by INTEGER,
    decided_at TEXT,
    decision_reason TEXT
);
CREATE INDEX ix_ladder_rec_user ON ladder_recommendations(user_id, status);
CREATE TABLE ladder_exceptions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    week_start TEXT NOT NULL,
    month TEXT NOT NULL,
    status TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('excused','no_tasks')),
    reason TEXT NOT NULL,
    granted_by INTEGER NOT NULL,
    granted_at TEXT NOT NULL,
    UNIQUE (user_id, week_start)
);
CREATE TABLE lp_transactions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    delta INTEGER NOT NULL CHECK (delta != 0),
    kind TEXT NOT NULL CHECK (kind IN ('award','deduct','annul','manual')),
    category TEXT NOT NULL,
    template_id INTEGER,
    reason TEXT,
    comment TEXT,
    recommended INTEGER,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','annulled')),
    linked_tx_id INTEGER REFERENCES lp_transactions(id),
    annulled_by INTEGER,
    annulled_at TEXT,
    annul_reason TEXT,
    balance_after INTEGER NOT NULL,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ix_lp_tx_user ON lp_transactions(user_id, created_at);
CREATE TABLE lp_templates (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('award','deduct')),
    title TEXT NOT NULL,
    min INTEGER NOT NULL,
    max INTEGER NOT NULL,
    free_form INTEGER NOT NULL DEFAULT 0,
    recommended INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE ladder_achievements (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    rarity TEXT NOT NULL CHECK (rarity IN ('common','uncommon','rare','epic','legendary')),
    icon TEXT NOT NULL,
    secret INTEGER NOT NULL DEFAULT 0,
    condition_type TEXT NOT NULL,
    condition_params TEXT NOT NULL DEFAULT '{}',
    reward TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    deleted_at TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE ladder_achievement_versions (
    id INTEGER PRIMARY KEY,
    achievement_id INTEGER NOT NULL REFERENCES ladder_achievements(id),
    version INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    changed_by INTEGER NOT NULL,
    changed_at TEXT NOT NULL
);
CREATE TABLE ladder_achievement_claims (
    id INTEGER PRIMARY KEY,
    achievement_id INTEGER NOT NULL REFERENCES ladder_achievements(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','rejected')),
    progress TEXT NOT NULL DEFAULT '{}',
    detected_at TEXT NOT NULL,
    decided_by INTEGER,
    decided_at TEXT,
    decision_reason TEXT,
    reward_lp_tx_id INTEGER REFERENCES lp_transactions(id)
);
CREATE UNIQUE INDEX ux_achievement_confirmed ON ladder_achievement_claims(user_id, achievement_id)
    WHERE status = 'confirmed';
CREATE UNIQUE INDEX ux_achievement_pending ON ladder_achievement_claims(user_id, achievement_id)
    WHERE status = 'pending';
CREATE TABLE ladder_rank_snapshots (
    user_id INTEGER NOT NULL REFERENCES users(id),
    week_start TEXT NOT NULL,
    place INTEGER NOT NULL,
    lp_total INTEGER NOT NULL,
    PRIMARY KEY (user_id, week_start)
);
""")
    stamp = now_iso()
    award = [
        ("Обучение новичка", 10, 30, 0, 0),
        ("Успешное сопровождение новичка", 20, 50, 0, 0),
        ("Помощь коллеге", 10, 30, 0, 0),
        ("Помощь команде в сложной ситуации", 10, 30, 0, 0),
        ("Инициативность и полезные предложения", 10, 30, 0, 0),
        ("Дисциплина и пунктуальность", 10, 20, 0, 0),
        ("Высокое качество работы", 10, 30, 0, 1),
        ("Перевыполнение объёма", 10, 50, 0, 1),
        ("Прочее", 1, 1_000_000, 1, 0),
    ]
    deduct = [
        ("Некачественная работа", 10, 30, 0, 0),
        ("Нарушение дисциплины", 10, 20, 0, 0),
        ("Невыполнение обязательств", 10, 30, 0, 0),
        ("Обман или ложные данные", 30, 100, 0, 0),
        ("Повторное нарушение", 1, 1_000_000, 1, 0),
        ("Прочее", 1, 1_000_000, 1, 0),
    ]
    for kind, rows in (("award", award), ("deduct", deduct)):
        for title, lo, hi, free, rec in rows:
            conn.execute(
                """INSERT INTO lp_templates (kind, title, min, max, free_form, recommended, enabled, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?)""", (kind, title, lo, hi, free, rec, stamp))
    used = set()
    for (uid,) in conn.execute("SELECT id FROM users").fetchall():
        n = random.randint(100, 999_999)
        while n in used:
            n = random.randint(100, 999_999)
        used.add(n)
        conn.execute("UPDATE users SET ladder_anon_no = ? WHERE id = ?", (n, uid))


MIGRATIONS.append(_ladder)


# 08.12: уведомление о выплате — рассылка, созданная при фиксации (NULL — не отправляли), и выбор «всем»
MIGRATIONS.append("""
ALTER TABLE payout_batches ADD COLUMN notify_broadcast_id INTEGER;
ALTER TABLE payout_batches ADD COLUMN notify_all INTEGER;
""")



def _review_fine_source(conn: sqlite3.Connection) -> None:
    """Migration 60 — 09.12: the ledger's source CHECK learns 'review_fine' — a fine given during report
    review without closing the report (reports.review_fine); one live fine of this kind per shift."""
    _widen_check(conn, "financial_transactions",
                 "IN ('manual','final_cancel','report','no_show','payout','attendance','broadcast','location_bonus')",
                 "IN ('manual','final_cancel','report','no_show','payout','attendance','broadcast','location_bonus','review_fine')")


MIGRATIONS.append(_review_fine_source)


# 09.12: аналитика — качество вручную за календарную неделю; журнал дописывается (история кто/когда),
# текущее значение недели — последняя запись; нет записей — оценки нет (не фиктивные 100%)
MIGRATIONS.append("""
CREATE TABLE quality_marks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    week_start TEXT NOT NULL,
    pct        INTEGER NOT NULL CHECK (pct >= 0 AND pct <= 100),
    comment    TEXT,
    set_by     INTEGER NOT NULL,
    set_at     TEXT NOT NULL
);
CREATE INDEX ix_quality_marks_user_week ON quality_marks (user_id, week_start);
""")


# 09.12: аналитика — составной индекс под выборку штрафов человека за период (user_id + event_date),
# ускоряет _fines/series/team без сканирования всего журнала
MIGRATIONS.append("""
CREATE INDEX IF NOT EXISTS ix_fin_user_date ON financial_transactions (user_id, event_date);
""")


def _assign_exempt(conn: sqlite3.Connection) -> None:
    """Migration 63 — 09.12: «Не показывать в распределении» — человек исчезает из списка «Смены → Распределение»
    у всех, включая себя, и назначить его там нельзя. Смены, «День» и история не затрагиваются."""
    _run_script(conn, "ALTER TABLE users ADD COLUMN assign_exempt INTEGER NOT NULL DEFAULT 0;")


MIGRATIONS.append(_assign_exempt)


def _rating_exempt(conn: sqlite3.Connection) -> None:
    """Migration 64 — 09.12: «Не учитывать в рейтинге» — человек не попадает в рейтинг LADDER и снапшоты мест.
    Скрытые из команды исключены из рейтинга и без тумблера, статус и LP человека не затрагиваются."""
    _run_script(conn, "ALTER TABLE users ADD COLUMN rating_exempt INTEGER NOT NULL DEFAULT 0;")


MIGRATIONS.append(_rating_exempt)


def _paid_facts_backfill(conn: sqlite3.Connection) -> None:
    """Migration 65 — 09.12: факт всех прошлых выплаченных периодов приведён к реально оплаченным штукам
    (сумма после вычета долгов ÷ ставка на момент выплаты, округление вниз, только вниз) — просьба владельца:
    «сделано» в системе должно совпадать с тем, что оплачено. Исходный факт остаётся в отчётах и событиях."""
    from datetime import date

    from . import payouts
    for b in conn.execute(
            "SELECT id, period_from, period_to, created_by FROM payout_batches "
            "WHERE status != 'annulled' AND product IS NULL ORDER BY id").fetchall():
        for it in conn.execute(
                "SELECT user_id, entered_amount, fines, deductions, rate_base FROM payout_items "
                "WHERE batch_id = ? AND voided = 0 AND entered_amount > 0", (b["id"],)).fetchall():
            rate = it["rate_base"] or 0
            if rate <= 0:
                continue
            paid = max(0, (it["entered_amount"] - (it["fines"] or 0) - (it["deductions"] or 0)) // rate)
            # 12.12: миграция 65 historically lowered fact_volume; on a fresh DB there are no payouts yet,
            # and the current rule records the paid pieces separately (paid_volume), keeping the reported fact
            payouts.apply_paid_volumes(conn, it["user_id"], date.fromisoformat(b["period_from"]),
                                       date.fromisoformat(b["period_to"]), paid, b["id"], b["created_by"] or 0)


MIGRATIONS.append(_paid_facts_backfill)


# 66 (10.12): своя картинка достижения (file_id из /admin/media) — квадратная PNG владельца вместо значка
MIGRATIONS.append("ALTER TABLE ladder_achievements ADD COLUMN icon_image TEXT")


def _claims_revoked(conn: sqlite3.Connection) -> None:
    """67 (10.12): отзыв выданного достижения — статус 'revoked' (CHECK пересозданием таблицы)."""
    conn.execute("ALTER TABLE ladder_achievement_claims RENAME TO ladder_achievement_claims_old")
    conn.execute("""CREATE TABLE ladder_achievement_claims (
        id INTEGER PRIMARY KEY,
        achievement_id INTEGER NOT NULL REFERENCES ladder_achievements(id),
        user_id INTEGER NOT NULL REFERENCES users(id),
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','rejected','revoked')),
        progress TEXT NOT NULL DEFAULT '{}',
        detected_at TEXT NOT NULL,
        decided_by INTEGER,
        decided_at TEXT,
        decision_reason TEXT,
        reward_lp_tx_id INTEGER REFERENCES lp_transactions(id)
    )""")
    conn.execute("INSERT INTO ladder_achievement_claims SELECT * FROM ladder_achievement_claims_old")
    conn.execute("DROP TABLE ladder_achievement_claims_old")
    conn.execute("CREATE UNIQUE INDEX ux_achievement_confirmed ON ladder_achievement_claims(user_id, achievement_id) "
                 "WHERE status = 'confirmed'")
    conn.execute("CREATE UNIQUE INDEX ux_achievement_pending ON ladder_achievement_claims(user_id, achievement_id) "
                 "WHERE status = 'pending'")


MIGRATIONS.append(_claims_revoked)


# 68 (10.12): неделя LADDER по скриншоту качества — объём = опубликовано, качество = отклонения со скриншота
MIGRATIONS.append("""ALTER TABLE ladder_weeks ADD COLUMN src_published INTEGER;
ALTER TABLE ladder_weeks ADD COLUMN src_quality REAL;
ALTER TABLE ladder_weeks ADD COLUMN src_at TEXT;
ALTER TABLE ladder_weeks ADD COLUMN src_by INTEGER""")


def _contacts(conn: sqlite3.Connection) -> None:
    """69 (10.12): контакты для связи — номера телефона человека, которые руководитель подтвердил после звонка.
    Заявка сотрудника ложится в те же profile_requests (вид «contacts», CHECK пересозданием таблицы); сам список
    номеров — user_contacts (первый по порядку — основной). «Обзвон»: журнал звонков call_log — по строке на
    попытку, результат отмечается после разговора."""
    _widen_check(conn, "profile_requests", "('profile','payment')", "('profile','payment','contacts')")
    conn.execute("CREATE INDEX ix_profile_requests_user ON profile_requests (user_id, kind)")
    conn.execute("""CREATE TABLE user_contacts (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL REFERENCES users(id),
        phone       TEXT NOT NULL,
        label       TEXT,
        position    INTEGER NOT NULL DEFAULT 0,
        created_at  TEXT NOT NULL,
        created_by  INTEGER
    )""")
    conn.execute("CREATE INDEX ix_user_contacts_user ON user_contacts (user_id, position)")
    conn.execute("""CREATE TABLE call_log (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL REFERENCES users(id),
        caller_id   INTEGER REFERENCES users(id),
        call_date   TEXT NOT NULL,
        contact_id  INTEGER,
        started_at  TEXT NOT NULL,
        result      TEXT CHECK (result IS NULL OR result IN ('yes','no','later','no_answer','wrong')),
        note        TEXT,
        decided_at  TEXT
    )""")
    conn.execute("CREATE INDEX ix_call_log_day ON call_log (call_date, user_id)")
    conn.execute("CREATE INDEX ix_call_log_user ON call_log (user_id, id)")


MIGRATIONS.append(_contacts)


# 70 (10.12): индексы для счётчика «Ждут решения» (опрос каждые 30 секунд у каждого руководителя) и «Обзвона» —
# до этого таблицы смен, штрафов, нарушений и заявок событий читались целиком ради нескольких открытых строк
MIGRATIONS.append("""CREATE INDEX IF NOT EXISTS ix_shifts_report_state ON shifts (report_state);
CREATE INDEX IF NOT EXISTS ix_event_entries_status ON event_entries (status);
CREATE INDEX IF NOT EXISTS ix_fin_status ON financial_transactions (status);
CREATE INDEX IF NOT EXISTS ix_violations_kind_week ON attendance_violations (kind, week_start_date);
CREATE INDEX IF NOT EXISTS ix_call_log_caller ON call_log (caller_id)""")


# 71 (10.12): «Неверный номер» в «Обзвоне» — текущий статус дня сбрасывается, когда человек указал номера заново
# (заявка) или руководитель вписал их сам: строка звонка остаётся в истории, но помечается cleared_at
MIGRATIONS.append("ALTER TABLE call_log ADD COLUMN cleared_at TEXT")


def _events_rework(conn: sqlite3.Connection) -> None:
    """72 (10.12): события — участники, состав и «Колесо удачи».
    `events.audience` — JSON-список id людей, для которых событие (NULL — для всех открытых).
    «Колесо удачи» — третий вид события (mode = 'raffle', порог в target): raffle_invited_at — когда позвали на
    розыгрыш, raffle_auto_min — через сколько минут после «Позвать» колесо крутится само (NULL — только кнопкой),
    raffle_at — назначенный момент прокрута, raffle_spin — счётчик прокрутов, raffle_winner_id и raffle_spun_at —
    победитель и время последнего прокрута. event_participants — кто участвует (вступают сами при старте),
    reminded_end_at — напоминание «осталось 15 минут» отправлено; event_raffles — история розыгрышей;
    event_prizes — денежный бонус победителю (одному человеку — один раз за событие)."""
    _widen_check(conn, "events", "'first_to_reach','accumulative'", "'first_to_reach','accumulative','raffle'")
    _run_script(conn, """ALTER TABLE events ADD COLUMN audience TEXT;
                         ALTER TABLE events ADD COLUMN reminded_start_at TEXT;
                         ALTER TABLE events ADD COLUMN raffle_auto_min INTEGER;
                         ALTER TABLE events ADD COLUMN raffle_invited_at TEXT;
                         ALTER TABLE events ADD COLUMN raffle_at TEXT;
                         ALTER TABLE events ADD COLUMN raffle_spin INTEGER NOT NULL DEFAULT 0;
                         ALTER TABLE events ADD COLUMN raffle_winner_id INTEGER;
                         ALTER TABLE events ADD COLUMN raffle_spun_at TEXT""")
    conn.execute("""CREATE TABLE event_participants (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id         INTEGER NOT NULL REFERENCES events(id),
        user_id          INTEGER NOT NULL REFERENCES users(id),
        joined_at        TEXT NOT NULL,
        reminded_end_at TEXT,
        UNIQUE (event_id, user_id)
    )""")
    conn.execute("""CREATE TABLE event_raffles (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id         INTEGER NOT NULL REFERENCES events(id),
        spin             INTEGER NOT NULL,
        winner_id        INTEGER NOT NULL REFERENCES users(id),
        spun_at          TEXT NOT NULL,
        spun_by          INTEGER,
        UNIQUE (event_id, spin)
    )""")
    conn.execute("""CREATE TABLE event_prizes (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id    INTEGER NOT NULL REFERENCES events(id),
        user_id     INTEGER NOT NULL REFERENCES users(id),
        tx_id       INTEGER REFERENCES financial_transactions(id),
        amount      INTEGER,
        created_at  TEXT NOT NULL,
        created_by  INTEGER,
        key         TEXT NOT NULL UNIQUE,
        UNIQUE (event_id, user_id)
    )""")


MIGRATIONS.append(_events_rework)


def _lazy_rule_v2(conn: sqlite3.Connection) -> None:
    """73 (10.12): правило налога на лень v2 («меньше порога ИЛИ меньше запроса», допуск выдачи команды
    `lazy_day_tolerance`) действует с дня выкладки — прошлые дни не пересчитываются (решение владельца).
    Граница хранится в raw:lazy_rule_v2_since; повторный накат её не двигает."""
    from .timeutil import now_local
    conn.execute("INSERT INTO app_settings (key, value) VALUES ('raw:lazy_rule_v2_since', ?) "
                 "ON CONFLICT(key) DO NOTHING", (now_local().date().isoformat(),))


MIGRATIONS.append(_lazy_rule_v2)


def _analytics_controls(conn: sqlite3.Connection) -> None:
    """74 (10.12): «Не включать в аналитику» на человеке + период «Запрошено/Выдано/Недобор».
    `users.analytics_exempt` — человек вне аналитики целиком (список, итоги, экспорт); скрытые и заблокированные
    исключаются и без него. `period_actuals` — вручную введённая выдача за период (network_id 0 — вся команда,
    иначе сеть актёра); запрошено считается автоматом из смен."""
    conn.execute("ALTER TABLE users ADD COLUMN analytics_exempt INTEGER NOT NULL DEFAULT 0")
    conn.execute("""CREATE TABLE period_actuals (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        date_from  TEXT NOT NULL,
        date_to    TEXT NOT NULL,
        network_id INTEGER NOT NULL DEFAULT 0,
        issued     INTEGER NOT NULL,
        set_by     INTEGER,
        set_at     TEXT NOT NULL,
        UNIQUE (date_from, date_to, network_id)
    )""")


MIGRATIONS.append(_analytics_controls)


def _duels(conn: sqlite3.Connection) -> None:
    """75 (10.12, просьба заказчика): «Дуэль» — один на один по согласию обоих (этап 3 плана 10.12).
    duels: соперники user_a/user_b, источник результата source ('entries' — заявки со скриншотом внутри дуэли,
    'report' — принятый отчёт за смену report_date, 'event' — подтверждённое в событии event_id), формат format
    ('first' — кто первым сделает target, 'most' — кто больше за период), ставка stake_type ('none', 'fine' —
    штраф в штуках, 'transfer' — перевод от проигравшего победителю, 'prize' — свой приз текстом stake_text),
    stake_amount, согласие accepted_a_at/accepted_b_at, accept_until — до кого ждут ответа, статус status
    ('offered' → 'active' → 'finished' | 'declined' | 'expired' | 'cancelled'), итог result ('win' | 'draw' |
    'none') и winner_id, stake_tx — JSON-список проводок ставки, stake_error — почему ставка не начислилась.
    duel_entries — заявки дуэли (число, скриншот, pending_review → confirmed | rejected)."""
    conn.execute("""CREATE TABLE duels (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        title            TEXT NOT NULL,
        description      TEXT,
        description_html TEXT,
        photo_file_id    TEXT,
        created_by       INTEGER NOT NULL,
        created_at       TEXT NOT NULL,
        starts_at        TEXT NOT NULL,
        ends_at          TEXT NOT NULL,
        accept_until     TEXT NOT NULL,
        user_a           INTEGER NOT NULL REFERENCES users(id),
        user_b           INTEGER NOT NULL REFERENCES users(id),
        source           TEXT NOT NULL CHECK (source IN ('entries','report','event')),
        format           TEXT NOT NULL CHECK (format IN ('first','most')),
        target           INTEGER,
        event_id         INTEGER REFERENCES events(id),
        report_date      TEXT,
        stake_type       TEXT NOT NULL DEFAULT 'none' CHECK (stake_type IN ('none','fine','transfer','prize')),
        stake_amount     INTEGER,
        stake_text       TEXT,
        accepted_a_at    TEXT,
        accepted_b_at    TEXT,
        status           TEXT NOT NULL DEFAULT 'offered'
                         CHECK (status IN ('offered','active','finished','declined','expired','cancelled')),
        winner_id        INTEGER REFERENCES users(id),
        result           TEXT CHECK (result IN ('win','draw','none')),
        finished_at      TEXT,
        reason           TEXT,
        stake_tx         TEXT,
        stake_error      TEXT,
        version          INTEGER NOT NULL DEFAULT 1,
        key              TEXT NOT NULL UNIQUE
    )""")
    conn.execute("""CREATE TABLE duel_entries (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        duel_id        INTEGER NOT NULL REFERENCES duels(id),
        user_id        INTEGER NOT NULL REFERENCES users(id),
        attempt        INTEGER NOT NULL,
        value          INTEGER NOT NULL CHECK (value > 0),
        photo_file_id  TEXT NOT NULL,
        status         TEXT NOT NULL DEFAULT 'pending_review'
                       CHECK (status IN ('pending_review','confirmed','rejected')),
        reason         TEXT,
        submitted_at   TEXT NOT NULL,
        reviewed_by    INTEGER,
        reviewed_at    TEXT
    )""")
    conn.execute("CREATE INDEX ix_duel_entries_duel ON duel_entries (duel_id, status)")
    conn.execute("CREATE INDEX ix_duels_status ON duels (status)")


MIGRATIONS.append(_duels)


def _point_ratings(conn: sqlite3.Connection) -> None:
    """76 (11.12, просьба заказчика): точки — оценка по дням недели и лимит людей на отдельные дни (этап 4 плана 10.12).
    `points.rating` — JSON {"0": "good"}: оценка руководителя по дню недели (0 — понедельник), пусто — оценки нет;
    пока включён тумблер «Автоматическая оценка точек», действует оценка системы по последним 90 дням (point_stats.py),
    а эта хранится и возвращается, когда тумблер выключают. `points.capacity_days` — JSON {"0": 3}: лимит людей
    на конкретный день недели, день без записи живёт по общему лимиту `capacity` (services.capacity_on)."""
    conn.execute("ALTER TABLE points ADD COLUMN rating TEXT")
    conn.execute("ALTER TABLE points ADD COLUMN capacity_days TEXT")


MIGRATIONS.append(_point_ratings)


def _finance_fund(conn: sqlite3.Connection) -> None:
    """77 (11.12, ТЗ финансовой системы владельца): «Финансы владельца» — безопасная основа (fund.py).
    Отдельный журнал фонда fund_ops (только дополняется) НЕ трогает журнал денег сотрудника
    financial_transactions. Деньги — целые рубли, время — ISO-текст, JSON — текст. Версии распределения
    fund_split_rules (сумма ровно 100), источники fund_sources (пять встроенных + custom владельца,
    уникальность kind только среди встроенных — partial unique index), история процентов fund_source_rules.
    Начисления fund_accruals (event_key уникален — защита от дублей на уровне базы), история изменений
    fund_accrual_changes, задачи пополнения fund_tasks (статус check зарезервирован для следующих этапов),
    связь fund_task_items, взносы fund_payments. Расходы fund_expenses (три бюджета, возвраты fund_refunds,
    подкатегории fund_subcategories, фото чеков media JSON), сверки fund_reconciliations,
    аудит fund_audit (только дополняется). created_by везде — Telegram ID действовавшего."""
    from .services import now_iso

    stamp = now_iso()
    conn.execute("""CREATE TABLE fund_split_rules (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        ops_pct     INTEGER NOT NULL CHECK (ops_pct BETWEEN 0 AND 100),
        team_pct    INTEGER NOT NULL CHECK (team_pct BETWEEN 0 AND 100),
        reserve_pct INTEGER NOT NULL CHECK (reserve_pct BETWEEN 0 AND 100),
        created_at  TEXT NOT NULL,
        created_by  INTEGER NOT NULL,
        note        TEXT,
        CHECK (ops_pct + team_pct + reserve_pct = 100)
    )""")
    conn.execute("""CREATE TABLE fund_sources (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        kind         TEXT NOT NULL CHECK (kind IN ('subscription','referral','lazy_tax','company_fine','manual','custom')),
        title        TEXT NOT NULL,
        percent      INTEGER CHECK (percent BETWEEN 0 AND 100),
        fixed_amount INTEGER CHECK (fixed_amount >= 0),
        builtin      INTEGER NOT NULL DEFAULT 0,
        created_at   TEXT NOT NULL,
        archived     INTEGER NOT NULL DEFAULT 0
    )""")
    conn.execute("CREATE UNIQUE INDEX ix_fund_sources_builtin_kind ON fund_sources (kind) WHERE builtin = 1")
    conn.execute("""CREATE TABLE fund_source_rules (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id    INTEGER NOT NULL REFERENCES fund_sources(id),
        percent      INTEGER CHECK (percent BETWEEN 0 AND 100),
        fixed_amount INTEGER CHECK (fixed_amount >= 0),
        created_at   TEXT NOT NULL,
        created_by   INTEGER NOT NULL
    )""")
    conn.execute("CREATE INDEX ix_fund_source_rules_source ON fund_source_rules (source_id, id)")
    conn.execute("""CREATE TABLE fund_subcategories (
        id       INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL CHECK (category IN ('ops','team','reserve')),
        title    TEXT NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0,
        UNIQUE (category, title)
    )""")
    conn.execute("""CREATE TABLE fund_tasks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        status      TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','partial','full','check','adjusted','annulled')),
        amount      INTEGER NOT NULL CHECK (amount >= 0),
        paid        INTEGER NOT NULL DEFAULT 0 CHECK (paid >= 0),
        detail      TEXT,
        payout_ids  TEXT,
        merged_into INTEGER REFERENCES fund_tasks(id),
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        closed_at   TEXT,
        history     TEXT
    )""")
    conn.execute("CREATE INDEX ix_fund_tasks_status ON fund_tasks (status)")
    conn.execute("""CREATE TABLE fund_accruals (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        event_key      TEXT NOT NULL UNIQUE,
        kind           TEXT NOT NULL,
        user_id        INTEGER REFERENCES users(id),
        payout_id      INTEGER,
        payout_version INTEGER,
        source_amount  INTEGER,
        percent        INTEGER CHECK (percent BETWEEN 0 AND 100),
        amount         INTEGER NOT NULL CHECK (amount >= 0),
        rule_id        INTEGER REFERENCES fund_source_rules(id),
        status         TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','in_task','filled','void')),
        task_id        INTEGER REFERENCES fund_tasks(id),
        paid           INTEGER NOT NULL DEFAULT 0 CHECK (paid >= 0),
        created_at     TEXT NOT NULL,
        voided_at      TEXT,
        void_reason    TEXT
    )""")
    conn.execute("CREATE INDEX ix_fund_accruals_status ON fund_accruals (status)")
    conn.execute("CREATE INDEX ix_fund_accruals_task ON fund_accruals (task_id)")
    conn.execute("CREATE INDEX ix_fund_accruals_kind ON fund_accruals (kind)")
    conn.execute("""CREATE TABLE fund_accrual_changes (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        accrual_id INTEGER NOT NULL REFERENCES fund_accruals(id),
        old_amount INTEGER NOT NULL,
        new_amount INTEGER NOT NULL,
        reason     TEXT,
        created_at TEXT NOT NULL,
        created_by INTEGER NOT NULL
    )""")
    conn.execute("CREATE INDEX ix_fund_accrual_changes_accrual ON fund_accrual_changes (accrual_id)")
    conn.execute("""CREATE TABLE fund_task_items (
        task_id    INTEGER NOT NULL REFERENCES fund_tasks(id),
        accrual_id INTEGER NOT NULL REFERENCES fund_accruals(id),
        PRIMARY KEY (task_id, accrual_id)
    )""")
    conn.execute("""CREATE TABLE fund_payments (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id       INTEGER NOT NULL REFERENCES fund_tasks(id),
        amount        INTEGER NOT NULL CHECK (amount > 0),
        split_rule_id INTEGER NOT NULL REFERENCES fund_split_rules(id),
        created_at    TEXT NOT NULL,
        created_by    INTEGER NOT NULL
    )""")
    conn.execute("CREATE INDEX ix_fund_payments_task ON fund_payments (task_id)")
    conn.execute("""CREATE TABLE fund_expenses (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        title          TEXT NOT NULL,
        category       TEXT NOT NULL CHECK (category IN ('ops','team','reserve')),
        subcategory_id INTEGER REFERENCES fund_subcategories(id),
        description    TEXT,
        comment        TEXT,
        amount         INTEGER NOT NULL CHECK (amount > 0),
        expense_date   TEXT NOT NULL,
        status         TEXT NOT NULL DEFAULT 'draft'
                       CHECK (status IN ('draft','planned','posted','annulled','partial_refund','refunded')),
        refunded       INTEGER NOT NULL DEFAULT 0 CHECK (refunded >= 0),
        hidden         INTEGER NOT NULL DEFAULT 0,
        media          TEXT,
        created_at     TEXT NOT NULL,
        created_by     INTEGER NOT NULL,
        updated_at     TEXT NOT NULL,
        posted_at      TEXT,
        posted_by      INTEGER,
        annulled_at    TEXT,
        annul_reason   TEXT
    )""")
    conn.execute("CREATE INDEX ix_fund_expenses_status ON fund_expenses (status)")
    conn.execute("CREATE INDEX ix_fund_expenses_category ON fund_expenses (category)")
    conn.execute("CREATE INDEX ix_fund_expenses_date ON fund_expenses (expense_date)")
    conn.execute("CREATE INDEX ix_fund_expenses_subcategory ON fund_expenses (subcategory_id)")
    conn.execute("""CREATE TABLE fund_refunds (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        expense_id INTEGER NOT NULL REFERENCES fund_expenses(id),
        amount     INTEGER NOT NULL CHECK (amount > 0),
        comment    TEXT,
        created_at TEXT NOT NULL,
        created_by INTEGER NOT NULL
    )""")
    conn.execute("CREATE INDEX ix_fund_refunds_expense ON fund_refunds (expense_id)")
    conn.execute("""CREATE TABLE fund_ops (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        kind          TEXT NOT NULL CHECK (kind IN ('inflow','expense','refund','correction','annul')),
        category      TEXT NOT NULL CHECK (category IN ('ops','team','reserve')),
        delta         INTEGER NOT NULL CHECK (delta != 0),
        source_id     INTEGER REFERENCES fund_sources(id),
        task_id       INTEGER REFERENCES fund_tasks(id),
        accrual_id    INTEGER REFERENCES fund_accruals(id),
        expense_id    INTEGER REFERENCES fund_expenses(id),
        payment_id    INTEGER REFERENCES fund_payments(id),
        split_rule_id INTEGER REFERENCES fund_split_rules(id),
        reverses_id   INTEGER REFERENCES fund_ops(id),
        corrects_id   INTEGER REFERENCES fund_ops(id),
        comment       TEXT,
        created_at    TEXT NOT NULL,
        created_by    INTEGER NOT NULL
    )""")
    conn.execute("CREATE INDEX ix_fund_ops_created ON fund_ops (created_at)")
    conn.execute("CREATE INDEX ix_fund_ops_category ON fund_ops (category)")
    conn.execute("CREATE INDEX ix_fund_ops_kind ON fund_ops (kind)")
    conn.execute("CREATE INDEX ix_fund_ops_task ON fund_ops (task_id)")
    conn.execute("CREATE INDEX ix_fund_ops_expense ON fund_ops (expense_id)")
    conn.execute("CREATE INDEX ix_fund_ops_source ON fund_ops (source_id)")
    conn.execute("""CREATE TABLE fund_reconciliations (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        calculated_amount INTEGER NOT NULL,
        entered_amount    INTEGER NOT NULL,
        difference        INTEGER NOT NULL,
        comment           TEXT,
        created_at        TEXT NOT NULL,
        created_by        INTEGER NOT NULL
    )""")
    conn.execute("""CREATE TABLE fund_audit (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        created_by INTEGER NOT NULL,
        action     TEXT NOT NULL,
        entity     TEXT NOT NULL,
        entity_id  INTEGER,
        old_value  TEXT,
        new_value  TEXT,
        comment    TEXT
    )""")
    conn.execute("CREATE INDEX ix_fund_audit_entity ON fund_audit (entity, entity_id)")
    conn.execute("CREATE INDEX ix_fund_audit_action ON fund_audit (action)")
    conn.execute("INSERT INTO fund_split_rules (ops_pct, team_pct, reserve_pct, created_at, created_by, note) "
                 "VALUES (50, 20, 30, ?, 0, 'Начальное распределение')", (stamp,))
    builtin = (("subscription", "Подписки", 20, None), ("referral", "Реферальные начисления", None, 1500),
               ("lazy_tax", "Налог на лень", 50, None), ("company_fine", "Дополнительные штрафы компании", 50, None),
               ("manual", "Ручное пополнение", None, None))
    for kind, title, percent, fixed in builtin:
        cur = conn.execute("INSERT INTO fund_sources (kind, title, percent, fixed_amount, builtin, created_at) "
                           "VALUES (?, ?, ?, ?, 1, ?)", (kind, title, percent, fixed, stamp))
        conn.execute("INSERT INTO fund_source_rules (source_id, percent, fixed_amount, created_at, created_by) "
                     "VALUES (?, ?, ?, ?, 0)", (cur.lastrowid, percent, fixed, stamp))


MIGRATIONS.append(_finance_fund)


# 78 (11.12): «Показывать объём прошлых дней» — личный тумблер владельца/админа на сотрудника (себе — можно).
# В «Графике» у включённого человека прошедшие дни показывают принятый факт против лимита («Сделано 430 из 400»),
# а не пустоту; день в состоянии «выполнено/заполнено» тоже получает цифры. Только отображение — запись не меняет.
MIGRATIONS.append("ALTER TABLE users ADD COLUMN limits_history INTEGER NOT NULL DEFAULT 0")


def _polls(conn: sqlite3.Connection) -> None:
    """79 (11.12, просьба заказчика): «Опрос» в рассылке. Опрос — это строка рассылки (реестр, адресаты, подпись,
    вложение, доставки, история) плюс настройки голосования. polls: вопрос question, необязательное описание
    description/description_html, тумблеры multiple (несколько ответов), show_names (имена участников, иначе
    анонимно), allow_suggest (участники предлагают варианты), allow_change (смена ответа), random_order (случайный
    порядок у каждого), quiz (правильные ответы), срок deadline_min (пресет 30/60/180/360/1440 минут или NULL —
    без срока) и deadline_at, статус status ('active' → 'closed'), closed_reason ('deadline' | 'manual'),
    results_sent — одноразовый флаг рассылки итогов (как ack_fines_done). poll_options: варианты position/text,
    correct (правильный в викторине), suggested_by (NULL — вариант автора, иначе предложивший участник).
    poll_votes: голос участника за вариант, UNIQUE(poll_id, option_id, user_id) — один голос за вариант."""
    conn.execute("""CREATE TABLE polls (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        broadcast_id     INTEGER NOT NULL UNIQUE REFERENCES broadcasts(id),
        question         TEXT NOT NULL,
        description      TEXT,
        description_html TEXT,
        multiple         INTEGER NOT NULL DEFAULT 0,
        show_names       INTEGER NOT NULL DEFAULT 0,
        allow_suggest    INTEGER NOT NULL DEFAULT 0,
        allow_change     INTEGER NOT NULL DEFAULT 0,
        random_order     INTEGER NOT NULL DEFAULT 0,
        quiz             INTEGER NOT NULL DEFAULT 0,
        deadline_min     INTEGER CHECK (deadline_min IS NULL OR deadline_min IN (30,60,180,360,1440)),
        deadline_at      TEXT,
        status           TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
        closed_at        TEXT,
        closed_reason    TEXT CHECK (closed_reason IN ('deadline','manual')),
        results_sent     INTEGER NOT NULL DEFAULT 0,
        created_by       INTEGER NOT NULL,
        created_at       TEXT NOT NULL,
        key              TEXT NOT NULL UNIQUE
    )""")
    conn.execute("""CREATE TABLE poll_options (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        poll_id      INTEGER NOT NULL REFERENCES polls(id),
        position     INTEGER NOT NULL,
        text         TEXT NOT NULL,
        correct      INTEGER NOT NULL DEFAULT 0,
        suggested_by INTEGER REFERENCES users(id),
        created_at   TEXT NOT NULL,
        UNIQUE (poll_id, position)
    )""")
    conn.execute("""CREATE TABLE poll_votes (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        poll_id    INTEGER NOT NULL REFERENCES polls(id),
        option_id  INTEGER NOT NULL REFERENCES poll_options(id),
        user_id    INTEGER NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        UNIQUE (poll_id, option_id, user_id)
    )""")
    conn.execute("CREATE INDEX ix_poll_votes_poll ON poll_votes (poll_id, user_id)")
    conn.execute("CREATE INDEX ix_poll_options_poll ON poll_options (poll_id, position)")
    conn.execute("CREATE INDEX ix_polls_status ON polls (status, deadline_at)")


MIGRATIONS.append(_polls)


def _ach_unique_reward(conn):
    """80 (11.12, просьба заказчика): флаг «уникальное» у достижения (скрыто полностью до получения, без заглушки)
    и учёт начисленной награды LP в заявке (reward_lp) для сверки при правке награды в обе стороны.
    unique — ключевое слово SQL, имя столбца в кавычках. Бэкфилл reward_lp из активной награды выданных заявок."""
    conn.execute('ALTER TABLE ladder_achievements ADD COLUMN "unique" INTEGER NOT NULL DEFAULT 0')
    conn.execute("ALTER TABLE ladder_achievement_claims ADD COLUMN reward_lp INTEGER NOT NULL DEFAULT 0")
    conn.execute("""UPDATE ladder_achievement_claims SET reward_lp = COALESCE(
        (SELECT t.delta FROM lp_transactions t
         WHERE t.id = ladder_achievement_claims.reward_lp_tx_id AND t.status = 'active' AND t.delta > 0), 0)
        WHERE status = 'confirmed'""")


MIGRATIONS.append(_ach_unique_reward)


def _polls_lifecycle(conn):
    """81 (11.12, просьба заказчика): lifecycle опросов как у событий (visibility/hidden_at/deleted_at/version),
    кастомный срок (deadline_value + deadline_unit, deadline_min остаётся для пресетов), награды викторины
    (reward/penalty: money/lp/prize/none) и метки рассылок для правки/удаления отправленных сообщений."""
    conn.execute("ALTER TABLE polls ADD COLUMN visibility TEXT NOT NULL DEFAULT 'auto'")
    conn.execute("ALTER TABLE polls ADD COLUMN hidden_at TEXT")
    conn.execute("ALTER TABLE polls ADD COLUMN deleted_at TEXT")
    conn.execute("ALTER TABLE polls ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
    conn.execute("ALTER TABLE polls ADD COLUMN updated_at TEXT")
    conn.execute("ALTER TABLE polls ADD COLUMN deadline_value INTEGER")
    conn.execute("ALTER TABLE polls ADD COLUMN deadline_unit TEXT CHECK (deadline_unit IN ('sec','min','hour','day'))")
    conn.execute("ALTER TABLE polls ADD COLUMN reward_type TEXT NOT NULL DEFAULT 'none' CHECK (reward_type IN ('money','lp','prize','none'))")
    conn.execute("ALTER TABLE polls ADD COLUMN reward_amount INTEGER")
    conn.execute("ALTER TABLE polls ADD COLUMN reward_text TEXT")
    conn.execute("ALTER TABLE polls ADD COLUMN penalty_type TEXT NOT NULL DEFAULT 'none' CHECK (penalty_type IN ('money','lp','none'))")
    conn.execute("ALTER TABLE polls ADD COLUMN penalty_amount INTEGER")
    conn.execute("ALTER TABLE broadcasts ADD COLUMN deleted_at TEXT")
    conn.execute("ALTER TABLE broadcasts ADD COLUMN edited_at TEXT")


MIGRATIONS.append(_polls_lifecycle)


def _payout_exempt(conn: sqlite3.Connection) -> None:
    """82 (12.12, хотфикс заказчика): «Не учитывать в выплатах» — человек вообще не появляется в мастере
    выплат (ни в списке, ни в «Заполнить по фото»); долги и история остаются. Тумблер в «Команде»,
    себе можно поставить самому. Миграции 85–88 — ветки финансов, при слиянии 17.12 встали после боевых 82–84."""
    conn.execute("ALTER TABLE users ADD COLUMN payout_exempt INTEGER NOT NULL DEFAULT 0")


MIGRATIONS.append(_payout_exempt)


def _paid_volume(conn: sqlite3.Connection) -> None:
    """83 (12.12, просьба заказчика): три показателя раздельно — план (shifts.volume), сделанные
    (fact_volume из отчёта, выплатой больше НЕ перезаписывается) и оплаченные (shifts.paid_volume —
    штуки, реально оплаченные выплатой за период). Заполнение для прошлых выплат: оплаченные штуки
    распределяются пропорционально текущему факту смен периода (оценка для уже выплаченных периодов)."""
    conn.execute("ALTER TABLE shifts ADD COLUMN paid_volume INTEGER CHECK (paid_volume IS NULL OR paid_volume >= 0)")
    _paid_volume_backfill(conn)


def _paid_volume_backfill(conn: sqlite3.Connection) -> None:
    """Оплаченные штуки прошлых выплат — пропорционально текущему факту смен периода (оценка)."""
    from datetime import date

    from . import payouts
    for b in conn.execute(
            "SELECT id, period_from, period_to, created_by FROM payout_batches "
            "WHERE status != 'annulled' AND product IS NULL ORDER BY id").fetchall():
        for it in conn.execute(
                "SELECT user_id, entered_amount, fines, deductions, rate_base FROM payout_items "
                "WHERE batch_id = ? AND voided = 0 AND entered_amount > 0", (b["id"],)).fetchall():
            rate = it["rate_base"] or 0
            if rate <= 0:
                continue
            paid = max(0, (it["entered_amount"] - (it["fines"] or 0) - (it["deductions"] or 0)) // rate)
            payouts.apply_paid_volumes(conn, it["user_id"], date.fromisoformat(b["period_from"]),
                                       date.fromisoformat(b["period_to"]), paid, b["id"], b["created_by"] or 0)


MIGRATIONS.append(_paid_volume)


def _instructor_requests(conn: sqlite3.Connection) -> None:
    """84 (16.12, ТЗ заказчика): заявка сотрудника на инструкторство — с порога статуса LADDER
    (настройка ladder_instructor_from, по умолчанию CHAMP), решает владелец; одна живая заявка на человека."""
    _run_script(conn, """
    CREATE TABLE instructor_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','rejected','cancelled')),
        created_at TEXT NOT NULL,
        decided_at TEXT,
        decided_by INTEGER,
        reason TEXT
    );
    CREATE UNIQUE INDEX ux_instructor_req_pending ON instructor_requests (user_id) WHERE status = 'pending';
    """)


MIGRATIONS.append(_instructor_requests)


def _application_experience(conn: sqlite3.Connection) -> None:
    """85 (18.12, ТЗ онбординга §7–8): блок анкеты «Предыдущий опыт работы» — exp_kind (none — не работал,
    no_people — работал без общения с людьми, people — работал с людьми, both — оба направления), exp_sphere —
    сфера или место работы текстом, exp_people — выбранные направления с общением (JSON-список названий из
    настройки experience_directions), exp_duration — продолжительность, необязательно; updated_at — дата
    последнего сохранения анкеты (правка анкеты — в той же записи). У старых анкет всё пусто — «не заполнено»."""
    _run_script(conn, """
    ALTER TABLE applications ADD COLUMN exp_kind TEXT CHECK (exp_kind IS NULL OR exp_kind IN ('none', 'no_people', 'people', 'both'));
    ALTER TABLE applications ADD COLUMN exp_sphere TEXT;
    ALTER TABLE applications ADD COLUMN exp_people TEXT;
    ALTER TABLE applications ADD COLUMN exp_duration TEXT;
    ALTER TABLE applications ADD COLUMN updated_at TEXT;
    """)


MIGRATIONS.append(_application_experience)


# 18.12 (ТЗ онбординга §14, §16): полное удаление аккаунта — только владелец. Право delete_accounts больше не выдаётся
# личным разрешением (исключено из GRANTABLE и GRANT_CATALOG в permissions.py, грант игнорируется); выданные раньше
# снимаются здесь. Нарушение, решённое человеком, чей аккаунт потом удалили, остаётся в истории сотрудника — поэтому
# «кто решил» может стать пустым (CHECK: решённой записи достаточно комментария и времени).
def _owner_only_deletion(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM user_grants WHERE capability = 'delete_accounts'")
    _widen_check(conn, "attendance_violations",
                 "status = 'pending' OR (resolution_admin_id IS NOT NULL AND resolution_comment IS NOT NULL",
                 "status = 'pending' OR (resolution_comment IS NOT NULL")


MIGRATIONS.append(_owner_only_deletion)


# 18.12 (ТЗ онбординга §8–9, §10): актуализация анкет зарегистрированных кандидатов. refresh_state — просьба обновить
# анкету (pending — отправлена и ждёт ответа, done — кандидат сохранил анкету, declined — отказался от онбординга);
# refresh_sent_at / refresh_reminded_at / refresh_overdue_at — когда ушла просьба, напоминание (через 24 ч) и когда
# наступила просрочка (через 48 ч); refreshed_at — когда анкета актуализирована. reject_side — кто отказал: staff
# (руководитель, аккаунт заблокирован) или candidate (отказался сам, аккаунт не блокируется, «Вернуть в резерв»
# возвращает). Ничего не удаляется и не решается само.
MIGRATIONS.append("""
ALTER TABLE applications ADD COLUMN refresh_state TEXT
    CHECK (refresh_state IS NULL OR refresh_state IN ('pending', 'done', 'declined'));
ALTER TABLE applications ADD COLUMN refresh_sent_at TEXT;
ALTER TABLE applications ADD COLUMN refresh_reminded_at TEXT;
ALTER TABLE applications ADD COLUMN refresh_overdue_at TEXT;
ALTER TABLE applications ADD COLUMN refreshed_at TEXT;
ALTER TABLE applications ADD COLUMN reject_side TEXT CHECK (reject_side IS NULL OR reject_side IN ('staff', 'candidate'));
""")


# 18.12 (ТЗ онбординга §4): обучающие на дату — кто готов проводить обучение в этот день и сколько кандидатов ему
# рекомендуется (по умолчанию 1). Одна строка на дату и обучающего; сама нагрузка не хранится — считается по
# назначениям обучения на эту дату.
MIGRATIONS.append("""
CREATE TABLE training_day_trainers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    training_date TEXT NOT NULL,
    trainer_id INTEGER NOT NULL REFERENCES users(id),
    recommended INTEGER NOT NULL DEFAULT 1 CHECK (recommended BETWEEN 1 AND 20),
    set_by INTEGER,
    set_at TEXT NOT NULL,
    UNIQUE (training_date, trainer_id)
);
CREATE INDEX ix_training_day_trainers_trainer ON training_day_trainers(trainer_id, training_date);
""")


# 18.12 (ТЗ онбординга §5): приглашения на дату — «волна» (одна рассылка: дата, время и место — последние два
# необязательны), обучающие волны (снимок списка даты на момент отправки) и по строке на кандидата. Ответ и точное
# время нажатия хранятся отдельно для каждой даты; «могу → не могу» меняется до окончательного выбора (прежний ответ
# и число изменений — рядом), ответ после выбора — только в историю (late_answer). delivered — доставлено ли сообщение
# (NULL — ещё не пробовали, 0 — бот не смог написать): приглашение не теряется, его повторяют кнопкой. Уникальность
# (волна, заявка) защищает от дублей.
MIGRATIONS.append("""
CREATE TABLE training_waves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    training_date TEXT NOT NULL,
    training_time TEXT,
    training_location TEXT,
    status TEXT NOT NULL DEFAULT 'sent' CHECK (status IN ('sent', 'selected', 'closed')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX ix_training_waves_date ON training_waves (training_date, id);
CREATE TABLE training_wave_trainers (
    wave_id INTEGER NOT NULL REFERENCES training_waves(id),
    trainer_id INTEGER NOT NULL REFERENCES users(id),
    recommended INTEGER NOT NULL DEFAULT 1 CHECK (recommended BETWEEN 1 AND 20),
    PRIMARY KEY (wave_id, trainer_id)
);
CREATE TABLE training_invitations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wave_id INTEGER NOT NULL REFERENCES training_waves(id),
    application_id INTEGER NOT NULL REFERENCES applications(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'invited' CHECK (status IN ('invited', 'can', 'cannot', 'selected', 'not_selected')),
    delivered INTEGER CHECK (delivered IN (0, 1)),
    invited_at TEXT NOT NULL,
    answered_at TEXT,
    answer TEXT CHECK (answer IS NULL OR answer IN ('can', 'cannot')),
    first_answered_at TEXT,
    answer_prev TEXT CHECK (answer_prev IS NULL OR answer_prev IN ('can', 'cannot')),
    answer_changes INTEGER NOT NULL DEFAULT 0,
    late_answer TEXT CHECK (late_answer IS NULL OR late_answer IN ('can', 'cannot')),
    late_answered_at TEXT,
    reminded_at TEXT,
    overdue_at TEXT,
    selected_at TEXT,
    trainer_id INTEGER REFERENCES users(id),
    UNIQUE (wave_id, application_id)
);
CREATE INDEX ix_training_invitations_app ON training_invitations (application_id, id);
CREATE INDEX ix_training_invitations_wave ON training_invitations (wave_id, status);
""")

# 18.12 (ТЗ онбординга §5, §13): отменённое обучение или неявка помнят приглашение волны, из которого вышла эта
# попытка, — на карточке волны видно, чем закончился выбор. При удалении аккаунта приглашение уходит вместе с
# кандидатом, ссылка в его же отмене просто очищается (ON DELETE SET NULL).
MIGRATIONS.append("""
ALTER TABLE training_cancellations ADD COLUMN invitation_id INTEGER REFERENCES training_invitations(id) ON DELETE SET NULL;
""")


def _fund_auto_sources(conn: sqlite3.Connection) -> None:
    """91 (12.12): автоматические источники фонда. financial_transactions.customer_amount —
    «из них штраф заказчика» (рубли, только у штрафов, заполняет владелец при создании; существующие штрафы — NULL).
    fund_accruals.excess — внесено больше, чем теперь ожидается после изменения выплаты (задача «требует проверки»)."""
    conn.execute("ALTER TABLE financial_transactions ADD COLUMN customer_amount INTEGER "
                 "CHECK (customer_amount IS NULL OR customer_amount >= 0)")
    conn.execute("ALTER TABLE fund_accruals ADD COLUMN excess INTEGER NOT NULL DEFAULT 0 CHECK (excess >= 0)")


MIGRATIONS.append(_fund_auto_sources)


def _fund_collections(conn: sqlite3.Connection) -> None:
    """92 (12.12): командные сборы (fund_collections.py). Обязательство участника — обычный вычет журнала денег
    со ссылкой link_kind/link_id (список значений link_kind в базе не ограничен — значения проверяет код;
    этап 4 добавил subscription). fund_sources пересобирается с видом collection (CHECK на месте не
    меняется), встроенный источник «Сборы» 100 %. fund_tasks.category — бюджет целевого взноса. Таблицы сборов,
    версий условий, участников и истории."""
    from .services import now_iso

    stamp = now_iso()
    conn.execute("ALTER TABLE financial_transactions ADD COLUMN link_kind TEXT")
    conn.execute("ALTER TABLE financial_transactions ADD COLUMN link_id INTEGER")
    _run_script(conn, """
    CREATE TABLE fund_sources_new (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        kind         TEXT NOT NULL CHECK (kind IN ('subscription','referral','lazy_tax','company_fine','manual','custom','collection')),
        title        TEXT NOT NULL,
        percent      INTEGER CHECK (percent BETWEEN 0 AND 100),
        fixed_amount INTEGER CHECK (fixed_amount >= 0),
        builtin      INTEGER NOT NULL DEFAULT 0,
        created_at   TEXT NOT NULL,
        archived     INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO fund_sources_new SELECT id, kind, title, percent, fixed_amount, builtin, created_at, archived
        FROM fund_sources;
    DROP TABLE fund_sources;
    ALTER TABLE fund_sources_new RENAME TO fund_sources;
    CREATE UNIQUE INDEX ix_fund_sources_builtin_kind ON fund_sources (kind) WHERE builtin = 1;
    """)
    if not conn.execute("SELECT 1 FROM fund_sources WHERE kind = 'collection' AND builtin = 1").fetchone():
        cur = conn.execute("INSERT INTO fund_sources (kind, title, percent, builtin, created_at) "
                           "VALUES ('collection', 'Сборы', 100, 1, ?)", (stamp,))
        conn.execute("INSERT INTO fund_source_rules (source_id, percent, fixed_amount, created_at, created_by) "
                     "VALUES (?, 100, NULL, ?, 0)", (cur.lastrowid, stamp))
    conn.execute("ALTER TABLE fund_tasks ADD COLUMN category TEXT "
                 "CHECK (category IS NULL OR category IN ('ops','team','reserve'))")
    _run_script(conn, """
    CREATE TABLE collections (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        status            TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','paused','closed','cancelled')),
        title             TEXT NOT NULL,
        description       TEXT,
        description_html  TEXT,
        cover_file_id     TEXT,
        cover_kind        TEXT CHECK (cover_kind IS NULL OR cover_kind IN ('photo','video')),
        media             TEXT,
        links             TEXT,
        network_id        INTEGER REFERENCES networks(id),
        audience          TEXT,
        organizer_id      INTEGER REFERENCES users(id),
        mode              TEXT NOT NULL CHECK (mode IN ('voluntary','paid_event')),
        kind              TEXT NOT NULL CHECK (kind IN ('target','fixed','free')),
        goal              INTEGER CHECK (goal IS NULL OR goal > 0),
        amount            INTEGER CHECK (amount IS NULL OR amount > 0),
        recommended       INTEGER NOT NULL DEFAULT 0,
        allow_more        INTEGER NOT NULL DEFAULT 0,
        min_amount        INTEGER CHECK (min_amount IS NULL OR min_amount >= 0),
        max_amount        INTEGER CHECK (max_amount IS NULL OR max_amount > 0),
        "limit"           INTEGER CHECK ("limit" IS NULL OR "limit" > 0),
        approval          INTEGER NOT NULL DEFAULT 0,
        anonymous         INTEGER NOT NULL DEFAULT 0,
        show_participants INTEGER NOT NULL DEFAULT 1,
        deadline_at       TEXT,
        free_cancel_until TEXT,
        late_cancel       INTEGER NOT NULL DEFAULT 0,
        late_refund       INTEGER NOT NULL DEFAULT 0,
        cancel_refund     INTEGER NOT NULL DEFAULT 1,
        category          TEXT CHECK (category IS NULL OR category IN ('ops','team','reserve')),
        version           INTEGER NOT NULL DEFAULT 1,
        created_by        INTEGER NOT NULL,
        created_at        TEXT NOT NULL,
        updated_at        TEXT NOT NULL,
        closed_at         TEXT,
        close_reason      TEXT
    );
    CREATE TABLE collection_terms (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        collection_id INTEGER NOT NULL REFERENCES collections(id),
        version       INTEGER NOT NULL,
        terms         TEXT NOT NULL,
        created_by    INTEGER NOT NULL,
        created_at    TEXT NOT NULL,
        UNIQUE (collection_id, version)
    );
    CREATE TABLE collection_participants (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        collection_id INTEGER NOT NULL REFERENCES collections(id),
        user_id       INTEGER NOT NULL REFERENCES users(id),
        status        TEXT NOT NULL CHECK (status IN ('invited','requested','joined','declined','left','removed')),
        terms_id      INTEGER REFERENCES collection_terms(id),
        amount        INTEGER CHECK (amount IS NULL OR amount >= 0),
        tx_id         INTEGER REFERENCES financial_transactions(id),
        consent_at    TEXT,
        decided_by    INTEGER,
        decided_at    TEXT,
        reason        TEXT,
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL,
        UNIQUE (collection_id, user_id)
    );
    CREATE INDEX ix_collection_participants_collection ON collection_participants (collection_id, status);
    CREATE TABLE collection_history (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        collection_id INTEGER NOT NULL REFERENCES collections(id),
        text          TEXT NOT NULL,
        created_by    INTEGER NOT NULL,
        created_at    TEXT NOT NULL
    );
    CREATE INDEX ix_collection_history_collection ON collection_history (collection_id, id);
    """)


MIGRATIONS.append(_fund_collections)


def _fund_subscriptions(conn: sqlite3.Connection) -> None:
    """93 (12.12): подписки (fund_subscriptions.py). Только новые таблицы, без пересборок: подписки, версии
    условий, подключения людей, периоды, история. Обязательство периода — вычет журнала денег со ссылкой
    link_kind='subscription'/link_id=период (колонки с этапа 3)."""
    _run_script(conn, """
    CREATE TABLE subscriptions (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        status           TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','closed')),
        title            TEXT NOT NULL,
        description      TEXT,
        description_html TEXT,
        cover_file_id    TEXT,
        cover_kind       TEXT CHECK (cover_kind IS NULL OR cover_kind IN ('photo','video')),
        media            TEXT,
        price            INTEGER NOT NULL CHECK (price > 0),
        currency         TEXT NOT NULL DEFAULT 'RUB',
        period_days      INTEGER NOT NULL CHECK (period_days BETWEEN 1 AND 365),
        "limit"          INTEGER CHECK ("limit" IS NULL OR "limit" > 0),
        self_subscribe   INTEGER NOT NULL DEFAULT 1,
        auto_renew       INTEGER NOT NULL DEFAULT 1,
        pay_payout       INTEGER NOT NULL DEFAULT 1,
        pay_manual       INTEGER NOT NULL DEFAULT 0,
        payment_note     TEXT,
        grace_minutes    INTEGER CHECK (grace_minutes IS NULL OR grace_minutes > 0),
        grace_days       INTEGER NOT NULL DEFAULT 3 CHECK (grace_days >= 0),
        refund_days      INTEGER NOT NULL DEFAULT 0 CHECK (refund_days >= 0),
        refund_mode      TEXT NOT NULL DEFAULT 'full' CHECK (refund_mode IN ('full','prorated')),
        delivery         TEXT NOT NULL DEFAULT 'auto' CHECK (delivery IN ('auto','manual')),
        product          TEXT CHECK (product IS NULL OR product IN ('alice','plus')),
        fund_percent     INTEGER NOT NULL DEFAULT 20 CHECK (fund_percent BETWEEN 0 AND 100),
        network_id       INTEGER REFERENCES networks(id),
        audience         TEXT,
        version          INTEGER NOT NULL DEFAULT 1,
        created_by       INTEGER NOT NULL,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        closed_at        TEXT,
        close_reason     TEXT,
        CHECK (pay_payout = 1 OR pay_manual = 1)
    );
    CREATE TABLE subscription_terms (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        subscription_id INTEGER NOT NULL REFERENCES subscriptions(id),
        version         INTEGER NOT NULL,
        terms           TEXT NOT NULL,
        created_by      INTEGER NOT NULL,
        created_at      TEXT NOT NULL,
        UNIQUE (subscription_id, version)
    );
    CREATE TABLE subscription_members (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        subscription_id INTEGER NOT NULL REFERENCES subscriptions(id),
        user_id         INTEGER NOT NULL REFERENCES users(id),
        status          TEXT NOT NULL DEFAULT 'invited' CHECK (status IN ('invited','active','declined','disconnected')),
        auto_renew      INTEGER NOT NULL DEFAULT 1,
        pay_method      TEXT NOT NULL DEFAULT 'payout' CHECK (pay_method IN ('payout','manual')),
        paused          INTEGER NOT NULL DEFAULT 0,
        pause_reason    TEXT,
        window_used     INTEGER NOT NULL DEFAULT 0,
        invited_at      TEXT,
        accepted_at     TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        UNIQUE (subscription_id, user_id)
    );
    CREATE TABLE subscription_periods (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        member_id     INTEGER NOT NULL REFERENCES subscription_members(id),
        n             INTEGER NOT NULL,
        status        TEXT NOT NULL DEFAULT 'awaiting_payment'
                      CHECK (status IN ('awaiting_payment','unpaid','awaiting_activation','active','cancelled','completed')),
        starts_at     TEXT NOT NULL,
        ends_at       TEXT NOT NULL,
        price         INTEGER NOT NULL CHECK (price > 0),
        fund_percent  INTEGER NOT NULL CHECK (fund_percent BETWEEN 0 AND 100),
        terms_version INTEGER NOT NULL,
        pay_method    TEXT NOT NULL CHECK (pay_method IN ('payout','manual')),
        tx_id         INTEGER REFERENCES financial_transactions(id),
        paid_at       TEXT,
        paid_by       TEXT CHECK (paid_by IS NULL OR paid_by IN ('payout','manual')),
        grace_until   TEXT,
        claimed_paid_at TEXT,
        activated_at  TEXT,
        activated_by  INTEGER,
        refunded      INTEGER NOT NULL DEFAULT 0 CHECK (refunded >= 0),
        closed_at     TEXT,
        close_reason  TEXT,
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );
    CREATE INDEX ix_subscription_periods_member ON subscription_periods (member_id, n);
    CREATE INDEX ix_subscription_periods_status ON subscription_periods (status, ends_at);
    CREATE TABLE subscription_history (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        subscription_id INTEGER NOT NULL REFERENCES subscriptions(id),
        text            TEXT NOT NULL,
        created_by      INTEGER NOT NULL,
        created_at      TEXT NOT NULL
    );
    CREATE INDEX ix_subscription_history_sub ON subscription_history (subscription_id, id);
    """)


MIGRATIONS.append(_fund_subscriptions)


def _fund_analytics(conn: sqlite3.Connection) -> None:
    """94 (12.12): аналитика фонда. Таблица распределения взносов по начислениям fund_payment_parts — без неё
    «поступления по источникам» не посчитать (у строк inflow нет source_id). Старые взносы заполняются
    пропорционально paid начислений задачи — это оценка для взносов, сделанных до таблицы (на боевом сервере
    взносов ещё нет, система выключена по умолчанию)."""
    _run_script(conn, """
    CREATE TABLE fund_payment_parts (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        payment_id INTEGER NOT NULL REFERENCES fund_payments(id),
        accrual_id INTEGER NOT NULL REFERENCES fund_accruals(id),
        amount     INTEGER NOT NULL CHECK (amount > 0)
    );
    CREATE INDEX ix_fund_payment_parts_payment ON fund_payment_parts (payment_id);
    CREATE INDEX ix_fund_payment_parts_accrual ON fund_payment_parts (accrual_id);
    """)
    for p in conn.execute("SELECT * FROM fund_payments ORDER BY id").fetchall():
        if conn.execute("SELECT 1 FROM fund_payment_parts WHERE payment_id = ?", (p["id"],)).fetchone():
            continue
        task = conn.execute("SELECT * FROM fund_tasks WHERE id = ?", (p["task_id"],)).fetchone()
        task_id = p["task_id"]
        accruals = conn.execute("SELECT * FROM fund_accruals WHERE task_id = ? AND paid > 0 ORDER BY id",
                                (task_id,)).fetchall()
        if not accruals and task is not None and task["merged_into"]:
            accruals = conn.execute("SELECT * FROM fund_accruals WHERE task_id = ? AND paid > 0 ORDER BY id",
                                    (task["merged_into"],)).fetchall()
        total_paid = sum(a["paid"] for a in accruals)
        if not accruals or total_paid <= 0:
            continue  # взнос без начислений остаётся без частей — код не падает
        remaining = p["amount"]
        for i, a in enumerate(accruals):
            part = remaining if i == len(accruals) - 1 else p["amount"] * a["paid"] // total_paid
            if part > 0:
                conn.execute("INSERT INTO fund_payment_parts (payment_id, accrual_id, amount) VALUES (?, ?, ?)",
                             (p["id"], a["id"], part))
            remaining -= part


MIGRATIONS.append(_fund_analytics)


def _limit_request_point(conn: sqlite3.Connection) -> None:
    """Migration 95 — 25.12 (ТЗ «Пешеходы» №12): точка в заявке сверх дневного лимита. Настройка
    limit_request_point (по умолчанию выключена) делает выбор точки в заявке обязательным; без неё —
    как раньше, точка не участвует."""
    _run_script(conn, "ALTER TABLE limit_requests ADD COLUMN point TEXT;")


MIGRATIONS.append(_limit_request_point)


def _contact_requests(conn: sqlite3.Connection) -> None:
    """Migration 96 — 25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» из карточки человека. Статусы:
    sent («Отправлен») → waiting («Ждёт номер» — сотрудник открыл форму) → done («Выполнен» — контакты
    подтверждены, заявка закрывается сама) либо cancelled («Отменён» руководителем). Разрешена и когда номер
    есть, и когда его нет; сама не истекает. Единый источник номера — по-прежнему user_contacts."""
    _run_script(conn, """
CREATE TABLE contact_requests (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    requested_by INTEGER,
    status TEXT NOT NULL DEFAULT 'sent' CHECK (status IN ('sent','waiting','done','cancelled')),
    reason TEXT,
    created_at TEXT NOT NULL,
    seen_at TEXT,
    decided_at TEXT,
    cancelled_by INTEGER,
    cancelled_at TEXT
);
CREATE INDEX ix_contact_requests_user ON contact_requests(user_id, status);
""")


MIGRATIONS.append(_contact_requests)
def _refresh_delivery_archive(conn: sqlite3.Connection) -> None:
    """Migration 97 — 25.12 (ТЗ «Пешеходы» №3 и №8): факт доставки просьбы актуализировать (refresh_delivered: 1 — доставлено,
    0 — Telegram не принял, NULL — ещё не отправлялась), счётчик напоминаний refresh_remind_count и архив анкет
    (archived_at/archived_by/archive_reason — вместо физического удаления, решение владельца §23 п. 6). refresh_history
    — одна строка на цикл актуализации: когда ушла просьба, напоминания, просрочка и чем цикл кончился; прошлые
    просьбы остаются историей, ничего не удаляется."""
    _run_script(conn, """
    ALTER TABLE applications ADD COLUMN refresh_delivered INTEGER CHECK (refresh_delivered IS NULL OR refresh_delivered IN (0, 1));
    ALTER TABLE applications ADD COLUMN refresh_remind_count INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE applications ADD COLUMN archived_at TEXT;
    ALTER TABLE applications ADD COLUMN archived_by INTEGER;
    ALTER TABLE applications ADD COLUMN archive_reason TEXT;
    CREATE INDEX ix_applications_archived ON applications (archived_at);
    CREATE TABLE refresh_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES applications(id),
        sent_at        TEXT NOT NULL,
        delivered      INTEGER CHECK (delivered IS NULL OR delivered IN (0, 1)),
        reminded_at    TEXT,
        remind_count   INTEGER NOT NULL DEFAULT 0,
        overdue_at     TEXT,
        outcome        TEXT CHECK (outcome IS NULL OR outcome IN ('refreshed', 'declined')),
        closed_at      TEXT,
        created_at     TEXT NOT NULL
    );
    CREATE INDEX ix_refresh_history_app ON refresh_history (application_id, id);
    """)


MIGRATIONS.append(_refresh_delivery_archive)
def _lazy_conversion(conn: sqlite3.Connection) -> None:
    """Migration 98 — 25.12 (ТЗ «Пешеходы» №7): конвертация копилки налога на лень в штрафные единицы — отдельная
    операция с предпросмотром и подтверждением, никогда не автоматическая. lazy_conversions — журнал
    конвертаций (ставки и результат заморожены на момент), lazy_writes — списания единиц из копилки вне
    выплат: payouts.lazy_pool вычитает их, поэтому списанное при выплате больше не оплачивается по ставке
    лени (двойного учёта нет, payout_items.lazy_units не затрагивается). Штраф-конвертация получает
    source = 'lazy_conversion' — CHECK источников расширяется перестройкой таблицы, как при 'broadcast'."""
    _widen_check(conn, "financial_transactions",
                 "'review_fine')", "'review_fine','lazy_conversion')")
    _run_script(conn, """
    CREATE TABLE lazy_conversions (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id         INTEGER NOT NULL REFERENCES users(id),
        pool_units      INTEGER NOT NULL CHECK (pool_units > 0),
        rate_base       INTEGER NOT NULL,
        rate_lazy       INTEGER NOT NULL,
        unit_rate       INTEGER NOT NULL,
        fine_units      INTEGER NOT NULL CHECK (fine_units >= 0),
        remainder_units INTEGER NOT NULL CHECK (remainder_units >= 0),
        tx_id           INTEGER REFERENCES financial_transactions(id),
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL
    );
    CREATE INDEX ix_lazy_conversions_user ON lazy_conversions (user_id, id);
    CREATE TABLE lazy_writes (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id       INTEGER NOT NULL REFERENCES users(id),
        units         INTEGER NOT NULL CHECK (units > 0),
        kind          TEXT NOT NULL,
        conversion_id INTEGER REFERENCES lazy_conversions(id),
        created_at    TEXT NOT NULL
    );
    CREATE INDEX ix_lazy_writes_user ON lazy_writes (user_id, id);
    """)


MIGRATIONS.append(_lazy_conversion)
def _payout_draft_and_marks(conn: sqlite3.Connection) -> None:
    """Migration 99 — 25.12 (ТЗ «Пешеходы» №15): the payout wizard's server-side draft (survives a tab close or a
    restart; the wizard's photos live in payout_draft_files as blobs — ocr._cache is process memory) and the
    manual «Выплачено» marks of the bank transfers (a partial mark is smaller than the row, an undone mark keeps
    who/when in the row — nothing is deleted)."""
    _run_script(conn, """
    CREATE TABLE payout_drafts (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id            INTEGER NOT NULL UNIQUE REFERENCES users(id),
        state              TEXT NOT NULL,
        revision           INTEGER NOT NULL DEFAULT 1,
        committed_batch_id INTEGER REFERENCES payout_batches(id),
        committed_at       TEXT,
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    );
    CREATE TABLE payout_draft_files (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER NOT NULL REFERENCES users(id),
        mime       TEXT NOT NULL,
        data       BLOB NOT NULL,
        sha256     TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX ix_payout_draft_files_user ON payout_draft_files (user_id);
    CREATE TABLE payout_marks (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        payout_item_id INTEGER NOT NULL REFERENCES payout_items(id),
        user_id        INTEGER NOT NULL REFERENCES users(id),
        amount         INTEGER NOT NULL CHECK (amount > 0),
        marked_by      INTEGER NOT NULL,
        marked_at      TEXT NOT NULL,
        undone_at      TEXT,
        undone_by      INTEGER,
        comment        TEXT
    );
    CREATE INDEX ix_payout_marks_item ON payout_marks (payout_item_id);
    """)


MIGRATIONS.append(_payout_draft_and_marks)
def _shop_units(conn: sqlite3.Connection) -> None:
    """Migration 100 — 25.12 (ТЗ «Пешеходы» №11): внутренний магазин. Баланс в рабочих единицах — таблица
    начислений shop_accruals (правка/отмена только корректирующей записью с parent_id, старая не стирается).
    Каталог расширяет подписки: price_kind ('rub' — как было; 'units' — фикс в единицах; 'dynamic' — единицы
    из рублёвой цены по личной ставке), price_units, market_price (₽, информационно), shop (показывать
    сотрудникам). Период снимает цену в единицах, ставку, формулу, рыночную цену и баланс после списания —
    своя строка на каждую покупку и каждое продление (§23 п. 8). Способ оплаты периодов и подключений
    дополняется значением 'units' (CHECK пересобирается, строки переносятся)."""
    _run_script(conn, """
    CREATE TABLE shop_accruals (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id        INTEGER NOT NULL REFERENCES users(id),
        kind           TEXT NOT NULL DEFAULT 'accrual' CHECK (kind IN ('accrual','correction')),
        period_from    TEXT,
        period_to      TEXT,
        proposed_units INTEGER,
        units          INTEGER NOT NULL,
        status         TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed','cancelled')),
        proof_media    TEXT,
        note           TEXT,
        parent_id      INTEGER REFERENCES shop_accruals(id),
        batch_id       INTEGER,
        created_by     INTEGER NOT NULL,
        created_at     TEXT NOT NULL
    );
    CREATE INDEX ix_shop_accruals_user ON shop_accruals (user_id, id);
    """)
    for column in ("price_kind TEXT NOT NULL DEFAULT 'rub'", "price_units INTEGER", "market_price INTEGER",
                   "shop INTEGER NOT NULL DEFAULT 0"):
        conn.execute(f"ALTER TABLE subscriptions ADD COLUMN {column}")
    for column in ("units_price INTEGER", "rate_snapshot INTEGER", "formula TEXT", "market_price INTEGER",
                   "balance_after INTEGER"):
        conn.execute(f"ALTER TABLE subscription_periods ADD COLUMN {column}")
    _widen_check(conn, "subscription_periods", "pay_method IN ('payout','manual')",
                 "pay_method IN ('payout','manual','units')")
    _widen_check(conn, "subscription_periods", "paid_by IN ('payout','manual')",
                 "paid_by IN ('payout','manual','units')")
    _widen_check(conn, "subscription_members", "pay_method IN ('payout','manual')",
                 "pay_method IN ('payout','manual','units')")


MIGRATIONS.append(_shop_units)
def _work_checks(conn: sqlite3.Connection) -> None:
    """Migration 101 — 25.12 (ТЗ «Пешеходы» №10): «Замеры» — промежуточные результаты руководителя по скриншотам.
    Один замер — одна строка; ручная правка — новая строка с supersedes_id (старая остаётся со статусом
    corrected). Черновики (draft) живут здесь же и чистятся через 24 ч. Замер — не отчёт смены: fact_volume,
    выплаты и графики не меняются."""
    _run_script(conn, """
    CREATE TABLE work_checks (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id        INTEGER REFERENCES users(id),
        shift_id       INTEGER REFERENCES shifts(id),
        point          TEXT,
        photo_media_id TEXT,
        photo_hash     TEXT,
        ocr_raw        TEXT,
        kind           TEXT NOT NULL DEFAULT 'cumulative' CHECK (kind IN ('cumulative','increment')),
        units          INTEGER,
        measured_at    TEXT,
        growth         INTEGER,
        hours          REAL,
        uph            REAL,
        plan_units     INTEGER,
        issued_team    INTEGER,
        done_team      INTEGER,
        event_id       INTEGER REFERENCES events(id),
        note           TEXT,
        status         TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','confirmed','corrected')),
        created_by     INTEGER NOT NULL,
        supersedes_id  INTEGER REFERENCES work_checks(id),
        created_at     TEXT NOT NULL,
        confirmed_at   TEXT
    );
    CREATE INDEX ix_work_checks_user ON work_checks (user_id, measured_at);
    CREATE INDEX ix_work_checks_shift ON work_checks (shift_id);
    CREATE INDEX ix_work_checks_event ON work_checks (event_id);
    """)


MIGRATIONS.append(_work_checks)
