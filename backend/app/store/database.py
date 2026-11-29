"""SQLite persistence layer for installations (audits), homeowners, messages, and media."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)

# Monotonic schema version tracked in SQLite PRAGMA user_version.
# Startup migrations are strictly additive/non-destructive.
SCHEMA_VERSION = 3
_DEPRECATED_INSTALLATION_COLUMNS: dict[str, str] = {
    "deadline_at": "",
    "mismatch_json": "{}",
}

from app.models import (
    AgentState,
    AttachmentKind,
    AttachmentRole,
    AuditAgentState,
    AuditChecklist,
    AuditConnectionState,
    AuditDetail,
    AuditListResponse,
    AuditSessionBadge,
    AuditSessionState,
    AuditStatus,
    AuditSummary,
    ChatAttachment,
    ChatMessage,
    ChecklistSummary,
    CheckMode,
    Decision,
    Flag,
    FlagsSummary,
    MediaUploadResponse,
    MessageDeliveryStatus,
    MessageListResponse,
    MessageSender,
    PatchItemRequest,
    PointCheck,
    PropertyMetadata,
    QuickReply,
    SenderRole,
    ThreadStatus,
    ThreadSummary,
    TranscriptionStatus,
    TranscriptSegment,
    VoiceTranscription,
    normalize_phone_number,
    utc_now,
)

OPEN_STATUSES: frozenset[str] = frozenset(
    {"pending_contact", "in_progress", "submitted", "more_requested", "call_rejected"}
)
CLOSED_STATUSES: frozenset[str] = frozenset({"approved", "call", "call_confirmed", "visit"})


def _to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _from_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class HomeownerRecord:
    homeowner_id: str
    phone_number: str
    display_name: str | None
    session_token: str
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class UserRecord:
    user_id: str
    phone_number: str
    created_at: datetime
    updated_at: datetime
    last_login_at: datetime | None


@dataclass(frozen=True)
class UserSessionRecord:
    session_id: str
    user_id: str
    token_hash: str
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    last_used_at: datetime


@dataclass(frozen=True)
class OtpChallengeRecord:
    challenge_id: str
    phone_number: str
    vonage_request_id: str
    status: str
    attempts: int
    expires_at: datetime
    created_at: datetime
    updated_at: datetime


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MediaRecord:
    media_id: str
    installation_id: str | None
    thread_id: str | None
    uploaded_by: SenderRole
    kind: AttachmentKind
    role: AttachmentRole | None
    original_filename: str | None
    mime_type: str
    storage_key: str
    thumbnail_key: str | None
    size_bytes: int
    width: int | None
    height: int | None
    sha256: str
    created_at: datetime
    duration_seconds: float | None = None

    def to_upload_response(self) -> MediaUploadResponse:
        url = f"/api/v1/media/{self.media_id}"
        thumb_url = f"/api/v1/media/{self.media_id}/thumbnail" if self.thumbnail_key else (
            url if self.kind == "image" else None
        )
        return MediaUploadResponse(
            media_id=self.media_id,
            kind=self.kind,
            mime_type=self.mime_type,
            url=url,
            thumbnail_url=thumb_url,
            size_bytes=self.size_bytes,
            width=self.width,
            height=self.height,
            duration_seconds=self.duration_seconds,
            sha256=self.sha256,
        )

    def to_chat_attachment(
        self,
        *,
        caption: str | None = None,
        role: AttachmentRole | None = None,
        transcript: str | None = None,
        transcription_status: TranscriptionStatus | None = None,
    ) -> ChatAttachment:
        resp = self.to_upload_response()
        return ChatAttachment(
            media_id=self.media_id,
            kind=self.kind,
            url=resp.url,
            thumbnail_url=resp.thumbnail_url,
            mime_type=self.mime_type,
            width=self.width,
            height=self.height,
            duration_seconds=self.duration_seconds,
            caption=caption,
            role=role or self.role,
            transcript=transcript,
            transcription_status=transcription_status,
        )


def compute_checklist_summary(
    points: dict[str, PointCheck], total_override: int | None = None
) -> ChecklistSummary:
    completed = 0
    needs_more = 0
    conflict = 0
    skipped = 0
    installer_todo = 0
    pending_retakes = 0

    for point in points.values():
        if point.verdict == "complete":
            completed += 1
        elif point.verdict == "needs_more":
            needs_more += 1
        elif point.verdict == "conflict":
            conflict += 1
        elif point.verdict == "skipped":
            skipped += 1
        pending_retakes += len(point.retake)
        for item in point.items.values():
            if item.status == "installer_todo":
                installer_todo += 1

    total_points = max(total_override or 0, len(points))
    return ChecklistSummary(
        total_points=total_points,
        completed_points=completed,
        needs_more_points=needs_more,
        conflict_points=conflict,
        skipped_points=skipped,
        installer_todo_items=installer_todo,
        pending_retakes=pending_retakes,
    )


def compute_flags_summary(flags: list[Flag]) -> FlagsSummary:
    high = sum(1 for f in flags if f.level == "high")
    medium = sum(1 for f in flags if f.level == "medium")
    low = sum(1 for f in flags if f.level == "low")
    needs_site_visit = any(f.needs_site_visit for f in flags)
    return FlagsSummary(high=high, medium=medium, low=low, needs_site_visit=needs_site_visit)


def to_audit_summary(audit: AuditDetail) -> AuditSummary:
    return AuditSummary(
        audit_id=audit.audit_id,
        thread_id=audit.thread_id,
        address=audit.address,
        homeowner_name=audit.homeowner_name,
        homeowner_phone=audit.homeowner_phone,
        mode=audit.mode,
        status=audit.status,
        session_state=AuditSessionBadge(
            homeowner_online=audit.session.connection.homeowner_online,
            agent_state=audit.session.agent.state,
            current_point_id=audit.session.agent.current_point_id,
            current_point_title=audit.session.agent.current_point_title,
            last_activity_at=audit.session.agent.last_turn_at or audit.updated_at,
        ),
        checklist_summary=audit.session.checklist_summary,
        flags_summary=compute_flags_summary(audit.flags),
        property_metadata=audit.property_metadata,
        created_at=audit.created_at,
        updated_at=audit.updated_at,
    )


def to_thread_summary(audit: AuditDetail, installer_company: str | None = None) -> ThreadSummary:
    last_msg = audit.messages[-1] if audit.messages else None
    thread_status: ThreadStatus = "active"
    if audit.status == "submitted":
        thread_status = "waiting_review"
    elif audit.status in ("more_requested", "call_rejected"):
        thread_status = "more_requested"
    elif audit.status in CLOSED_STATUSES:
        thread_status = "completed"

    preview: str | None = None
    if last_msg:
        if last_msg.text and last_msg.text.strip():
            preview = last_msg.text.strip()
        elif any(a.kind == "audio" for a in last_msg.attachments):
            preview = "🎤 Voice memo"
        elif last_msg.attachments:
            preview = "📷 Photo attachment"

    return ThreadSummary(
        thread_id=audit.thread_id,
        audit_id=audit.audit_id,
        title=f"Site Check · {audit.address}",
        installer_company=installer_company or "Reonic Partner Installer",
        status=thread_status,
        unread_count=audit.session.connection.unread_by_homeowner_count,
        completed_points=audit.checklist.completed_points,
        total_points=audit.checklist.total_points,
        last_message_preview=preview,
        last_message_at=last_msg.created_at if last_msg else audit.updated_at,
    )


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS homeowners (
    homeowner_id TEXT PRIMARY KEY,
    phone_number TEXT NOT NULL UNIQUE,
    display_name TEXT,
    session_token TEXT NOT NULL,
    last_seen_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS installations (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL UNIQUE,
    homeowner_id TEXT REFERENCES homeowners(homeowner_id) ON DELETE SET NULL,
    homeowner_phone TEXT NOT NULL,
    homeowner_name TEXT,
    address TEXT NOT NULL,
    installer_name TEXT,
    mode TEXT NOT NULL DEFAULT 'homeowner',
    status TEXT NOT NULL DEFAULT 'pending_contact',
    installer_note TEXT,
    requested_point_ids_json TEXT NOT NULL DEFAULT '[]',
    checklist_json TEXT NOT NULL,
    agent_state_json TEXT NOT NULL,
    flags_json TEXT NOT NULL DEFAULT '[]',
    decision_json TEXT,
    property_metadata_json TEXT,
    session_version INTEGER NOT NULL DEFAULT 1,
    unread_by_homeowner_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_installations_phone ON installations(homeowner_phone);
CREATE INDEX IF NOT EXISTS idx_installations_status ON installations(status);

CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    client_msg_id TEXT,
    installation_id TEXT NOT NULL REFERENCES installations(id) ON DELETE CASCADE,
    thread_id TEXT NOT NULL,
    sender_role TEXT NOT NULL,
    sender_name TEXT NOT NULL,
    sender_avatar_url TEXT,
    text TEXT,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    point_id TEXT,
    reply_to_message_id TEXT,
    delivery_status TEXT NOT NULL DEFAULT 'sent',
    quick_replies_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_thread_seq ON messages(thread_id, seq);
CREATE INDEX IF NOT EXISTS idx_messages_installation_seq ON messages(installation_id, seq);

CREATE TABLE IF NOT EXISTS media_objects (
    media_id TEXT PRIMARY KEY,
    installation_id TEXT REFERENCES installations(id) ON DELETE SET NULL,
    thread_id TEXT,
    uploaded_by TEXT NOT NULL DEFAULT 'homeowner',
    kind TEXT NOT NULL DEFAULT 'image',
    role TEXT,
    original_filename TEXT,
    mime_type TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    thumbnail_key TEXT,
    size_bytes INTEGER NOT NULL,
    width INTEGER,
    height INTEGER,
    duration_seconds REAL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_media_installation ON media_objects(installation_id);
CREATE INDEX IF NOT EXISTS idx_media_thread ON media_objects(thread_id);

CREATE TABLE IF NOT EXISTS voice_transcriptions (
    transcription_id TEXT PRIMARY KEY,
    media_id TEXT NOT NULL UNIQUE REFERENCES media_objects(media_id) ON DELETE CASCADE,
    message_id TEXT REFERENCES messages(message_id) ON DELETE SET NULL,
    installation_id TEXT REFERENCES installations(id) ON DELETE SET NULL,
    thread_id TEXT,
    storage_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT NOT NULL DEFAULT 'gradium',
    model_name TEXT NOT NULL DEFAULT 'default',
    language TEXT,
    transcript_text TEXT,
    segments_json TEXT NOT NULL DEFAULT '[]',
    duration_seconds REAL,
    request_id TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_voice_transcriptions_installation
    ON voice_transcriptions(installation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_voice_transcriptions_thread
    ON voice_transcriptions(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_voice_transcriptions_message
    ON voice_transcriptions(message_id);

CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    phone_number TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS user_sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    last_used_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_user_sessions_expires ON user_sessions(expires_at);

CREATE TABLE IF NOT EXISTS auth_otp_challenges (
    challenge_id TEXT PRIMARY KEY,
    phone_number TEXT NOT NULL,
    vonage_request_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_otp_phone_created
    ON auth_otp_challenges(phone_number, created_at);
"""


