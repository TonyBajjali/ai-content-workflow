"""
All workflow state, in one SQLite file.

n8n decides which step comes next. This module decides what is allowed: every change checks the
current status inside a transaction, so a repeated or unexpected call cannot skip a step.
"""
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import content as rules
from .settings import (MAX_AI_ATTEMPTS, MAX_QUALITY_RETRIES, MAX_REVISIONS, N8N_URL, RETRY_WAIT_SECONDS,
                       STALLED_SECONDS)

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, brief_key TEXT NOT NULL, brief TEXT NOT NULL, status TEXT NOT NULL,
    status_detail TEXT NOT NULL DEFAULT '', execution_id TEXT, resume_url TEXT, pending_action TEXT,
    cycle INTEGER NOT NULL DEFAULT 1, stage TEXT NOT NULL DEFAULT 'outline',
    rewrites INTEGER NOT NULL DEFAULT 0, revisions INTEGER NOT NULL DEFAULT 0,
    revision_note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
-- A brief can only be sent again after its earlier run was rejected or failed.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_run ON runs(brief_key) WHERE status NOT IN ('rejected', 'failed');
CREATE TABLE IF NOT EXISTS stages (
    run_id TEXT NOT NULL REFERENCES runs, cycle INTEGER NOT NULL, stage TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, output TEXT, PRIMARY KEY (run_id, cycle, stage));
CREATE TABLE IF NOT EXISTS versions (
    run_id TEXT NOT NULL REFERENCES runs, number INTEGER NOT NULL, source TEXT NOT NULL,
    content TEXT NOT NULL, sha256 TEXT NOT NULL, checks TEXT, passed INTEGER,
    created_at TEXT NOT NULL, PRIMARY KEY (run_id, number));
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, version INTEGER NOT NULL,
    sha256 TEXT NOT NULL, action TEXT NOT NULL, comment TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS packages (
    run_id TEXT NOT NULL REFERENCES runs, version INTEGER NOT NULL, folder TEXT NOT NULL,
    created_at TEXT NOT NULL, outdated INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (run_id, version));
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, actor TEXT NOT NULL,
    text TEXT NOT NULL, created_at TEXT NOT NULL);
-- Calls to n8n that must arrive, even if n8n is restarting.
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, url TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL);
"""

SESSION_SECONDS = 8 * 3600
MAX_DELIVERY_ATTEMPTS = 60
WORKING = ("generating", "checking", "approved")  # n8n is expected to continue without a person


class Refused(Exception):
    """The request is not allowed in the current state. The message is safe to show."""


def now(ago=0):
    return (datetime.now(timezone.utc) - timedelta(seconds=ago)).isoformat(timespec="seconds")


class Store:
    def __init__(self, data_dir):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "workflow.db"
        self.code_path = data_dir / "reviewer-code"
        self.failed_logins = []
        # Stays open and unused. Without it, SQLite would tidy up its files after every single request.
        self._open = sqlite3.connect(self.path, check_same_thread=False)
        self._open.execute("PRAGMA journal_mode = WAL")
        self._open.executescript(SCHEMA)
        if not self.code_path.exists():
            self.code_path.touch(mode=0o600)
            self.code_path.write_text(secrets.token_urlsafe(12))

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = NORMAL")  # Safe with WAL, and much faster on a slow disk
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    # --- helpers -----------------------------------------------------------------------------

    @staticmethod
    def _run(db, run_id):
        run = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise Refused("Unknown run")
        return run

    @staticmethod
    def _update(db, run_id, **values):
        values["updated_at"] = now()
        db.execute(f"UPDATE runs SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                   (*values.values(), run_id))

    @staticmethod
    def _event(db, run_id, actor, text):
        db.execute("INSERT INTO events (run_id, actor, text, created_at) VALUES (?, ?, ?, ?)",
                   (run_id, actor, text, now()))

    @staticmethod
    def _latest(db, run_id):
        return db.execute("SELECT * FROM versions WHERE run_id = ? ORDER BY number DESC LIMIT 1",
                          (run_id,)).fetchone()

    def _add_version(self, db, run_id, source, content):
        latest = self._latest(db, run_id)
        number = latest["number"] + 1 if latest else 1
        db.execute("INSERT INTO versions (run_id, number, source, content, sha256, created_at) "
                   "VALUES (?, ?, ?, ?, ?, ?)",
                   (run_id, number, source, json.dumps(content, ensure_ascii=False), rules.sha256(content), now()))
        return number

    @staticmethod
    def _call_n8n(db, run_id, url):
        db.execute("INSERT INTO outbox (run_id, url) VALUES (?, ?)", (run_id, url))

    @staticmethod
    def _expect(run, *statuses):
        if run["status"] not in statuses:
            raise Refused(f"Not possible while the status is \"{run['status'].replace('_', ' ')}\"")

    # --- steps called by the workflow ----------------------------------------------------------

    def register(self, data, execution_id):
        brief, errors = rules.parse_brief(data)
        if errors:
            return {"outcome": "invalid", "errors": errors}
        key = rules.brief_key(brief)
        with self.transaction() as db:
            open_run = db.execute("SELECT id, execution_id FROM runs WHERE brief_key = ? AND status NOT IN "
                                  "('rejected', 'failed')", (key,)).fetchone()
            if open_run and execution_id and open_run["execution_id"] == execution_id:
                return {"outcome": "accepted", "run_id": open_run["id"]}  # n8n repeats a call that got no answer
            if open_run:
                self._event(db, open_run["id"], "workflow", "The same brief was sent again and was not processed twice")
                return {"outcome": "duplicate", "run_id": open_run["id"]}
            run_id = secrets.token_hex(6)
            db.execute("INSERT INTO runs (id, brief_key, brief, status, execution_id, created_at, updated_at) "
                       "VALUES (?, ?, ?, 'generating', ?, ?, ?)",
                       (run_id, key, brief.model_dump_json(), execution_id, now(), now()))
            self._event(db, run_id, "workflow", "Brief accepted")
            return {"outcome": "accepted", "run_id": run_id}

    def prepare_prompt(self, run_id):
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "generating")
            stage, cycle = run["stage"], run["cycle"]
            db.execute("INSERT OR IGNORE INTO stages (run_id, cycle, stage) VALUES (?, ?, ?)", (run_id, cycle, stage))
            row = db.execute("SELECT attempts FROM stages WHERE run_id = ? AND cycle = ? AND stage = ?",
                             (run_id, cycle, stage)).fetchone()
            return {"run_id": run_id, "request": {
                "stage": stage, "attempt": row["attempts"] + 1, "rewrite": run["rewrites"], "variant": cycle - 1,
                "revision_note": run["revision_note"], "brief": json.loads(run["brief"]),
                "previous": self._outputs(db, run_id, cycle)}}

    @staticmethod
    def _outputs(db, run_id, cycle):
        """The latest accepted output of each stage. A rewrite keeps the outline."""
        rows = db.execute("SELECT stage, output FROM stages WHERE run_id = ? AND cycle <= ? AND output "
                          "IS NOT NULL ORDER BY cycle", (run_id, cycle))
        return {r["stage"]: json.loads(r["output"]) for r in rows}

    def save_ai_result(self, run_id, status_code, body):
        """Check one AI answer. Returns what the workflow should do next."""
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "generating")
            stage, cycle = run["stage"], run["cycle"]
            where = (run_id, cycle, stage)
            if not db.execute("UPDATE stages SET attempts = attempts + 1 WHERE run_id = ? AND cycle = ? "
                              "AND stage = ? AND output IS NULL", where).rowcount:
                raise Refused("No prompt was prepared for this stage")
            attempt = db.execute("SELECT attempts FROM stages WHERE run_id = ? AND cycle = ? AND stage = ?",
                                 where).fetchone()["attempts"]
            text = body.get("text") if isinstance(body, dict) else None
            if status_code != 200:
                output, error = None, f"AI service answered with error {status_code}"
            elif not isinstance(text, str):
                output, error = None, "AI answer contains no text"
            else:
                output, error = rules.parse_ai_output(stage, text)

            if error:
                self._event(db, run_id, "workflow", f"{stage.capitalize()}, attempt {attempt} of {MAX_AI_ATTEMPTS}: {error}")
                if attempt < MAX_AI_ATTEMPTS:
                    return {"run_id": run_id, "outcome": "retry", "wait_seconds": RETRY_WAIT_SECONDS}
                return self._give_up(db, run_id, f"AI gave no usable {stage} in {MAX_AI_ATTEMPTS} attempts")

            db.execute("UPDATE stages SET output = ? WHERE run_id = ? AND cycle = ? AND stage = ?",
                       (json.dumps(output, ensure_ascii=False), *where))
            self._event(db, run_id, "mock AI", f"{stage.capitalize()} written")
            following = rules.STAGES[rules.STAGES.index(stage) + 1:]
            if following:
                self._update(db, run_id, stage=following[0])
                return {"run_id": run_id, "outcome": "next"}
            parts = self._outputs(db, run_id, cycle)
            number = self._add_version(db, run_id, "ai", {
                "title": parts["outline"]["title"], "paragraphs": parts["script"]["paragraphs"],
                "scenes": parts["scenes"]["scenes"]})
            self._update(db, run_id, status="checking")
            self._event(db, run_id, "workflow", f"Version {number} assembled")
            return {"run_id": run_id, "outcome": "ready"}

    def _give_up(self, db, run_id, reason):
        """Stop, or return to the reviewer when an earlier version exists."""
        if self._latest(db, run_id):
            self._update(db, run_id, status="checking")
            self._event(db, run_id, "workflow", f"{reason}. The previous version goes back to the reviewer")
            return {"run_id": run_id, "outcome": "review"}
        self._update(db, run_id, status="failed", status_detail=reason)
        self._event(db, run_id, "workflow", f"Stopped: {reason}. A person needs to look at it")
        return {"run_id": run_id, "outcome": "stopped"}

    def check_quality(self, run_id, execution_id):
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "checking")
            version = self._latest(db, run_id)
            checks = rules.quality_checks(rules.Brief.model_validate_json(run["brief"]), json.loads(version["content"]))
            failed = [c for c in checks if not c["passed"]]
            db.execute("UPDATE versions SET checks = ?, passed = ? WHERE run_id = ? AND number = ?",
                       (json.dumps(checks), not failed, run_id, version["number"]))
            self._update(db, run_id, execution_id=execution_id)
            if not failed:
                self._event(db, run_id, "workflow", f"Version {version['number']} passed all {len(checks)} quality checks")
                return {"run_id": run_id, "outcome": "review"}
            self._event(db, run_id, "workflow", f"Version {version['number']} failed: " +
                        "; ".join(f"{c['name']} ({c['detail']})" for c in failed))
            # Only AI text is rewritten automatically. A person's edit goes back to a person.
            if version["source"] == "ai" and run["rewrites"] < MAX_QUALITY_RETRIES:
                self._update(db, run_id, status="generating", stage="script", cycle=run["cycle"] + 1,
                             rewrites=run["rewrites"] + 1)
                return {"run_id": run_id, "outcome": "retry"}
            return {"run_id": run_id, "outcome": "review"}

    def request_review(self, run_id, execution_id, resume_url):
        if not resume_url.startswith(f"{N8N_URL}/webhook-waiting/"):
            raise Refused("Unexpected resume address")
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "checking", "awaiting_review")
            version = self._latest(db, run_id)
            self._update(db, run_id, status="awaiting_review", execution_id=execution_id,
                         resume_url=resume_url, pending_action=None)
            if run["status"] != "awaiting_review":
                self._event(db, run_id, "workflow", f"Version {version['number']} is waiting for a reviewer")
            return {"run_id": run_id, "outcome": "waiting"}

    def pending_action(self, execution_id):
        """What the reviewer did. The workflow asks here and does not trust the resume call itself."""
        with self.transaction(write=False) as db:
            run = db.execute("SELECT * FROM runs WHERE execution_id = ?", (execution_id,)).fetchone()
            if not run:
                raise Refused("Unknown execution")
            return {"run_id": run["id"], "action": run["pending_action"] or "none"}

    def package(self, run_id, build):
        """Build the package, but only for the exact version that was approved."""
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "approved", "checking")
            version = self._latest(db, run_id)
            approval = db.execute("SELECT * FROM decisions WHERE run_id = ? AND action = 'approve' "
                                  "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
            content = json.loads(version["content"])
            if (run["status"] != "approved" or not approval or approval["version"] != version["number"]
                    or not hmac.compare_digest(approval["sha256"], rules.sha256(content))):
                self._update(db, run_id, status="checking")
                self._event(db, run_id, "workflow", "The content changed after approval. No package was made")
                return {"run_id": run_id, "outcome": "outdated"}
            folder = build(run, version, approval, content)
            db.execute("INSERT OR REPLACE INTO packages (run_id, version, folder, created_at) VALUES (?, ?, ?, ?)",
                       (run_id, version["number"], folder, now()))
            self._update(db, run_id, status="completed")
            self._event(db, run_id, "workflow", f"Package made from version {version['number']}")
            return {"run_id": run_id, "outcome": "completed"}

    def workflow_failed(self, execution_id, message):
        with self.transaction() as db:
            run = db.execute("SELECT * FROM runs WHERE execution_id = ?", (execution_id,)).fetchone()
            if run and run["status"] not in ("completed", "rejected", "failed"):
                self._update(db, run["id"], status="failed", status_detail="The workflow stopped with an error")
                self._event(db, run["id"], "workflow", f"Workflow error: {message[:200]}")

    # --- actions of the reviewer ---------------------------------------------------------------

    def decide(self, run_id, version_number, sha256, action, comment):
        comment = " ".join(comment.split())[:500]
        if action not in ("approve", "revise", "reject"):
            raise Refused("Unknown decision")
        if action == "revise" and len(comment) < 5:
            raise Refused("Describe what should change")
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "awaiting_review")
            latest = self._latest(db, run_id)
            actual = rules.sha256(json.loads(latest["content"]))
            if latest["number"] != version_number or not hmac.compare_digest(actual, sha256):
                raise Refused("The content has changed since you opened it. Please review the current version")
            if action == "approve" and not latest["passed"]:
                raise Refused("This version has not passed the quality checks")
            if action == "revise" and run["revisions"] >= MAX_REVISIONS:
                raise Refused(f"The limit of {MAX_REVISIONS} revisions is reached. Edit the text or reject it")
            db.execute("INSERT INTO decisions (run_id, version, sha256, action, comment, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?)", (run_id, version_number, sha256, action, comment, now()))
            if action == "approve":
                changes, text = {"status": "approved"}, f"Approved version {version_number}"
            elif action == "reject":
                changes, text = {"status": "rejected"}, f"Rejected version {version_number}"
            else:
                changes = {"status": "generating", "stage": "script", "cycle": run["cycle"] + 1, "rewrites": 0,
                           "revisions": run["revisions"] + 1, "revision_note": comment}
                text = f"Requested a revision of version {version_number}"
            self._update(db, run_id, pending_action=action, **changes)
            self._event(db, run_id, "reviewer", text + (f": {comment}" if comment else ""))
            self._call_n8n(db, run_id, run["resume_url"])

    def edit(self, run_id, version_number, title, texts):
        """Save the reviewer's own wording as a new version. Any earlier approval stops counting."""
        with self.transaction() as db:
            run = self._run(db, run_id)
            self._expect(run, "awaiting_review", "approved", "completed")
            latest = self._latest(db, run_id)
            if latest["number"] != version_number:
                raise Refused("The content has changed since you opened it. Please edit the current version")
            old = json.loads(latest["content"])
            try:
                new = rules.edited(old, title, texts)
            except rules.ValidationError as e:
                raise Refused("; ".join(rules.readable_errors(e))) from e
            except ValueError as e:
                raise Refused(str(e)) from e
            if new["title"] == old["title"] and new["paragraphs"] == old["paragraphs"]:
                raise Refused("Nothing was changed")
            number = self._add_version(db, run_id, "reviewer", new)
            db.execute("UPDATE packages SET outdated = 1 WHERE run_id = ?", (run_id,))
            after = "" if run["status"] == "awaiting_review" else ". The earlier approval no longer applies"
            self._event(db, run_id, "reviewer", f"Edited the text, which made version {number}{after}")
            self._update(db, run_id, status="checking", pending_action="edit")
            if run["status"] == "awaiting_review":
                self._call_n8n(db, run_id, run["resume_url"])
            elif run["status"] == "completed":
                self._call_n8n(db, run_id, f"{N8N_URL}/webhook/content-changed")
            # While "approved", the workflow is about to build the package and will notice the change.

    # --- calls to n8n --------------------------------------------------------------------------

    def due_calls(self):
        with self.transaction(write=False) as db:
            return [dict(r) for r in db.execute("SELECT * FROM outbox WHERE done = 0 AND next_try <= ? "
                                                "ORDER BY id LIMIT 20", (time.time(),))]

    def call_finished(self, call, delivered):
        with self.transaction() as db:
            attempts = call["attempts"] + 1
            give_up = not delivered and attempts >= MAX_DELIVERY_ATTEMPTS
            db.execute("UPDATE outbox SET attempts = ?, done = ?, next_try = ? WHERE id = ?",
                       (attempts, delivered or give_up, time.time() + min(attempts, 10), call["id"]))
            if give_up:
                run = self._run(db, call["run_id"])
                self._event(db, run["id"], "workflow", "n8n could not be reached to continue the workflow")
                if run["status"] in WORKING:
                    self._update(db, run["id"], status="failed", status_detail="n8n could not be reached")
            elif delivered:
                self._update(db, call["run_id"])  # The time without progress counts from here

    def close_stalled(self):
        """Close runs that n8n should be working on but is not, for example after a crash."""
        with self.transaction(write=False) as db:
            query = (f"SELECT id FROM runs WHERE status IN {WORKING} AND updated_at < ? "
                     "AND id NOT IN (SELECT run_id FROM outbox WHERE done = 0)")
            if not db.execute(query, (now(STALLED_SECONDS),)).fetchone():
                return
        with self.transaction() as db:
            for run in db.execute(query, (now(STALLED_SECONDS),)).fetchall():
                self._update(db, run["id"], status="failed", status_detail="The workflow stopped responding")
                self._event(db, run["id"], "workflow", f"Closed after {STALLED_SECONDS // 60} minutes without progress")

    # --- reading -------------------------------------------------------------------------------

    def runs(self):
        with self.transaction(write=False) as db:
            return [{**dict(r), "brief": json.loads(r["brief"])} for r in
                    db.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 100")]

    def details(self, run_id):
        with self.transaction(write=False) as db:
            run = dict(self._run(db, run_id))
            run["brief"] = json.loads(run["brief"])
            versions = [{**dict(v), "content": json.loads(v["content"]), "checks": json.loads(v["checks"] or "[]")}
                        for v in db.execute("SELECT * FROM versions WHERE run_id = ? ORDER BY number DESC", (run_id,))]
            return {"run": run, "versions": versions,
                    "events": [dict(e) for e in db.execute("SELECT * FROM events WHERE run_id = ? ORDER BY id DESC", (run_id,))],
                    "decisions": [dict(d) for d in db.execute("SELECT * FROM decisions WHERE run_id = ? ORDER BY id", (run_id,))],
                    "packages": [dict(p) for p in db.execute("SELECT * FROM packages WHERE run_id = ? ORDER BY version DESC", (run_id,))]}

    # --- reviewer sign-in ----------------------------------------------------------------------

    @staticmethod
    def _hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def sign_in(self, code):
        """Returns a session token, or None. Five wrong codes block sign-in for 30 seconds."""
        self.failed_logins = [t for t in self.failed_logins if t > time.monotonic() - 30]
        if len(self.failed_logins) >= 5:
            raise Refused("Too many wrong codes. Wait 30 seconds and try again")
        if not hmac.compare_digest(code.strip().encode(), self.code_path.read_text().encode()):
            self.failed_logins.append(time.monotonic())
            return None
        token = secrets.token_urlsafe(32)
        with self.transaction() as db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                       (self._hash(token), secrets.token_urlsafe(32), time.time() + SESSION_SECONDS))
        return token

    def session(self, token):
        if not token:
            return None
        with self.transaction(write=False) as db:
            row = db.execute("SELECT * FROM sessions WHERE token_hash = ? AND expires > ?",
                             (self._hash(token), time.time())).fetchone()
            return dict(row) if row else None

    def sign_out(self, token):
        with self.transaction() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (self._hash(token or ""),))