class SQLiteStore:
    """Thread-safe SQLite store for installations, homeowners, messages, and media metadata."""

    SCHEMA_VERSION = SCHEMA_VERSION

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._legacy_required_installation_cols: dict[str, str] = {}
        self._conn = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.row_factory = sqlite3.Row
        self._on_audit_changed: Any = None
        self._on_message_added: Any = None
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._ensure_migrations()

    def set_change_hooks(
        self,
        *,
        on_audit_changed: Any = None,
        on_message_added: Any = None,
    ) -> None:
        """Attach optional non-blocking replication callbacks (e.g., ClickHouse OLAP sync)."""
        self._on_audit_changed = on_audit_changed
        self._on_message_added = on_message_added

    def _notify_audit_changed(self, audit: AuditDetail | None) -> None:
        if audit is not None and self._on_audit_changed is not None:
            try:
                self._on_audit_changed(audit)
            except Exception:
                pass

    def _notify_message_added(self, msg: ChatMessage) -> None:
        if self._on_message_added is not None:
            try:
                self._on_message_added(msg)
            except Exception:
                pass

    def _table_columns(self, table_name: str) -> dict[str, sqlite3.Row]:
        return {
            row["name"]: row
            for row in self._conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        }

    def _migrate_v1_property_metadata(self) -> None:
        cols = self._table_columns("installations")
        if "property_metadata_json" not in cols:
            self._conn.execute(
                "ALTER TABLE installations ADD COLUMN property_metadata_json TEXT"
            )

    def _migrate_v2_media_duration(self) -> None:
        media_cols = self._table_columns("media_objects")
        if "duration_seconds" not in media_cols:
            self._conn.execute(
                "ALTER TABLE media_objects ADD COLUMN duration_seconds REAL"
            )

    def _migrate_v3_installation_mode(self) -> None:
        cols = self._table_columns("installations")
        if "mode" not in cols:
            self._conn.execute(
                "ALTER TABLE installations ADD COLUMN mode TEXT NOT NULL DEFAULT 'homeowner'"
            )

    def _ensure_migrations(self) -> None:
        """Apply versioned, non-destructive additive migrations tracked by PRAGMA user_version.

        Deprecated columns (such as legacy ``deadline_at`` or ``mismatch_json``) are
        intentionally preserved rather than dropped on startup to avoid silent data loss
        and maintain compatibility with SQLite < 3.35.0.
        """
        current_version = int(
            self._conn.execute("PRAGMA user_version").fetchone()[0]
        )
        if current_version > SCHEMA_VERSION:
            logger.warning(
                "SQLite database %s has schema version %d newer than supported %d; skipping startup migrations",
                self._db_path,
                current_version,
                SCHEMA_VERSION,
            )
        else:
            migrations = (
                (1, self._migrate_v1_property_metadata),
                (2, self._migrate_v2_media_duration),
                (3, self._migrate_v3_installation_mode),
            )
            for target_version, migration_fn in migrations:
                if current_version >= target_version:
                    continue
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    migration_fn()
                    self._conn.execute(f"PRAGMA user_version = {target_version}")
                    self._conn.execute("COMMIT")
                    current_version = target_version
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise

        # Detect any preserved legacy columns so inserts remain compatible if they have NOT NULL constraints.
        inst_cols = self._table_columns("installations")
        present_deprecated = [
            col for col in _DEPRECATED_INSTALLATION_COLUMNS if col in inst_cols
        ]
        if present_deprecated:
            logger.info(
                "Preserving deprecated columns on installations table (%s); "
                "run an explicit offline migration with a backup if you wish to remove them.",
                ", ".join(present_deprecated),
            )
        self._legacy_required_installation_cols = {
            col: default_val
            for col, default_val in _DEPRECATED_INSTALLATION_COLUMNS.items()
            if col in inst_cols
            and int(inst_cols[col]["notnull"]) == 1
            and inst_cols[col]["dflt_value"] is None
        }

    @property
    def schema_version(self) -> int:
        with self._lock:
            return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    @property
    def db_path(self) -> Path:
        return self._db_path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Homeowners
    # ------------------------------------------------------------------

    def upsert_homeowner(
        self, phone_number: str, display_name: str | None = None
    ) -> HomeownerRecord:
        normalized = normalize_phone_number(phone_number)
        now_iso = _to_iso(utc_now())
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM homeowners WHERE phone_number = ?", (normalized,)
            ).fetchone()
            if row is not None:
                next_name = display_name.strip() if display_name and display_name.strip() else row["display_name"]
                self._conn.execute(
                    """
                    UPDATE homeowners
                    SET display_name = ?, updated_at = ?
                    WHERE homeowner_id = ?
                    """,
                    (next_name, now_iso, row["homeowner_id"]),
                )
                row = self._conn.execute(
                    "SELECT * FROM homeowners WHERE homeowner_id = ?", (row["homeowner_id"],)
                ).fetchone()
                return self._row_to_homeowner(row)

            homeowner_id = f"ho_{uuid4().hex[:12]}"
            session_token = f"tok_{secrets.token_urlsafe(24)}"
            clean_name = display_name.strip() if display_name and display_name.strip() else None
            self._conn.execute(
                """
                INSERT INTO homeowners (
                    homeowner_id, phone_number, display_name, session_token,
                    last_seen_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (homeowner_id, normalized, clean_name, session_token, now_iso, now_iso, now_iso),
            )
            # Link any pre-existing installations created for this phone before registration.
            self._conn.execute(
                """
                UPDATE installations
                SET homeowner_id = ?
                WHERE homeowner_phone = ? AND homeowner_id IS NULL
                """,
                (homeowner_id, normalized),
            )
            row = self._conn.execute(
                "SELECT * FROM homeowners WHERE homeowner_id = ?", (homeowner_id,)
            ).fetchone()
            return self._row_to_homeowner(row)

    def get_homeowner_by_phone(self, phone_number: str) -> HomeownerRecord | None:
        normalized = normalize_phone_number(phone_number)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM homeowners WHERE phone_number = ?", (normalized,)
            ).fetchone()
            return self._row_to_homeowner(row) if row is not None else None

    def touch_homeowner_seen(self, phone_number: str, seen_at: datetime | None = None) -> None:
        normalized = normalize_phone_number(phone_number)
        iso = _to_iso(seen_at or utc_now())
        with self._lock:
            self._conn.execute(
                "UPDATE homeowners SET last_seen_at = ?, updated_at = ? WHERE phone_number = ?",
                (iso, iso, normalized),
            )

    def _row_to_homeowner(self, row: sqlite3.Row) -> HomeownerRecord:
        return HomeownerRecord(
            homeowner_id=row["homeowner_id"],
            phone_number=row["phone_number"],
            display_name=row["display_name"],
            session_token=row["session_token"],
            last_seen_at=_from_iso(row["last_seen_at"]),
            created_at=_from_iso(row["created_at"]) or utc_now(),
            updated_at=_from_iso(row["updated_at"]) or utc_now(),
        )

    # ------------------------------------------------------------------
    # Phone-only Backoffice Users, Sessions & Vonage OTP Challenges
    # ------------------------------------------------------------------

    def count_recent_otp_challenges(self, phone_number: str, since: datetime) -> int:
        since_iso = _to_iso(since)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM auth_otp_challenges
                WHERE phone_number = ? AND created_at >= ?
                """,
                (phone_number, since_iso),
            ).fetchone()
            return int(row["cnt"]) if row is not None else 0

    def get_latest_otp_challenge_for_phone(self, phone_number: str) -> OtpChallengeRecord | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM auth_otp_challenges
                WHERE phone_number = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (phone_number,),
            ).fetchone()
            return self._row_to_otp_challenge(row) if row is not None else None

    def get_latest_pending_otp_challenge(self, phone_number: str) -> OtpChallengeRecord | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM auth_otp_challenges
                WHERE phone_number = ? AND status = 'pending'
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (phone_number,),
            ).fetchone()
            return self._row_to_otp_challenge(row) if row is not None else None

    def create_otp_challenge(
        self,
        *,
        phone_number: str,
        vonage_request_id: str,
        expires_at: datetime,
    ) -> OtpChallengeRecord:
        challenge_id = f"chl_{uuid4().hex[:16]}"
        now_iso = _to_iso(utc_now())
        exp_iso = _to_iso(expires_at)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO auth_otp_challenges (
                    challenge_id, phone_number, vonage_request_id,
                    status, attempts, expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, 'pending', 0, ?, ?, ?)
                """,
                (challenge_id, phone_number, vonage_request_id, exp_iso, now_iso, now_iso),
            )
            row = self._conn.execute(
                "SELECT * FROM auth_otp_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            return self._row_to_otp_challenge(row)

    def get_otp_challenge(self, challenge_id: str) -> OtpChallengeRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM auth_otp_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            return self._row_to_otp_challenge(row) if row is not None else None

    def update_otp_challenge_status(
        self,
        challenge_id: str,
        *,
        status: str | None = None,
        increment_attempts: bool = False,
    ) -> None:
        now_iso = _to_iso(utc_now())
        with self._lock:
            if status is not None and increment_attempts:
                self._conn.execute(
                    """
                    UPDATE auth_otp_challenges
                    SET status = ?, attempts = attempts + 1, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (status, now_iso, challenge_id),
                )
            elif status is not None:
                self._conn.execute(
                    """
                    UPDATE auth_otp_challenges
                    SET status = ?, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (status, now_iso, challenge_id),
                )
            elif increment_attempts:
                self._conn.execute(
                    """
                    UPDATE auth_otp_challenges
                    SET attempts = attempts + 1, updated_at = ?
                    WHERE challenge_id = ?
                    """,
                    (now_iso, challenge_id),
                )

    def upsert_user_on_login(self, phone_number: str) -> tuple[UserRecord, bool]:
        """Create a phone-only user account on first verified OTP login, or update last_login_at."""
        now_iso = _to_iso(utc_now())
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE phone_number = ?",
                (phone_number,),
            ).fetchone()
            if row is not None:
                self._conn.execute(
                    """
                    UPDATE users
                    SET last_login_at = ?, updated_at = ?
                    WHERE user_id = ?
                    """,
                    (now_iso, now_iso, row["user_id"]),
                )
                updated = self._conn.execute(
                    "SELECT * FROM users WHERE user_id = ?",
                    (row["user_id"],),
                ).fetchone()
                return self._row_to_user(updated), False

            user_id = f"usr_{uuid4().hex[:12]}"
            self._conn.execute(
                """
                INSERT INTO users (user_id, phone_number, created_at, updated_at, last_login_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, phone_number, now_iso, now_iso, now_iso),
            )
            created = self._conn.execute(
                "SELECT * FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            return self._row_to_user(created), True

    def create_user_session(
        self, user_id: str, *, ttl_hours: int = 168
    ) -> tuple[str, UserSessionRecord]:
        now = utc_now()
        expires_at = now + timedelta(hours=ttl_hours)
        session_id = f"ses_{uuid4().hex[:16]}"
        raw_token = f"usr_{secrets.token_urlsafe(32)}"
        token_hash = _hash_token(raw_token)
        now_iso = _to_iso(now)
        exp_iso = _to_iso(expires_at)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_sessions (
                    session_id, user_id, token_hash, expires_at,
                    revoked_at, created_at, last_used_at
                ) VALUES (?, ?, ?, ?, NULL, ?, ?)
                """,
                (session_id, user_id, token_hash, exp_iso, now_iso, now_iso),
            )
            row = self._conn.execute(
                "SELECT * FROM user_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return raw_token, self._row_to_user_session(row)

    def validate_user_session(
        self, raw_token: str
    ) -> tuple[UserRecord, UserSessionRecord] | None:
        if not raw_token or not raw_token.strip():
            return None
        token_hash = _hash_token(raw_token.strip())
        now = utc_now()
        now_iso = _to_iso(now)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    s.session_id AS s_session_id,
                    s.user_id AS s_user_id,
                    s.token_hash AS s_token_hash,
                    s.expires_at AS s_expires_at,
                    s.revoked_at AS s_revoked_at,
                    s.created_at AS s_created_at,
                    s.last_used_at AS s_last_used_at,
                    u.user_id AS u_user_id,
                    u.phone_number AS u_phone_number,
                    u.created_at AS u_created_at,
                    u.updated_at AS u_updated_at,
                    u.last_login_at AS u_last_login_at
                FROM user_sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            if row["s_revoked_at"] is not None:
                return None
            expires_at = _from_iso(row["s_expires_at"])
            if expires_at is None or expires_at <= now:
                return None

            self._conn.execute(
                "UPDATE user_sessions SET last_used_at = ? WHERE session_id = ?",
                (now_iso, row["s_session_id"]),
            )
            user = UserRecord(
                user_id=row["u_user_id"],
                phone_number=row["u_phone_number"],
                created_at=_from_iso(row["u_created_at"]) or now,
                updated_at=_from_iso(row["u_updated_at"]) or now,
                last_login_at=_from_iso(row["u_last_login_at"]),
            )
            session = UserSessionRecord(
                session_id=row["s_session_id"],
                user_id=row["s_user_id"],
                token_hash=row["s_token_hash"],
                expires_at=expires_at,
                revoked_at=None,
                created_at=_from_iso(row["s_created_at"]) or now,
                last_used_at=now,
            )
            return user, session

    def revoke_user_session(self, raw_token: str) -> bool:
        if not raw_token or not raw_token.strip():
            return False
        token_hash = _hash_token(raw_token.strip())
        now_iso = _to_iso(utc_now())
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE user_sessions
                SET revoked_at = ?
                WHERE token_hash = ? AND revoked_at IS NULL
                """,
                (now_iso, token_hash),
            )
            return cur.rowcount > 0

    def _row_to_user(self, row: sqlite3.Row) -> UserRecord:
        return UserRecord(
            user_id=row["user_id"],
            phone_number=row["phone_number"],
            created_at=_from_iso(row["created_at"]) or utc_now(),
            updated_at=_from_iso(row["updated_at"]) or utc_now(),
            last_login_at=_from_iso(row["last_login_at"]),
        )

    def _row_to_user_session(self, row: sqlite3.Row) -> UserSessionRecord:
        return UserSessionRecord(
            session_id=row["session_id"],
            user_id=row["user_id"],
            token_hash=row["token_hash"],
            expires_at=_from_iso(row["expires_at"]) or utc_now(),
            revoked_at=_from_iso(row["revoked_at"]),
            created_at=_from_iso(row["created_at"]) or utc_now(),
            last_used_at=_from_iso(row["last_used_at"]) or utc_now(),
        )

    def _row_to_otp_challenge(self, row: sqlite3.Row) -> OtpChallengeRecord:
        return OtpChallengeRecord(
            challenge_id=row["challenge_id"],
            phone_number=row["phone_number"],
            vonage_request_id=row["vonage_request_id"],
            status=row["status"],
            attempts=int(row["attempts"]),
            expires_at=_from_iso(row["expires_at"]) or utc_now(),
            created_at=_from_iso(row["created_at"]) or utc_now(),
            updated_at=_from_iso(row["updated_at"]) or utc_now(),
        )

    # ------------------------------------------------------------------
    # Installations (Audits)
    # ------------------------------------------------------------------

    def create_installation(
        self,
        *,
        homeowner_phone: str,
        address: str,
        homeowner_name: str | None = None,
        checklist_template_id: str = "reonic_pv_hp_v1",
        mode: CheckMode = "homeowner",
        installer_name: str | None = None,
        initial_note: str | None = None,
        property_metadata: PropertyMetadata | None = None,
        online_phones: set[str] | None = None,
    ) -> AuditDetail:
        normalized_phone = normalize_phone_number(homeowner_phone)
        now = utc_now()
        now_iso = _to_iso(now)
        raw_uuid = str(uuid4())
        audit_id = f"aud_{raw_uuid}"
        thread_id = f"thr_{raw_uuid}"

        checklist = AuditChecklist(template_id=checklist_template_id)
        agent_state = AuditAgentState(
            state="queued",
            status_detail="Starting site check session...",
            last_turn_at=now,
        )

        with self._lock:
            ho_row = self._conn.execute(
                "SELECT homeowner_id, display_name FROM homeowners WHERE phone_number = ?",
                (normalized_phone,),
            ).fetchone()
            homeowner_id = ho_row["homeowner_id"] if ho_row is not None else None
            resolved_name = homeowner_name or (ho_row["display_name"] if ho_row is not None else None)

            insert_cols = [
                "id",
                "thread_id",
                "homeowner_id",
                "homeowner_phone",
                "homeowner_name",
                "address",
                "installer_name",
                "mode",
                "status",
                "installer_note",
                "requested_point_ids_json",
                "checklist_json",
                "agent_state_json",
                "flags_json",
                "decision_json",
                "property_metadata_json",
                "session_version",
                "unread_by_homeowner_count",
                "created_at",
                "updated_at",
            ]
            insert_vals: list[Any] = [
                audit_id,
                thread_id,
                homeowner_id,
                normalized_phone,
                resolved_name,
                address,
                installer_name,
                mode,
                "pending_contact",
                initial_note,
                "[]",
                checklist.model_dump_json(),
                agent_state.model_dump_json(),
                "[]",
                None,
                property_metadata.model_dump_json() if property_metadata else None,
                1,
                0,
                now_iso,
                now_iso,
            ]
            for legacy_col, default_val in self._legacy_required_installation_cols.items():
                insert_cols.append(legacy_col)
                insert_vals.append(now_iso if legacy_col == "deadline_at" else default_val)

            placeholders = ", ".join("?" for _ in insert_cols)
            self._conn.execute(
                f"INSERT INTO installations ({', '.join(insert_cols)}) VALUES ({placeholders})",
                tuple(insert_vals),
            )
            created = self.get_installation(audit_id, online_phones=online_phones)  # type: ignore[return-value]
        self._notify_audit_changed(created)
        return created

    def get_installation(
        self, audit_id: str, *, online_phones: set[str] | None = None
    ) -> AuditDetail | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM installations WHERE id = ?", (audit_id,)
            ).fetchone()
            if row is None:
                return None
            return self._row_to_audit_detail(row, online_phones=online_phones)

    def get_installation_by_thread(
        self, thread_id: str, *, online_phones: set[str] | None = None
    ) -> AuditDetail | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM installations WHERE thread_id = ?", (thread_id,)
            ).fetchone()
            if row is None:
                return None
            return self._row_to_audit_detail(row, online_phones=online_phones)

    def get_installer_name(self, audit_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT installer_name FROM installations WHERE id = ?", (audit_id,)
            ).fetchone()
            return row["installer_name"] if row is not None else None

    def list_installations(
        self,
        *,
        status: str = "open",
        sort: str = "updated_desc",
        search: str | None = None,
        online_phones: set[str] | None = None,
    ) -> AuditListResponse:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM installations").fetchall()
            all_summaries: list[AuditSummary] = []
            counts_by_status: dict[str, int] = {}

            for row in rows:
                detail = self._row_to_audit_detail(row, include_messages=False, online_phones=online_phones)
                summary = to_audit_summary(detail)
                all_summaries.append(summary)
                counts_by_status[summary.status] = counts_by_status.get(summary.status, 0) + 1

        filtered: list[AuditSummary] = []
        for item in all_summaries:
            if status == "all":
                pass
            elif status == "open":
                if item.status not in OPEN_STATUSES:
                    continue
            elif status == "closed":
                if item.status not in CLOSED_STATUSES:
                    continue
            elif item.status != status:
                continue

            if search and search.strip():
                needle = search.strip().lower()
                haystack = " ".join(
                    [
                        item.audit_id,
                        item.address,
                        item.homeowner_name or "",
                        item.homeowner_phone,
                    ]
                ).lower()
                if needle not in haystack:
                    continue

            filtered.append(item)

        filtered.sort(key=lambda a: a.updated_at, reverse=True)

        return AuditListResponse(
            items=filtered,
            total=len(filtered),
            counts_by_status=counts_by_status,
        )

    def list_threads_for_phone(
        self, phone_number: str, *, online_phones: set[str] | None = None
    ) -> list[ThreadSummary]:
        normalized = normalize_phone_number(phone_number)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM installations WHERE homeowner_phone = ? ORDER BY updated_at DESC",
                (normalized,),
            ).fetchall()
            threads: list[ThreadSummary] = []
            for row in rows:
                detail = self._row_to_audit_detail(row, include_messages=True, online_phones=online_phones)
                threads.append(to_thread_summary(detail, installer_company=row["installer_name"]))
            return threads

    def save_installation_state(
        self,
        *,
        audit_id: str,
        status: AuditStatus | None = None,
        installer_note: str | None = ...,  # type: ignore[assignment]
        requested_point_ids: list[str] | None = None,
        checklist: AuditChecklist | None = None,
        agent_state: AuditAgentState | None = None,
        flags: list[Flag] | None = None,
        decision: Decision | None = ...,  # type: ignore[assignment]
        property_metadata: PropertyMetadata | None = ...,  # type: ignore[assignment]
        unread_delta: int = 0,
        unread_reset: bool = False,
        bump_version: bool = True,
        online_phones: set[str] | None = None,
    ) -> AuditDetail:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM installations WHERE id = ?", (audit_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Installation not found: {audit_id}")

            now_iso = _to_iso(utc_now())
            next_status = status if status is not None else row["status"]
            next_note = row["installer_note"] if installer_note is ... else installer_note
            next_req_points = (
                json.dumps(requested_point_ids)
                if requested_point_ids is not None
                else row["requested_point_ids_json"]
            )
            next_checklist = (
                checklist.model_dump_json() if checklist is not None else row["checklist_json"]
            )
            next_agent = (
                agent_state.model_dump_json() if agent_state is not None else row["agent_state_json"]
            )
            next_flags = (
                json.dumps([f.model_dump(mode="json") for f in flags])
                if flags is not None
                else row["flags_json"]
            )
            if decision is ...:
                next_decision = row["decision_json"]
            elif decision is None:
                next_decision = None
            else:
                next_decision = decision.model_dump_json()

            if property_metadata is ...:
                next_property_meta = row["property_metadata_json"]
            elif property_metadata is None:
                next_property_meta = None
            else:
                next_property_meta = property_metadata.model_dump_json()

            next_version = row["session_version"] + (1 if bump_version else 0)
            if unread_reset:
                next_unread = 0
            else:
                next_unread = max(0, row["unread_by_homeowner_count"] + unread_delta)

            self._conn.execute(
                """
                UPDATE installations
                SET status = ?,
                    installer_note = ?,
                    requested_point_ids_json = ?,
                    checklist_json = ?,
                    agent_state_json = ?,
                    flags_json = ?,
                    decision_json = ?,
                    property_metadata_json = ?,
                    session_version = ?,
                    unread_by_homeowner_count = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    next_status,
                    next_note,
                    next_req_points,
                    next_checklist,
                    next_agent,
                    next_flags,
                    next_decision,
                    next_property_meta,
                    next_version,
                    next_unread,
                    now_iso,
                    audit_id,
                ),
            )
            updated = self.get_installation(audit_id, online_phones=online_phones)  # type: ignore[return-value]
        self._notify_audit_changed(updated)
        return updated

    def patch_checklist_item(
        self,
        audit_id: str,
        item_id: str,
        req: PatchItemRequest,
        *,
        online_phones: set[str] | None = None,
    ) -> tuple[AuditDetail, PointCheck | None]:
        with self._lock:
            detail = self.get_installation(audit_id, online_phones=online_phones)
            if detail is None:
                raise KeyError(f"Installation not found: {audit_id}")

            updated_point: PointCheck | None = None
            checklist = detail.checklist.model_copy(deep=True)
            for point in checklist.points.values():
                if item_id in point.items:
                    item = point.items[item_id]
                    item.value = req.value
                    item.display_value = (
                        req.display_value
                        if req.display_value is not None
                        else ("" if req.value is None else str(req.value))
                    )
                    item.status = req.status
                    item.source = "installer"
                    if req.note is not None:
                        item.note = req.note
                    if point.items and all(
                        it.status in ("complete", "not_applicable", "hidden")
                        for it in point.items.values()
                    ):
                        point.verdict = "complete"
                    elif any(it.status == "conflict" for it in point.items.values()):
                        point.verdict = "conflict"
                    elif any(it.status == "needs_more" for it in point.items.values()):
                        point.verdict = "needs_more"
                    updated_point = point
                    break

            if updated_point is None:
                raise LookupError(f"Checklist item not found: {item_id}")

            summary = compute_checklist_summary(checklist.points, checklist.total_points)
            checklist.total_points = summary.total_points
            checklist.completed_points = summary.completed_points

            saved = self.save_installation_state(
                audit_id=audit_id,
                checklist=checklist,
                online_phones=online_phones,
            )
            return saved, updated_point

    def dismiss_flag(
        self,
        audit_id: str,
        flag_id: str,
        *,
        online_phones: set[str] | None = None,
    ) -> tuple[AuditDetail, list[PointCheck]]:
        """Dismiss an audit flag and mark its linked checklist items complete."""
        with self._lock:
            detail = self.get_installation(audit_id, online_phones=online_phones)
            if detail is None:
                raise KeyError(f"Installation not found: {audit_id}")

            target_flag = next((f for f in detail.flags if f.flag_id == flag_id), None)
            if target_flag is None:
                raise LookupError(f"Flag not found: {flag_id}")

            remaining_flags = [f for f in detail.flags if f.flag_id != flag_id]
            flagged_item_ids = set(target_flag.item_ids)
            checklist = detail.checklist.model_copy(deep=True)
            updated_points: list[PointCheck] = []

            if flagged_item_ids:
                for point in checklist.points.values():
                    touched = False
                    for item_id, item in point.items.items():
                        if item_id in flagged_item_ids:
                            item.status = "complete"
                            item.source = "installer"
                            touched = True
                    if not touched:
                        continue
                    if point.items and all(
                        it.status in ("complete", "not_applicable", "hidden")
                        for it in point.items.values()
                    ):
                        point.verdict = "complete"
                        point.retake = []
                        point.conflicts = []
                        point.missing = []
                    elif any(it.status == "conflict" for it in point.items.values()):
                        point.verdict = "conflict"
                    elif any(it.status == "needs_more" for it in point.items.values()):
                        point.verdict = "needs_more"
                    updated_points.append(point)

            summary = compute_checklist_summary(checklist.points, checklist.total_points)
            checklist.total_points = summary.total_points
            checklist.completed_points = summary.completed_points

            saved = self.save_installation_state(
                audit_id=audit_id,
                checklist=checklist,
                flags=remaining_flags,
                online_phones=online_phones,
            )
            return saved, updated_points

    def _row_to_audit_detail(
        self,
        row: sqlite3.Row,
        *,
        include_messages: bool = True,
        online_phones: set[str] | None = None,
    ) -> AuditDetail:
        now = utc_now()
        checklist = AuditChecklist.model_validate_json(row["checklist_json"])
        agent_state = AuditAgentState.model_validate_json(row["agent_state_json"])
        flags = [Flag.model_validate(f) for f in json.loads(row["flags_json"])]
        decision = Decision.model_validate_json(row["decision_json"]) if row["decision_json"] else None
        property_metadata = (
            PropertyMetadata.model_validate_json(row["property_metadata_json"])
            if row["property_metadata_json"]
            else None
        )
        requested_point_ids: list[str] = json.loads(row["requested_point_ids_json"])
        created_at = _from_iso(row["created_at"]) or now
        updated_at = _from_iso(row["updated_at"]) or now
        status: AuditStatus = row["status"]

        summary = compute_checklist_summary(checklist.points, checklist.total_points)
        checklist.total_points = summary.total_points
        checklist.completed_points = max(summary.completed_points, checklist.completed_points)
        summary.completed_points = checklist.completed_points

        ho_row = self._conn.execute(
            "SELECT last_seen_at FROM homeowners WHERE phone_number = ?",
            (row["homeowner_phone"],),
        ).fetchone()
        last_seen_at = _from_iso(ho_row["last_seen_at"]) if ho_row is not None else None
        is_online = row["homeowner_phone"] in (online_phones or set())

        session = AuditSessionState(
            audit_id=row["id"],
            thread_id=row["thread_id"],
            version=row["session_version"],
            status=status,
            connection=AuditConnectionState(
                homeowner_phone=row["homeowner_phone"],
                homeowner_online=is_online,
                last_seen_at=last_seen_at,
                unread_by_homeowner_count=row["unread_by_homeowner_count"],
            ),
            agent=agent_state,
            checklist_summary=summary,
            updated_at=updated_at,
        )

        messages = self._fetch_messages_for_installation(row["id"]) if include_messages else []

        return AuditDetail(
            audit_id=row["id"],
            thread_id=row["thread_id"],
            address=row["address"],
            homeowner_name=row["homeowner_name"],
            homeowner_phone=row["homeowner_phone"],
            mode=(
                row["mode"]
                if row["mode"] in ("homeowner", "bulk_upload")
                else "bulk_upload"
            ),
            status=status,
            installer_note=row["installer_note"],
            requested_point_ids=requested_point_ids,
            property_metadata=property_metadata,
            session=session,
            checklist=checklist,
            flags=flags,
            decision=decision,
            messages=messages,
            created_at=created_at,
            updated_at=updated_at,
        )

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    def message_exists(self, message_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            return row is not None

    def add_message(self, msg: ChatMessage) -> ChatMessage:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO messages (
                    message_id, client_msg_id, installation_id, thread_id,
                    sender_role, sender_name, sender_avatar_url, text,
                    attachments_json, point_id, reply_to_message_id,
                    delivery_status, quick_replies_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg.message_id,
                    msg.client_msg_id,
                    msg.audit_id,
                    msg.thread_id,
                    msg.sender.role,
                    msg.sender.name,
                    msg.sender.avatar_url,
                    msg.text,
                    json.dumps([a.model_dump(mode="json") for a in msg.attachments]),
                    msg.point_id,
                    msg.reply_to_message_id,
                    msg.delivery_status,
                    json.dumps([q.model_dump(mode="json") for q in msg.quick_replies]),
                    _to_iso(msg.created_at),
                ),
            )
        self._notify_message_added(msg)
        return msg

    def list_all_installations_detailed(self) -> list[AuditDetail]:
        """Return all installations (without message bodies) for OLAP backfill/analytics."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM installations ORDER BY created_at ASC"
            ).fetchall()
            return [
                self._row_to_audit_detail(row, include_messages=False)
                for row in rows
            ]

    def list_all_messages(self) -> list[ChatMessage]:
        """Return all chat messages in chronological order for OLAP backfill/analytics."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages ORDER BY seq ASC"
            ).fetchall()
            return [self._row_to_message(row) for row in rows]

    def get_message(self, message_id: str) -> ChatMessage | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            return self._row_to_message(row) if row is not None else None

    def update_message_status(
        self, message_id: str, delivery_status: MessageDeliveryStatus
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE messages SET delivery_status = ? WHERE message_id = ?",
                (delivery_status, message_id),
            )

    def update_message_content(
        self,
        message_id: str,
        *,
        text: str | None = ...,  # type: ignore[assignment]
        attachments: list[ChatAttachment] | None = None,
    ) -> ChatMessage | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            if row is None:
                return None
            next_text = row["text"] if text is ... else text
            next_attachments = (
                json.dumps([a.model_dump(mode="json") for a in attachments])
                if attachments is not None
                else row["attachments_json"]
            )
            self._conn.execute(
                """
                UPDATE messages
                SET text = ?, attachments_json = ?
                WHERE message_id = ?
                """,
                (next_text, next_attachments, message_id),
            )
            updated = self._conn.execute(
                "SELECT * FROM messages WHERE message_id = ?", (message_id,)
            ).fetchone()
            return self._row_to_message(updated) if updated is not None else None

    def mark_thread_read(self, thread_id: str, last_read_message_id: str) -> AuditDetail | None:
        with self._lock:
            inst_row = self._conn.execute(
                "SELECT id FROM installations WHERE thread_id = ?", (thread_id,)
            ).fetchone()
            if inst_row is None:
                return None

            seq_row = self._conn.execute(
                "SELECT seq FROM messages WHERE thread_id = ? AND message_id = ?",
                (thread_id, last_read_message_id),
            ).fetchone()
            if seq_row is not None:
                self._conn.execute(
                    """
                    UPDATE messages
                    SET delivery_status = 'read'
                    WHERE thread_id = ? AND sender_role != 'homeowner' AND seq <= ?
                    """,
                    (thread_id, seq_row["seq"]),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE messages
                    SET delivery_status = 'read'
                    WHERE thread_id = ? AND sender_role != 'homeowner'
                    """,
                    (thread_id,),
                )
            return self.save_installation_state(
                audit_id=inst_row["id"],
                unread_reset=True,
                bump_version=True,
            )

    def get_thread_messages(
        self, thread_id: str, *, before: str | None = None, limit: int = 50
    ) -> MessageListResponse:
        safe_limit = max(1, min(limit, 200))
        with self._lock:
            if before:
                before_row = self._conn.execute(
                    "SELECT seq FROM messages WHERE thread_id = ? AND message_id = ?",
                    (thread_id, before),
                ).fetchone()
                if before_row is None:
                    return MessageListResponse(messages=[], has_more=False)
                rows = self._conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE thread_id = ? AND seq < ?
                    ORDER BY seq DESC
                    LIMIT ?
                    """,
                    (thread_id, before_row["seq"], safe_limit + 1),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE thread_id = ?
                    ORDER BY seq DESC
                    LIMIT ?
                    """,
                    (thread_id, safe_limit + 1),
                ).fetchall()

            has_more = len(rows) > safe_limit
            selected = list(reversed(rows[:safe_limit]))
            return MessageListResponse(
                messages=[self._row_to_message(r) for r in selected],
                has_more=has_more,
            )

    def _fetch_messages_for_installation(self, installation_id: str) -> list[ChatMessage]:
        rows = self._conn.execute(
            "SELECT * FROM messages WHERE installation_id = ? ORDER BY seq ASC",
            (installation_id,),
        ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def _row_to_message(self, row: sqlite3.Row) -> ChatMessage:
        attachments = [
            ChatAttachment.model_validate(a) for a in json.loads(row["attachments_json"])
        ]
        quick_replies = [
            QuickReply.model_validate(q) for q in json.loads(row["quick_replies_json"])
        ]
        return ChatMessage(
            message_id=row["message_id"],
            client_msg_id=row["client_msg_id"],
            thread_id=row["thread_id"],
            audit_id=row["installation_id"],
            sender=MessageSender(
                role=row["sender_role"],
                name=row["sender_name"],
                avatar_url=row["sender_avatar_url"],
            ),
            text=row["text"],
            attachments=attachments,
            point_id=row["point_id"],
            reply_to_message_id=row["reply_to_message_id"],
            delivery_status=row["delivery_status"],
            quick_replies=quick_replies,
            created_at=_from_iso(row["created_at"]) or utc_now(),
        )

    # ------------------------------------------------------------------
    # Media objects
    # ------------------------------------------------------------------

    def save_media_record(
        self,
        *,
        media_id: str,
        installation_id: str | None,
        thread_id: str | None,
        uploaded_by: SenderRole,
        kind: AttachmentKind,
        role: AttachmentRole | None,
        original_filename: str | None,
        mime_type: str,
        storage_key: str,
        thumbnail_key: str | None,
        size_bytes: int,
        width: int | None,
        height: int | None,
        sha256: str,
        duration_seconds: float | None = None,
    ) -> MediaRecord:
        now = utc_now()
        with self._lock:
            resolved_installation_id = installation_id
            if resolved_installation_id is None and thread_id:
                row = self._conn.execute(
                    "SELECT id FROM installations WHERE thread_id = ?", (thread_id,)
                ).fetchone()
                if row is not None:
                    resolved_installation_id = row["id"]

            self._conn.execute(
                """
                INSERT INTO media_objects (
                    media_id, installation_id, thread_id, uploaded_by, kind, role,
                    original_filename, mime_type, storage_key, thumbnail_key,
                    size_bytes, width, height, duration_seconds, sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    media_id,
                    resolved_installation_id,
                    thread_id,
                    uploaded_by,
                    kind,
                    role,
                    original_filename,
                    mime_type,
                    storage_key,
                    thumbnail_key,
                    size_bytes,
                    width,
                    height,
                    duration_seconds,
                    sha256,
                    _to_iso(now),
                ),
            )
            return self.get_media_record(media_id)  # type: ignore[return-value]

    def get_media_record(self, media_id: str) -> MediaRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM media_objects WHERE media_id = ?", (media_id,)
            ).fetchone()
            return self._row_to_media(row) if row is not None else None

    def update_media_duration(self, media_id: str, duration_seconds: float | None) -> None:
        if duration_seconds is None:
            return
        with self._lock:
            self._conn.execute(
                "UPDATE media_objects SET duration_seconds = ? WHERE media_id = ?",
                (duration_seconds, media_id),
            )

    def attach_media_to_installation(
        self, media_ids: list[str], installation_id: str, thread_id: str
    ) -> None:
        if not media_ids:
            return
        with self._lock:
            placeholders = ",".join("?" for _ in media_ids)
            self._conn.execute(
                f"""
                UPDATE media_objects
                SET installation_id = COALESCE(installation_id, ?),
                    thread_id = COALESCE(thread_id, ?)
                WHERE media_id IN ({placeholders})
                """,
                [installation_id, thread_id, *media_ids],
            )
            self._conn.execute(
                f"""
                UPDATE voice_transcriptions
                SET installation_id = COALESCE(installation_id, ?),
                    thread_id = COALESCE(thread_id, ?),
                    updated_at = ?
                WHERE media_id IN ({placeholders})
                """,
                [installation_id, thread_id, _to_iso(utc_now()), *media_ids],
            )

    def list_media_for_installation(self, installation_id: str) -> list[MediaRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM media_objects WHERE installation_id = ? ORDER BY created_at ASC",
                (installation_id,),
            ).fetchall()
            return [self._row_to_media(r) for r in rows]

    def _row_to_media(self, row: sqlite3.Row) -> MediaRecord:
        return MediaRecord(
            media_id=row["media_id"],
            installation_id=row["installation_id"],
            thread_id=row["thread_id"],
            uploaded_by=row["uploaded_by"],
            kind=row["kind"],
            role=row["role"],
            original_filename=row["original_filename"],
            mime_type=row["mime_type"],
            storage_key=row["storage_key"],
            thumbnail_key=row["thumbnail_key"],
            size_bytes=row["size_bytes"],
            width=row["width"],
            height=row["height"],
            duration_seconds=row["duration_seconds"],
            sha256=row["sha256"],
            created_at=_from_iso(row["created_at"]) or utc_now(),
        )

    # ------------------------------------------------------------------
    # Voice memo transcriptions
    # ------------------------------------------------------------------

    def upsert_voice_transcription(
        self,
        *,
        media_id: str,
        storage_key: str,
        status: TranscriptionStatus = "pending",
        provider: str = "gradium",
        model_name: str = "default",
        message_id: str | None = ...,  # type: ignore[assignment]
        installation_id: str | None = ...,  # type: ignore[assignment]
        thread_id: str | None = ...,  # type: ignore[assignment]
        language: str | None = ...,  # type: ignore[assignment]
        text: str | None = ...,  # type: ignore[assignment]
        segments: list[TranscriptSegment] | None = None,
        duration_seconds: float | None = ...,  # type: ignore[assignment]
        request_id: str | None = ...,  # type: ignore[assignment]
        error_message: str | None = ...,  # type: ignore[assignment]
    ) -> VoiceTranscription:
        now_iso = _to_iso(utc_now())
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM voice_transcriptions WHERE media_id = ?", (media_id,)
            ).fetchone()
            media_row = self._conn.execute(
                "SELECT * FROM media_objects WHERE media_id = ?", (media_id,)
            ).fetchone()

            resolved_thread = (
                (existing["thread_id"] if existing is not None else (media_row["thread_id"] if media_row else None))
                if thread_id is ...
                else thread_id
            )
            resolved_inst = (
                (
                    existing["installation_id"]
                    if existing is not None
                    else (media_row["installation_id"] if media_row else None)
                )
                if installation_id is ...
                else installation_id
            )
            if resolved_inst is None and resolved_thread:
                inst_row = self._conn.execute(
                    "SELECT id FROM installations WHERE thread_id = ?", (resolved_thread,)
                ).fetchone()
                if inst_row is not None:
                    resolved_inst = inst_row["id"]

            if existing is not None:
                next_message_id = existing["message_id"] if message_id is ... else message_id
                next_language = existing["language"] if language is ... else language
                next_text = existing["transcript_text"] if text is ... else text
                next_segments = (
                    json.dumps([s.model_dump(mode="json") for s in segments])
                    if segments is not None
                    else existing["segments_json"]
                )
                next_duration = (
                    existing["duration_seconds"]
                    if duration_seconds is ...
                    else duration_seconds
                )
                next_request_id = existing["request_id"] if request_id is ... else request_id
                next_error = existing["error_message"] if error_message is ... else error_message
                self._conn.execute(
                    """
                    UPDATE voice_transcriptions
                    SET message_id = ?,
                        installation_id = ?,
                        thread_id = ?,
                        storage_key = ?,
                        status = ?,
                        provider = ?,
                        model_name = ?,
                        language = ?,
                        transcript_text = ?,
                        segments_json = ?,
                        duration_seconds = ?,
                        request_id = ?,
                        error_message = ?,
                        updated_at = ?
                    WHERE media_id = ?
                    """,
                    (
                        next_message_id,
                        resolved_inst,
                        resolved_thread,
                        storage_key,
                        status,
                        provider,
                        model_name,
                        next_language,
                        next_text,
                        next_segments,
                        next_duration,
                        next_request_id,
                        next_error,
                        now_iso,
                        media_id,
                    ),
                )
                transcription_id = existing["transcription_id"]
            else:
                transcription_id = f"trn_{uuid4().hex[:12]}"
                init_message_id = None if message_id is ... else message_id
                init_language = None if language is ... else language
                init_text = None if text is ... else text
                init_segments = json.dumps([s.model_dump(mode="json") for s in (segments or [])])
                init_duration = (
                    (media_row["duration_seconds"] if media_row else None)
                    if duration_seconds is ...
                    else duration_seconds
                )
                init_request_id = None if request_id is ... else request_id
                init_error = None if error_message is ... else error_message
                self._conn.execute(
                    """
                    INSERT INTO voice_transcriptions (
                        transcription_id, media_id, message_id, installation_id, thread_id,
                        storage_key, status, provider, model_name, language,
                        transcript_text, segments_json, duration_seconds,
                        request_id, error_message, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        transcription_id,
                        media_id,
                        init_message_id,
                        resolved_inst,
                        resolved_thread,
                        storage_key,
                        status,
                        provider,
                        model_name,
                        init_language,
                        init_text,
                        init_segments,
                        init_duration,
                        init_request_id,
                        init_error,
                        now_iso,
                        now_iso,
                    ),
                )

            return self.get_voice_transcription(transcription_id)  # type: ignore[return-value]

    def get_voice_transcription(self, transcription_id: str) -> VoiceTranscription | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT vt.*, m.mime_type, m.size_bytes, m.duration_seconds AS media_duration_seconds
                FROM voice_transcriptions vt
                JOIN media_objects m ON m.media_id = vt.media_id
                WHERE vt.transcription_id = ?
                """,
                (transcription_id,),
            ).fetchone()
            return self._row_to_voice_transcription(row) if row is not None else None

    def get_voice_transcription_by_media(self, media_id: str) -> VoiceTranscription | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT vt.*, m.mime_type, m.size_bytes, m.duration_seconds AS media_duration_seconds
                FROM voice_transcriptions vt
                JOIN media_objects m ON m.media_id = vt.media_id
                WHERE vt.media_id = ?
                """,
                (media_id,),
            ).fetchone()
            return self._row_to_voice_transcription(row) if row is not None else None

    def get_voice_transcription_by_message(self, message_id: str) -> VoiceTranscription | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT vt.*, m.mime_type, m.size_bytes, m.duration_seconds AS media_duration_seconds
                FROM voice_transcriptions vt
                JOIN media_objects m ON m.media_id = vt.media_id
                WHERE vt.message_id = ?
                ORDER BY vt.created_at ASC
                LIMIT 1
                """,
                (message_id,),
            ).fetchone()
            return self._row_to_voice_transcription(row) if row is not None else None

    def list_voice_transcriptions(
        self,
        *,
        installation_id: str | None = None,
        thread_id: str | None = None,
        status: TranscriptionStatus | None = None,
    ) -> list[VoiceTranscription]:
        clauses: list[str] = []
        params: list[Any] = []
        if installation_id:
            clauses.append("vt.installation_id = ?")
            params.append(installation_id)
        if thread_id:
            clauses.append("vt.thread_id = ?")
            params.append(thread_id)
        if status:
            clauses.append("vt.status = ?")
            params.append(status)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT vt.*, m.mime_type, m.size_bytes, m.duration_seconds AS media_duration_seconds
                FROM voice_transcriptions vt
                JOIN media_objects m ON m.media_id = vt.media_id
                {where}
                ORDER BY vt.created_at ASC
                """,
                params,
            ).fetchall()
            return [self._row_to_voice_transcription(r) for r in rows]

    def _row_to_voice_transcription(self, row: sqlite3.Row) -> VoiceTranscription:
        segments = [
            TranscriptSegment.model_validate(s) for s in json.loads(row["segments_json"] or "[]")
        ]
        duration = (
            row["duration_seconds"]
            if row["duration_seconds"] is not None
            else row["media_duration_seconds"]
        )
        return VoiceTranscription(
            transcription_id=row["transcription_id"],
            media_id=row["media_id"],
            message_id=row["message_id"],
            audit_id=row["installation_id"],
            thread_id=row["thread_id"],
            storage_key=row["storage_key"],
            audio_url=f"/api/v1/media/{row['media_id']}",
            mime_type=row["mime_type"],
            size_bytes=row["size_bytes"],
            duration_seconds=duration,
            status=row["status"],
            provider=row["provider"],
            model_name=row["model_name"],
            language=row["language"],
            text=row["transcript_text"],
            segments=segments,
            request_id=row["request_id"],
            error_message=row["error_message"],
            created_at=_from_iso(row["created_at"]) or utc_now(),
            updated_at=_from_iso(row["updated_at"]) or utc_now(),
        )
