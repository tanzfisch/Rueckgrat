import sqlite3
import time
import json
import uuid
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import sqlite_vec

from app.common import get_logger
from .contact_model import Contact
logger = get_logger()

# no embedding model yet: 384 fits the common small sentence embedders (all-MiniLM-L6-v2, bge-small, e5-small).
# a different model with another size needs this changed and SCHEMA_VERSION bumped
MEMORY_EMBEDDING_DIM = 384
# PRAGMA user_version of a db made by this hub. bump it on every schema change: until 1.0 an older db is wiped, never migrated
SCHEMA_VERSION = 14     # 14: notes and note_items, the notes, lists and bookmarks of the notes tool (#289)
# #227 an agent job that is done with warnings (steps its sandbox could not check): its own status in jobs and job_protocols
JOB_DONE_WITH_WARNINGS = "done_with_warnings"
# #174 finished job protocols older than this are deleted (at the end of a job and at hub start), they are for looking into recent jobs
PROTOCOL_RETENTION_HOURS = 24

class ChatDB:
    _read_only = False

    @classmethod
    def read_only(cls, db_path):
        """an existing db for queries only, e.g. a separate process next to a running hub: no table setup, writes fail"""
        db = cls.__new__(cls)
        db.db_path = db_path
        db._read_only = True
        return db

    CAMERA_PERMISSIONS = ("cameras_allowed", "surveillance_allowed", "surveillance_manage_allowed")    # COD-95 columns of users and invites

    def __init__(self, db_path):
        self.db_path = db_path

        logger.debug(f"db path is: {db_path}")
        conn = self.get_connection()
        cursor = conn.cursor()

        version = cursor.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION and (version or cursor.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]):
            conn.close()
            logger.error(f"database {db_path} has schema version {version}, this hub needs {SCHEMA_VERSION}. "
                               f"There is no migration before 1.0: wipe the database")
            raise RuntimeError(f"database {db_path} has schema version {version}, this hub needs {SCHEMA_VERSION}. "
                               f"there is no migration before 1.0: wipe the database")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            gender TEXT CHECK(gender IN ('male', 'female')) DEFAULT NULL,
            role TEXT,
            personality TEXT,
            profile TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            UNIQUE(user_id, name)
        );""")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS contact_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL,
            type TEXT CHECK(type IN ('profile', 'conversation_images')) DEFAULT 'profile',
            file_key TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
        );
        """)

        self._ensure_inference_usage_table(cursor)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            contact_id INTEGER NOT NULL,
            title TEXT DEFAULT '...',
            context TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
        )""")                

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'error')),
            name TEXT,
            content TEXT NOT NULL,
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
            sources TEXT,
            data TEXT,      -- json {kind: value} a tool shows under the message, e.g. {"poll": {...}, "map": {...}}, see set_message_data

            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )""")

        # file_type e.g. 'image/png', 'application/pdf'
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                file_name TEXT,
                file_url TEXT,
                file_type TEXT,                
                file_size INTEGER,
                FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT,
                email TEXT NOT NULL DEFAULT '',
                nsfw_allowed INTEGER NOT NULL DEFAULT 0,
                cameras_allowed INTEGER NOT NULL DEFAULT 0,
                surveillance_allowed INTEGER NOT NULL DEFAULT 0,
                surveillance_manage_allowed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")

        # invites gate signup when the hub runs with SIGNUP_MODE=invite
        # only a sha256 of the token is stored, the plain token is shown once on creation
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS invites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_hash TEXT UNIQUE NOT NULL,
                created_by TEXT,
                email TEXT DEFAULT NULL,
                expires_at TEXT DEFAULT NULL,
                max_uses INTEGER NOT NULL DEFAULT 1,
                uses INTEGER NOT NULL DEFAULT 0,
                used_at TEXT DEFAULT NULL,
                used_by INTEGER DEFAULT NULL,
                nsfw_allowed INTEGER NOT NULL DEFAULT 0,
                cameras_allowed INTEGER NOT NULL DEFAULT 0,
                surveillance_allowed INTEGER NOT NULL DEFAULT 0,
                surveillance_manage_allowed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (used_by) REFERENCES users(id) ON DELETE SET NULL
        )""")

        # stay-logged-in sessions, one row per device login. only a sha256 of the token is stored: the token is
        # 256 random bits, so unlike a password it can't be guessed or brute forced from the hash and a fast
        # hash is enough. a db leak gives no usable tokens. rotated_at: swapped for a new one by /refresh, kept
        # until it expires so a second use (stolen copy) is noticed
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS refresh_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_used_at TEXT DEFAULT NULL,
                rotated_at TEXT DEFAULT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON refresh_tokens(user_id)")
        cursor.execute("DELETE FROM refresh_tokens WHERE expires_at < ?", (self._now(),))

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS voices (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            contact_id INTEGER DEFAULT NULL,
            file_key TEXT NOT NULL,
            sample_rate INTEGER,
            duration REAL,
            content_hash TEXT DEFAULT NULL,
            predefined_id TEXT DEFAULT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE SET NULL
        )""")

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS images (
            file_key TEXT PRIMARY KEY,
            generation TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")

        # images of the image generation tool, per user. the row is written when the prompt is submitted (status pending,
        # no file yet) and finished later: done + file_name (the png is in /hub/images) or failed. the client's request_id
        # matches the live result to the row. UNIQUE allows many NULL file names
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS generated_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            prompt TEXT NOT NULL,
            request_id TEXT NOT NULL DEFAULT '',
            file_name TEXT,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed')),
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (user_id, file_name),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")

        # what a contact remembers (remember tool), per user and contact. the vector is in contact_memory_vectors
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS contact_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            contact_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
        )""")

        # nearest neighbour index of the memory embeddings (sqlite-vec), one partition per contact. memory_id is contact_memories.id.
        # a virtual table can't have foreign keys: the trigger removes the vector with its memory, also in the contact/user cascade
        cursor.execute(f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS contact_memory_vectors USING vec0(
            memory_id INTEGER PRIMARY KEY,
            contact_id INTEGER PARTITION KEY,
            user_id INTEGER,
            embedding FLOAT[{MEMORY_EMBEDDING_DIM}] distance_metric=cosine
        )""")
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS contact_memory_vectors_delete AFTER DELETE ON contact_memories
            BEGIN
                DELETE FROM contact_memory_vectors WHERE memory_id = OLD.id;
            END
        """)

        # #289 the user's notes, lists and bookmarks (notes tool, /notes), per user and contact like contact_memories.
        # kind: note, list or bookmark. content: a note's text or a bookmark's quote, title, tags and source optional
        # (source: where a bookmark comes from). updated_at orders them, newest change first
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            contact_id INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('note', 'list', 'bookmark')),
            title TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            conversation_id INTEGER DEFAULT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL
        )""")
        # the items of a list, in their order (position), checked: ticked off
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS note_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            note_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            checked INTEGER NOT NULL DEFAULT 0,
            position INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (note_id) REFERENCES notes(id) ON DELETE CASCADE
        )""")

        # #147 one summary per conversation for finding it again by meaning, made by the maintenance sweeper (app/maintenance).
        # updated_at (UTC, like messages.timestamp): when it was made, messages newer than this make it stale
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversation_summaries (
            conversation_id INTEGER PRIMARY KEY,
            summary TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )""")

        # the summaries' vectors (same model and dimension as the memories), one partition per user.
        # the trigger removes the vector with its conversation, also in the contact/user cascade. memories are not touched
        cursor.execute(f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS conversation_summary_vectors USING vec0(
            conversation_id INTEGER PRIMARY KEY,
            user_id INTEGER PARTITION KEY,
            contact_id INTEGER,
            embedding FLOAT[{MEMORY_EMBEDDING_DIM}] distance_metric=cosine
        )""")
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS conversation_summary_vectors_delete AFTER DELETE ON conversations
            BEGIN
                DELETE FROM conversation_summary_vectors WHERE conversation_id = OLD.id;
            END
        """)

        # per user settings. profile: the user's profile json (get_user_data). timezone: IANA name the user chose, the companion
        # plans in it (timestamps stay UTC). device_timezone: the one the app sent at login, used while timezone is NULL.
        # profile_image_key: current user avatar in /hub/images, NULL if none. tts_voice: the voice uuid (voices) the
        # text_to_speech tool speaks with, NULL: the contact's voice. location: manual websearch location override,
        # device_location: resolved place name from the phone's GPS, used while location is NULL (#265)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            profile TEXT,
            timezone TEXT,
            profile_image_key TEXT,
            device_timezone TEXT DEFAULT NULL,
            tts_voice TEXT DEFAULT NULL,
            location TEXT DEFAULT NULL,
            device_location TEXT DEFAULT NULL,
            github_token TEXT DEFAULT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")

        # the private calendar of a companion contact (profile "companion": true), see app/companion.
        # due_at / fired_at are UTC "YYYY-MM-DD HH:MM:SS" like CURRENT_TIMESTAMP. recurrence: see clock.RECURRENCES ('' once).
        # a recurring row stays pending and moves on after firing, result and message_id are of its last firing.
        # kind 'task' (#170) is a task of the user (task tool, /tasks), note its text: alarm rings the app, conversation_id is
        # where it was asked for (NULL: the contact's latest conversation)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS companion_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL,
            due_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            recurrence TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'missed')),
            result TEXT NOT NULL DEFAULT '',
            message_id INTEGER DEFAULT NULL,
            fired_at TEXT DEFAULT NULL,
            alarm INTEGER NOT NULL DEFAULT 0,
            conversation_id INTEGER DEFAULT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_companion_due ON companion_calendar(status, due_at)")

        # what each companion pass decided (json, see CompanionJob.log), the last COMPANION_LOG_KEEP per contact.
        # at = the companion's clock (may be simulated), created_at = the wall clock. only for the Hub Management Debug page
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS companion_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            contact_id INTEGER NOT NULL,
            at TEXT NOT NULL,
            record TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
        )""")

        # #152 background jobs started by the spawn_job tool. id is uuid4 hex, made by the tool. started_at / finished_at are UTC
        # "YYYY-MM-DD HH:MM:SS" like CURRENT_TIMESTAMP. result is the report of what the job did, NULL until it finished.
        # result is JSON text (sqlite has no JSON column type; stored with json.dumps like messages.sources):
        # {"summary": str | null, "details": str | null}, more keys (e.g. file paths) can be added later without a migration.
        # folder: the job's folder below the sandbox files (projects/<name>), set when the job starts, also of a running,
        # failed or cancelled job: a later job of the conversation continues there (conversation_jobs, Controller.choose_folder)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'initializing' CHECK (status IN ('initializing', 'running', 'done', 'done_with_warnings', 'failed', 'cancelled')),
            prompt TEXT NOT NULL,
            result TEXT DEFAULT NULL CHECK (result IS NULL OR json_valid(result)),
            folder TEXT DEFAULT NULL,
            conversation_id INTEGER DEFAULT NULL,
            started_at TEXT DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT DEFAULT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )""")

        # #174 #215 the decision trace of an agent job, a user's task pass or a companion pass (app.agent_jobs.protocol, its
        # comment has the fields), written as it happens. id is the protocol id of the Hub Management Debug page, job_id the job's own id
        # (jobs.id of an agent job, the AgentJob id of a pass: no jobs row, so no foreign key). kind: job / task / companion.
        # conversation_id, message_id: an agent job's conversation and the user message that started it (no foreign key: an
        # edited or deleted message keeps its job's protocol until the retention ends). report_message_id: the message that
        # told the user about it. source_id: a pass's companion_calendar row. status: running until it ends, interrupted when
        # the hub restarted while it ran. plan: JSON, the current plan only. time_limit: seconds. created_at: its start (UTC).
        # the lines, tool calls and outputs go with their protocol (ON DELETE CASCADE, also the retention)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS job_protocols (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL CHECK (kind IN ('job', 'task', 'companion')),
            user_id INTEGER NOT NULL,
            contact_id INTEGER DEFAULT NULL,
            conversation_id INTEGER DEFAULT NULL,
            message_id INTEGER DEFAULT NULL,
            report_message_id INTEGER DEFAULT NULL,
            source_id INTEGER DEFAULT NULL,
            name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'done', 'done_with_warnings', 'failed', 'cancelled', 'interrupted')),
            plan TEXT DEFAULT NULL CHECK (plan IS NULL OR json_valid(plan)),
            time_limit INTEGER DEFAULT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            finished_at TEXT DEFAULT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )""")
        # one per action. step: the controller's step (1-based) or NULL, task: the plan's task id or NULL, ok: 1 / 0 / NULL.
        # data: JSON, the action's other fields, data.out = {field: ref} for the long texts in protocol_outputs
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS protocol_lines (
            protocol_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            at TEXT NOT NULL,
            agent TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            step INTEGER DEFAULT NULL,
            task TEXT DEFAULT NULL,
            action TEXT NOT NULL,
            ok INTEGER DEFAULT NULL,
            data TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(data)),
            PRIMARY KEY (protocol_id, seq),
            FOREIGN KEY (protocol_id) REFERENCES job_protocols(id) ON DELETE CASCADE
        )""")
        # one per tool call of a worker. call: its number in the protocol (the line's data.call). args: JSON text in full
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS protocol_tool_calls (
            protocol_id INTEGER NOT NULL,
            call INTEGER NOT NULL,
            at TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            step INTEGER DEFAULT NULL,
            task TEXT DEFAULT NULL,
            tool TEXT NOT NULL,
            args TEXT,
            ok INTEGER NOT NULL,
            error TEXT DEFAULT NULL,
            duration_ms INTEGER,
            PRIMARY KEY (protocol_id, call),
            FOREIGN KEY (protocol_id) REFERENCES job_protocols(id) ON DELETE CASCADE
        )""")
        # the long texts of a protocol in full (prompts, tasks, summaries, errors, ...), ref "o1", "o2", ... kind: the field
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS protocol_outputs (
            protocol_id INTEGER NOT NULL,
            ref TEXT NOT NULL,
            kind TEXT NOT NULL,
            text TEXT NOT NULL,
            PRIMARY KEY (protocol_id, ref),
            FOREIGN KEY (protocol_id) REFERENCES job_protocols(id) ON DELETE CASCADE
        )""")

        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_voices_contact
            ON voices(contact_id) WHERE contact_id IS NOT NULL
        """)

        # text files of write_file. real_name is the path the AI wrote (css/style.css).
        # stored_name is the hashed file in files/<user_id>/<conversation_id>/<message_id>/.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS message_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            conversation_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            real_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            file_type TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            parent_id INTEGER DEFAULT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
            FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE,
            FOREIGN KEY (parent_id) REFERENCES message_files(id) ON DELETE CASCADE
        )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_message_files_message ON message_files(message_id)")

        # #198 the recordings of the transcribe app, per user. duration: seconds recorded so far.
        # a segment is the text of one utterance, a bookmark the moment it was tapped, both in seconds of the recording
        # (only to place the bookmark in the text and to skip audio sent twice, the audio is not kept). label: the user's name for it.
        # text stays as recognised (voice commands are read from it), edited: the user's text for the segment, NULL if not edited.
        # kind 'heading': a heading the user added after the recording, text its words, start = end between its neighbours.
        # title: '' = the app names it by its date, an enhanced copy is named after its original.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transcripts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            language TEXT NOT NULL DEFAULT '',
            duration REAL NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            title TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transcript_segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transcript_id INTEGER NOT NULL,
            start_time REAL NOT NULL,
            end_time REAL NOT NULL,
            text TEXT NOT NULL,
            edited TEXT DEFAULT NULL,
            kind TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (transcript_id) REFERENCES transcripts(id) ON DELETE CASCADE
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS transcript_bookmarks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            transcript_id INTEGER NOT NULL,
            at_time REAL NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (transcript_id) REFERENCES transcripts(id) ON DELETE CASCADE
        )""")
        # #273 the cameras a scan found (the node with camera_relay looks for them) and their streams, shared by all users who
        # may use them (user_id: who found it first). name: what discovery found, label: the users' name for it. username / password: the camera's login (RTSP, ONVIF), only for
        # the node that resolves and relays the streams, never in a listing. the stream urls have no credentials.
        # additive like message_files: SCHEMA_VERSION stays put
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS cameras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            uid TEXT NOT NULL,
            host TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL DEFAULT '',
            vendor TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            onvif_url TEXT NOT NULL DEFAULT '',
            rtsp_port INTEGER NOT NULL DEFAULT 0,
            found_by TEXT NOT NULL DEFAULT '',
            username TEXT NOT NULL DEFAULT '',
            password TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT '',
            last_seen TEXT DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (user_id, uid),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_streams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            url TEXT NOT NULL,
            codec TEXT NOT NULL DEFAULT '',
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            UNIQUE (camera_id, kind),
            FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE CASCADE
        )""")
        # #273 what the camera detection saw (the node's CameraDetector, CameraBroker fetches it): one row per event, uid
        # the node's id (an event changes while it goes on). started_at / ended_at: unix seconds (ended_at NULL while it
        # goes on). kind motion, person or face; label: the known people's names; message: what the apps show.
        # image_key: its snapshot in /hub/images (ImageStore). the faces with their SFace features in camera_event_faces,
        # the known people (shared too) in camera_faces with the features they were named by (camera_face_embeddings).
        # additive: SCHEMA_VERSION stays put
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            uid TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            started_at REAL NOT NULL,
            ended_at REAL,
            label TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            boxes_json TEXT NOT NULL DEFAULT '[]',
            image_key TEXT NOT NULL DEFAULT '',
            suppressed INTEGER NOT NULL DEFAULT 0,
            notified INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        # #273 the groups of the known people (family, friends, ...), shared like them. log_mode: what an event of them
        # keeps (images: snapshot and clip, text: only what was seen, none: nothing, CameraBroker.log_mode), color: on
        # the timeline, importance: 0.0 - 1.0, how much an event of them matters to a companion (CameraBroker.importance)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_face_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            log_mode TEXT NOT NULL DEFAULT 'images' CHECK (log_mode IN ('images', 'text', 'none')),
            color TEXT NOT NULL DEFAULT '#66BB6A',
            importance REAL NOT NULL DEFAULT 0.5,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_faces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            group_id INTEGER REFERENCES camera_face_groups(id) ON DELETE SET NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (user_id, name),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_face_embeddings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            face_id INTEGER NOT NULL,
            embedding BLOB NOT NULL,
            FOREIGN KEY (face_id) REFERENCES camera_faces(id) ON DELETE CASCADE
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_event_faces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL,
            box_json TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 0,
            embedding BLOB NOT NULL,
            face_id INTEGER,
            FOREIGN KEY (event_id) REFERENCES camera_events(id) ON DELETE CASCADE,
            FOREIGN KEY (face_id) REFERENCES camera_faces(id) ON DELETE SET NULL
        )""")
        # #273 an event's clip: 5 frames a second (#302, before: one) from 5 s before its start to 5 s after its end (the node's
        # CameraEvent.clip), at: unix seconds it was taken, image_key: in /hub/images (ImageStore) like the snapshot
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_event_frames (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id INTEGER NOT NULL,
            at REAL NOT NULL,
            image_key TEXT NOT NULL,
            FOREIGN KEY (event_id) REFERENCES camera_events(id) ON DELETE CASCADE
        )""")
        # #287 how urgent an event is, shared like the cameras: the category of each event kind (CAMERA_CATEGORIES, a kind
        # without a row has its default, CAMERA_KIND_CATEGORIES) and what each category triggers (alarms: JSON list of
        # CAMERA_ALARMS, a category without a row has its default, CAMERA_CATEGORY_ALARMS). additive
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_kind_categories (
            kind TEXT PRIMARY KEY,
            category TEXT NOT NULL
        )""")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_category_alarms (
            category TEXT PRIMARY KEY,
            alarms TEXT NOT NULL DEFAULT '[]'
        )""")
        # #294 the colour of an event kind on the timeline, shared like the categories: a kind without a row has the
        # app's colour of that kind. additive
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_kind_colors (
            kind TEXT PRIMARY KEY,
            color TEXT NOT NULL
        )""")
        # #294 a db that gets camera_alarm_rules now (a new db, or one from before the rules) gets the default rules once
        rules_table_new = cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'camera_alarm_rules'").fetchone() is None
        # #294 the priority-ordered alarm rules (CameraAlarmRules): who (group_id of the known people), what (kind, faces
        # as known_face or unknown_face), where (camera_id) and when (time_start - time_end, days: JSON list), NULL or []:
        # any. category and colour ("#RRGGBB", "group", "category" or NULL: the category's colour) of the events the rule
        # matches. position: the order, the first rule that matches wins. additive
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_alarm_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            position INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            kind TEXT,
            kinds TEXT NOT NULL DEFAULT '[]',
            group_id INTEGER,
            camera_id INTEGER,
            camera_ids TEXT NOT NULL DEFAULT '[]',
            time_start TEXT,
            time_end TEXT,
            days TEXT NOT NULL DEFAULT '[]',
            category TEXT NOT NULL DEFAULT 'normal',
            color TEXT
        )""")
        # #313 surveillance map: one background image (image_key in /hub/images, ImageStore) and its dimensions
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_map (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            image_key TEXT NOT NULL DEFAULT '',
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")
        # #310 user-configurable alarm situations (Home, Away, Night, etc.): controls + per-category actions
        situations_table_new = cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'camera_alarm_situations'").fetchone() is None
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_alarm_situations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 0,
            controls TEXT NOT NULL DEFAULT '{}',
            categories TEXT NOT NULL DEFAULT '{}'
        )""")
        # #310 global alarm snooze & last "We're safe / False alarm" state (single row id=1)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS camera_alarm_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            snoozed_until REAL NOT NULL DEFAULT 0,
            last_safe_at REAL NOT NULL DEFAULT 0,
            last_safe_by INTEGER,
            last_safe_event_id INTEGER
        )""")
        # sqlite does not index foreign keys by itself: the lookups by conversation, contact and message
        for index, table_columns in (
            ("idx_messages_conversation", "messages(conversation_id)"),
            ("idx_conversations_contact", "conversations(user_id, contact_id)"),
            ("idx_attachments_message", "attachments(message_id)"),
            ("idx_contact_images_contact", "contact_images(contact_id)"),
            ("idx_contact_memories_contact", "contact_memories(user_id, contact_id)"),
            ("idx_companion_log_contact", "companion_log(contact_id)"),
            ("idx_jobs_conversation", "jobs(conversation_id)"),
            ("idx_job_protocols_user", "job_protocols(user_id)"),
            ("idx_transcripts_user", "transcripts(user_id)"),
            ("idx_transcript_segments_transcript", "transcript_segments(transcript_id)"),
            ("idx_transcript_bookmarks_transcript", "transcript_bookmarks(transcript_id)"),
            ("idx_cameras_user", "cameras(user_id)"),
            ("idx_camera_events_user", "camera_events(user_id, started_at)"),
            ("idx_camera_event_faces_event", "camera_event_faces(event_id)"),
            ("idx_camera_event_frames_event", "camera_event_frames(event_id, at)"),
            ("idx_camera_face_embeddings_face", "camera_face_embeddings(face_id)"),
        ):
            cursor.execute(f"CREATE INDEX IF NOT EXISTS {index} ON {table_columns}")

        # #273 who may use the cameras and the surveillance tool, a known person's group, an event forgotten for its
        # group (suppressed) and how far the companions heard of it (notified, CameraBroker._notify). additive: a db made
        # before has the columns added (off / no group for everybody), SCHEMA_VERSION stays put. COD-95: the same for
        # surveillance_manage_allowed (changing the surveillance: cameras, settings, people, groups, deleting events), so
        # users who had the surveillance tool only look at it until Hub Management lets them change it
        added = [(table, column, "INTEGER NOT NULL DEFAULT 0") for table in ("users", "invites") for column in self.CAMERA_PERMISSIONS]
        # a user's session version: Hub Management raises it when the user's access changes, tokens made before
        # it are refused (the apps go back to the login). additive like the above
        added += [("users", "session_version", "INTEGER NOT NULL DEFAULT 0")]
        # an admin can create a user without a password (e.g. a guest), who logs in with the username only: users.no_password.
        # explicit, never an empty password or a hash of "", so an accidentally empty password never opens an account.
        # additive like the permissions above
        added += [("users", "no_password", "INTEGER NOT NULL DEFAULT 0")]

        added += [("camera_faces", "group_id", "INTEGER REFERENCES camera_face_groups(id) ON DELETE SET NULL"),
                  ("camera_events", "suppressed", "INTEGER NOT NULL DEFAULT 0"),
                  ("camera_events", "notified", "INTEGER NOT NULL DEFAULT 0"),
                  ("camera_events", "person_count", "INTEGER NOT NULL DEFAULT 0"),     # #273 the most people at once
                  ("camera_events", "alerted", "INTEGER NOT NULL DEFAULT 0"),          # #287 its category's alarms went off
                  ("camera_events", "false_alarm", "INTEGER NOT NULL DEFAULT 0"),      # #310 marked false alarm / safe
                  ("camera_events", "detected_at", "REAL"),
                  ("camera_events", "audio_key", "TEXT NOT NULL DEFAULT ''"),          # #301 the clip's sound (WAV) in the image dir
                  ("camera_events", "audio_at", "REAL"),
                  ("camera_events", "transcript", "TEXT NOT NULL DEFAULT ''")]
        added += [("cameras", "mac", "TEXT NOT NULL DEFAULT ''")]
        # #313 each camera's placement on the surveillance map (normalized x, y in 0..1; angle 0..360 deg where 0=up/north; fov 10..180 deg)
        added += [("cameras", "map_x", "REAL"), ("cameras", "map_y", "REAL"),
                  ("cameras", "map_angle", "REAL"), ("cameras", "map_fov", "REAL")]
        # #313 how far the camera's FOV cone reaches on the map, in shares of the map image's shorter side (0.03 - 1.0).
        # NULL: no range set, the apps draw the cone at their default size
        added += [("cameras", "map_range", "REAL")]
        # whether the camera is enabled (1) or disabled (0): disabled cameras are not relayed or watched
        added += [("cameras", "enabled", "INTEGER NOT NULL DEFAULT 1")]
        # what the camera tells about itself when its streams are resolved (OnvifClient.camera_info and its streams:
        # firmware, serial, hardware id, MAC, services, video sources, profiles), as JSON, for its settings. '' until read
        added += [("cameras", "info", "TEXT NOT NULL DEFAULT ''")]
        # #308 which event face a known person's features came from (camera_event_faces), so a face named wrong can be
        # corrected: its features go from the person it was named as. NULL for the features named before
        added += [("camera_face_embeddings", "event_face_id", "INTEGER")]
        # #329 the picture of the face a known person was named by (CameraFaceCrop, JPEG), kept with the person, so they
        # can be exported and recognised again after a reinstall. not camera media: the event retention never touches it
        added += [("camera_face_embeddings", "crop", "BLOB")]
        # the camera's hardware address, to find it again at a new IP            # #301 what was said in the clip's sound                               # #301 when that sound begins                            # #302 when the frame of its snapshot and boxes was taken
        added += [("camera_alarm_rules", "kinds", "TEXT NOT NULL DEFAULT '[]'"),
                  ("camera_alarm_rules", "camera_ids", "TEXT NOT NULL DEFAULT '[]'")]
        added += [("cameras", column, f"{kind} NOT NULL DEFAULT {default}") for column, (kind, default) in self.CAMERA_SETTINGS.items()]
        # #265 per-user websearch location: manual override and phone GPS locality
        # #335 per-user agent GitHub token (server-side only, never returned by API or injected into sandbox)
        added += [("user_settings", "location", "TEXT DEFAULT NULL"),
                  ("user_settings", "device_location", "TEXT DEFAULT NULL"),
                  ("user_settings", "github_token", "TEXT DEFAULT NULL")]
        # #245 per-contact pinned sandbox node id (multi-node sandbox spread)
        added += [("contacts", "sandbox_node_id", "TEXT DEFAULT NULL")]
        for table, column, definition in added:
            if column not in {row["name"] for row in cursor.execute(f"PRAGMA table_info({table})")}:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

        # #326 who may open Hub Management (the cluster, users, logs): users.is_admin. additive like the permissions above.
        # A db without the column yet (or without any admin) makes its oldest user the admin, so nobody is locked out
        if "is_admin" not in {row["name"] for row in cursor.execute("PRAGMA table_info(users)")}:
            cursor.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        if not cursor.execute("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1").fetchone():
            # a user without a password never becomes an admin
            cursor.execute("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users WHERE no_password = 0)")

        if rules_table_new:
            from app.common.camera_alarm_rules import CameraAlarmRules
            # once only: the table itself says it was made, so rules the user deleted later stay deleted
            cursor.executemany("""INSERT INTO camera_alarm_rules (position, enabled, kind, kinds, category, color)
                                  VALUES (?, 1, ?, ?, ?, ?)""",
                               [(position, kinds[0] if len(kinds) == 1 else None, json.dumps(list(kinds)), category, color)
                                for position, (kinds, category, color) in enumerate(CameraAlarmRules.DEFAULTS)])
        if situations_table_new:
            from app.common.alarm_situation import AlarmSituation
            for situation in AlarmSituation.defaults():
                cursor.execute("""INSERT INTO camera_alarm_situations (name, is_active, controls, categories)
                                  VALUES (?, ?, ?, ?)""",
                               (situation.name(), 1 if situation.is_active() else 0,
                                json.dumps(situation.controls()), json.dumps(situation.categories())))

        # #338 per-contact Proton Mail Bridge credentials (additive: SCHEMA_VERSION stays put)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS contact_email_accounts (
                contact_id INTEGER PRIMARY KEY,
                address TEXT NOT NULL DEFAULT '',
                password TEXT NOT NULL DEFAULT '',
                imap_host TEXT NOT NULL DEFAULT '',
                imap_port INTEGER DEFAULT NULL,
                smtp_host TEXT NOT NULL DEFAULT '',
                smtp_port INTEGER DEFAULT NULL,
                allowed_senders TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0,
                FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
            )
        """)
        email_cols = {row[1] for row in cursor.execute("PRAGMA table_info(contact_email_accounts)").fetchall()}
        if "allowed_senders" not in email_cols:
            cursor.execute("ALTER TABLE contact_email_accounts ADD COLUMN allowed_senders TEXT NOT NULL DEFAULT ''")

        # #338 #339 blocked non-whitelisted email / Matrix senders waiting for admin review in Hub Management
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS blocked_senders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel TEXT NOT NULL,
                contact_id INTEGER DEFAULT NULL,
                sender TEXT NOT NULL,
                context TEXT NOT NULL DEFAULT '',
                count INTEGER NOT NULL DEFAULT 1,
                first_seen REAL NOT NULL,
                last_seen REAL NOT NULL,
                FOREIGN KEY (contact_id) REFERENCES contacts(id) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_blocked_senders_unique
            ON blocked_senders (channel, COALESCE(contact_id, 0), sender)
        """)

        cursor.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        conn.close()

        logger.info("Database initialized")

    def get_connection(self):
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True) if self._read_only else sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON")
        # on every connection: the delete trigger needs vec0 wherever contacts, users or memories are deleted
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
        except Exception as e:
            logger.error(f"failed loading sqlite-vec, no memory vector index: {e}")
        conn.row_factory = sqlite3.Row
        return conn

    def create_user(self, username: str, passwd: str = None, nsfw_allowed: bool = False, cameras_allowed: bool = False,
                    surveillance_allowed: bool = False, surveillance_manage_allowed: bool = False,
                    is_admin: bool = False, no_password: bool = False) -> int:
        """no_password: an account an admin made without a password (logs in with the username only), stored without a hash"""
        if no_password:
            passwd = None
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO users (username, password, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed, is_admin, no_password) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (username, passwd, 1 if nsfw_allowed else 0, 1 if cameras_allowed else 0, 1 if surveillance_allowed else 0,
                     1 if surveillance_manage_allowed else 0, 1 if is_admin else 0, 1 if no_password else 0)
                )
                conn.commit()
                logger.info("created user")
                return cursor.lastrowid
            except sqlite3.IntegrityError:
                logger.error("Username already exists")

    def remove_user(self, user_name: str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM users WHERE username = ?", (user_name,))
            conn.commit()

    def remove_user_by_id(self, user_id: int):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
        
    def get_user(self, user_name: str):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, username, password, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed, is_admin, no_password, session_version, created_at FROM users WHERE username = ?",
                (user_name,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None 

    def update_password(self, user_id: int, passwd: str) -> bool:
        with self.get_connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET password = ?, no_password = 0, session_version = session_version + 1 WHERE id = ?",
                (passwd, user_id),
            )
            conn.commit()
            return cursor.rowcount == 1

    def set_no_password(self, user_id: int) -> bool:
        """the user logs in with the username only (Hub Management). like a password change, every stay-logged-in session
        and access token of the user ends (session_version goes up). False if the user doesn't exist."""
        with self.get_connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET password = NULL, no_password = 1, session_version = session_version + 1 WHERE id = ?",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount == 1

    ########### refresh tokens (stay logged in)
    def add_refresh_token(self, user_id: int, token: str, days: float) -> None:
        now = datetime.now(timezone.utc)
        with self.get_connection() as conn:
            conn.execute(
                "INSERT INTO refresh_tokens (user_id, token_hash, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (user_id, self._hash_token(token), now.isoformat(timespec="seconds"),
                 (now + timedelta(days=days)).isoformat(timespec="seconds")))
            conn.commit()

    def rotate_refresh_token(self, token: str, new_token: str, days: float, reuse_grace_seconds: float = 30) -> tuple[int | None, str]:
        """swaps a valid refresh token for new_token (new expiry: sliding window).
        returns (user_id, "ok") or (None, reason): "unknown", "expired", "reused" (all of the user's sessions
        were revoked: an already rotated token came back, so someone else has a copy) or "retry" (rotated
        within the last reuse_grace_seconds, e.g. a retried request: refused, nothing revoked)"""
        now = datetime.now(timezone.utc)
        now_s = now.isoformat(timespec="seconds")
        with self.get_connection() as conn:
            # one writer at a time: two refreshes with the same token can't both win
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM refresh_tokens WHERE expires_at < ?", (now_s,))
            row = conn.execute("SELECT id, user_id, expires_at, rotated_at FROM refresh_tokens WHERE token_hash = ?",
                               (self._hash_token(token),)).fetchone()
            if not row:
                conn.commit()
                return None, "unknown"
            if row["rotated_at"]:
                rotated = datetime.fromisoformat(row["rotated_at"])
                if (now - rotated).total_seconds() <= reuse_grace_seconds:
                    conn.commit()
                    return None, "retry"
                conn.execute("DELETE FROM refresh_tokens WHERE user_id = ?", (row["user_id"],))
                conn.commit()
                return None, "reused"
            if row["expires_at"] < now_s:
                conn.execute("DELETE FROM refresh_tokens WHERE id = ?", (row["id"],))
                conn.commit()
                return None, "expired"
            conn.execute("UPDATE refresh_tokens SET rotated_at = ?, last_used_at = ? WHERE id = ?", (now_s, now_s, row["id"]))
            conn.execute(
                "INSERT INTO refresh_tokens (user_id, token_hash, created_at, expires_at, last_used_at) VALUES (?, ?, ?, ?, ?)",
                (row["user_id"], self._hash_token(new_token), now_s, (now + timedelta(days=days)).isoformat(timespec="seconds"), now_s))
            conn.commit()
            return row["user_id"], "ok"

    def delete_refresh_token(self, user_id: int, token: str) -> bool:
        """logout of one device. only the user's own token"""
        with self.get_connection() as conn:
            cursor = conn.execute("DELETE FROM refresh_tokens WHERE user_id = ? AND token_hash = ?", (user_id, self._hash_token(token)))
            conn.commit()
            return cursor.rowcount > 0

    def delete_refresh_tokens(self, user_id: int) -> int:
        """logs every device of the user out (password change)"""
        with self.get_connection() as conn:
            cursor = conn.execute("DELETE FROM refresh_tokens WHERE user_id = ?", (user_id,))
            conn.commit()
            return cursor.rowcount

    def get_email(self, user_id: int) -> str:
        with self.get_connection() as conn:
            row = conn.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
            return row["email"] if row else ""

    def set_email(self, user_id: int, email: str) -> bool:
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE users SET email = ? WHERE id = ?", (email, user_id))
            conn.commit()
            return cursor.rowcount == 1

    def session_version(self, user_name: str) -> int | None:
        """the version access tokens of the user must carry (users.session_version), None for an unknown user"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT session_version FROM users WHERE username = ?", (user_name,)).fetchone()
            return row["session_version"] if row else None

    def user_nsfw_allowed(self, user_id: int) -> bool:
        """
        True only if the user's account (copied from their invite) allows NSFW. Unknown user = False (SFW).
        """
        with self.get_connection() as conn:
            row = conn.execute("SELECT nsfw_allowed FROM users WHERE id = ?", (user_id,)).fetchone()
            return bool(row and row["nsfw_allowed"])

    def _user_permission(self, user_id: int, column: str) -> bool:
        """a permission column of users (CAMERA_PERMISSIONS), read now: False for an unknown user"""
        assert column in self.CAMERA_PERMISSIONS
        with self.get_connection() as conn:
            row = conn.execute(f"SELECT {column} FROM users WHERE id = ?", (user_id,)).fetchone()
            return bool(row and row[column])

    def user_cameras_allowed(self, user_id: int) -> bool:
        """#273 True if the user may watch, listen and talk to the cameras (surveillance_allowed includes it, COD-95
        surveillance_manage_allowed too). Unknown user = False"""
        return self._user_permission(user_id, "cameras_allowed") or self.user_surveillance_allowed(user_id)

    def user_surveillance_allowed(self, user_id: int) -> bool:
        """#273 True if the user may use the surveillance tool (look at the events and known people; COD-95
        surveillance_manage_allowed includes it). Unknown user = False"""
        return self._user_permission(user_id, "surveillance_allowed") or self.user_surveillance_manage_allowed(user_id)

    def user_surveillance_manage_allowed(self, user_id: int) -> bool:
        """COD-95 True if the user may change the surveillance: scan for cameras, their names, logins and settings, name
        people and their groups, delete events. Unknown user = False"""
        return self._user_permission(user_id, "surveillance_manage_allowed")

    def get_user_id(self, user_name: str):
        """
        Retrieve the user ID for a given username.
        Returns the ID if found, otherwise None.
        """

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM users WHERE username = ?",
                (user_name,)
            )
            row = cursor.fetchone()
            return row[0] if row else None

    def get_user_by_id(self, user_id: int):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, username, password, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed, is_admin, no_password, session_version, created_at FROM users WHERE id = ?",
                (user_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None            
        
    def get_users(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, username, created_at FROM users")
            return [dict(row) for row in cursor.fetchall()]        

    def update_user_data(self, user_id: int, user_data: dict) -> bool:
        """stores the user's profile (user_data["profile"], json text), the other settings stay"""
        if "profile" not in user_data:
            return False
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("""
                    INSERT INTO user_settings (user_id, profile) VALUES (?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET profile = excluded.profile
                """, (user_id, user_data["profile"]))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed updating user data {e}")
                return False

    def get_user_data(self, user_id: int) -> dict | None:
        """{"profile": json text}, None without a profile"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT profile FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return {"profile": row[0]} if row and row[0] is not None else None

    def create_contact(self, user_id: int, contact_name: str) -> int:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    INSERT INTO contacts (user_id, name, profile)
                    VALUES (?, ?, '{}')
                """, (user_id, contact_name))

                conn.commit()
                return cursor.lastrowid
            
            except Exception as e:
                logger.error(f"failed creating contact: {e}")
                
        return -1    

    def save_image_generation(self, file_key: str, generation: dict) -> bool:
        """stores everything that went into an image (prompts, seed, model, size, steps, cfg ...) as json"""
        with self.get_connection() as conn:
            try:
                conn.execute("""
                    INSERT OR REPLACE INTO images (file_key, generation)
                    VALUES (?, ?)
                """, (file_key, json.dumps(generation)))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"Failed saving generation for image {file_key}: {e}")
        return False

    def get_image_generation(self, file_key: str) -> dict | None:
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT generation FROM images WHERE file_key = ?", (file_key,)).fetchone()
                return json.loads(row[0]) if row else None
            except Exception as e:
                logger.error(f"Failed reading generation for image {file_key}: {e}")
        return None

    def add_generated_image_pending(self, user_id: int, prompt: str, request_id: str) -> int:
        """a prompt of the image tool was submitted. returns the row id (0 if it could not be saved)"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO generated_images (user_id, prompt, request_id) VALUES (?, ?, ?)",
                    (user_id, prompt, request_id))
                conn.commit()
                return cursor.lastrowid
            except Exception as e:
                logger.error(f"failed saving pending generated image: {e}")
        return 0

    def add_job(self, job_id: str, prompt: str, conversation_id: int | None = None) -> bool:
        """a job was started (status initializing, no result yet). conversation_id may be None"""
        with self.get_connection() as conn:
            try:
                conn.execute(
                    "INSERT INTO jobs (id, status, prompt, conversation_id) VALUES (?, 'initializing', ?, ?)",
                    (job_id, prompt, conversation_id))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed saving job {job_id}: {e}")
        return False

    def set_job(self, job_id: str, status: str, result: dict | None = None, folder: str | None = None) -> bool:
        """running, or done / failed / cancelled (sets finished_at). result: the report {"summary", "details"}, stored as json.
        folder: the job's folder below the sandbox files, omitted leaves the column as it is"""
        finished_at = "CURRENT_TIMESTAMP" if status in ("done", JOB_DONE_WITH_WARNINGS, "failed", "cancelled") else "NULL"
        stored = None if result is None else json.dumps({k: v for k, v in result.items() if k != "folder"})
        with self.get_connection() as conn:
            try:
                if folder is not None:
                    conn.execute(f"UPDATE jobs SET status = ?, result = ?, folder = ?, finished_at = {finished_at} WHERE id = ?",
                                 (status, stored, folder, job_id))
                else:
                    conn.execute(f"UPDATE jobs SET status = ?, result = ?, finished_at = {finished_at} WHERE id = ?",
                                 (status, stored, job_id))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed setting job {job_id} to {status}: {e}")
        return False

    def fail_stale_jobs(self) -> int:
        """at hub start: jobs still initializing or running lost their thread with the old hub, they are failed (their
        folder kept, a later job continues there). returns how many"""
        result = json.dumps({"error": "interrupted", "details": "hub restarted"})
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE jobs SET status = 'failed', result = ?, finished_at = CURRENT_TIMESTAMP WHERE status IN ('initializing', 'running')",
                                  (result,))
            conn.commit()
            return cursor.rowcount

    def conversation_jobs(self, conversation_id: int, limit: int = 5) -> list[dict]:
        """the conversation's newest jobs first, at most limit: id, status, prompt, result (the dict, {} while it has
        none), folder ("" without one), started_at. what a later job continues (Controller.choose_folder) and the chat
        names (spawn_job)"""
        with self.get_connection() as conn:
            rows = conn.execute("SELECT id, status, prompt, result, folder, started_at FROM jobs WHERE conversation_id = ? "
                                "ORDER BY started_at DESC, rowid DESC LIMIT ?", (conversation_id, limit)).fetchall()
        return [{**dict(row), "result": json.loads(row["result"]) if row["result"] else {},
                 "folder": row["folder"] or ""} for row in rows]

    def conversation_folder(self, conversation_id: int) -> str:
        """the folder of the conversation's last job that has one (conversation_jobs), "" without one"""
        return next((job["folder"] for job in self.conversation_jobs(conversation_id) if job["folder"]), "")

    def last_user_message_id(self, conversation_id: int) -> int | None:
        """the newest user message of the conversation, None if it has none"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT MAX(id) FROM messages WHERE conversation_id = ? AND role = 'user'", (conversation_id,)).fetchone()
            return row[0] if row else None

    def create_protocol(self, job_id: str, kind: str, user_id: int, name: str, contact_id: int = None, conversation_id: int = None,
                        message_id: int = None, source_id: int = None, time_limit: int = None) -> int:
        """#215 the protocol row of a job or pass that starts (status running), returns its id"""
        with self.get_connection() as conn:
            protocol_id = conn.execute("""INSERT INTO job_protocols (job_id, kind, user_id, name, contact_id, conversation_id, message_id, source_id, time_limit)
                                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                       (job_id, kind, user_id, name or "", contact_id, conversation_id, message_id, source_id,
                                        None if time_limit is None else int(time_limit))).lastrowid
            conn.commit()
            return protocol_id

    @staticmethod
    def _add_protocol_outputs(conn, protocol_id: int, outputs: dict):
        conn.executemany("INSERT INTO protocol_outputs (protocol_id, ref, kind, text) VALUES (?, ?, ?, ?)",
                         [(protocol_id, ref, o["kind"], o["text"]) for ref, o in outputs.items()])

    def add_protocol_line(self, protocol_id: int, seq: int, line: dict, outputs: dict):
        """#215 one line of a running protocol and the long texts it moved to the outputs {ref: {kind, text}}"""
        with self.get_connection() as conn:
            self._add_protocol_outputs(conn, protocol_id, outputs)
            conn.execute("INSERT INTO protocol_lines (protocol_id, seq, at, agent, agent_id, step, task, action, ok, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (protocol_id, seq, line["at"], line["agent"], line["agent_id"], line["step"], line["task"], line["action"], line["ok"],
                          json.dumps(line["data"], ensure_ascii=False, default=str)))
            conn.commit()

    def add_protocol_tool_call(self, protocol_id: int, call: dict):
        with self.get_connection() as conn:
            conn.execute("INSERT INTO protocol_tool_calls (protocol_id, call, at, agent_id, step, task, tool, args, ok, error, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (protocol_id, call["call"], call["at"], call["agent_id"], call["step"], call["task"], call["tool"] or "?", call["args"],
                          call["ok"], call["error"], call["duration_ms"]))
            conn.commit()

    def set_protocol_plan(self, protocol_id: int, plan: dict, outputs: dict):
        """the current plan (its name is the protocol's name too) and the long texts of its new tasks"""
        with self.get_connection() as conn:
            self._add_protocol_outputs(conn, protocol_id, outputs)
            conn.execute("UPDATE job_protocols SET plan = ?, name = COALESCE(?, name) WHERE id = ?",
                         (json.dumps(plan, ensure_ascii=False), plan.get("name") or None, protocol_id))
            conn.commit()

    def finish_protocol(self, protocol_id: int, status: str, name: str = None):
        """the end of a job or pass: done, done_with_warnings, failed or cancelled. prunes the old ones"""
        with self.get_connection() as conn:
            conn.execute("UPDATE job_protocols SET status = ?, name = COALESCE(?, name), finished_at = CURRENT_TIMESTAMP WHERE id = ?",
                         (status, name or None, protocol_id))
            self._prune_protocols(conn)
            conn.commit()

    def set_protocol_report(self, user_id: int, job_id: str, message_id: int) -> bool:
        """the message that told the user about the job or pass (its conversation too). False: no such protocol of the user"""
        with self.get_connection() as conn:
            count = conn.execute("""UPDATE job_protocols SET report_message_id = ?,
                                    conversation_id = COALESCE((SELECT conversation_id FROM messages WHERE id = ?), conversation_id)
                                    WHERE job_id = ? AND user_id = ?""", (message_id, message_id, job_id, user_id)).rowcount
            conn.commit()
            return count > 0

    def interrupt_protocols(self) -> int:
        """at hub start: the protocols still running lost their job with the old hub. returns how many"""
        with self.get_connection() as conn:
            count = conn.execute("UPDATE job_protocols SET status = 'interrupted', finished_at = CURRENT_TIMESTAMP WHERE status = 'running'").rowcount
            conn.commit()
            return count

    def prune_protocols(self) -> int:
        """deletes the finished protocols older than PROTOCOL_RETENTION_HOURS, returns how many"""
        with self.get_connection() as conn:
            count = self._prune_protocols(conn)
            conn.commit()
            return count

    @staticmethod
    def _prune_protocols(conn) -> int:
        return conn.execute("DELETE FROM job_protocols WHERE status != 'running' AND COALESCE(finished_at, created_at) < datetime('now', ?)",
                            (f"-{PROTOCOL_RETENTION_HOURS} hours",)).rowcount

    _SUMMARY = """SELECT p.job_id, p.kind, p.name, p.status, p.contact_id, c.name AS contact_name, p.conversation_id, p.message_id,
                         p.report_message_id, p.source_id, p.time_limit, p.created_at AS started_at, p.finished_at,
                         (SELECT MAX(seq) FROM protocol_lines l WHERE l.protocol_id = p.id) AS seq
                  FROM job_protocols p LEFT JOIN contacts c ON c.id = p.contact_id"""

    @staticmethod
    def _utc(value):
        """a db timestamp (UTC, 'YYYY-MM-DD HH:MM:SS') as ISO 8601 with Z, None stays None"""
        return f"{value.replace(' ', 'T')}Z" if value and "T" not in value else value

    def _summary(self, row) -> dict:
        return {**dict(row), "started_at": self._utc(row["started_at"]), "finished_at": self._utc(row["finished_at"]), "seq": row["seq"] or 0}

    def protocol_summaries(self, user_id: int) -> list:
        """#215 the user's protocols running or finished in the last PROTOCOL_RETENTION_HOURS (all contacts), newest first: job_id, kind, name, status, contact_id,
        contact_name, conversation_id, message_id, report_message_id, source_id, time_limit, started_at, finished_at (ISO, UTC), seq"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""{self._SUMMARY} WHERE p.user_id = ?
                                    AND (p.status = 'running' OR COALESCE(p.finished_at, p.created_at) >= datetime('now', ?))
                                    ORDER BY p.id DESC""", (user_id, f"-{PROTOCOL_RETENTION_HOURS} hours")).fetchall()
        return [self._summary(row) for row in rows]

    def protocol_summary(self, user_id: int, job_id: str) -> dict | None:
        """one of protocol_summaries, None if the user has no protocol with that job_id"""
        with self.get_connection() as conn:
            row = conn.execute(f"{self._SUMMARY} WHERE p.user_id = ? AND p.job_id = ?", (user_id, job_id)).fetchone()
        return self._summary(row) if row else None

    def get_contact_sandbox_node(self, contact_id: int) -> str | None:
        """#245 Returns the pinned sandbox node_id for contact_id, or None if unassigned."""
        with self.get_connection() as conn:
            row = conn.execute("SELECT sandbox_node_id FROM contacts WHERE id = ?", (int(contact_id),)).fetchone()
            val = row["sandbox_node_id"] if row else None
            return str(val).strip() if val else None

    def set_contact_sandbox_node(self, contact_id: int, node_id: str | None) -> bool:
        """#245 Persists the pinned sandbox node_id for contact_id."""
        cleaned = str(node_id).strip() if node_id else None
        with self.get_connection() as conn:
            cursor = conn.execute(
                "UPDATE contacts SET sandbox_node_id = ? WHERE id = ?",
                (cleaned, int(contact_id)),
            )
            conn.commit()
            return cursor.rowcount > 0

    def count_contacts_by_sandbox_node(self) -> dict[str, int]:
        """#245 Returns {sandbox_node_id: contact_count} for load-balanced per-contact placement."""
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT sandbox_node_id, COUNT(*) AS cnt FROM contacts "
                "WHERE sandbox_node_id IS NOT NULL AND sandbox_node_id != '' "
                "GROUP BY sandbox_node_id"
            ).fetchall()
            return {str(row["sandbox_node_id"]): int(row["cnt"]) for row in rows}

    def contact_name(self, contact_id: int) -> str | None:
        with self.get_connection() as conn:
            row = conn.execute("SELECT name FROM contacts WHERE id = ?", (contact_id,)).fetchone()
        return row["name"] if row else None

    def protocol_lines(self, user_id: int, job_id: str, after_seq: int = 0):
        """#215 (plan, lines after after_seq [{seq, at, agent, agent_id, step, task, action, ok, data}]) of the user's protocol,
        None if the user has none with that job_id"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT id, plan FROM job_protocols WHERE user_id = ? AND job_id = ?", (user_id, job_id)).fetchone()
            if row is None:
                return None
            lines = conn.execute("SELECT * FROM protocol_lines WHERE protocol_id = ? AND seq > ? ORDER BY seq", (row["id"], after_seq)).fetchall()
        return json.loads(row["plan"]) if row["plan"] else None, [self._line(line) for line in lines]

    @staticmethod
    def _line(line) -> dict:
        return {**{k: line[k] for k in line.keys() if k != "protocol_id"}, "ok": None if line["ok"] is None else bool(line["ok"]),
                "data": json.loads(line["data"])}

    def protocol_output(self, user_id: int, job_id: str, ref: str) -> dict | None:
        """{kind, text} of a long text of the user's protocol, None if there is none"""
        with self.get_connection() as conn:
            row = conn.execute("""SELECT o.kind, o.text FROM protocol_outputs o JOIN job_protocols p ON p.id = o.protocol_id
                                  WHERE p.user_id = ? AND p.job_id = ? AND o.ref = ?""", (user_id, job_id, ref)).fetchone()
        return dict(row) if row else None

    def get_protocols(self, limit: int = 20) -> list:
        """the newest protocols first: id, created_at and finished_at (UTC), kind, user_id, conversation_id, message_id, job_id, status, name
        (the plan's, else the start of the job's prompt), lines, tool calls and failed tool calls"""
        with self.get_connection() as conn:
            rows = conn.execute("""SELECT p.id, p.created_at, p.finished_at, p.kind, p.user_id, p.conversation_id, p.message_id, p.job_id, p.status,
                                          COALESCE(NULLIF(p.name, ''), j.prompt) AS name,
                                          (SELECT COUNT(*) FROM protocol_lines l WHERE l.protocol_id = p.id) AS lines,
                                          (SELECT COUNT(*) FROM protocol_tool_calls c WHERE c.protocol_id = p.id) AS tool_calls,
                                          (SELECT COUNT(*) FROM protocol_tool_calls c WHERE c.protocol_id = p.id AND NOT c.ok) AS failed_calls
                                   FROM job_protocols p LEFT JOIN jobs j ON j.id = p.job_id ORDER BY p.id DESC LIMIT ?""", (limit,)).fetchall()
        return [{**dict(row), "name": " ".join(str(row["name"] or "").split()[:6])} for row in rows]

    def get_protocol(self, protocol_id: int) -> dict | None:
        """one protocol: its row, plan, lines, tool_calls and outputs {ref: {kind, text}}. None if there is none with that id"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM job_protocols WHERE id = ?", (protocol_id,)).fetchone()
            if row is None:
                return None
            lines = conn.execute("SELECT * FROM protocol_lines WHERE protocol_id = ? ORDER BY seq", (protocol_id,)).fetchall()
            calls = conn.execute("SELECT * FROM protocol_tool_calls WHERE protocol_id = ? ORDER BY call", (protocol_id,)).fetchall()
            outputs = conn.execute("SELECT ref, kind, text FROM protocol_outputs WHERE protocol_id = ?", (protocol_id,)).fetchall()
        return {**dict(row), "plan": json.loads(row["plan"]) if row["plan"] else None,
                "lines": [{k: v for k, v in self._line(line).items() if k != "seq"} for line in lines],
                "tool_calls": [{**{k: call[k] for k in call.keys() if k != "protocol_id"}, "ok": bool(call["ok"])} for call in calls],
                "outputs": {o["ref"]: {"kind": o["kind"], "text": o["text"]} for o in outputs}}

    def protocol_tool_stats(self) -> list:
        """per tool over the stored protocols: calls, failed, average and longest duration (ms), the last error. most failures first"""
        with self.get_connection() as conn:
            rows = conn.execute("""SELECT tool, COUNT(*) AS calls, SUM(NOT ok) AS failed, CAST(AVG(duration_ms) AS INTEGER) AS avg_ms,
                                          MAX(duration_ms) AS max_ms,
                                          (SELECT error FROM protocol_tool_calls e WHERE e.tool = c.tool AND NOT e.ok
                                           ORDER BY e.protocol_id DESC, e.call DESC LIMIT 1) AS last_error
                                   FROM protocol_tool_calls c GROUP BY tool ORDER BY failed DESC, calls DESC, tool""").fetchall()
        return [dict(row) for row in rows]

    def complete_generated_image(self, row_id: int, file_name: str) -> bool:
        return self._set_generated_image(row_id, "done", file_name)

    def fail_generated_image(self, row_id: int) -> bool:
        return self._set_generated_image(row_id, "failed", None)

    def _set_generated_image(self, row_id: int, status: str, file_name: str | None) -> bool:
        with self.get_connection() as conn:
            try:
                conn.execute("UPDATE generated_images SET status = ?, file_name = ? WHERE id = ?", (status, file_name, row_id))
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                # the same image (same prompt, settings and seed) is in this user's history already: this row is not needed
                conn.execute("DELETE FROM generated_images WHERE id = ?", (row_id,))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed setting generated image {row_id} to {status}: {e}")
        return False

    def get_generated_images(self, user_id: int, limit: int = 50) -> list[dict]:
        """the latest rows (pending, done and failed) of this user only, oldest first"""
        with self.get_connection() as conn:
            try:
                # the negative prompt of a done image is in its stored generation (images), none while it is pending
                rows = conn.execute("""
                    SELECT g.id, g.prompt, g.request_id, g.file_name, g.status, g.created_at,
                           json_extract(i.generation, '$.negative_prompt') AS negative_prompt,
                           json_extract(i.generation, '$.width') AS width, json_extract(i.generation, '$.height') AS height,
                           json_extract(i.generation, '$.seed') AS seed FROM (
                        SELECT id, prompt, request_id, file_name, status, created_at FROM generated_images
                        WHERE user_id = ? ORDER BY id DESC LIMIT ?
                    ) g LEFT JOIN images i ON i.file_key = g.file_name ORDER BY g.id
                """, (user_id, limit)).fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logger.error(f"failed reading generated images of user {user_id}: {e}")
        return []

    def get_user_images(self, user_id: int, limit: int = 60, offset: int = 0) -> list[dict]:
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    WITH all_images AS (
                        SELECT ci.file_key AS file_key, ci.contact_id AS contact_id, NULL AS conversation_id, ci.created_at AS created_at
                        FROM contact_images ci JOIN contacts c ON c.id = ci.contact_id
                        WHERE c.user_id = ?
                        UNION ALL
                        SELECT a.file_name, cv.contact_id, cv.id, m.timestamp
                        FROM attachments a
                        JOIN messages m ON m.id = a.message_id
                        JOIN conversations cv ON cv.id = m.conversation_id
                        WHERE cv.user_id = ? AND a.file_url = 'images/' || a.file_name
                        UNION ALL
                        SELECT file_name, NULL, NULL, created_at FROM generated_images
                        WHERE user_id = ? AND status = 'done' AND file_name IS NOT NULL
                        UNION ALL
                        SELECT profile_image_key, NULL, NULL, NULL FROM user_settings
                        WHERE user_id = ? AND profile_image_key IS NOT NULL AND profile_image_key != ''
                    ), grouped AS (
                        SELECT file_key, MAX(contact_id) AS contact_id, MAX(conversation_id) AS conversation_id, MIN(created_at) AS created_at
                        FROM all_images WHERE file_key IS NOT NULL AND file_key != ''
                        GROUP BY file_key
                    )
                    SELECT g.file_key, g.contact_id, ct.name AS contact_name, g.conversation_id, g.created_at,
                           EXISTS (SELECT 1 FROM images i WHERE i.file_key = g.file_key) AS has_generation
                    FROM grouped g LEFT JOIN contacts ct ON ct.id = g.contact_id
                    ORDER BY g.created_at DESC, g.file_key DESC
                    LIMIT ? OFFSET ?
                """, (user_id, user_id, user_id, user_id, limit, offset)).fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logger.error(f"failed reading images of user {user_id}: {e}")
        return []

    def add_contact_image(self, contact_id: int, file_name: str, image_type: str) -> int:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    INSERT INTO contact_images (contact_id, type, file_key)
                    VALUES (?, ?, ?)
                """, (contact_id, image_type, file_name))

                conn.commit()
                return cursor.lastrowid

            except Exception as e:
                logger.error(f"Failed adding image for contact {contact_id}: {e}")
        
        return -1

    def get_contact_images(self, contact_id: int, image_type: str = None) -> list[dict]:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                if image_type:
                    cursor.execute("""
                        SELECT id, file_key, type, created_at
                        FROM contact_images
                        WHERE contact_id = ? AND type = ?
                        ORDER BY created_at ASC
                    """, (contact_id, image_type))
                else:
                    cursor.execute("""
                        SELECT id, file_key, type, created_at
                        FROM contact_images
                        WHERE contact_id = ?
                        ORDER BY created_at ASC
                    """, (contact_id,))

                rows = cursor.fetchall()

                images = [
                    {"id": row[0], "file_key": row[1], "type": row[2], "created_at": row[3]}
                    for row in rows
                ]

                return images

            except Exception as e:
                logger.error(f"Failed fetching images for contact {contact_id}: {e}")

        return []

    def get_current_profile_image_key(self, contact_id: int, image_dir: str = "/hub/images") -> str:
        """file key of the contact's current profile image: the newest 'profile' row whose file exists.
        rows are added before their image is generated, so a profile still rendering is skipped and the
        previous one is used. "" if the contact has no finished profile image"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    SELECT file_key FROM contact_images
                    WHERE contact_id = ? AND type = 'profile'
                    ORDER BY created_at DESC, id DESC
                """, (contact_id,)).fetchall()
            except Exception as e:
                logger.error(f"Failed fetching profile image of contact {contact_id}: {e}")
                return ""

        for (file_key,) in rows:
            if file_key and "/" not in file_key and (Path(image_dir) / file_key).is_file():
                return file_key
        return ""

    def remove_contact_image(self, image_id: int) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    DELETE FROM contact_images
                    WHERE id = ?
                """, (image_id,))

                conn.commit()
                return cursor.rowcount > 0

            except Exception as e:
                logger.error(f"Failed removing image {image_id}: {e}")
        
        return False

    def update_contact(self, user_id: int, contact_id: int, contact: Contact):
        """the identity fields it gives and its whole profile (#232 Contact: only known fields). a user without NSFW
        access stores no NSFW contact (Contact.allow_nsfw)"""
        contact.allow_nsfw(self.user_nsfw_allowed(user_id))
        columns = contact.columns()
        with self.get_connection() as conn:
            # the companion flag is only set by PUT /contacts/{id}/companion: a saved or imported profile keeps the stored one
            value = json.dumps(contact.profile_json())
            updates = [f"{key} = ?" for key in columns]
            updates.append("profile = CASE WHEN json_extract(profile, '$.companion') = 1 "
                           "THEN json_set(?, '$.companion', json('true')) ELSE json_remove(?, '$.companion') END")
            values = [*columns.values(), value, value, contact_id, user_id]

            set_clause = ", ".join(updates)

            query = f"""
                UPDATE contacts
                SET {set_clause}
                WHERE id = ? AND user_id = ?
            """

            try:
                cursor = conn.cursor()
                cursor.execute(query, values)
                conn.commit()

                return cursor.rowcount > 0

            except sqlite3.IntegrityError as e:
                logger.error(f"Integrity error: {e}")
                return False

            except Exception as e:
                logger.error(f"updating contact: {e}")
                return False                

    @staticmethod
    def _profile_for_user(nsfw_allowed: bool, profile: dict) -> dict:
        """the profile as its owner may have it: without NSFW access the contact is SFW, whatever is stored (the client
        sets it, and an account's access can change later). every prompt (chat, agent jobs, companion, images) reads
        contacts through get_contact_by_id, so this is the one place the user's access and the contact's sfw meet"""
        return profile if nsfw_allowed else {**profile, "sfw": "SFW"}

    def get_contact_by_id(self, contact_id: int):
        """
        Retrieve contact by contact_id and return as JSON-like dictionary.
        """

        with self.get_connection() as conn:
            try:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT *
                    FROM contacts
                    WHERE id = ?
                """, (contact_id,))

                row = cursor.fetchone()

                if not row:
                    return None

                contact = dict(row)

                return {
                    "identity": {
                        "name": contact["name"],
                        "gender": contact["gender"],
                        "role": contact["role"],
                        "personality": contact["personality"]
                    },
                    "profile": self._profile_for_user(self.user_nsfw_allowed(contact["user_id"]), json.loads(contact["profile"] or "{}"))
                }

            except Exception as e:
                logger.error(f"retrieving contact: {e}")
                return None                
            
    def get_contacts(self, user_id: int):
        with self.get_connection() as conn:
            try:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT *
                    FROM contacts
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                """, (user_id,))

                rows = cursor.fetchall()

                contacts = []
                nsfw_allowed = self.user_nsfw_allowed(user_id)

                for row in rows:
                    contact = dict(row)

                    # Deserialize JSON fields
                    if contact.get("profile"):
                        profile = json.loads(contact["profile"])
                        contact.pop("profile")
                        contact["profile"] = self._profile_for_user(nsfw_allowed, profile)
                    else:
                        continue

                    contacts.append(contact)

                return contacts

            except Exception as e:
                logger.error(f"retrieving contacts: {e}")
                return []        

    def get_conversations(self, user_id: int, contact_id: int):
        with self.get_connection() as conn:
            try:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT id, user_id, contact_id, title, context, created_at
                    FROM conversations
                    WHERE user_id = ?
                    AND contact_id = ?
                    ORDER BY created_at DESC
                """, (user_id, contact_id))

                rows = cursor.fetchall()

                conversations = []

                for row in rows:
                    conversation = dict(row)

                    if conversation["context"] != "":
                        try:
                            context = json.loads(conversation["context"])
                        except Exception as e:
                            logger.error(f"failed to load json: {e}")

                        conversation.pop("context")
                        conversation["context"] = context

                    conversations.append(conversation)

                return conversations
            
            except Exception as e:
                logger.error(f"retrieving conversations: {e}")
                
        return []             
            
    def get_conversation(self, conversation_id: int):
        with self.get_connection() as conn:
            try:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()

                # summary: the nightly maintenance summary (ConversationSummaryTask), None if there is none yet
                cursor.execute("""
                    SELECT c.id, c.user_id, c.contact_id, c.title, c.context, c.created_at, s.summary
                    FROM conversations c LEFT JOIN conversation_summaries s ON s.conversation_id = c.id
                    WHERE c.id = ?
                """, (conversation_id,))

                row = cursor.fetchone()

                if not row:
                    logger.error(f"can't find conversation with id {conversation_id}")
                    return None                

                # Convert row → dict
                conversation = dict(row)

                if conversation["context"] != "":
                    context = json.loads(conversation["context"])
                    conversation.pop("context")
                    conversation["context"] = context

                return conversation

            except Exception as e:
                logger.error(f"retrieving conversation: {e}")

        return None
    
    def update_conversation(self, conversation_id: int, title: str, context: str) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    UPDATE conversations
                    SET title = ?, context = ?
                    WHERE id = ?
                """, (title, context, conversation_id))

                conn.commit()

                return cursor.rowcount > 0  # True if a row was updated

            except Exception as e:
                logger.error(f"updating conversation: {e}")

        return False    

    def create_conversation(self, user_id: int, contact_id: int) -> int:
        with self.get_connection() as conn:
            try:
                profile_picture_context = ""
                cursor = conn.cursor()

                cursor.execute("""
                    INSERT INTO conversations (user_id, contact_id, context)
                    VALUES (?, ?, ?)
                """, (user_id, contact_id, profile_picture_context))

                conn.commit()
                return cursor.lastrowid
            
            except Exception as e:
                logger.error(f"failed creating conversation: {e}")
                
        return -1
    
    def delete_conversation(self, conversation_id: int) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    DELETE FROM conversations
                    WHERE id = ?
                """, (conversation_id,))

                conn.commit()

                return cursor.rowcount > 0  # True if something was deleted
            
            except Exception as e:
                logger.error(f"failed deleting conversation: {e}")

        return False

    def conversation_last_activity(self, conversation_id: int) -> str | None:
        """the time of the conversation's latest message (db format, UTC), its creation without messages, None if it is gone"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT COALESCE(MAX(m.timestamp), c.created_at)
                    FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
                    WHERE c.id = ?
                    GROUP BY c.id
                """, (conversation_id,))
                row = cursor.fetchone()
                return row[0] if row else None
            except Exception as e:
                logger.error(f"failed reading the last activity of conversation {conversation_id}: {e}")
                return ""   # not None: a failed read must not remove its files

    def contact_last_activity(self, contact_id: int) -> str | None:
        """the time of the latest message in any conversation of the contact (db format, UTC), the latest conversation's
        creation without messages, "" without conversations, None if the contact is gone"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("""
                    SELECT ct.id, MAX(COALESCE(m.timestamp, c.created_at))
                    FROM contacts ct
                    LEFT JOIN conversations c ON c.contact_id = ct.id
                    LEFT JOIN messages m ON m.conversation_id = c.id
                    WHERE ct.id = ?
                    GROUP BY ct.id
                """, (contact_id,)).fetchone()
                return (row[1] or "") if row else None
            except Exception as e:
                logger.error(f"failed reading the last activity of contact {contact_id}: {e}")
                return ""   # not None: a failed read must not remove its files

    def get_conversation_image_keys(self, conversation_id: int) -> list[str]:
        """file keys of the hub images attached to messages of this conversation (images/<file_key>)"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    SELECT DISTINCT a.file_name
                    FROM attachments a
                    JOIN messages m ON m.id = a.message_id
                    WHERE m.conversation_id = ? AND a.file_url = 'images/' || a.file_name
                """, (conversation_id,)).fetchall()
                return [row[0] for row in rows if row[0]]
            except Exception as e:
                logger.error(f"failed fetching images of conversation {conversation_id}: {e}")
        return []

    def get_contact_image_keys(self, contact_id: int) -> list[str]:
        """file keys of all hub images of this contact: its contact_images (profile, conversation_images)
        and the images attached to messages in any of its conversations"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    SELECT file_key FROM contact_images WHERE contact_id = ?
                    UNION
                    SELECT a.file_name
                    FROM attachments a
                    JOIN messages m ON m.id = a.message_id
                    JOIN conversations c ON c.id = m.conversation_id
                    WHERE c.contact_id = ? AND a.file_url = 'images/' || a.file_name
                """, (contact_id, contact_id)).fetchall()
                return [row[0] for row in rows if row[0]]
            except Exception as e:
                logger.error(f"failed fetching images of contact {contact_id}: {e}")
        return []

    def release_images(self, file_keys: list[str], drop_conversation_images: bool = True) -> list[str]:
        """forgets every image in file_keys no message attachment refers to anymore: drops its conversation_images rows,
        and its stored generation if it is no profile image either. returns the file keys whose files can be deleted.
        after delete_contact the contact's own contact_images rows are already gone (cascade), pass
        drop_conversation_images=False so the rows of other contacts are kept and keep their images"""
        unused = []
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                for file_key in set(file_keys):
                    # still attached in another conversation, keep everything
                    if cursor.execute("SELECT 1 FROM attachments WHERE file_name = ? AND file_url = 'images/' || file_name LIMIT 1", (file_key,)).fetchone():
                        continue

                    # conversation_images rows are created by the conversation tools (take_photo, generate_image)
                    if drop_conversation_images:
                        cursor.execute("DELETE FROM contact_images WHERE file_key = ? AND type = 'conversation_images'", (file_key,))

                    # a contact or user profile image keeps its file and generation
                    if cursor.execute("SELECT 1 FROM contact_images WHERE file_key = ? LIMIT 1", (file_key,)).fetchone():
                        continue
                    if cursor.execute("SELECT 1 FROM user_settings WHERE profile_image_key = ? LIMIT 1", (file_key,)).fetchone():
                        continue

                    # #273 a camera event's snapshot or clip frame (a companion sent it with a message) stays with the event
                    if self._camera_image_used(conn, file_key):
                        continue

                    # an image tool image picked as a contact image stays in the image tool's list
                    if cursor.execute("SELECT 1 FROM generated_images WHERE file_name = ? LIMIT 1", (file_key,)).fetchone():
                        continue

                    cursor.execute("DELETE FROM images WHERE file_key = ?", (file_key,))
                    unused.append(file_key)
                conn.commit()
            except Exception as e:
                logger.error(f"failed releasing images: {e}")
                return []
        return unused

    def owns_contact(self, user_id: int, contact_id: int) -> bool:
        """False for foreign and unknown contacts alike"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT 1 FROM contacts WHERE id = ? AND user_id = ?", (contact_id, user_id)).fetchone()
                return row is not None
            except Exception as e:
                logger.error(f"failed checking contact owner: {e}")
        return False

    def owns_conversation(self, user_id: int, conversation_id: int) -> bool:
        """False for foreign and unknown conversations alike"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT 1 FROM conversations WHERE id = ? AND user_id = ?", (conversation_id, user_id)).fetchone()
                return row is not None
            except Exception as e:
                logger.error(f"failed checking conversation owner: {e}")
        return False

    def owns_message(self, user_id: int, message_id: int) -> bool:
        """False for foreign and unknown messages alike, a message belongs to the owner of its conversation"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT 1 FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE m.id = ? AND c.user_id = ?", (message_id, user_id)).fetchone()
                return row is not None
            except Exception as e:
                logger.error(f"failed checking message owner: {e}")
        return False

    def user_has_image(self, user_id: int, file_key: str) -> bool:
        """True if the image is in the user's gallery (get_user_images): a contact image, a chat attachment,
        an image tool image or the user's current profile image"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("""
                    SELECT 1 FROM contact_images ci JOIN contacts c ON c.id = ci.contact_id WHERE ci.file_key = ? AND c.user_id = ?
                    UNION ALL
                    SELECT 1 FROM attachments a JOIN messages m ON m.id = a.message_id JOIN conversations cv ON cv.id = m.conversation_id
                    WHERE a.file_name = ? AND cv.user_id = ? AND a.file_url = 'images/' || a.file_name
                    UNION ALL
                    SELECT 1 FROM generated_images WHERE file_name = ? AND user_id = ? AND status = 'done'
                    UNION ALL
                    SELECT 1 FROM user_settings WHERE profile_image_key = ? AND user_id = ?
                    LIMIT 1
                """, (file_key, user_id, file_key, user_id, file_key, user_id, file_key, user_id)).fetchone()
                return row is not None
            except Exception as e:
                logger.error(f"failed checking image of user: {e}")
        return False

    def owns_image(self, user_id: int, file_key: str) -> bool:
        """False for foreign and unknown images alike: the image belongs to this user as a contact image or their profile image"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("""
                    SELECT 1 FROM contact_images ci JOIN contacts c ON c.id = ci.contact_id WHERE ci.file_key = ? AND c.user_id = ?
                    UNION ALL
                    SELECT 1 FROM user_settings WHERE profile_image_key = ? AND user_id = ?
                    LIMIT 1
                """, (file_key, user_id, file_key, user_id)).fetchone()
                return row is not None
            except Exception as e:
                logger.error(f"failed checking image owner: {e}")
        return False

    def delete_contact(self, contact_id: int) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    DELETE FROM contacts
                    WHERE id = ?
                """, (contact_id,))

                conn.commit()

                return cursor.rowcount > 0  # True if something was deleted
            
            except Exception as e:
                logger.error(f"failed deleting contact: {e}")

        return False

    def add_contact_memory(self, user_id: int, contact_id: int, text: str) -> int | None:
        """stores one memory of a contact, returns its id. None if the contact is not the user's:
        the ownership check is part of the insert, a foreign contact_id inserts nothing"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("""
                    INSERT INTO contact_memories (user_id, contact_id, text)
                    SELECT user_id, id, ? FROM contacts WHERE id = ? AND user_id = ?
                """, (text, contact_id, user_id))
                conn.commit()
                return cursor.lastrowid if cursor.rowcount else None
            except Exception as e:
                logger.error(f"failed adding contact memory: {e}")
        return None

    def set_memory_embedding(self, user_id: int, memory_id: int, embedding: list[float]) -> bool:
        """stores or replaces the vector of one of the user's memories in the index.
        False for foreign and unknown memories, a wrong dimension or without sqlite-vec"""
        if len(embedding) != MEMORY_EMBEDDING_DIM:
            logger.error(f"memory embedding not stored (dimension {len(embedding)} of {MEMORY_EMBEDDING_DIM})")
            return False
        with self.get_connection() as conn:
            try:
                # vec0 has no upsert: delete the old vector, insert the new one in the same transaction
                conn.execute("DELETE FROM contact_memory_vectors WHERE memory_id = ? AND user_id = ?", (memory_id, user_id))
                cursor = conn.execute("""
                    INSERT INTO contact_memory_vectors (memory_id, contact_id, user_id, embedding)
                    SELECT m.id, m.contact_id, m.user_id, ? FROM contact_memories m
                    JOIN contacts c ON c.id = m.contact_id
                    WHERE m.id = ? AND m.user_id = ? AND c.user_id = ?
                """, (sqlite_vec.serialize_float32(embedding), memory_id, user_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed storing memory embedding: {e}")
        return False

    def nearest_contact_memories(self, user_id: int, contact_id: int, embedding: list[float], k: int = 5) -> list[dict]:
        """the k memories of this contact closest to embedding, closest first (cosine distance).
        only searches the contact's partition, empty for foreign and unknown contacts alike"""
        if len(embedding) != MEMORY_EMBEDDING_DIM:
            return []
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    WITH knn AS (
                        SELECT memory_id, distance FROM contact_memory_vectors
                        WHERE embedding MATCH ? AND k = ? AND contact_id = ? AND user_id = ?
                    )
                    SELECT m.id, m.text, m.created_at, knn.distance FROM knn
                    JOIN contact_memories m ON m.id = knn.memory_id
                    JOIN contacts c ON c.id = m.contact_id
                    WHERE m.user_id = ? AND c.user_id = ?
                    ORDER BY knn.distance
                """, (sqlite_vec.serialize_float32(embedding), int(k), contact_id, user_id, user_id, user_id)).fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logger.error(f"failed searching memory embeddings: {e}")
        return []

    def get_contact_memories(self, user_id: int, contact_id: int) -> list[dict]:
        """all memories of this contact, newest first, without vectors. empty for foreign and unknown contacts alike"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    SELECT m.id, m.text, m.created_at FROM contact_memories m
                    JOIN contacts c ON c.id = m.contact_id
                    WHERE m.contact_id = ? AND m.user_id = ? AND c.user_id = ?
                    ORDER BY m.created_at DESC, m.id DESC
                """, (contact_id, user_id, user_id)).fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logger.error(f"failed reading contact memories: {e}")
        return []

    def delete_contact_memory(self, user_id: int, contact_id: int, memory_id: int) -> bool:
        """deletes one memory of the user's contact, the trigger removes its vector. False for foreign and unknown memories"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("""
                    DELETE FROM contact_memories
                    WHERE id = ? AND contact_id = ? AND user_id = ?
                    AND contact_id IN (SELECT id FROM contacts WHERE user_id = ?)
                """, (memory_id, contact_id, user_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed deleting contact memory: {e}")
        return False

    ########### transcribe app (#198)

    # a segment sent again after a reconnect (the app replays the audio the hub had not answered yet) overlaps the stored one
    SEGMENT_OVERLAP = 0.25

    def create_transcript(self, user_id: int, language: str = "") -> int:
        """a recording was started. returns its id, 0 if it could not be saved"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("INSERT INTO transcripts (user_id, language) VALUES (?, ?)", (user_id, language))
                conn.commit()
                return cursor.lastrowid
            except Exception as e:
                logger.error(f"failed creating a transcript: {e}")
        return 0

    def owns_transcript(self, user_id: int, transcript_id: int) -> bool:
        """False for foreign and unknown transcripts alike"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT 1 FROM transcripts WHERE id = ? AND user_id = ?", (transcript_id, user_id)).fetchone()
                return row is not None
            except Exception as e:
                logger.error(f"failed checking transcript owner: {e}")
        return False

    def get_transcripts(self, user_id: int, limit: int = 100) -> list[dict]:
        """the user's transcripts, newest first, without their text: id, language, duration, created_at, title,
        segments and bookmarks (counts) and preview (the start of the first segment)"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""
                    SELECT t.id, t.language, t.duration, t.created_at, t.title,
                        (SELECT COUNT(*) FROM transcript_segments s WHERE s.transcript_id = t.id) AS segments,
                        (SELECT COUNT(*) FROM transcript_bookmarks b WHERE b.transcript_id = t.id) AS bookmarks,
                        COALESCE((SELECT substr(s.text, 1, 100) FROM transcript_segments s WHERE s.transcript_id = t.id
                                  ORDER BY s.start_time LIMIT 1), '') AS preview
                    FROM transcripts t WHERE t.user_id = ? ORDER BY t.id DESC LIMIT ?
                """, (user_id, limit)).fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logger.error(f"failed reading transcripts of user {user_id}: {e}")
        return []

    def get_transcript(self, transcript_id: int) -> dict | None:
        """one transcript with its segments [{id, start, end, text, edited, kind}] and bookmarks [{id, at, label}], both in time order"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT id, language, duration, created_at, title FROM transcripts WHERE id = ?", (transcript_id,)).fetchone()
                if row is None:
                    return None
                segments = conn.execute("""SELECT id, start_time AS start, end_time AS end, text, edited, kind FROM transcript_segments
                                           WHERE transcript_id = ? ORDER BY start_time, id""", (transcript_id,)).fetchall()
                bookmarks = conn.execute("""SELECT id, at_time AS at, label FROM transcript_bookmarks
                                            WHERE transcript_id = ? ORDER BY at_time, id""", (transcript_id,)).fetchall()
                return {**dict(row), "segments": [dict(s) for s in segments], "bookmarks": [dict(b) for b in bookmarks]}
            except Exception as e:
                logger.error(f"failed reading transcript {transcript_id}: {e}")
        return None

    def add_transcript_segment(self, transcript_id: int, start: float, end: float, text: str) -> int:
        """the text of one utterance, start / end in seconds of the recording. returns the row id,
        0 if it overlaps a stored segment by more than SEGMENT_OVERLAP (the same audio again) or could not be saved"""
        with self.get_connection() as conn:
            try:
                if conn.execute("""SELECT 1 FROM transcript_segments WHERE transcript_id = ?
                                   AND end_time > ? + ? AND start_time < ? - ? LIMIT 1""",
                                (transcript_id, start, self.SEGMENT_OVERLAP, end, self.SEGMENT_OVERLAP)).fetchone():
                    return 0
                cursor = conn.execute("INSERT INTO transcript_segments (transcript_id, start_time, end_time, text) VALUES (?, ?, ?, ?)",
                                      (transcript_id, start, end, text))
                conn.commit()
                return cursor.lastrowid
            except Exception as e:
                logger.error(f"failed adding a segment to transcript {transcript_id}: {e}")
        return 0

    def add_transcript_heading(self, transcript_id: int, at: float, text: str) -> int:
        """a heading the user added at second at (between two segments, no overlap check), returns its id or 0"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("""INSERT INTO transcript_segments (transcript_id, start_time, end_time, text, kind)
                                         VALUES (?, ?, ?, ?, 'heading')""", (transcript_id, at, at, text))
                conn.commit()
                return cursor.lastrowid
            except Exception as e:
                logger.error(f"failed adding a heading to transcript {transcript_id}: {e}")
        return 0

    def split_transcript_segment(self, transcript_id: int, segment_id: int, parts: list[dict]) -> list[int]:
        """the segment becomes parts [{start, end, text, kind}] in one go (a marked text made a heading): the first
        keeps its row, the others are new rows. each part's text is its text from now on (edited cleared), its times
        inside the segment's. returns the ids in order, [] if the segment is not there, a time is outside or it failed"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT start_time, end_time FROM transcript_segments WHERE id = ? AND transcript_id = ?",
                                   (segment_id, transcript_id)).fetchone()
                if row is None or not parts:
                    return []
                low, high = min(row[0], row[1]) - 1e-6, max(row[0], row[1]) + 1e-6
                if any(not (low <= p["start"] <= high and low <= p["end"] <= high) for p in parts):
                    return []
                first, rest = parts[0], parts[1:]
                conn.execute("""UPDATE transcript_segments SET start_time = ?, end_time = ?, text = ?, edited = NULL, kind = ?
                                WHERE id = ?""", (first["start"], first["end"], first["text"], first["kind"], segment_id))
                ids = [segment_id]
                for p in rest:
                    cursor = conn.execute("""INSERT INTO transcript_segments (transcript_id, start_time, end_time, text, kind)
                                             VALUES (?, ?, ?, ?, ?)""", (transcript_id, p["start"], p["end"], p["text"], p["kind"]))
                    ids.append(cursor.lastrowid)
                conn.commit()
                return ids
            except Exception as e:
                conn.rollback()
                logger.error(f"failed splitting segment {segment_id}: {e}")
        return []

    def edit_transcript_segment(self, transcript_id: int, segment_id: int, text: str | None) -> bool:
        """the user's text for a segment (None: back to the recognised one), the recognised text stays"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("UPDATE transcript_segments SET edited = ? WHERE id = ? AND transcript_id = ?",
                                      (text, segment_id, transcript_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed editing segment {segment_id}: {e}")
        return False

    def set_transcript_duration(self, transcript_id: int, duration: float) -> bool:
        """the seconds recorded so far, a shorter value (a replay after a reconnect) keeps the longer one"""
        with self.get_connection() as conn:
            try:
                conn.execute("UPDATE transcripts SET duration = MAX(duration, ?) WHERE id = ?", (duration, transcript_id))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed setting the duration of transcript {transcript_id}: {e}")
        return False

    def add_transcript_bookmark(self, transcript_id: int, at: float, label: str = "") -> int:
        """a bookmark at second at of the recording, returns its id (0 if it could not be saved)"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("INSERT INTO transcript_bookmarks (transcript_id, at_time, label) VALUES (?, ?, ?)",
                                      (transcript_id, at, label))
                conn.commit()
                return cursor.lastrowid
            except Exception as e:
                logger.error(f"failed adding a bookmark to transcript {transcript_id}: {e}")
        return 0

    def rename_transcript_bookmark(self, transcript_id: int, bookmark_id: int, label: str) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("UPDATE transcript_bookmarks SET label = ? WHERE id = ? AND transcript_id = ?",
                                      (label, bookmark_id, transcript_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed renaming bookmark {bookmark_id}: {e}")
        return False

    def delete_transcript_bookmark(self, transcript_id: int, bookmark_id: int) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("DELETE FROM transcript_bookmarks WHERE id = ? AND transcript_id = ?", (bookmark_id, transcript_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed deleting bookmark {bookmark_id}: {e}")
        return False

    def copy_transcript(self, user_id: int, transcript: dict, title: str, texts: dict[int, str]) -> int:
        """a new transcript of the user, a copy of transcript (get_transcript) named title: the same segments (times,
        kinds, edits) and bookmarks, the segments in texts (id -> text) with that text instead (their edit cleared).
        all or nothing, returns the copy's id or 0"""
        with self.get_connection() as conn:
            try:
                copy_id = conn.execute("INSERT INTO transcripts (user_id, language, duration, title) VALUES (?, ?, ?, ?)",
                                       (user_id, transcript.get("language", ""), transcript.get("duration", 0.0), title)).lastrowid
                for s in transcript.get("segments", []):
                    text, edited = (texts[s["id"]], None) if s["id"] in texts else (s["text"], s.get("edited"))
                    conn.execute("""INSERT INTO transcript_segments (transcript_id, start_time, end_time, text, edited, kind)
                                    VALUES (?, ?, ?, ?, ?, ?)""", (copy_id, s["start"], s["end"], text, edited, s.get("kind") or ""))
                for b in transcript.get("bookmarks", []):
                    conn.execute("INSERT INTO transcript_bookmarks (transcript_id, at_time, label) VALUES (?, ?, ?)",
                                 (copy_id, b["at"], b.get("label", "")))
                conn.commit()
                return copy_id
            except Exception as e:
                conn.rollback()
                logger.error(f"failed copying transcript {transcript.get('id')}: {e}")
        return 0

    def delete_empty_transcripts(self, user_id: int, min_age_seconds: int, keep=()) -> int:
        """deletes the user's transcripts without text, bookmarks and title (a recording that got nothing) made more than
        min_age_seconds ago, except the ids in keep (being recorded). returns how many"""
        keep = [int(transcript_id) for transcript_id in keep]
        with self.get_connection() as conn:
            try:
                cursor = conn.execute(f"""
                    DELETE FROM transcripts WHERE user_id = ? AND title = ''
                        AND created_at < datetime('now', ?)
                        AND NOT EXISTS (SELECT 1 FROM transcript_segments s WHERE s.transcript_id = transcripts.id)
                        AND NOT EXISTS (SELECT 1 FROM transcript_bookmarks b WHERE b.transcript_id = transcripts.id)
                        AND id NOT IN ({",".join("?" * len(keep))})
                """, (user_id, f"-{int(min_age_seconds)} seconds", *keep))
                conn.commit()
                if cursor.rowcount:
                    logger.info(f"deleted {cursor.rowcount} empty transcripts of user {user_id}")
                return cursor.rowcount
            except Exception as e:
                logger.error(f"failed deleting the empty transcripts of user {user_id}: {e}")
        return 0

    def delete_transcript(self, user_id: int, transcript_id: int) -> bool:
        """the transcript with its segments and bookmarks. False for foreign and unknown transcripts"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("DELETE FROM transcripts WHERE id = ? AND user_id = ?", (transcript_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed deleting transcript {transcript_id}: {e}")
        return False

    ########### conversation summaries (#147, app/maintenance)

    # conversations with messages, their last message time and whether they have a summary / a vector
    _SUMMARY_STATE = """
        SELECT c.id, c.user_id, c.contact_id, s.summary, s.updated_at,
            (SELECT MAX(m.timestamp) FROM messages m WHERE m.conversation_id = c.id) AS last_message,
            EXISTS (SELECT 1 FROM conversation_summary_vectors v WHERE v.conversation_id = c.id) AS has_vector
        FROM conversations c LEFT JOIN conversation_summaries s ON s.conversation_id = c.id
    """

    CAMERA_FIELDS = ("uid", "host", "name", "vendor", "model", "onvif_url", "rtsp_port")
    # #273 what a camera's feed interruption (event kind feed_interrupted) does, per camera: column -> (sql type, default).
    # enabled: whether it is looked for at all, grace_seconds: from when on it is a camera_down event,
    # black_threshold: how dark is black (the node's FeedCheck, 0: the stream only).
    # #273 what the camera detection does on it: log_mode, what its events keep at most (images, text: no pictures,
    # none: nothing, CameraBroker.log_mode), the detectors (on unless switched off) and its sound (on unless switched off,
    # and the categories), ignore_zones: JSON [{name, box: [x0, y0, x1, y1] 0..1, scope: all or a detector,
    # mask_snapshot}] (the node's IgnoreZones). smoke_threshold: smoke is an event from this percentage (its score) on
    CAMERA_DETECTORS = ("motion", "person", "face", "animal", "fire")
    CAMERA_AUDIO_CATEGORIES = ("glass_break", "alarm", "barking", "baby_cry")
    CAMERA_SETTINGS = {"feed_interrupted_enabled": ("INTEGER", 1), "feed_interrupted_grace_seconds": ("INTEGER", 300),
                       "feed_interrupted_black_threshold": ("INTEGER", 8), "log_mode": ("TEXT", "'images'"),
                       **{f"{name}_enabled": ("INTEGER", 1) for name in CAMERA_DETECTORS},
                       "audio_enabled": ("INTEGER", 1),
                       **{f"{name}_enabled": ("INTEGER", 1) for name in CAMERA_AUDIO_CATEGORIES},
                       "smoke_threshold": ("INTEGER", 60),
                       "recording_fps": ("INTEGER", 5),        # #302 frames a second the camera's clips keep (1 to 15)
                       "detection_ms": ("INTEGER", 1000),       # #302 every how many ms people and fire are looked for (200 to 10000)
                       "ignore_zones": ("TEXT", "'[]'")}

    # #287 how urgent an event is: a category for each event kind (the detectors, the sounds, an interrupted feed and a
    # camera down) and what a category triggers. notify: a notification on the apps of the users who may use the
    # surveillance tool. more alarms (email, sound) are added to CAMERA_ALARMS and CameraBroker.ALARMS
    CAMERA_CATEGORIES = ("critical", "important", "normal", "not_important")
    CAMERA_DEFAULT_CATEGORY = "normal"
    CAMERA_ALARMS = ("notify",)
    CAMERA_KIND_CATEGORIES = {"fire": "critical", "alarm": "critical", "glass_break": "important",
                              "camera_down": "important", "baby_cry": "important", "person": "important",
                              "face": "important", "motion": "normal", "feed_interrupted": "normal",
                              "animal": "not_important", "barking": "not_important",
                              "camera_disabled": "not_important", "camera_enabled": "not_important"}
    CAMERA_CATEGORY_ALARMS = {"critical": ["notify"]}

    def save_cameras(self, user_id: int, cameras: list[dict], add_new: bool = True) -> list[int]:
        """#273 what a scan found (Camera.to_dict): a known camera gets what was found now, the label and login stay. a known
        camera is the one with the same uid, else (the scan has its mac) the one with the same mac, else the one at the same
        host (unless both have a mac and they differ: then it is another camera at that address). a new one is the user's
        (its cameras are shared by all who may use them), unless add_new is False (the automatic recheck only relocates
        known cameras). a known camera found at another address moved there (relocate_camera). returns the ids, in order,
        without the ones not added"""
        ids = []
        with self.get_connection() as conn:
            try:
                for camera in cameras:
                    found_by = ",".join(camera.get("found_by") or [])
                    mac = camera.get("mac") or ""
                    row = conn.execute("SELECT * FROM cameras WHERE uid = ? ORDER BY id LIMIT 1", (camera["uid"],)).fetchone()
                    if row is None and mac:
                        row = conn.execute("SELECT * FROM cameras WHERE mac = ? ORDER BY id LIMIT 1", (mac,)).fetchone()
                    if row is None:
                        same_host = conn.execute("SELECT * FROM cameras WHERE host = ? ORDER BY id LIMIT 1", (camera["host"],)).fetchone()
                        if same_host is not None and not (mac and same_host["mac"] and same_host["mac"] != mac):
                            row = same_host
                    if row is None:
                        if not add_new:
                            continue
                        cursor = conn.execute(f"""INSERT INTO cameras (user_id, {', '.join(self.CAMERA_FIELDS)}, found_by, mac)
                                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                              (user_id, *(camera.get(f) or ("" if f != "rtsp_port" else 0) for f in self.CAMERA_FIELDS), found_by, mac))
                        ids.append(cursor.lastrowid)
                        continue
                    if row["host"] != camera["host"]:
                        self._relocate_camera(conn, row, camera["host"])
                    # an address based uid gives way to the camera's own (ONVIF), never the other way round
                    uid = row["uid"] if camera["uid"].startswith("host:") and not row["uid"].startswith("host:") else camera["uid"]
                    if uid.startswith("host:") and uid != f"host:{camera['host']}":
                        uid = f"host:{camera['host']}"      # the address based uid of where it is now
                    conn.execute("""UPDATE cameras SET uid = ?, host = ?, name = COALESCE(NULLIF(?, ''), name),
                                    vendor = COALESCE(NULLIF(?, ''), vendor), model = COALESCE(NULLIF(?, ''), model),
                                    onvif_url = COALESCE(NULLIF(?, ''), onvif_url), rtsp_port = COALESCE(NULLIF(?, 0), rtsp_port),
                                    mac = COALESCE(NULLIF(?, ''), mac),
                                    found_by = ?, last_seen = CURRENT_TIMESTAMP WHERE id = ?""",
                                 (uid, camera["host"], camera.get("name", ""), camera.get("vendor", ""), camera.get("model", ""),
                                  camera.get("onvif_url", ""), int(camera.get("rtsp_port") or 0), mac, found_by, row["id"]))
                    ids.append(row["id"])
                conn.commit()
            except Exception as e:
                logger.error(f"failed saving the cameras of user {user_id}: {e}")
                return []
        return ids

    @staticmethod
    def _relocate_camera(conn, row, host: str) -> None:
        """the camera row moved from its host to host: its ONVIF url and its stream urls that name the old host name the
        new one, so the relay reaches it there. id, label, login, settings, zones and events stay"""
        old = row["host"]
        if row["onvif_url"]:
            conn.execute("UPDATE cameras SET onvif_url = ? WHERE id = ?", (ChatDB._with_host(row["onvif_url"], old, host), row["id"]))
        for stream in conn.execute("SELECT id, url FROM camera_streams WHERE camera_id = ?", (row["id"],)).fetchall():
            conn.execute("UPDATE camera_streams SET url = ? WHERE id = ?", (ChatDB._with_host(stream["url"], old, host), stream["id"]))
        logger.info(f"camera {row['id']} moved from {old} to {host}")

    @staticmethod
    def _with_host(url: str, old: str, new: str) -> str:
        """url with its host old replaced by new (the port, path and query stay), unchanged if it names another host"""
        parts = urlsplit(url)
        if parts.hostname != old:
            return url
        userinfo = parts.netloc[:parts.netloc.rfind("@") + 1] if "@" in parts.netloc else ""
        port = f":{parts.port}" if parts.port else ""
        return urlunsplit((parts.scheme, f"{userinfo}{new}{port}", parts.path, parts.query, parts.fragment))

    @staticmethod
    def _camera(conn, row) -> dict:
        """a camera as the app sees it: no login, only whether it has one, and its streams without their urls"""
        streams = conn.execute("SELECT kind, codec, width, height FROM camera_streams WHERE camera_id = ? ORDER BY kind",
                               (row["id"],)).fetchall()
        return {"id": row["id"], "name": row["label"] or row["name"] or row["host"], "label": row["label"],
                "host": row["host"], "vendor": row["vendor"], "model": row["model"],
                "found_by": [f for f in row["found_by"].split(",") if f], "status": row["status"],
                "enabled": bool(row["enabled"]), "has_login": bool(row["username"]),
                "last_seen": row["last_seen"], "streams": [dict(s) for s in streams],
                "settings": ChatDB.camera_settings(row), "info": ChatDB._camera_info(row)}

    @staticmethod
    def _camera_info(row) -> dict:
        """what the camera told about itself (cameras.info, JSON), {} if nothing was read yet"""
        try:
            info = json.loads(row["info"] or "{}")
        except (ValueError, IndexError):
            return {}
        return info if isinstance(info, dict) else {}

    @classmethod
    def camera_settings(cls, row) -> dict:
        """the camera's settings (CAMERA_SETTINGS) of its row, enabled as a bool, the ignore zones as a list"""
        settings = {column: bool(row[column]) if column.endswith("_enabled") else row[column] for column in cls.CAMERA_SETTINGS}
        try:
            settings["ignore_zones"] = json.loads(settings["ignore_zones"] or "[]")
        except ValueError:
            settings["ignore_zones"] = []
        return settings

    def get_cameras(self) -> list[dict]:
        """#273 the cameras in the order they were found (see _camera: without their login)"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("SELECT * FROM cameras ORDER BY id").fetchall()
                return [self._camera(conn, row) for row in rows]
            except Exception as e:
                logger.error(f"failed reading the cameras: {e}")
        return []

    def get_camera(self, camera_id: int) -> dict | None:
        """#273 one camera (without its login), None for an unknown one"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT * FROM cameras WHERE id = ?", (camera_id,)).fetchone()
                return self._camera(conn, row) if row else None
            except Exception as e:
                logger.error(f"failed reading camera {camera_id}: {e}")
        return None

    def camera_source(self, camera_id: int) -> dict | None:
        """#273 what the node needs to resolve the camera's streams: {"camera": Camera.to_dict, "username", "password"}.
        the login leaves the hub only this way and through relay_cameras, never logged"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT * FROM cameras WHERE id = ?", (camera_id,)).fetchone()
            except Exception as e:
                logger.error(f"failed reading camera {camera_id}: {e}")
                return None
        if row is None:
            return None
        camera = {f: row[f] for f in self.CAMERA_FIELDS}
        camera["found_by"] = [f for f in row["found_by"].split(",") if f]
        return {"camera": camera, "username": row["username"], "password": row["password"]}

    def relay_cameras(self) -> list[dict]:
        """#273 every user's cameras with streams, for the relay: [{id, username, password, streams: {kind: url}, feed:
        {enabled, black_threshold}, settings (camera_settings)}]"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""SELECT c.*, s.kind, s.url FROM cameras c
                                       JOIN camera_streams s ON s.camera_id = c.id
                                       WHERE c.enabled = 1 ORDER BY c.id""").fetchall()
            except Exception as e:
                logger.error(f"failed reading the cameras to relay: {e}")
                return []
        cameras: dict[int, dict] = {}
        for row in rows:
            camera = cameras.setdefault(row["id"], {"id": row["id"], "username": row["username"], "password": row["password"], "streams": {},
                                                    "feed": {"enabled": bool(row["feed_interrupted_enabled"]),
                                                             "black_threshold": row["feed_interrupted_black_threshold"]},
                                                    "settings": self.camera_settings(row)})
            camera["streams"][row["kind"]] = row["url"]
        return list(cameras.values())

    def update_camera(self, camera_id: int, label: str | None = None, username: str | None = None,
                      password: str | None = None, enabled: bool | None = None) -> bool:
        """#273 the label, login and enabled state, None: stays as it is. False for an unknown camera"""
        changes = {key: value for key, value in (("label", label), ("username", username), ("password", password)) if value is not None}
        if enabled is not None:
            changes["enabled"] = int(bool(enabled))
        with self.get_connection() as conn:
            try:
                if not conn.execute("SELECT 1 FROM cameras WHERE id = ?", (camera_id,)).fetchone():
                    return False
                if changes:
                    conn.execute(f"UPDATE cameras SET {', '.join(f'{key} = ?' for key in changes)} WHERE id = ?", (*changes.values(), camera_id))
                    conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed updating camera {camera_id}: {e}")
        return False

    def update_camera_settings(self, camera_id: int, **settings) -> bool:
        """#273 the camera's settings (CAMERA_SETTINGS) that are given, the others stay. False for an unknown camera"""
        changes = {key: int(value) if key.endswith("_enabled") else json.dumps(value) if key == "ignore_zones" else value
                   for key, value in settings.items() if key in self.CAMERA_SETTINGS and value is not None}
        with self.get_connection() as conn:
            try:
                if not conn.execute("SELECT 1 FROM cameras WHERE id = ?", (camera_id,)).fetchone():
                    return False
                if changes:
                    conn.execute(f"UPDATE cameras SET {', '.join(f'{key} = ?' for key in changes)} WHERE id = ?", (*changes.values(), camera_id))
                    conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed updating the settings of camera {camera_id}: {e}")
        return False

    def set_camera_info(self, camera_id: int, info: dict) -> bool:
        """what the camera told about itself (JSON), for its settings. False for an unknown camera"""
        with self.get_connection() as conn:
            try:
                changed = conn.execute("UPDATE cameras SET info = ? WHERE id = ?", (json.dumps(info), camera_id)).rowcount
                conn.commit()
                return changed > 0
            except Exception as e:
                logger.error(f"failed saving the info of camera {camera_id}: {e}")
        return False

    def set_camera_streams(self, camera_id: int, streams: list[dict], status: str) -> bool:
        """#273 the camera's streams (CameraStream.to_dict) instead of the ones before, and how resolving them went"""
        with self.get_connection() as conn:
            try:
                conn.execute("DELETE FROM camera_streams WHERE camera_id = ?", (camera_id,))
                conn.executemany("INSERT INTO camera_streams (camera_id, kind, url, codec, width, height) VALUES (?, ?, ?, ?, ?, ?)",
                                 [(camera_id, s["kind"], s["url"], s.get("codec", ""), int(s.get("width") or 0), int(s.get("height") or 0))
                                  for s in streams])
                conn.execute("UPDATE cameras SET status = ? WHERE id = ?", (status, camera_id))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed saving the streams of camera {camera_id}: {e}")
        return False

    def delete_camera(self, camera_id: int) -> bool:
        """#273 the camera and its streams. False for an unknown camera"""
        with self.get_connection() as conn:
            try:
                deleted = conn.execute("DELETE FROM cameras WHERE id = ?", (camera_id,)).rowcount
                conn.commit()
                return deleted > 0
            except Exception as e:
                logger.error(f"failed deleting camera {camera_id}: {e}")
        return False

    def camera_user(self, camera_id: int) -> int | None:
        """#273 the user who found the camera (its events are theirs in the db), None for an unknown camera"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT user_id FROM cameras WHERE id = ?", (camera_id,)).fetchone()
            return row["user_id"] if row else None

    def save_camera_event(self, camera_id: int, user_id: int, event: dict, label: str, message: str, image_key: str,
                          faces: list[dict]) -> tuple[int, str] | None:
        """#273 an event of the camera detection (the node's CameraEvent.to_dict), new or changed (same uid): its kind, end,
        boxes, label, message and snapshot. faces [{box, score, embedding (float32 bytes), face_id}] replace the ones
        before when there are any. returns (its id, the image key it had before when that is another one, else ""),
        None on an error"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("SELECT id, image_key, kind FROM camera_events WHERE uid = ?", (event["uid"],)).fetchone()
                values = (event["kind"], event.get("ended_at"), label, message, json.dumps(event.get("boxes") or []), image_key)
                person_count = int(event.get("person_count") or 0)
                detected_at = event.get("detected_at")
                detected_at = float(detected_at) if isinstance(detected_at, (int, float)) else None    # #302 None: an older node
                if row is None:
                    event_id = conn.execute("""INSERT INTO camera_events (camera_id, user_id, uid, kind, ended_at, label, message,
                                               boxes_json, image_key, started_at, person_count, detected_at)
                                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                            (camera_id, user_id, event["uid"], *values, float(event["started_at"]), person_count,
                                             detected_at)).lastrowid
                    old_key = ""
                else:
                    event_id, old_key = row["id"], row["image_key"] if image_key and row["image_key"] != image_key else ""
                    values = (self.kept_kind(row["kind"], event["kind"]), *values[1:])
                    if values[0] == "camera_down":      # escalated already: its label stays, the node still calls it feed_interrupted
                        values = (*values[:3], self.camera_down_message(message), *values[4:])
                    conn.execute("""UPDATE camera_events SET kind = ?, ended_at = ?, label = ?, message = ?, boxes_json = ?,
                                    image_key = COALESCE(NULLIF(?, ''), image_key), person_count = MAX(person_count, ?),
                                    detected_at = COALESCE(?, detected_at)
                                    WHERE id = ?""", (*values, person_count, detected_at, event_id))
                if faces:
                    conn.execute("DELETE FROM camera_event_faces WHERE event_id = ?", (event_id,))
                    conn.executemany("""INSERT INTO camera_event_faces (event_id, box_json, score, embedding, face_id)
                                        VALUES (?, ?, ?, ?, ?)""",
                                     [(event_id, json.dumps(f["box"]), float(f.get("score") or 0), f["embedding"], f.get("face_id"))
                                      for f in faces])
                conn.commit()
                return event_id, old_key
            except Exception as e:
                logger.error(f"failed saving an event of camera {camera_id}: {e}")
        return None

    @staticmethod
    def _camera_event(conn, row) -> dict:
        """an event as the apps see it: its faces without their features, with the name of the known ones"""
        faces = conn.execute("""SELECT ef.id, ef.box_json, ef.score, f.name, g.id AS group_id, g.name AS group_name,
                                g.log_mode, g.color, g.importance FROM camera_event_faces ef
                                LEFT JOIN camera_faces f ON f.id = ef.face_id LEFT JOIN camera_face_groups g ON g.id = f.group_id
                                WHERE ef.event_id = ? ORDER BY ef.id""", (row["id"],)).fetchall()
        camera = conn.execute("SELECT * FROM cameras WHERE id = ?", (row["camera_id"],)).fetchone() if row["kind"] in ("feed_interrupted", "camera_down") else None
        return {"id": row["id"], "camera_id": row["camera_id"], "kind": row["kind"], "started_at": row["started_at"],
                "ended_at": row["ended_at"], "label": row["label"], "message": row["message"],
                **({"feed": ChatDB.camera_settings(camera)} if camera else {}),
                "boxes": json.loads(row["boxes_json"] or "[]"), "has_image": bool(row["image_key"]),
                "person_count": row["person_count"], "detected_at": row["detected_at"],
                "audio_at": row["audio_at"] if row["audio_key"] else None,
                "transcript": row["transcript"] if row["audio_key"] else "",             # #301       # #301 None: the clip has no sound
                "frames": conn.execute("SELECT COUNT(*) FROM camera_event_frames WHERE event_id = ?", (row["id"],)).fetchone()[0],
                "faces": [{"id": f["id"], "box": json.loads(f["box_json"]), "score": f["score"], "name": f["name"] or "",
                           "group_id": f["group_id"], "group": f["group_name"] or "", "log_mode": f["log_mode"],
                           "color": f["color"], "importance": f["importance"]} for f in faces]}

    def get_camera_events(self, since: float, until: float, camera_id: int | None = None, limit: int = 2000) -> list[dict]:
        """#273 the events (_camera_event) between since and until (unix seconds, the ones going on then too),
        of one camera or all, oldest first"""
        with self.get_connection() as conn:
            try:
                rows = conn.execute("""SELECT * FROM camera_events WHERE started_at <= ? AND suppressed = 0
                                       AND ((ended_at IS NULL AND kind = 'camera_disabled') OR COALESCE(ended_at, started_at) >= ?)
                                       AND (? IS NULL OR camera_id = ?)
                                       ORDER BY started_at, id LIMIT ?""",
                                    (until, since, camera_id, camera_id, limit)).fetchall()
                return [self._camera_event(conn, row) for row in rows]
            except Exception as e:
                logger.error(f"failed reading the camera events: {e}")
        return []

    def get_camera_event(self, event_id: int) -> dict | None:
        """#273 one event with its image_key, None for an unknown one"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM camera_events WHERE id = ?", (event_id,)).fetchone()
            return {**self._camera_event(conn, row), "image_key": row["image_key"], "audio_key": row["audio_key"], "notified": row["notified"],
                    "alerted": row["alerted"]} if row else None

    def close_open_camera_events(self, camera_id: int, ended_at: float, kinds: tuple[str, ...] | None = None) -> int:
        """ends open events (ended_at IS NULL) of camera_id at ended_at, optionally only of kinds. returns how many"""
        with self.get_connection() as conn:
            if kinds:
                placeholders = ", ".join("?" for _ in kinds)
                cursor = conn.execute(
                    f"UPDATE camera_events SET ended_at = ? WHERE camera_id = ? AND ended_at IS NULL AND suppressed = 0 AND kind IN ({placeholders})",
                    (float(ended_at), camera_id, *kinds),
                )
            else:
                cursor = conn.execute(
                    "UPDATE camera_events SET ended_at = ? WHERE camera_id = ? AND ended_at IS NULL AND suppressed = 0",
                    (float(ended_at), camera_id),
                )
            conn.commit()
            return cursor.rowcount

    def open_feed_events(self) -> list[int]:
        """#273 the ids of the interrupted feeds that go on and are not camera_down yet (CameraBroker.check_feeds)"""
        with self.get_connection() as conn:
            return [row["id"] for row in conn.execute("""SELECT id FROM camera_events WHERE kind = 'feed_interrupted'
                                                         AND ended_at IS NULL AND suppressed = 0""")]

    @staticmethod
    def kept_kind(stored: str, kind: str) -> str:
        """the kind a re-sent event gets: camera_down stays (the hub escalated it, the node only knows feed_interrupted)"""
        return stored if stored == "camera_down" and kind == "feed_interrupted" else kind

    @staticmethod
    def camera_down_message(message: str) -> str:
        """the message of an interrupted feed once it is camera_down: "camera down" instead of 'feed interrupted'"""
        return message.replace("feed interrupted", "camera down", 1) if message.startswith("feed interrupted") else message

    def escalate_camera_event(self, event_id: int) -> bool:
        """#273 an interrupted feed that lasted its camera's grace time is a camera_down event from now on (its kind and
        message). False if it is none or escalated already"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT message FROM camera_events WHERE id = ? AND kind = 'feed_interrupted'", (event_id,)).fetchone()
            if row is None:
                return False
            conn.execute("UPDATE camera_events SET kind = 'camera_down', message = ? WHERE id = ?",
                         (self.camera_down_message(row["message"]), event_id))
            conn.commit()
            return True

    def camera_event_suppressed(self, uid: str) -> bool:
        """#273 the node's event uid was forgotten for its faces' group (reduce_camera_event): its re-sends stay away"""
        with self.get_connection() as conn:
            return conn.execute("SELECT 1 FROM camera_events WHERE uid = ? AND suppressed = 1", (uid,)).fetchone() is not None

    def reduce_camera_event(self, event_id: int, suppress: bool) -> list[str]:
        """#273 the event keeps no pictures (its faces' group logs text only): no snapshot, no clip. suppress (the group
        logs nothing): nothing else either, only the forgotten row with its uid stays. the image keys nothing refers to any more"""
        with self.get_connection() as conn:
            try:
                keys = {row["image_key"] for row in conn.execute(
                    "SELECT image_key FROM camera_events WHERE id = ? AND image_key != '' UNION "
                    "SELECT audio_key FROM camera_events WHERE id = ? AND audio_key != '' UNION "
                    "SELECT image_key FROM camera_event_frames WHERE event_id = ?", (event_id, event_id, event_id))}
                conn.execute("DELETE FROM camera_event_frames WHERE event_id = ?", (event_id,))
                conn.execute("UPDATE camera_events SET image_key = '', audio_key = '', audio_at = NULL, transcript = '' WHERE id = ?",
                             (event_id,))
                if suppress:
                    conn.execute("DELETE FROM camera_event_faces WHERE event_id = ?", (event_id,))
                    conn.execute("""UPDATE camera_events SET suppressed = 1, label = '', message = '', boxes_json = '[]'
                                    WHERE id = ?""", (event_id,))
                conn.commit()
                return sorted(key for key in keys if not self._camera_image_used(conn, key))
            except Exception as e:
                logger.error(f"failed reducing camera event {event_id}: {e}")
        return []

    def delete_camera_event(self, event_id: int) -> list[str] | None:
        """#273 a user deleted the event: its snapshot, clip, faces and what it said go (reduce_camera_event), only the
        forgotten row with its uid stays, so the node's re-sends of it (it keeps its events a while, a restarted hub
        fetches them all again) stay away. the image keys nothing refers to any more, None for an unknown event or one
        deleted already"""
        with self.get_connection() as conn:
            if not conn.execute("SELECT 1 FROM camera_events WHERE id = ? AND suppressed = 0", (event_id,)).fetchone():
                return None
        return self.reduce_camera_event(event_id, True)

    def set_camera_event_notified(self, event_id: int, notified: int) -> None:
        """#273 how far the companions heard of the event (CameraBroker._notify)"""
        with self.get_connection() as conn:
            conn.execute("UPDATE camera_events SET notified = ? WHERE id = ?", (notified, event_id))
            conn.commit()

    def set_camera_event_alerted(self, event_id: int) -> bool:
        """#287 the event's category's alarms go off once: True if they had not yet (CameraBroker._alert)"""
        with self.get_connection() as conn:
            changed = conn.execute("UPDATE camera_events SET alerted = 1 WHERE id = ? AND alerted = 0", (event_id,)).rowcount
            conn.commit()
            return changed > 0

    def get_camera_categories(self) -> dict:
        """#287 {"kinds": {kind: category}, "alarms": {category: [alarm]}} for every kind and category, the defaults where
        nothing was set"""
        with self.get_connection() as conn:
            kinds = {row["kind"]: row["category"] for row in conn.execute("SELECT kind, category FROM camera_kind_categories")}
            alarms = {row["category"]: json.loads(row["alarms"]) for row in conn.execute("SELECT category, alarms FROM camera_category_alarms")}
        return {"kinds": {kind: kinds.get(kind, default) for kind, default in self.CAMERA_KIND_CATEGORIES.items()},
                "alarms": {category: alarms.get(category, self.CAMERA_CATEGORY_ALARMS.get(category, []))
                           for category in self.CAMERA_CATEGORIES}}

    def camera_kind_category(self, kind: str) -> str:
        """#287 the category of an event kind, normal for a kind not known here"""
        return self.get_camera_categories()["kinds"].get(kind, self.CAMERA_DEFAULT_CATEGORY)

    def set_camera_categories(self, kinds: dict | None = None, alarms: dict | None = None) -> bool:
        """#287 the categories of the kinds given and the alarms of the categories given, the others stay. False (nothing
        stored) for an unknown kind, category or alarm"""
        kinds, alarms = kinds or {}, alarms or {}
        if any(kind not in self.CAMERA_KIND_CATEGORIES or category not in self.CAMERA_CATEGORIES for kind, category in kinds.items()) or                 any(category not in self.CAMERA_CATEGORIES or any(alarm not in self.CAMERA_ALARMS for alarm in values)
                    for category, values in alarms.items()):
            return False
        with self.get_connection() as conn:
            conn.executemany("INSERT INTO camera_kind_categories (kind, category) VALUES (?, ?) "
                             "ON CONFLICT(kind) DO UPDATE SET category = excluded.category", list(kinds.items()))
            conn.executemany("INSERT INTO camera_category_alarms (category, alarms) VALUES (?, ?) "
                             "ON CONFLICT(category) DO UPDATE SET alarms = excluded.alarms",
                             [(category, json.dumps(sorted(set(values)))) for category, values in alarms.items()])
            if alarms:
                row = conn.execute("SELECT id, categories FROM camera_alarm_situations WHERE is_active = 1 LIMIT 1").fetchone()
                if row is not None:
                    from app.common.alarm_situation import AlarmSituation
                    cats = AlarmSituation.normalize_categories(json.loads(row["categories"] or "{}"))
                    for category, values in alarms.items():
                        if category in cats:
                            cats[category]["notify"] = "notify" in values
                    conn.execute("UPDATE camera_alarm_situations SET categories = ? WHERE id = ?",
                                 (json.dumps(cats), row["id"]))
            conn.commit()
        return True

    def get_camera_kind_colors(self) -> dict:
        """#294 {kind: colour} of the event kinds whose colour was set"""
        with self.get_connection() as conn:
            return {row["kind"]: row["color"] for row in conn.execute("SELECT kind, color FROM camera_kind_colors")}

    def _camera_kind_colors_valid(self, colors: dict) -> bool:
        """#294 every kind is known and its colour "#RRGGBB" (or None: the kind's own colour)"""
        return not any(kind not in self.CAMERA_KIND_CATEGORIES or
                       (color is not None and not (isinstance(color, str) and len(color) == 7 and color[0] == "#"
                                                   and all(c in "0123456789abcdefABCDEF" for c in color[1:])))
                       for kind, color in colors.items())

    def set_camera_kind_colors(self, colors: dict) -> bool:
        """#294 the colours of the kinds given ({kind: "#RRGGBB"}, None: the kind's own colour again), the others stay.
        False (nothing stored) for an unknown kind or a colour that is not #RRGGBB."""
        if not self._camera_kind_colors_valid(colors):
            return False
        with self.get_connection() as conn:
            conn.executemany("DELETE FROM camera_kind_colors WHERE kind = ?", [(k,) for k, c in colors.items() if c is None])
            conn.executemany("INSERT INTO camera_kind_colors (kind, color) VALUES (?, ?) "
                             "ON CONFLICT(kind) DO UPDATE SET color = excluded.color",
                             [(k, c.upper()) for k, c in colors.items() if c is not None])
            conn.commit()
        return True

    def get_camera_alarm_rules(self) -> list[dict]:
        """#294 the alarm rules in their order [{id, enabled, kinds, group_id, camera_ids, time_start, time_end, days,
        category, color}], reading legacy single kind/camera_id rows transparently"""
        with self.get_connection() as conn:
            rows = conn.execute("SELECT * FROM camera_alarm_rules ORDER BY position, id").fetchall()
        result = []
        for row in rows:
            kinds = json.loads(row["kinds"] or "[]")
            if not kinds and row["kind"]:
                kinds = [row["kind"]]
            camera_ids = json.loads(row["camera_ids"] or "[]")
            if not camera_ids and row["camera_id"] is not None:
                camera_ids = [row["camera_id"]]
            result.append({
                "id": row["id"], "enabled": bool(row["enabled"]), "kinds": kinds, "group_id": row["group_id"],
                "camera_ids": camera_ids, "time_start": row["time_start"], "time_end": row["time_end"],
                "days": json.loads(row["days"] or "[]"), "category": row["category"], "color": row["color"],
            })
        return result

    def surveillance_timezone(self):
        """#316 the timezone the alarm rules' times of day and days are in: the one of the users who may change the
        surveillance (chosen, else their device's), else of the users who may use it, else clock.DEFAULT_TIMEZONE. the hub
        runs in UTC, the rules are set in the users' local time"""
        from app.utils import clock
        with self.get_connection() as conn:
            rows = conn.execute("""SELECT id, surveillance_manage_allowed FROM users
                                   WHERE surveillance_allowed = 1 OR surveillance_manage_allowed = 1
                                   ORDER BY surveillance_manage_allowed DESC, id""").fetchall()
        for row in rows:
            if clock.user_timezone_name(self, row["id"])[1] != "default":
                return clock.user_timezone(self, row["id"])
        return clock.ZoneInfo(clock.DEFAULT_TIMEZONE) if clock.valid_timezone(clock.DEFAULT_TIMEZONE) else clock.ZoneInfo("UTC")

    def camera_event_category(self, event: dict) -> str:
        """the urgency category of an event from the priority-ordered alarm rules (critical when unmatched), their times
        in the surveillance timezone (surveillance_timezone)"""
        from app.common.camera_alarm_rules import CameraAlarmRules
        return CameraAlarmRules(self.get_camera_alarm_rules(), self.surveillance_timezone()).event_category(event)

    def set_camera_alarm_rules(self, rules: list[dict]) -> bool:
        """#294 the alarm rules, all of them in this order (the old ones go). False (nothing stored) for a rule that is not
        valid (CameraAlarmRules.normalized)"""
        from app.common.camera_alarm_rules import CameraAlarmRules
        normalized = [CameraAlarmRules.normalized(rule) for rule in rules]
        if any(rule is None for rule in normalized):
            return False
        with self.get_connection() as conn:
            conn.execute("DELETE FROM camera_alarm_rules")
            conn.executemany("""INSERT INTO camera_alarm_rules (position, enabled, kind, kinds, group_id, camera_id,
                             camera_ids, time_start, time_end, days, category, color)
                             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             [(position, int(rule["enabled"]),
                               rule["kinds"][0] if len(rule["kinds"]) == 1 else None, json.dumps(rule["kinds"]),
                               rule["group_id"],
                               rule["camera_ids"][0] if len(rule["camera_ids"]) == 1 else None, json.dumps(rule["camera_ids"]),
                               rule["time_start"], rule["time_end"], json.dumps(rule["days"]), rule["category"],
                               rule["color"]) for position, rule in enumerate(normalized)])
            conn.commit()
        return True

    # ---------------------------------------------------------------- surveillance settings export / import
    SETTINGS_EXPORT_VERSION = 1     # the settings json; the export file is a .tar.gz of it (version 2) with the known people (#329)
    # a camera's columns in the export besides its settings (CAMERA_SETTINGS): what a scan found, its name, login,
    # state and its place on the map
    CAMERA_EXPORT_FIELDS = CAMERA_FIELDS + ("found_by", "mac", "label", "username", "password", "enabled",
                                           "map_x", "map_y", "map_angle", "map_fov", "map_range")

    # ---------------------------------------------------------------- #310 alarm situations, snooze & false alarm
    def _row_to_alarm_situation(self, row) -> dict:
        from app.common.alarm_situation import AlarmSituation
        return AlarmSituation(
            name=row["name"],
            controls=json.loads(row["controls"] or "{}"),
            categories=json.loads(row["categories"] or "{}"),
            situation_id=row["id"],
            is_active=bool(row["is_active"]),
        ).to_dict()

    def get_alarm_situations(self) -> list[dict]:
        """#310 all user-configurable alarm situations, ordered by id"""
        with self.get_connection() as conn:
            rows = conn.execute("SELECT * FROM camera_alarm_situations ORDER BY id").fetchall()
        return [self._row_to_alarm_situation(row) for row in rows]

    def get_alarm_situation(self, situation_id: int) -> dict | None:
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM camera_alarm_situations WHERE id = ?", (situation_id,)).fetchone()
        return self._row_to_alarm_situation(row) if row is not None else None

    def get_active_alarm_situation(self) -> dict:
        """#310 the currently active alarm situation (or first/default Home if none active)"""
        from app.common.alarm_situation import AlarmSituation
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM camera_alarm_situations WHERE is_active = 1 ORDER BY id LIMIT 1").fetchone()
            if row is None:
                row = conn.execute("SELECT * FROM camera_alarm_situations ORDER BY id LIMIT 1").fetchone()
        if row is None:
            return AlarmSituation.defaults()[0].to_dict()
        return self._row_to_alarm_situation(row)

    def set_active_alarm_situation(self, situation_id: int) -> dict | None:
        """#310 switches the active alarm situation and syncs legacy camera_category_alarms notify flags"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM camera_alarm_situations WHERE id = ?", (situation_id,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE camera_alarm_situations SET is_active = 0")
            conn.execute("UPDATE camera_alarm_situations SET is_active = 1 WHERE id = ?", (situation_id,))
            self._sync_category_notify_locked(conn, json.loads(row["categories"] or "{}"))
            conn.commit()
            updated = conn.execute("SELECT * FROM camera_alarm_situations WHERE id = ?", (situation_id,)).fetchone()
        return self._row_to_alarm_situation(updated) if updated is not None else None

    def create_alarm_situation(self, name: str, controls: dict | None = None,
                               categories: dict | None = None) -> dict | None:
        """#310 creates a new alarm situation; None if name invalid or already taken (case-insensitive)"""
        from app.common.alarm_situation import AlarmSituation
        cleaned = AlarmSituation.validate_name(name)
        if cleaned is None:
            return None
        norm_controls = AlarmSituation.normalize_controls(controls)
        norm_categories = AlarmSituation.normalize_categories(categories)
        with self.get_connection() as conn:
            dup = conn.execute("SELECT 1 FROM camera_alarm_situations WHERE LOWER(name) = LOWER(?)", (cleaned,)).fetchone()
            if dup is not None:
                return None
            has_any = conn.execute("SELECT 1 FROM camera_alarm_situations LIMIT 1").fetchone() is not None
            cur = conn.execute(
                "INSERT INTO camera_alarm_situations (name, is_active, controls, categories) VALUES (?, ?, ?, ?)",
                (cleaned, 0 if has_any else 1, json.dumps(norm_controls), json.dumps(norm_categories)),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM camera_alarm_situations WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_alarm_situation(row) if row is not None else None

    def update_alarm_situation(self, situation_id: int, name: str | None = None,
                               controls: dict | None = None, categories: dict | None = None) -> dict | None:
        """#310 updates an existing alarm situation; None if not found or name invalid/duplicate"""
        from app.common.alarm_situation import AlarmSituation
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM camera_alarm_situations WHERE id = ?", (situation_id,)).fetchone()
            if row is None:
                return None
            new_name = row["name"]
            if name is not None:
                cleaned = AlarmSituation.validate_name(name)
                if cleaned is None:
                    return None
                dup = conn.execute("SELECT 1 FROM camera_alarm_situations WHERE LOWER(name) = LOWER(?) AND id != ?",
                                   (cleaned, situation_id)).fetchone()
                if dup is not None:
                    return None
                new_name = cleaned
            cur_controls = json.loads(row["controls"] or "{}")
            new_controls = AlarmSituation.normalize_controls({**cur_controls, **controls}) if controls is not None else AlarmSituation.normalize_controls(cur_controls)
            cur_categories = AlarmSituation.normalize_categories(json.loads(row["categories"] or "{}"))
            if categories is not None:
                merged = {}
                for cat in AlarmSituation.CATEGORIES:
                    merged[cat] = {**cur_categories[cat], **(categories.get(cat) or {})} if isinstance(categories.get(cat), dict) else cur_categories[cat]
                new_categories = AlarmSituation.normalize_categories(merged)
            else:
                new_categories = cur_categories
            conn.execute(
                "UPDATE camera_alarm_situations SET name = ?, controls = ?, categories = ? WHERE id = ?",
                (new_name, json.dumps(new_controls), json.dumps(new_categories), situation_id),
            )
            if row["is_active"]:
                self._sync_category_notify_locked(conn, new_categories)
            conn.commit()
            updated = conn.execute("SELECT * FROM camera_alarm_situations WHERE id = ?", (situation_id,)).fetchone()
        return self._row_to_alarm_situation(updated) if updated is not None else None

    def delete_alarm_situation(self, situation_id: int) -> bool:
        """#310 deletes an alarm situation; refuses if it is the last remaining one"""
        with self.get_connection() as conn:
            count = conn.execute("SELECT COUNT(*) FROM camera_alarm_situations").fetchone()[0]
            if count <= 1:
                return False
            row = conn.execute("SELECT is_active FROM camera_alarm_situations WHERE id = ?", (situation_id,)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM camera_alarm_situations WHERE id = ?", (situation_id,))
            if row["is_active"]:
                first = conn.execute("SELECT id, categories FROM camera_alarm_situations ORDER BY id LIMIT 1").fetchone()
                if first is not None:
                    conn.execute("UPDATE camera_alarm_situations SET is_active = 1 WHERE id = ?", (first["id"],))
                    self._sync_category_notify_locked(conn, json.loads(first["categories"] or "{}"))
            conn.commit()
            return True

    def _sync_category_notify_locked(self, conn, categories: dict) -> None:
        from app.common.alarm_situation import AlarmSituation
        norm = AlarmSituation.normalize_categories(categories)
        for cat in self.CAMERA_CATEGORIES:
            alarms = ["notify"] if norm.get(cat, {}).get("notify") else []
            conn.execute(
                "INSERT INTO camera_category_alarms (category, alarms) VALUES (?, ?) "
                "ON CONFLICT(category) DO UPDATE SET alarms = excluded.alarms",
                (cat, json.dumps(alarms)),
            )

    def get_alarm_state(self) -> dict:
        """#310 global snooze and last We're-safe state"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT * FROM camera_alarm_state WHERE id = 1").fetchone()
        if row is None:
            return {"snoozed_until": 0.0, "last_safe_at": 0.0, "last_safe_by": None, "last_safe_event_id": None}
        return {
            "snoozed_until": float(row["snoozed_until"] or 0.0),
            "last_safe_at": float(row["last_safe_at"] or 0.0),
            "last_safe_by": row["last_safe_by"],
            "last_safe_event_id": row["last_safe_event_id"],
        }

    def get_alarm_snooze_until(self) -> float:
        return self.get_alarm_state()["snoozed_until"]

    def set_alarm_safe_snooze(self, snooze_until: float, user_id: int | None = None,
                              event_id: int | None = None, now: float | None = None) -> dict:
        """#310 records a We're-safe / False-alarm / Global-snooze press"""
        at = float(now if now is not None else time.time())
        until = max(0.0, float(snooze_until))
        with self.get_connection() as conn:
            conn.execute("""INSERT INTO camera_alarm_state (id, snoozed_until, last_safe_at, last_safe_by, last_safe_event_id)
                            VALUES (1, ?, ?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET snoozed_until = excluded.snoozed_until,
                                last_safe_at = excluded.last_safe_at,
                                last_safe_by = excluded.last_safe_by,
                                last_safe_event_id = excluded.last_safe_event_id""",
                         (until, at, user_id, event_id))
            conn.commit()
        return self.get_alarm_state()

    def clear_alarm_snooze(self) -> dict:
        with self.get_connection() as conn:
            conn.execute("""INSERT INTO camera_alarm_state (id, snoozed_until) VALUES (1, 0.0)
                            ON CONFLICT(id) DO UPDATE SET snoozed_until = 0.0""")
            conn.commit()
        return self.get_alarm_state()

    def mark_camera_event_false_alarm(self, event_id: int) -> bool:
        with self.get_connection() as conn:
            changed = conn.execute("UPDATE camera_events SET false_alarm = 1 WHERE id = ?", (event_id,)).rowcount
            conn.commit()
            return changed > 0

    def recent_known_person_seen(self, since: float, camera_id: int | None = None) -> bool:
        """#310 True if a known (named) face was detected in a camera event at or after since"""
        with self.get_connection() as conn:
            if camera_id is not None:
                row = conn.execute("""SELECT 1 FROM camera_events e
                                      JOIN camera_event_faces f ON f.event_id = e.id
                                      WHERE f.face_id IS NOT NULL AND e.suppressed = 0
                                        AND e.camera_id = ?
                                        AND COALESCE(e.ended_at, e.started_at) >= ?
                                      LIMIT 1""", (camera_id, float(since))).fetchone()
            else:
                row = conn.execute("""SELECT 1 FROM camera_events e
                                      JOIN camera_event_faces f ON f.event_id = e.id
                                      WHERE f.face_id IS NOT NULL AND e.suppressed = 0
                                        AND COALESCE(e.ended_at, e.started_at) >= ?
                                      LIMIT 1""", (float(since),)).fetchone()
        return row is not None

    def export_camera_settings(self) -> dict:
        """the surveillance settings as one json object (CameraBroker.export_settings adds the map image):
        {"version", "exported_at", "cameras", "camera_map", "people_groups", "categories", "alarm_rules"}. the cameras
        with their logins (username, password) in plain text, and their streams. an alarm rule names its camera (uid and
        name) and its group (name) too, so an import into another db finds them by that, not by the ids"""
        with self.get_connection() as conn:
            rows = conn.execute("SELECT * FROM cameras ORDER BY id").fetchall()
            cameras = []
            for row in rows:
                camera = {"id": row["id"], **{field: row[field] for field in self.CAMERA_EXPORT_FIELDS}}
                camera["enabled"] = bool(camera["enabled"])
                camera["settings"] = self.camera_settings(row)
                camera["streams"] = [dict(s) for s in conn.execute(
                    "SELECT kind, url, codec, width, height FROM camera_streams WHERE camera_id = ? ORDER BY kind", (row["id"],))]
                cameras.append(camera)
            names = {row["id"]: row["label"] or row["name"] or row["host"] for row in rows}
            uids = {row["id"]: row["uid"] for row in rows}
            groups = [{"id": g["id"], "name": g["name"], "log_mode": g["log_mode"], "color": g["color"],
                       "importance": g["importance"]} for g in conn.execute("SELECT * FROM camera_face_groups ORDER BY id")]
            group_names = {g["id"]: g["name"] for g in groups}
            image = conn.execute("SELECT width, height, image_key FROM camera_map WHERE id = 1").fetchone()
        rules = []
        for rule in self.get_camera_alarm_rules():
            rule.pop("id", None)
            rule["camera_uids"] = [uids.get(cid) for cid in rule["camera_ids"]]
            rule["camera_names"] = [names.get(cid) for cid in rule["camera_ids"]]
            rule["group_name"] = group_names.get(rule["group_id"]) if rule["group_id"] is not None else None
            rules.append(rule)
        return {"version": self.SETTINGS_EXPORT_VERSION,
                "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "cameras": cameras,
                "camera_map": {"width": image["width"] if image else 0, "height": image["height"] if image else 0,
                               "image": None, "_image_key": image["image_key"] if image else ""},
                "people_groups": groups, "categories": self.categories_for_export(), "alarm_rules": rules,
                # #310 the alarm situations (name, active, escalation controls, actions per category). the warning clip
                # and script files are added by CameraBroker.export_settings
                "alarm_situations": [{"name": s["name"], "is_active": bool(s["is_active"]),
                                      "controls": s["controls"], "categories": s["categories"]}
                                     for s in self.get_alarm_situations()]}

    def categories_for_export(self) -> dict:
        """the categories of the event kinds, the alarms of the categories and the kinds' colours (as GET /cameras/categories)"""
        return {**self.get_camera_categories(), "colors": self.get_camera_kind_colors()}

    @classmethod
    def camera_settings_import_problem(cls, data) -> str | None:
        """why an exported surveillance settings object cannot be imported, None when it can. checked before anything
        is stored"""
        from app.common.camera_alarm_rules import CameraAlarmRules
        if not isinstance(data, dict):
            return "not a surveillance settings file"
        if data.get("version") not in (cls.SETTINGS_EXPORT_VERSION, cls.SETTINGS_EXPORT_VERSION + 1):     # 2: the .tar.gz (#329)
            return f"unknown version {data.get('version')!r}"
        for key, kind in (("cameras", list), ("people_groups", list), ("alarm_rules", list),
                          ("categories", dict), ("camera_map", dict)):
            if key in data and not isinstance(data[key], kind):
                return f"{key} is not a {kind.__name__}"
        for camera in data.get("cameras") or []:
            if not isinstance(camera, dict) or not isinstance(camera.get("uid"), str) or not camera["uid"]                     or not isinstance(camera.get("host"), str) or not camera["host"]:
                return "a camera without uid or host"
            if "settings" in camera and not isinstance(camera["settings"], dict):
                return "a camera's settings are not an object"
            if "streams" in camera and not (isinstance(camera["streams"], list) and all(
                    isinstance(s, dict) and isinstance(s.get("kind"), str) and isinstance(s.get("url"), str)
                    for s in camera["streams"])):
                return "a camera's streams are not valid"
            for field in ("enabled",):
                if field in camera and not isinstance(camera[field], bool):
                    return f"a camera's {field} is not true or false"
        for group in data.get("people_groups") or []:
            if not isinstance(group, dict) or not isinstance(group.get("name"), str) or not group["name"].strip():
                return "a group of people without a name"
            if group.get("log_mode", "images") not in ("images", "text", "none"):
                return "a group's log_mode is not images, text or none"
        categories = data.get("categories") or {}
        kinds, alarms, colors = categories.get("kinds") or {}, categories.get("alarms") or {}, categories.get("colors") or {}
        if not all(isinstance(d, dict) for d in (kinds, alarms, colors)):
            return "categories are not valid"
        if any(kind not in cls.CAMERA_KIND_CATEGORIES or c not in cls.CAMERA_CATEGORIES for kind, c in kinds.items()):
            return "an unknown event kind or category"
        if any(c not in cls.CAMERA_CATEGORIES or not isinstance(v, list) or any(a not in cls.CAMERA_ALARMS for a in v)
               for c, v in alarms.items()):
            return "an unknown category or alarm"
        if not cls._camera_kind_colors_valid_static(colors):
            return "a colour of an event kind is not valid"
        for rule in data.get("alarm_rules") or []:
            if not isinstance(rule, dict) or CameraAlarmRules.normalized(rule) is None:
                return "an alarm rule is not valid"
        image = (data.get("camera_map") or {}).get("image")
        if image is not None and not isinstance(image, str):
            return "the map image is not valid"
        if "alarm_situations" in data:     # #310, missing in exports from before
            from app.common.alarm_situation import AlarmSituation
            situations = data["alarm_situations"]
            if not isinstance(situations, list):
                return "alarm_situations is not a list"
            names = set()
            for situation in situations:
                if not isinstance(situation, dict) or AlarmSituation.validate_name(situation.get("name")) is None:
                    return "an alarm situation without a valid name"
                name = AlarmSituation.validate_name(situation.get("name")).lower()
                if name in names:
                    return "two alarm situations with the same name"
                names.add(name)
                if "is_active" in situation and not isinstance(situation["is_active"], bool):
                    return "an alarm situation's is_active is not true or false"
                if not isinstance(situation.get("controls", {}), dict) or not isinstance(situation.get("categories", {}), dict):
                    return "an alarm situation's settings are not valid"
        for key in ("alarm_clips", "alarm_scripts"):
            if key in data:
                files = data[key]
                if not isinstance(files, list) or not all(
                        isinstance(f, dict) and isinstance(f.get("name"), str) and isinstance(f.get("data"), str)
                        for f in files):
                    return f"{key} is not valid"
        return None

    @classmethod
    def _camera_kind_colors_valid_static(cls, colors: dict) -> bool:
        return not any(kind not in cls.CAMERA_KIND_CATEGORIES or
                       (color is not None and not (isinstance(color, str) and len(color) == 7 and color[0] == "#"
                                                   and all(c in "0123456789abcdefABCDEF" for c in color[1:])))
                       for kind, color in colors.items())

    def import_camera_settings(self, user_id: int, data: dict) -> dict:
        """stores checked surveillance settings (camera_settings_import_problem is None). cameras: a known camera (same
        uid, else same mac, else same host, as save_cameras) gets the exported name, login, state, settings, streams and
        place on the map, a new one is added for user_id. cameras not in the file stay. groups of people: by name, a new
        one is added. categories and kind colours as given. alarm rules: all of them, in their order, their camera and
        group found by uid / name (the ids of the export mean nothing here). returns {"cameras": {exported id: id},
        counts}"""
        from app.common.camera_alarm_rules import CameraAlarmRules
        counts = {"cameras": 0, "cameras_added": 0, "people_groups": 0, "alarm_rules": 0}
        camera_ids: dict = {}
        with self.get_connection() as conn:
            for camera in data.get("cameras") or []:
                mac = camera.get("mac") or ""
                row = conn.execute("SELECT * FROM cameras WHERE uid = ? ORDER BY id LIMIT 1", (camera["uid"],)).fetchone()
                if row is None and mac:
                    row = conn.execute("SELECT * FROM cameras WHERE mac = ? ORDER BY id LIMIT 1", (mac,)).fetchone()
                if row is None:
                    same_host = conn.execute("SELECT * FROM cameras WHERE host = ? ORDER BY id LIMIT 1", (camera["host"],)).fetchone()
                    if same_host is not None and not (mac and same_host["mac"] and same_host["mac"] != mac):
                        row = same_host
                if row is None:
                    camera_id = conn.execute("INSERT INTO cameras (user_id, uid, host) VALUES (?, ?, ?)",
                                             (user_id, camera["uid"], camera["host"])).lastrowid
                    counts["cameras_added"] += 1
                else:
                    camera_id = row["id"]
                changes = {}
                for field in self.CAMERA_EXPORT_FIELDS:
                    if field in camera and camera[field] is not None or field in ("map_x", "map_y", "map_angle", "map_fov", "map_range"):
                        if field in camera:
                            changes[field] = int(camera[field]) if field in ("enabled", "rtsp_port") else camera[field]
                for field in ("uid", "host"):
                    if not changes.get(field):
                        changes.pop(field, None)
                settings = camera.get("settings") or {}
                for key in self.CAMERA_SETTINGS:
                    if key in settings and settings[key] is not None:
                        value = settings[key]
                        changes[key] = json.dumps(value) if key == "ignore_zones" else int(value) if key.endswith("_enabled") else value
                if changes:
                    conn.execute(f"UPDATE cameras SET {', '.join(f'{k} = ?' for k in changes)} WHERE id = ?",
                                 (*changes.values(), camera_id))
                if "streams" in camera:
                    conn.execute("DELETE FROM camera_streams WHERE camera_id = ?", (camera_id,))
                    conn.executemany("INSERT OR REPLACE INTO camera_streams (camera_id, kind, url, codec, width, height) VALUES (?, ?, ?, ?, ?, ?)",
                                     [(camera_id, s["kind"], s["url"], s.get("codec") or "", int(s.get("width") or 0),
                                       int(s.get("height") or 0)) for s in camera["streams"]])
                if camera.get("id") is not None:
                    camera_ids[camera["id"]] = camera_id
                counts["cameras"] += 1

            group_ids: dict = {}
            for group in data.get("people_groups") or []:
                name = group["name"].strip()
                row = conn.execute("SELECT id FROM camera_face_groups WHERE name = ?", (name,)).fetchone()
                values = (group.get("log_mode") or "images", group.get("color") or "#66BB6A", float(group.get("importance", 0.5)))
                if row is None:
                    group_id = conn.execute("INSERT INTO camera_face_groups (name, log_mode, color, importance) VALUES (?, ?, ?, ?)",
                                            (name, *values)).lastrowid
                else:
                    group_id = row["id"]
                    conn.execute("UPDATE camera_face_groups SET log_mode = ?, color = ?, importance = ? WHERE id = ?", (*values, group_id))
                if group.get("id") is not None:
                    group_ids[group["id"]] = group_id
                counts["people_groups"] += 1

            categories = data.get("categories") or {}
            conn.executemany("INSERT INTO camera_kind_categories (kind, category) VALUES (?, ?) "
                             "ON CONFLICT(kind) DO UPDATE SET category = excluded.category", list((categories.get("kinds") or {}).items()))
            conn.executemany("INSERT INTO camera_category_alarms (category, alarms) VALUES (?, ?) "
                             "ON CONFLICT(category) DO UPDATE SET alarms = excluded.alarms",
                             [(c, json.dumps(sorted(set(v)))) for c, v in (categories.get("alarms") or {}).items()])
            colors = categories.get("colors") or {}
            conn.executemany("DELETE FROM camera_kind_colors WHERE kind = ?", [(k,) for k, c in colors.items() if c is None])
            conn.executemany("INSERT INTO camera_kind_colors (kind, color) VALUES (?, ?) "
                             "ON CONFLICT(kind) DO UPDATE SET color = excluded.color",
                             [(k, c.upper()) for k, c in colors.items() if c is not None])

            if "alarm_rules" in data:
                rules = []
                for raw_rule in data["alarm_rules"]:
                    rule = CameraAlarmRules.normalized(raw_rule)
                    remapped_cameras = self._imported_camera_ids(conn, raw_rule, camera_ids)
                    group_id = self._imported_group_id(conn, raw_rule, group_ids)
                    rules.append({**rule, "camera_ids": remapped_cameras, "group_id": group_id})
                conn.execute("DELETE FROM camera_alarm_rules")
                conn.executemany("""INSERT INTO camera_alarm_rules (position, enabled, kind, kinds, group_id, camera_id,
                                 camera_ids, time_start, time_end, days, category, color)
                                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                 [(position, int(rule["enabled"]),
                                   rule["kinds"][0] if len(rule["kinds"]) == 1 else None, json.dumps(rule["kinds"]),
                                   rule["group_id"],
                                   rule["camera_ids"][0] if len(rule["camera_ids"]) == 1 else None, json.dumps(rule["camera_ids"]),
                                   rule["time_start"], rule["time_end"], json.dumps(rule["days"]), rule["category"],
                                   rule["color"]) for position, rule in enumerate(rules)])
                counts["alarm_rules"] = len(rules)

            if "alarm_situations" in data:     # #310 all of them, as exported; an older export leaves them as they are
                from app.common.alarm_situation import AlarmSituation
                situations = data["alarm_situations"]
                if situations:
                    conn.execute("DELETE FROM camera_alarm_situations")
                    active_name = None
                    for situation in situations:
                        name = AlarmSituation.validate_name(situation.get("name"))
                        active = bool(situation.get("is_active")) and active_name is None
                        if active:
                            active_name = name
                        conn.execute(
                            "INSERT INTO camera_alarm_situations (name, is_active, controls, categories) VALUES (?, ?, ?, ?)",
                            (name, int(active),
                             json.dumps(AlarmSituation.normalize_controls(situation.get("controls"))),
                             json.dumps(AlarmSituation.normalize_categories(situation.get("categories")))))
                    if active_name is None:
                        conn.execute("UPDATE camera_alarm_situations SET is_active = 1 WHERE id = "
                                     "(SELECT MIN(id) FROM camera_alarm_situations)")
                    counts["alarm_situations"] = len(situations)
            conn.commit()
        return {**counts, "camera_ids": camera_ids}

    @classmethod
    def _imported_camera_ids(cls, conn, rule: dict, camera_ids: dict) -> list[int]:
        """the cameras of an imported rule here: remaps camera_uids / camera_names / camera_ids lists (or legacy
        single camera_uid / camera_name / camera_id), preserving order and dropping duplicates"""
        uids = rule.get("camera_uids") if isinstance(rule.get("camera_uids"), list) else None
        names = rule.get("camera_names") if isinstance(rule.get("camera_names"), list) else None
        ids = rule.get("camera_ids") if isinstance(rule.get("camera_ids"), list) else None
        if uids is not None or names is not None or ids is not None:
            count = max(len(uids or ()), len(names or ()), len(ids or ()))
            resolved: list[int] = []
            for idx in range(count):
                cid = cls._resolve_imported_camera(
                    conn,
                    uids[idx] if uids and idx < len(uids) else None,
                    names[idx] if names and idx < len(names) else None,
                    ids[idx] if ids and idx < len(ids) else None,
                    camera_ids,
                )
                if cid is not None and cid not in resolved:
                    resolved.append(cid)
            return resolved
        single = cls._resolve_imported_camera(conn, rule.get("camera_uid"), rule.get("camera_name"),
                                              rule.get("camera_id"), camera_ids)
        return [single] if single is not None else []

    @staticmethod
    def _resolve_imported_camera(conn, uid: str | None, name: str | None, exported_id: int | None,
                                 camera_ids: dict) -> int | None:
        if exported_id is None and not uid and not name:
            return None
        row = None
        if uid:
            row = conn.execute("SELECT id FROM cameras WHERE uid = ? ORDER BY id LIMIT 1", (uid,)).fetchone()
        if row is None and name:
            row = conn.execute("""SELECT id FROM cameras WHERE label = ?1 OR (label = '' AND name = ?1)
                                 OR (label = '' AND name = '' AND host = ?1) ORDER BY id LIMIT 1""",
                               (name,)).fetchone()
        if row is None and not uid and not name and exported_id in camera_ids:
            return camera_ids[exported_id]
        return row["id"] if row else None

    @staticmethod
    def _imported_group_id(conn, rule: dict, group_ids: dict) -> int | None:
        """the group of an imported rule here, by its name, else the exported id mapped. None (anyone) when not here"""
        if rule.get("group_id") is None and not rule.get("group_name"):
            return None
        if rule.get("group_name"):
            row = conn.execute("SELECT id FROM camera_face_groups WHERE name = ?", (rule["group_name"],)).fetchone()
            if row is not None:
                return row["id"]
        return None if rule.get("group_name") else group_ids.get(rule.get("group_id"))

    def set_camera_event_label(self, event_id: int, label: str, message: str) -> None:
        with self.get_connection() as conn:
            conn.execute("UPDATE camera_events SET label = ?, message = ? WHERE id = ?", (label, message, event_id))
            conn.commit()

    def save_camera_event_frames(self, event_id: int, frames: list[tuple[float, str]],
                                 audio: tuple[float, str] | None = None) -> bool:
        """#273 a chunk of the clip of an event [(taken at, image key)] after the frames it has: one taken at or before
        its last one it has already (a chunk fetched again) and is left out. #301 audio: the clip's whole sound now
        (when it begins, the WAV's key), None: its sound stays as it is"""
        with self.get_connection() as conn:
            try:
                last = conn.execute("SELECT MAX(at) FROM camera_event_frames WHERE event_id = ?", (event_id,)).fetchone()[0]
                conn.executemany("INSERT INTO camera_event_frames (event_id, at, image_key) VALUES (?, ?, ?)",
                                 [(event_id, float(at), key) for at, key in frames if last is None or float(at) > last])
                if audio is not None:
                    conn.execute("UPDATE camera_events SET audio_at = ?, audio_key = ? WHERE id = ?",
                                 (float(audio[0]), audio[1], event_id))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"failed saving the clip of camera event {event_id}: {e}")
        return False

    def set_camera_event_transcript(self, event_id: int, transcript: str) -> None:
        """#301 what was said in the event's clip"""
        with self.get_connection() as conn:
            conn.execute("UPDATE camera_events SET transcript = ? WHERE id = ?", (transcript, event_id))
            conn.commit()

    def camera_events_to_tell(self, now: float, wait_seconds: float, since: float) -> list[int]:
        """#301 the camera events the companions have not heard of yet (notified 0) although they are due (ended, or an
        urgent kind), ended (or started) between since and wait_seconds ago: waiting ones whose transcript never came,
        or whose hub restarted while they waited"""
        with self.get_connection() as conn:
            rows = conn.execute("""SELECT id FROM camera_events WHERE notified = 0 AND suppressed = 0
                                   AND (ended_at IS NOT NULL OR kind IN ('fire', 'glass_break', 'alarm', 'camera_down'))
                                   AND COALESCE(ended_at, started_at) BETWEEN ? AND ? ORDER BY id""",
                                (since, now - wait_seconds)).fetchall()
            return [row["id"] for row in rows]

    def get_camera_event_frames(self, event_id: int) -> list[dict] | None:
        """#273 the clip of an event [{id, at, image_key}], oldest first, None for an unknown event"""
        with self.get_connection() as conn:
            if not conn.execute("SELECT 1 FROM camera_events WHERE id = ?", (event_id,)).fetchone():
                return None
            rows = conn.execute("SELECT id, at, image_key FROM camera_event_frames WHERE event_id = ? ORDER BY at, id",
                                (event_id,)).fetchall()
            return [{"id": row["id"], "at": row["at"], "image_key": row["image_key"]} for row in rows]

    def prune_camera_events(self, before: float) -> list[str]:
        """#273 deletes the events that ended before (unix seconds) with their clips: the image keys no event (snapshot
        or clip frame) refers to any more"""
        with self.get_connection() as conn:
            try:
                old = "SELECT id FROM camera_events WHERE COALESCE(ended_at, started_at) < ?"
                keys = {row["image_key"] for row in conn.execute(
                    "SELECT image_key FROM camera_events WHERE COALESCE(ended_at, started_at) < ? AND image_key != ''", (before,))}
                keys |= {row["image_key"] for row in conn.execute(
                    f"SELECT image_key FROM camera_event_frames WHERE event_id IN ({old})", (before,))}
                keys |= {row["audio_key"] for row in conn.execute(       # #301 the clips' sound
                    "SELECT audio_key FROM camera_events WHERE COALESCE(ended_at, started_at) < ? AND audio_key != ''", (before,))}
                conn.execute(f"DELETE FROM camera_event_frames WHERE event_id IN ({old})", (before,))
                conn.execute("DELETE FROM camera_events WHERE COALESCE(ended_at, started_at) < ?", (before,))
                conn.commit()
                return sorted(key for key in keys if not self._camera_image_used(conn, key))
            except Exception as e:
                logger.error(f"failed pruning the camera events: {e}")
        return []

    def camera_image_in_use(self, image_key: str) -> bool:
        with self.get_connection() as conn:
            return self._camera_image_used(conn, image_key)

    @staticmethod
    def _camera_image_used(conn, image_key: str) -> bool:
        """an event's snapshot, a frame of a clip (the same JPEG is the same key), a clip's sound (#301), or the map (#313)"""
        return conn.execute("SELECT 1 FROM camera_events WHERE image_key = ? OR audio_key = ? UNION ALL "
                            "SELECT 1 FROM camera_event_frames WHERE image_key = ? UNION ALL "
                            "SELECT 1 FROM camera_map WHERE image_key = ? UNION ALL "
                            "SELECT 1 FROM attachments WHERE file_name = ? LIMIT 1",
                            (image_key, image_key, image_key, image_key, image_key)).fetchone() is not None

    def match_camera_face(self, embedding: bytes, max_distance: float) -> tuple[int, str] | None:
        """#273 the known person whose features are nearest to embedding (float32 bytes, by cosine distance,
        sqlite-vec), (face id, name) if within max_distance, else None"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("""SELECT f.id, f.name, MIN(vec_distance_cosine(e.embedding, ?)) AS distance
                                      FROM camera_face_embeddings e JOIN camera_faces f ON f.id = e.face_id
                                      GROUP BY f.id ORDER BY distance LIMIT 1""",
                                   (embedding,)).fetchone()
            except Exception as e:
                logger.error(f"failed matching a face: {e}")
                return None
        return (row["id"], row["name"]) if row and row["distance"] is not None and row["distance"] <= max_distance else None

    def get_camera_faces(self) -> list[dict]:
        """#273 the known people: [{id, name, samples (how many faces they were named by), created_at}]"""
        with self.get_connection() as conn:
            rows = conn.execute("""SELECT f.id, f.name, f.created_at, f.group_id, COALESCE(g.name, '') AS "group",
                                   COUNT(e.id) AS samples FROM camera_faces f
                                   LEFT JOIN camera_face_embeddings e ON e.face_id = f.id
                                   LEFT JOIN camera_face_groups g ON g.id = f.group_id
                                   GROUP BY f.id ORDER BY f.name""").fetchall()
            return [dict(row) for row in rows]

    def update_camera_face(self, face_id: int, name: str | None = None, group_id: int | None = None) -> bool:
        """#273 a known person's name and group (None: unchanged, group_id 0: no group). False for an unknown person,
        a name another person has or an unknown group"""
        changes = {key: value for key, value in (("name", name), ("group_id", group_id)) if value is not None}
        if changes.get("group_id") == 0:
            changes["group_id"] = None
        with self.get_connection() as conn:
            try:
                if not conn.execute("SELECT 1 FROM camera_faces WHERE id = ?", (face_id,)).fetchone():
                    return False
                if changes:
                    conn.execute(f"UPDATE camera_faces SET {', '.join(f'{key} = ?' for key in changes)} WHERE id = ?",
                                 (*changes.values(), face_id))
                    conn.commit()
                return True
            except sqlite3.IntegrityError as e:
                logger.info(f"camera face {face_id} not changed: {e}")
        return False

    _CAMERA_FACE_GROUP = """SELECT g.*, (SELECT COUNT(*) FROM camera_faces f WHERE f.group_id = g.id) AS people
                            FROM camera_face_groups g"""

    def get_camera_face_groups(self) -> list[dict]:
        """#273 the groups of the known people: [{id, name, log_mode, color, importance, people, created_at}] by name"""
        with self.get_connection() as conn:
            return [dict(row) for row in conn.execute(f"{self._CAMERA_FACE_GROUP} ORDER BY g.name").fetchall()]

    def get_camera_face_group(self, group_id: int) -> dict | None:
        with self.get_connection() as conn:
            row = conn.execute(f"{self._CAMERA_FACE_GROUP} WHERE g.id = ?", (group_id,)).fetchone()
            return dict(row) if row else None

    def create_camera_face_group(self, name: str, log_mode: str, color: str, importance: float) -> dict | None:
        """#273 a new group of known people, None when there is one of that name already"""
        with self.get_connection() as conn:
            try:
                group_id = conn.execute("INSERT INTO camera_face_groups (name, log_mode, color, importance) VALUES (?, ?, ?, ?)",
                                        (name, log_mode, color, importance)).lastrowid
                conn.commit()
            except sqlite3.IntegrityError as e:
                logger.info(f"camera face group {name!r} not made: {e}")
                return None
        return self.get_camera_face_group(group_id)

    def update_camera_face_group(self, group_id: int, **changes) -> dict | None:
        """#273 a group's name, log_mode, color and importance (the ones given). None for an unknown group or a name
        another group has. their past events stay as they were, the next ones follow it"""
        changes = {key: value for key, value in changes.items() if key in ("name", "log_mode", "color", "importance") and value is not None}
        with self.get_connection() as conn:
            try:
                if not conn.execute("SELECT 1 FROM camera_face_groups WHERE id = ?", (group_id,)).fetchone():
                    return None
                if changes:
                    conn.execute(f"UPDATE camera_face_groups SET {', '.join(f'{key} = ?' for key in changes)} WHERE id = ?",
                                 (*changes.values(), group_id))
                    conn.commit()
            except sqlite3.IntegrityError as e:
                logger.info(f"camera face group {group_id} not changed: {e}")
                return None
        return self.get_camera_face_group(group_id)

    def delete_camera_face_group(self, group_id: int) -> bool:
        """#273 the group goes, its people stay without a group. False for an unknown group"""
        with self.get_connection() as conn:
            conn.execute("UPDATE camera_faces SET group_id = NULL WHERE group_id = ?", (group_id,))
            deleted = conn.execute("DELETE FROM camera_face_groups WHERE id = ?", (group_id,)).rowcount
            conn.commit()
            return deleted > 0

    def add_camera_face(self, user_id: int, name: str, event_face_id: int, group_id: int | None = None) -> dict | None:
        """#273 the face of an event (camera_event_faces) is name's: the known person name (made if new) gets its
        features, the event's face their name (a new person is the user's, known people are shared by all who may use the
        surveillance tool). group_id: the person's group from now on (None: unchanged). returns {id, name, event_id},
        None for an unknown face"""
        with self.get_connection() as conn:
            try:
                face = conn.execute("SELECT id, event_id, embedding, face_id FROM camera_event_faces WHERE id = ?", (event_face_id,)).fetchone()
                if face is None:
                    return None
                known = conn.execute("SELECT id FROM camera_faces WHERE name = ?", (name,)).fetchone()
                face_id = known["id"] if known else conn.execute("INSERT INTO camera_faces (user_id, name) VALUES (?, ?)", (user_id, name)).lastrowid
                # #308 named before as somebody else (or again as the same): what that naming saved goes first
                self._forget_camera_event_face_samples(conn, event_face_id, face["face_id"], face["embedding"], face_id)
                if not conn.execute("""SELECT 1 FROM camera_face_embeddings WHERE face_id = ? AND (event_face_id = ?
                                      OR (event_face_id IS NULL AND embedding = ?))""", (face_id, event_face_id, face["embedding"])).fetchone():
                    conn.execute("INSERT INTO camera_face_embeddings (face_id, embedding, event_face_id) VALUES (?, ?, ?)",
                                 (face_id, face["embedding"], event_face_id))
                conn.execute("UPDATE camera_event_faces SET face_id = ? WHERE id = ?", (face_id, event_face_id))
                if group_id is not None:
                    conn.execute("UPDATE camera_faces SET group_id = ? WHERE id = ?", (group_id, face_id))
                conn.commit()
                return {"id": face_id, "name": name, "event_id": face["event_id"]}
            except Exception as e:
                logger.error(f"failed naming face {event_face_id}: {e}")
        return None

    @staticmethod
    def _forget_camera_event_face_samples(conn, event_face_id: int, old_face_id: int | None, embedding: bytes,
                                          keep_face_id: int | None = None) -> None:
        """#308 the features an event's face gave the person it was named as (old_face_id) go: the ones saved from it
        (event_face_id), and for a naming before #308 (event_face_id NULL) one with the same features for that person.
        keep_face_id: the person it is named as again, their features from it stay"""
        if old_face_id is None:
            return
        kept = "" if keep_face_id is None else " AND face_id != ?"
        args = () if keep_face_id is None else (keep_face_id,)
        conn.execute(f"DELETE FROM camera_face_embeddings WHERE event_face_id = ?{kept}", (event_face_id, *args))
        if old_face_id != keep_face_id:
            conn.execute("""DELETE FROM camera_face_embeddings WHERE id = (SELECT id FROM camera_face_embeddings
                            WHERE event_face_id IS NULL AND face_id = ? AND embedding = ? LIMIT 1)""", (old_face_id, embedding))

    def clear_camera_event_face(self, event_face_id: int) -> int | None:
        """#308 the face of an event (camera_event_faces) is nobody known again: the features it gave the person it was
        named as go, the event's face has no name. returns the event's id, None for an unknown face"""
        with self.get_connection() as conn:
            try:
                face = conn.execute("SELECT id, event_id, embedding, face_id FROM camera_event_faces WHERE id = ?",
                                    (event_face_id,)).fetchone()
                if face is None:
                    return None
                self._forget_camera_event_face_samples(conn, event_face_id, face["face_id"], face["embedding"])
                conn.execute("UPDATE camera_event_faces SET face_id = NULL WHERE id = ?", (event_face_id,))
                conn.commit()
                return face["event_id"]
            except Exception as e:
                logger.error(f"failed clearing the name of face {event_face_id}: {e}")
        return None

    def camera_event_face_picture(self, event_face_id: int) -> tuple[str, str] | None:
        """#329 (snapshot image key, box json) of an event's face, None for an unknown face or an event without a
        snapshot"""
        with self.get_connection() as conn:
            row = conn.execute("""SELECT e.image_key, ef.box_json FROM camera_event_faces ef
                                 JOIN camera_events e ON e.id = ef.event_id WHERE ef.id = ?""", (event_face_id,)).fetchone()
        return (row["image_key"], row["box_json"]) if row and row["image_key"] else None

    def set_camera_face_crop(self, face_id: int, event_face_id: int, crop: bytes) -> None:
        """#329 keeps the crop of the face (event_face_id) with the person (face_id) it was named as"""
        with self.get_connection() as conn:
            conn.execute("UPDATE camera_face_embeddings SET crop = ? WHERE face_id = ? AND event_face_id = ?",
                         (crop, face_id, event_face_id))
            conn.commit()

    def camera_face_samples_without_crop(self) -> list[dict]:
        """#329 the samples of the known people without a crop yet (named before #329, or while the snapshot was gone):
        [{id, embedding, event_face_id, face_id}], only those whose event face is still there"""
        with self.get_connection() as conn:
            return [dict(row) for row in conn.execute(
                """SELECT s.id, s.embedding, s.event_face_id, s.face_id FROM camera_face_embeddings s
                   WHERE s.crop IS NULL""").fetchall()]

    def camera_event_face_by_embedding(self, face_id: int, embedding: bytes) -> int | None:
        """#329 an event's face of the person with these features (a sample named before #308, event_face_id NULL)"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT id FROM camera_event_faces WHERE face_id = ? AND embedding = ? ORDER BY id DESC LIMIT 1",
                               (face_id, embedding)).fetchone()
        return row["id"] if row else None

    def set_camera_face_sample_crop(self, sample_id: int, crop: bytes) -> None:
        with self.get_connection() as conn:
            conn.execute("UPDATE camera_face_embeddings SET crop = ? WHERE id = ?", (crop, sample_id))
            conn.commit()

    def export_camera_people(self) -> list[dict]:
        """#329 the known people with their samples: [{name, group (name or None), samples: [{embedding, crop}]}]"""
        with self.get_connection() as conn:
            people = []
            for face in conn.execute("""SELECT f.id, f.name, g.name AS "group" FROM camera_faces f
                                       LEFT JOIN camera_face_groups g ON g.id = f.group_id ORDER BY f.name""").fetchall():
                samples = [{"embedding": bytes(s["embedding"]), "crop": bytes(s["crop"]) if s["crop"] is not None else None}
                           for s in conn.execute("SELECT embedding, crop FROM camera_face_embeddings WHERE face_id = ? ORDER BY id",
                                                 (face["id"],)).fetchall()]
                people.append({"name": face["name"], "group": face["group"], "samples": samples})
            return people

    def merge_camera_people(self, user_id: int, people: list[dict]) -> dict:
        """#329 adds imported known people to the ones here: a person of the same name gets the samples it does not have
        yet, a new person is made (user_id) with its group (by name, if that group is here). nobody is deleted or
        renamed, an existing person's group stays. a sample is the same if its features are the same bytes or its crop
        the same picture. people: [{name, group, samples: [{embedding, crop}]}], embeddings as float32 bytes.
        returns {people_added, samples_added}"""
        counts = {"people_added": 0, "samples_added": 0}
        with self.get_connection() as conn:
            for person in people:
                name = person["name"]
                row = conn.execute("SELECT id FROM camera_faces WHERE name = ? ORDER BY id LIMIT 1", (name,)).fetchone()
                if row is None:
                    group = None
                    if person.get("group"):
                        found = conn.execute("SELECT id FROM camera_face_groups WHERE name = ?", (person["group"],)).fetchone()
                        group = found["id"] if found else None
                    face_id = conn.execute("INSERT INTO camera_faces (user_id, name, group_id) VALUES (?, ?, ?)",
                                           (user_id, name, group)).lastrowid
                    counts["people_added"] += 1
                else:
                    face_id = row["id"]
                have = conn.execute("SELECT embedding, crop FROM camera_face_embeddings WHERE face_id = ?", (face_id,)).fetchall()
                embeddings = {bytes(h["embedding"]) for h in have}
                crops = {bytes(h["crop"]) for h in have if h["crop"] is not None}
                for sample in person.get("samples") or []:
                    embedding, crop = sample.get("embedding"), sample.get("crop")
                    if not embedding or embedding in embeddings or (crop is not None and crop in crops):
                        continue
                    conn.execute("INSERT INTO camera_face_embeddings (face_id, embedding, event_face_id, crop) VALUES (?, ?, NULL, ?)",
                                 (face_id, embedding, crop))
                    embeddings.add(embedding)
                    if crop is not None:
                        crops.add(crop)
                    counts["samples_added"] += 1
            conn.commit()
        return counts

    def delete_camera_face(self, face_id: int) -> bool:
        """#273 forgets a known person and their features (their events keep the faces, without the name)"""
        with self.get_connection() as conn:
            deleted = conn.execute("DELETE FROM camera_faces WHERE id = ?", (face_id,)).rowcount
            conn.commit()
            return deleted > 0

    def get_camera_map(self) -> dict:
        """#313 the surveillance map background metadata and all cameras with their optional placement"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT image_key, width, height FROM camera_map WHERE id = 1").fetchone()
            cams = conn.execute("SELECT id, label, name, host, map_x, map_y, map_angle, map_fov, map_range FROM cameras ORDER BY id").fetchall()
        cameras = [{"id": c["id"], "name": c["label"] or c["name"] or c["host"],
                    "x": c["map_x"], "y": c["map_y"], "angle": c["map_angle"], "fov": c["map_fov"],
                    "range": c["map_range"]} for c in cams]
        return {"image_key": row["image_key"] if row else "",
                "width": row["width"] if row else 0,
                "height": row["height"] if row else 0,
                "cameras": cameras}

    def set_camera_map_image(self, image_key: str, width: int = 0, height: int = 0) -> str:
        """#313 sets the surveillance map background image key and dimensions, returning the previous image_key (or '')"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT image_key FROM camera_map WHERE id = 1").fetchone()
            previous = row["image_key"] if row else ""
            conn.execute("""INSERT INTO camera_map (id, image_key, width, height, updated_at)
                            VALUES (1, ?, ?, ?, CURRENT_TIMESTAMP)
                            ON CONFLICT(id) DO UPDATE SET
                                image_key = excluded.image_key,
                                width = excluded.width,
                                height = excluded.height,
                                updated_at = CURRENT_TIMESTAMP""", (image_key, int(width), int(height)))
            conn.commit()
            return previous

    def clear_camera_map_image(self) -> str:
        """#313 removes the surveillance map background image, returning the previous image_key (or '')"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT image_key FROM camera_map WHERE id = 1").fetchone()
            previous = row["image_key"] if row else ""
            conn.execute("DELETE FROM camera_map WHERE id = 1")
            conn.commit()
            return previous

    def set_camera_map_position(self, camera_id: int, x: float, y: float, angle: float, fov: float,
                                range_: float | None = None) -> dict | None:
        """#313 places or updates a camera on the surveillance map, returning its map entry or None if unknown.
        range_ None: the camera keeps its range (a client from before the range sends none)"""
        with self.get_connection() as conn:
            if range_ is None:
                cursor = conn.execute("UPDATE cameras SET map_x = ?, map_y = ?, map_angle = ?, map_fov = ? WHERE id = ?",
                                      (float(x), float(y), float(angle), float(fov), camera_id))
            else:
                cursor = conn.execute("UPDATE cameras SET map_x = ?, map_y = ?, map_angle = ?, map_fov = ?, map_range = ? WHERE id = ?",
                                      (float(x), float(y), float(angle), float(fov), float(range_), camera_id))
            if cursor.rowcount <= 0:
                return None
            row = conn.execute("SELECT id, label, name, host, map_x, map_y, map_angle, map_fov, map_range FROM cameras WHERE id = ?",
                               (camera_id,)).fetchone()
            conn.commit()
        return {"id": row["id"], "name": row["label"] or row["name"] or row["host"],
                "x": row["map_x"], "y": row["map_y"], "angle": row["map_angle"], "fov": row["map_fov"],
                "range": row["map_range"]}

    def clear_camera_map_position(self, camera_id: int) -> bool:
        """#313 unplaces a camera from the surveillance map. False if the camera does not exist"""
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE cameras SET map_x = NULL, map_y = NULL, map_angle = NULL, map_fov = NULL, map_range = NULL WHERE id = ?",
                                  (camera_id,))
            conn.commit()
            return cursor.rowcount > 0

    def conversations_to_summarize(self, user_id: int | None = None, limit: int | None = None) -> list[dict]:
        """conversations without a summary, with messages newer than their summary or without a vector, oldest change first.
        stale = the summary has to be made (again), else only the vector is missing. user_id None = all users"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""
                SELECT *, (summary IS NULL OR last_message > updated_at) AS stale FROM ({self._SUMMARY_STATE})
                WHERE last_message IS NOT NULL AND (? IS NULL OR user_id = ?)
                AND (summary IS NULL OR last_message > updated_at OR NOT has_vector)
                ORDER BY last_message LIMIT ?
            """, (user_id, user_id, -1 if limit is None else int(limit))).fetchall()
            return [dict(row) for row in rows]

    def summary_status(self) -> dict:
        """Hub Management: how many conversations (with messages) are summarized, stale or without a vector"""
        with self.get_connection() as conn:
            row = conn.execute(f"""
                SELECT COUNT(*) AS conversations, COUNT(summary) AS summarized,
                    SUM(summary IS NULL) AS missing, SUM(summary IS NOT NULL AND last_message > updated_at) AS stale,
                    SUM(summary IS NOT NULL AND NOT has_vector) AS without_vector, MAX(updated_at) AS last_update
                FROM ({self._SUMMARY_STATE}) WHERE last_message IS NOT NULL
            """).fetchone()
            return {k: row[k] or 0 for k in row.keys()} | {"last_update": row["last_update"]}

    def set_conversation_summary(self, conversation_id: int, summary: str, updated_at: str) -> bool:
        """stores or replaces the summary. the old vector goes with it, set_conversation_embedding adds the new one"""
        with self.get_connection() as conn:
            conn.execute("DELETE FROM conversation_summary_vectors WHERE conversation_id = ?", (conversation_id,))
            cursor = conn.execute("""
                INSERT INTO conversation_summaries (conversation_id, summary, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET summary = excluded.summary, updated_at = excluded.updated_at
            """, (conversation_id, summary, updated_at))
            conn.commit()
            return cursor.rowcount == 1

    def set_conversation_embedding(self, conversation_id: int, embedding: list[float]) -> bool:
        """stores or replaces the vector of a conversation's summary. False for unknown conversations or a wrong dimension"""
        if len(embedding) != MEMORY_EMBEDDING_DIM:
            logger.error(f"summary embedding not stored (dimension {len(embedding)} of {MEMORY_EMBEDDING_DIM})")
            return False
        with self.get_connection() as conn:
            try:
                # vec0 has no upsert, like set_memory_embedding
                conn.execute("DELETE FROM conversation_summary_vectors WHERE conversation_id = ?", (conversation_id,))
                cursor = conn.execute("""
                    INSERT INTO conversation_summary_vectors (conversation_id, user_id, contact_id, embedding)
                    SELECT id, user_id, contact_id, ? FROM conversations WHERE id = ?
                """, (sqlite_vec.serialize_float32(embedding), conversation_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"failed storing summary embedding: {e}")
        return False

    def nearest_conversations(self, user_id: int, embedding: list[float], k: int = 5, contact_id: int | None = None,
                              exclude_id: int | None = None) -> list[dict]:
        """the k conversations of the user whose summaries are closest to embedding, closest first (cosine distance),
        optionally only those with one contact and without one conversation (e.g. the current one)"""
        if len(embedding) != MEMORY_EMBEDDING_DIM:
            return []
        contact_filter = "AND contact_id = ?" if contact_id is not None else ""
        with self.get_connection() as conn:
            try:
                rows = conn.execute(f"""
                    WITH knn AS (
                        SELECT conversation_id, distance FROM conversation_summary_vectors
                        WHERE embedding MATCH ? AND k = ? AND user_id = ? {contact_filter}
                    )
                    SELECT c.id, c.contact_id, ct.name AS contact, c.title, c.created_at, s.summary, s.updated_at, knn.distance
                    FROM knn JOIN conversations c ON c.id = knn.conversation_id
                    JOIN conversation_summaries s ON s.conversation_id = c.id
                    JOIN contacts ct ON ct.id = c.contact_id
                    WHERE c.user_id = ? AND c.id IS NOT ?
                    ORDER BY knn.distance LIMIT ?
                """, (sqlite_vec.serialize_float32(embedding), int(k) + 1, user_id,
                      *([contact_id] if contact_id is not None else []), user_id, exclude_id, int(k))).fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logger.error(f"failed searching conversation summaries: {e}")
        return []

    def get_message_count_by_conversation(self, conversation_id: int):
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT COUNT(*) FROM messages WHERE conversation_id = ?
                """, (conversation_id,))
                return cursor.fetchone()[0]
            except Exception as e:
                logger.error(f"failed returning message count: {e}")
                return 0

    def get_messages_by_conversation(self, conversation_id: int, max_messages: int):
        with self.get_connection() as conn:
            try:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
            
                cursor.execute("""
                    SELECT *
                    FROM (
                        SELECT id, role, name, content, timestamp, sources, data
                        FROM messages
                        WHERE conversation_id = ?
                        ORDER BY timestamp DESC
                        LIMIT ?
                    )
                    ORDER BY timestamp ASC;
                """, (conversation_id, max_messages))

                messages = [dict(row) for row in cursor.fetchall()]
                for message in messages:
                    message["sources"] = json.loads(message["sources"]) if message["sources"] else []
                    message["data"] = json.loads(message["data"]) if message["data"] else {}
                return messages
            except Exception as e:
                logger.error(f"failed returning messages: {e}")         

    def add_message(self, conversation_id: int, role: str, content: str, name: str) -> int:
        valid_roles = {"user", "assistant", "system", "error"}

        if role not in valid_roles:
            logger.error(f"Invalid role: {role}")
            return None

        with self.get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute("""
                INSERT INTO messages (conversation_id, role, name, content)
                VALUES (?, ?, ?, ?)
            """, (conversation_id, role, name, content))

            return cursor.lastrowid    
        
    def update_message(self, message_id: int, role: str, content: str, name: str) -> bool:
        valid_roles = {"user", "assistant", "system", "error"}

        if role not in valid_roles:
            logger.error(f"Invalid role: {role}")
            return None

        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    UPDATE messages 
                    SET role = ?, name = ?, content = ?
                    WHERE id = ?
                """, (role, name, content, message_id))

                conn.commit()

                return cursor.rowcount > 0  # True if a row was updated       

            except Exception as e:
                logger.error(f"updating message: {e}")

        return False

    def append_to_message(self, message_id: int, content: str) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    UPDATE messages 
                    SET content = COALESCE(content, '') || ?
                    WHERE id = ?
                """, (content, message_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"appending to message: {e}")
        return False

    def set_message_content(self, message_id: int, content: str) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("UPDATE messages SET content = ? WHERE id = ?", (content, message_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"setting message content: {e}")
        return False

    def delete_message(self, message_id: int) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM messages WHERE id = ?", (message_id,))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"deleting message: {e}")
        return False

    def set_message_sources(self, message_id: int, sources: list) -> bool:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("UPDATE messages SET sources = ? WHERE id = ?", (json.dumps(sources), message_id))
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"setting message sources: {e}")
        return False

    def set_message_data(self, message_id: int, kind: str, value) -> bool:
        """stores value under kind in the data of message_id ({kind: value}, the other kinds stay). a tool's poll, map or price
        ranking: a new kind needs no schema change, the client shows the kinds it knows (Tool.show_data)"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                self._set_message_data(cursor, message_id, kind, value)
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                logger.error(f"setting message data {kind}: {e}")
        return False

    @staticmethod
    def _set_message_data(cursor, message_id: int, kind: str, value) -> None:
        """merges {kind: value} into the data of message_id in one statement, a parallel call for another kind is kept"""
        if not kind.isidentifier():
            raise ValueError(f"not a kind of message data: {kind}")
        cursor.execute("UPDATE messages SET data = json_set(COALESCE(data, '{}'), ?, json(?)) WHERE id = ?",
                       (f"$.{kind}", json.dumps(value), message_id))

    @staticmethod
    def _message_data(cursor, message_id: int, conversation_id: int) -> dict:
        """the data of message_id in conversation_id, {} if it has none or is not there"""
        row = cursor.execute("SELECT data FROM messages WHERE id = ? AND conversation_id = ?", (message_id, conversation_id)).fetchone()
        return json.loads(row[0]) if row and row[0] else {}

    def answer_poll(self, message_id: int, conversation_id: int, chosen: list) -> list | None:
        """stores the user's choice in the open poll of message_id (in conversation_id). the valid choices in option order,
        None if there is no open poll or no valid choice (single mode: exactly one)"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                poll = self._message_data(cursor, message_id, conversation_id).get("poll")
                if not isinstance(poll, dict) or poll.get("chosen"):
                    return None
                chosen = [option for option in poll["options"] if option in chosen]
                if not chosen or (poll["mode"] == "single" and len(chosen) != 1):
                    return None
                poll["chosen"] = chosen
                self._set_message_data(cursor, message_id, "poll", poll)
                conn.commit()
                return chosen
            except Exception as e:
                logger.error(f"answering poll: {e}")
        return None

    def add_message_file(self, user_id: int, conversation_id: int, message_id: int, real_name: str,
                         stored_name: str, file_type: str, file_size: int, parent_id: int = None) -> int:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO message_files
                    (user_id, conversation_id, message_id, real_name, stored_name, file_type, file_size, parent_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (user_id, conversation_id, message_id, real_name, stored_name, file_type, file_size, parent_id))
                conn.commit()
                return cursor.lastrowid
            except Exception as e:
                logger.error(f"failed adding message file {real_name} for message {message_id}: {e}")
        return -1

    def get_message_file(self, message_id: int, stored_name: str) -> dict | None:
        """the downloadable row with this hashed name"""
        with self.get_connection() as conn:
            try:
                row = conn.execute("""
                    SELECT id, user_id, conversation_id, message_id, real_name, stored_name, file_type, file_size, parent_id
                    FROM message_files
                    WHERE message_id = ? AND stored_name = ? AND parent_id IS NULL
                """, (message_id, stored_name)).fetchone()
                return dict(row) if row else None
            except Exception as e:
                logger.error(f"failed reading message file {stored_name}: {e}")
        return None

    def get_message_files_for_messages(self, message_ids: list[int]) -> dict[int, list]:
        if not message_ids:
            return {}
        marks = ",".join("?" for _ in message_ids)
        with self.get_connection() as conn:
            try:
                rows = conn.execute(f"""
                    SELECT id, user_id, conversation_id, message_id, real_name, stored_name, file_type, file_size, parent_id
                    FROM message_files WHERE message_id IN ({marks}) ORDER BY id
                """, message_ids).fetchall()
                grouped = {}
                for row in rows:
                    grouped.setdefault(row["message_id"], []).append(dict(row))
                return grouped
            except Exception as e:
                logger.error(f"failed reading message files: {e}")
        return {}

    def add_attachment(self, message_id: int, file_name: str, file_url: str, file_type: str, file_size: int) -> int:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    INSERT INTO attachments (message_id, file_name, file_url, file_type, file_size)
                    VALUES (?, ?, ?, ?, ?)
                """, (message_id, file_name, file_url, file_type, file_size))

                conn.commit()
                return cursor.lastrowid

            except Exception as e:
                logger.error(f"Failed adding attachment for message {message_id}: {e}")
        
        return -1
    
    def set_attachment_size(self, file_url: str, file_size: int) -> int:
        """the size of the attachments of file_url, for images attached before they exist (ImageTool). returns how many"""
        with self.get_connection() as conn:
            try:
                cursor = conn.execute("UPDATE attachments SET file_size = ? WHERE file_url = ?", (file_size, file_url))
                conn.commit()
                return cursor.rowcount
            except Exception as e:
                logger.error(f"failed setting the size of {file_url}: {e}")
        return 0

    def get_attachments_for_message(self, message_id: int) -> list:
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()

                cursor.execute("""
                    SELECT id, file_name, file_url, file_type, file_size
                    FROM attachments
                    WHERE message_id = ?
                """, (message_id,))

                rows = cursor.fetchall()

                return [
                    {
                        "id": row[0],
                        "file_name": row[1],
                        "file_url": row[2],
                        "file_type": row[3],
                        "file_size": row[4],
                    }
                    for row in rows
                ]

            except Exception as e:
                logger.error(f"Failed fetching attachments for message {message_id}: {e}")
        
        return []    

    def get_attachments_for_messages(self, message_ids: list[int]) -> dict[int, list]:
        """attachments of many messages in one query: message id -> list shaped like get_attachments_for_message"""
        if not message_ids:
            return {}
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                placeholders = ",".join("?" * len(message_ids))
                cursor.execute(f"""
                    SELECT message_id, id, file_name, file_url, file_type, file_size
                    FROM attachments
                    WHERE message_id IN ({placeholders})
                    ORDER BY id
                """, message_ids)

                attachments = {}
                for row in cursor.fetchall():
                    attachments.setdefault(row[0], []).append({
                        "id": row[1],
                        "file_name": row[2],
                        "file_url": row[3],
                        "file_type": row[4],
                        "file_size": row[5],
                    })
                return attachments

            except Exception as e:
                logger.error(f"Failed fetching attachments for messages: {e}")

        return {}

    # ---- voices ---------------------------------------------------------
    # the wav file lives in VOICES_DIR/<file_key>, the row only knows the file key

    VOICES_DIR = Path("/hub/voices")

    def add_voice(self, user_id: int, sample_rate: int, duration: float, contact_id: int | None = None, file_key: str | None = None, content_hash: str | None = None, predefined_id: str = "") -> str | None:
        """inserts a voice row and returns its uuid, or None on failure. file_key defaults to <uuid>.wav"""
        voice_id = str(uuid.uuid4())
        file_key = file_key or f"{voice_id}.wav"
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO voices (id, user_id, contact_id, file_key, sample_rate, duration, content_hash, predefined_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (voice_id, user_id, contact_id, file_key, sample_rate, duration, content_hash, predefined_id))
                conn.commit()
                return voice_id

            except Exception as e:
                logger.error(f"failed adding voice for user {user_id}: {e}")

        return None

    def find_voice_by_hash(self, user_id: int, content_hash: str, predefined_id: str = "") -> str | None:
        """returns the id of a voice of this user with the same sha256 and the same origin, or None.
        an upload ("") never reuses a predefined voice row and the other way round, even if the bytes are equal"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id FROM voices WHERE user_id = ? AND content_hash = ? AND predefined_id = ? LIMIT 1",
                    (user_id, content_hash, predefined_id),
                )
                row = cursor.fetchone()
                return row["id"] if row else None
            except Exception as e:
                logger.error(f"failed looking up voice hash for user {user_id}: {e}")
        return None

    def find_user_voice(self, user_id: int, value: str) -> str | None:
        """id of this user's voice whose id or sha256 content hash is value, or None. an exact id wins"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id FROM voices WHERE user_id = ? AND (id = ? OR content_hash = ?) ORDER BY id = ? DESC LIMIT 1",
                    (user_id, value, value, value),
                )
                row = cursor.fetchone()
                return row["id"] if row else None
            except Exception as e:
                logger.error(f"failed looking up voice {value} for user {user_id}: {e}")
        return None

    def find_predefined_voice(self, user_id: int, predefined_id: str) -> str | None:
        """id of the user's stored copy of a predefined voice, or None"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id FROM voices WHERE user_id = ? AND predefined_id = ? LIMIT 1
                """, (user_id, predefined_id))
                row = cursor.fetchone()
                return row["id"] if row else None
            except Exception as e:
                logger.error(f"failed looking up predefined voice {predefined_id} for user {user_id}: {e}")
        return None

    def remove_voice(self, voice_id: str, user_id: int | None = None) -> bool:
        """deletes the voice row and its wav file. with user_id only a voice owned by that user is removed"""
        with self.get_connection() as conn:
            try:
                cursor = conn.cursor()
                if user_id is None:
                    cursor.execute("SELECT file_key FROM voices WHERE id = ?", (voice_id,))
                else:
                    cursor.execute("SELECT file_key FROM voices WHERE id = ? AND user_id = ?", (voice_id, user_id))
                row = cursor.fetchone()
                if not row:
                    logger.warning(f"voice {voice_id} not found")
                    return False

                cursor.execute("DELETE FROM voices WHERE id = ?", (voice_id,))
                conn.commit()

            except Exception as e:
                logger.error(f"failed removing voice {voice_id}: {e}")
                return False

        # file is removed after the row, a leftover file is harmless, a row without file is not
        try:
            (self.VOICES_DIR / row["file_key"]).unlink(missing_ok=True)
        except Exception as e:
            logger.error(f"failed deleting voice file {row['file_key']}: {e}")

        return True


    ########### invites
    @staticmethod
    def _now() -> str:
        # one fixed format so expiry strings compare correctly as text
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create_invite(self, created_by: str | None = None, email: str | None = None, expires_in_days: float | None = 7, max_uses: int = 1, nsfw_allowed: bool = False,
                      cameras_allowed: bool = False, surveillance_allowed: bool = False, surveillance_manage_allowed: bool = False) -> str:
        """
        Creates an invite and returns the plain token. Only its hash is stored.
        nsfw_allowed: the invited user may use NSFW settings (default off = SFW only)
        cameras_allowed / surveillance_allowed: the invited user may use the cameras / the surveillance tool (default off)
        surveillance_manage_allowed: the invited user may change the surveillance (COD-95, default off)
        """
        token = secrets.token_urlsafe(24)
        expires_at = None
        if expires_in_days is not None:
            expires_at = (datetime.now(timezone.utc) + timedelta(days=expires_in_days)).isoformat(timespec="seconds")

        with self.get_connection() as conn:
            conn.execute(
                "INSERT INTO invites (token_hash, created_by, email, expires_at, max_uses, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self._hash_token(token), created_by, email.lower() if email else None, expires_at, max_uses, 1 if nsfw_allowed else 0,
                 1 if cameras_allowed else 0, 1 if surveillance_allowed else 0, 1 if surveillance_manage_allowed else 0)
            )
        logger.info(f"invite created by {created_by or 'no name'}")
        return token

    def get_invites(self) -> list:
        with self.get_connection() as conn:
            cursor = conn.execute(
                "SELECT id, created_by, email, expires_at, max_uses, uses, used_at, used_by, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed, created_at "
                "FROM invites ORDER BY id"
            )
            return [dict(row) for row in cursor.fetchall()]

    def remove_invite(self, invite_id: int) -> bool:
        with self.get_connection() as conn:
            cursor = conn.execute("DELETE FROM invites WHERE id = ?", (invite_id,))
            return cursor.rowcount > 0

    # Hub Management: change the NSFW permission after creation
    def set_invite_nsfw(self, invite_id: int, nsfw_allowed: bool) -> bool:
        """only affects users who sign up with this invite from now on. False if the invite doesn't exist."""
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE invites SET nsfw_allowed = ? WHERE id = ?", (1 if nsfw_allowed else 0, invite_id))
            return cursor.rowcount > 0

    def _set_user_access(self, column: str, username: str, allowed: bool) -> bool:
        """a user's nsfw_allowed or CAMERA_PERMISSIONS column. a change logs the user out everywhere: their session version
        goes up (access tokens of the old one are refused, open websockets are closed by the hub) and their refresh tokens
        go, so the apps return to the login and show the new access. no change (already that value) logs nobody out.
        False if the user doesn't exist"""
        assert column == "nsfw_allowed" or column in self.CAMERA_PERMISSIONS
        with self.get_connection() as conn:
            row = conn.execute(f"SELECT id, {column} FROM users WHERE username = ?", (username,)).fetchone()
            if not row:
                return False
            if bool(row[column]) != allowed:
                conn.execute(f"UPDATE users SET {column} = ?, session_version = session_version + 1 WHERE id = ?", (1 if allowed else 0, row["id"]))
                conn.execute("DELETE FROM refresh_tokens WHERE user_id = ?", (row["id"],))
            return True

    def set_user_nsfw(self, username: str, nsfw_allowed: bool) -> bool:
        """a change logs the user out (_set_user_access). False if the user doesn't exist."""
        return self._set_user_access("nsfw_allowed", username, nsfw_allowed)

    def _set_permission(self, table: str, key: str, value, column: str, allowed: bool) -> bool:
        """a permission column (CAMERA_PERMISSIONS) of an invite (by id, users: _set_user_access). False if it doesn't exist"""
        assert column in self.CAMERA_PERMISSIONS
        with self.get_connection() as conn:
            cursor = conn.execute(f"UPDATE {table} SET {column} = ? WHERE {key} = ?", (1 if allowed else 0, value))
            return cursor.rowcount > 0

    def set_user_cameras(self, username: str, allowed: bool) -> bool:
        """#273 the user may use the cameras. the hub checks it on every request, a change logs the user out (_set_user_access)"""
        return self._set_user_access("cameras_allowed", username, allowed)

    def set_user_surveillance(self, username: str, allowed: bool) -> bool:
        """#273 the user may use the surveillance tool (and so the cameras)"""
        return self._set_user_access("surveillance_allowed", username, allowed)

    def set_user_surveillance_manage(self, username: str, allowed: bool) -> bool:
        """COD-95 the user may change the surveillance (and so use the surveillance tool and the cameras)"""
        return self._set_user_access("surveillance_manage_allowed", username, allowed)

    def set_invite_cameras(self, invite_id: int, allowed: bool) -> bool:
        """#273 only affects users who sign up with this invite from now on"""
        return self._set_permission("invites", "id", invite_id, "cameras_allowed", allowed)

    def set_invite_surveillance(self, invite_id: int, allowed: bool) -> bool:
        return self._set_permission("invites", "id", invite_id, "surveillance_allowed", allowed)

    def set_invite_surveillance_manage(self, invite_id: int, allowed: bool) -> bool:
        return self._set_permission("invites", "id", invite_id, "surveillance_manage_allowed", allowed)

    def user_is_admin(self, username: str) -> bool:
        """#326 True if the user may open Hub Management. Unknown user = False. A hub whose users were all made after
        its start without an admin (e.g. signups before the first-run setup) makes its oldest user the admin here, so
        nobody is locked out of Hub Management."""
        with self.get_connection() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE is_admin = 1 LIMIT 1").fetchone():
                conn.execute("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users WHERE no_password = 0)")
                conn.commit()
            row = conn.execute("SELECT is_admin FROM users WHERE username = ?", (username,)).fetchone()
            return bool(row and row["is_admin"])

    def set_user_admin(self, username: str, is_admin: bool) -> bool:
        """#326 the user may open Hub Management. Unlike the app permissions this does not log the user out of the apps.
        False if the user doesn't exist."""
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE users SET is_admin = ? WHERE username = ?", (1 if is_admin else 0, username))
            conn.commit()
            return cursor.rowcount > 0

    def count_admins(self) -> int:
        """#326 how many users may open Hub Management"""
        with self.get_connection() as conn:
            return conn.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1").fetchone()[0]

    def get_users_admin(self) -> list:
        """users with their NSFW and camera permissions, for Hub Management only (not exposed to the apps)"""
        with self.get_connection() as conn:
            cursor = conn.execute("SELECT id, username, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed, is_admin, no_password, created_at FROM users ORDER BY id")
            return [dict(row) for row in cursor.fetchall()]

    def hub_stats(self, active_minutes: int = 24 * 60) -> dict:
        """counts for Hub Management: running agent jobs, users, users active in the last active_minutes.
        active = wrote a message, logged in or refreshed their login in that time (an open app that only reads is not seen)"""
        since = datetime.now(timezone.utc) - timedelta(minutes=active_minutes)
        since_message = since.strftime("%Y-%m-%d %H:%M:%S")       # messages.timestamp: CURRENT_TIMESTAMP format
        since_token = since.isoformat(timespec="seconds")          # refresh_tokens: isoformat with +00:00
        with self.get_connection() as conn:
            agents = conn.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('initializing', 'running')").fetchone()[0]
            users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            active = conn.execute("""
                SELECT COUNT(*) FROM users u WHERE EXISTS (
                    SELECT 1 FROM messages m JOIN conversations c ON c.id = m.conversation_id
                    WHERE c.user_id = u.id AND m.role = 'user' AND m.timestamp >= ?
                ) OR EXISTS (
                    SELECT 1 FROM refresh_tokens t WHERE t.user_id = u.id AND (t.created_at >= ? OR t.last_used_at >= ?)
                )""", (since_message, since_token, since_token)).fetchone()[0]
        return {"running_agent_jobs": agents, "users": users, "active_users": active}

    def cameras_online(self) -> int:
        """#273 the cameras that are streaming now: enabled, their streams resolved (status ok) and no feed interruption
        or camera down event that goes on (ended_at IS NULL, also when it is suppressed)"""
        with self.get_connection() as conn:
            return conn.execute("""
                SELECT COUNT(*) FROM cameras c WHERE c.enabled = 1 AND c.status = 'ok' AND NOT EXISTS (
                    SELECT 1 FROM camera_events e WHERE e.camera_id = c.id AND e.ended_at IS NULL
                    AND e.kind IN ('feed_interrupted', 'camera_down')
                )""").fetchone()[0]

    def create_user_with_invite(self, username: str, passwd: str, token: str, email: str | None = None) -> tuple[int | None, str | None]:
        """
        Redeems an invite and creates the user in one transaction.
        Returns (user_id, None) on success or (None, reason) on failure.
        If the user can't be created the invite use is rolled back.
        """
        now = self._now()
        conn = self.get_connection()
        try:
            # take the write lock up front so two signups can't redeem the last use at once
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, email, expires_at, max_uses, uses, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed FROM invites WHERE token_hash = ?",
                (self._hash_token(token),)
            ).fetchone()

            if row is None:
                reason = "unknown"
            elif row["expires_at"] is not None and row["expires_at"] <= now:
                reason = "expired"
            elif row["uses"] >= row["max_uses"]:
                reason = "exhausted"
            elif row["email"] is not None and (email or "").lower() != row["email"]:
                reason = "email mismatch"
            else:
                reason = None

            if reason:
                conn.rollback()
                return None, reason

            try:
                # the user gets the invite's NSFW permission (0 = SFW only) and camera permissions
                cursor = conn.execute(
                    "INSERT INTO users (username, password, nsfw_allowed, cameras_allowed, surveillance_allowed, surveillance_manage_allowed) VALUES (?, ?, ?, ?, ?, ?)",
                    (username, passwd, 1 if row["nsfw_allowed"] else 0, 1 if row["cameras_allowed"] else 0, 1 if row["surveillance_allowed"] else 0,
                     1 if row["surveillance_manage_allowed"] else 0)
                )
            except sqlite3.IntegrityError:
                conn.rollback()
                return None, "username exists"

            user_id = cursor.lastrowid
            conn.execute(
                "UPDATE invites SET uses = uses + 1, used_at = ?, used_by = ? WHERE id = ?",
                (now, user_id, row["id"])
            )
            conn.commit()
            logger.info(f"created user via invite {row['id']}")
            return user_id, None
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    ########### user settings

    def get_user_timezone(self, user_id: int) -> str | None:
        with self.get_connection() as conn:
            row = conn.execute("SELECT timezone FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["timezone"] if row and row["timezone"] else None

    def get_device_timezone(self, user_id: int) -> str | None:
        """the timezone of the device the user logged in with last (set_device_timezone), None if none sent one"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT device_timezone FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["device_timezone"] if row and row["device_timezone"] else None

    def set_device_timezone(self, user_id: int, timezone: str) -> bool:
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO user_settings (user_id, device_timezone) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET device_timezone = excluded.device_timezone
            """, (user_id, timezone))
            conn.commit()
            return cursor.rowcount == 1

    def set_user_timezone(self, user_id: int, timezone: str | None) -> bool:
        """the timezone the user chose, None clears it (their device's counts again, get_device_timezone)"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO user_settings (user_id, timezone) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET timezone = excluded.timezone
            """, (user_id, timezone))
            conn.commit()
            return cursor.rowcount == 1

    def get_user_location(self, user_id: int) -> str | None:
        """#265 manual location override for local web searches, None if not set"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT location FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["location"] if row and row["location"] else None

    def set_user_location(self, user_id: int, location: str | None) -> bool:
        """#265 manual location override for local web searches, None clears it (device_location counts again)"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO user_settings (user_id, location) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET location = excluded.location
            """, (user_id, location or None))
            conn.commit()
            return cursor.rowcount == 1

    def get_device_location(self, user_id: int) -> str | None:
        """#265 resolved locality from the user's phone GPS, None if none was sent"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT device_location FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["device_location"] if row and row["device_location"] else None

    def set_device_location(self, user_id: int, location: str | None) -> bool:
        """#265 stores or clears the resolved phone GPS locality"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO user_settings (user_id, device_location) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET device_location = excluded.device_location
            """, (user_id, location or None))
            conn.commit()
            return cursor.rowcount == 1

    def get_user_tts_voice(self, user_id: int) -> str | None:
        """the voice uuid the user chose for the text_to_speech tool, None: the contact's voice"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT tts_voice FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["tts_voice"] if row and row["tts_voice"] else None

    def set_user_tts_voice(self, user_id: int, voice: str | None) -> bool:
        """voice: one of the user's voice uuids (the caller checks), None: back to the contact's voice"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO user_settings (user_id, tts_voice) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET tts_voice = excluded.tts_voice
            """, (user_id, voice or None))
            conn.commit()
            return cursor.rowcount == 1

    def get_user_github_token(self, user_id: int) -> str | None:
        """#335 server-side GitHub token for the user's dedicated agent account, None if not configured.
        never return this value from any HTTP endpoint or inject it into SandboxContainer"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT github_token FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["github_token"] if row and row["github_token"] else None

    def has_user_github_token(self, user_id: int) -> bool:
        """#335 whether the user has a server-side agent GitHub token configured"""
        return self.get_user_github_token(user_id) is not None

    def set_user_github_token(self, user_id: int, token: str | None) -> bool:
        """#335 stores or clears (None/blank) the user's server-side agent GitHub token"""
        cleaned = (token or "").strip() or None
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO user_settings (user_id, github_token) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET github_token = excluded.github_token
            """, (user_id, cleaned))
            conn.commit()
            return cursor.rowcount == 1

    def get_user_profile_image_key(self, user_id: int) -> str | None:
        """the current profile image file key, None if the user has none"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT profile_image_key FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return row["profile_image_key"] if row and row["profile_image_key"] else None

    def get_current_user_profile_image_key(self, user_id: int, image_dir: str = "/hub/images") -> str:
        """file key of the user's current profile image if the file exists, otherwise "".
        same existence check as get_current_profile_image_key: a lost upload or a key not on disk is skipped,
        so image generation can run without a face reference"""
        file_key = self.get_user_profile_image_key(user_id)
        if file_key and "/" not in file_key and (Path(image_dir) / file_key).is_file():
            return file_key
        return ""

    def set_user_profile_image_key(self, user_id: int, file_key: str | None) -> str | None:
        """sets the current profile image (None clears it). returns the previous key, if any"""
        with self.get_connection() as conn:
            row = conn.execute("SELECT profile_image_key FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            previous = row["profile_image_key"] if row and row["profile_image_key"] else None
            conn.execute("""
                INSERT INTO user_settings (user_id, profile_image_key) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET profile_image_key = excluded.profile_image_key
            """, (user_id, file_key))
            conn.commit()
            return previous

    ########### companion calendar

    # only rows of contacts that are still companions fire
    _COMPANION = "json_extract(c.profile, '$.companion') = 1"
    TASK_KIND = "task"     # #170 the rows of the user's tasks, the others are the companion's own life
    SURVEILLANCE_KIND = "surveillance"     # #273 a camera event for the companion (SurveillanceJob), no part of its own day
    EMAIL_KIND = "email"                  # #338 a new email for the companion (IncomingJob), no part of its own day
    MATRIX_KIND = "matrix"                # #339 a new Matrix message for the companions (IncomingJob), no part of its own day

    def set_contact_companion(self, user_id: int, contact_id: int, enabled: bool) -> bool:
        """the companion flag lives in the profile. switching it off drops the calendar, on again seeds a new one"""
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE contacts SET profile = json_set(profile, '$.companion', json(?)) WHERE id = ? AND user_id = ?",
                                  ("true" if enabled else "false", contact_id, user_id))
            if cursor.rowcount == 1 and not enabled:
                conn.execute("DELETE FROM companion_calendar WHERE contact_id = ?", (contact_id,))
            conn.commit()
            return cursor.rowcount == 1

    def is_companion(self, contact_id: int) -> bool:
        with self.get_connection() as conn:
            return conn.execute(f"SELECT 1 FROM contacts c WHERE c.id = ? AND {self._COMPANION}", (contact_id,)).fetchone() is not None

    def drop_inactive_companion_rows(self) -> int:
        """the calendars of contacts that are no companions (anymore), e.g. the flag was edited in the db"""
        with self.get_connection() as conn:
            cursor = conn.execute(f"""
                DELETE FROM companion_calendar WHERE contact_id NOT IN (SELECT c.id FROM contacts c WHERE {self._COMPANION})
            """)
            conn.commit()
            return cursor.rowcount

    def last_companion_run(self, contact_id: int) -> str | None:
        """when the companion's last pass ran (missed rows don't count)"""
        with self.get_connection() as conn:
            return conn.execute("SELECT MAX(fired_at) FROM companion_calendar WHERE contact_id = ?", (contact_id,)).fetchone()[0]

    def unseeded_companions(self) -> list[dict]:
        """companions without a calendar yet (the user's tasks and camera events don't count): id, user_id"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""
                SELECT c.id, c.user_id FROM contacts c
                WHERE {self._COMPANION} AND NOT EXISTS (SELECT 1 FROM companion_calendar r WHERE r.contact_id = c.id AND r.kind NOT IN (?, ?, ?, ?))
            """, (self.TASK_KIND, self.SURVEILLANCE_KIND, self.EMAIL_KIND, self.MATRIX_KIND)).fetchall()
            return [dict(row) for row in rows]

    def surveillance_users(self) -> list[int]:
        """#287 the ids of the users who may use the surveillance tool (they hear of the alarms, CameraBroker._alert)"""
        with self.get_connection() as conn:
            rows = conn.execute("SELECT id FROM users WHERE surveillance_allowed = 1 OR surveillance_manage_allowed = 1 ORDER BY id")
            return [row["id"] for row in rows]

    def companions(self) -> list[dict]:
        """#339 the contacts that are companions: id, user_id (MatrixWatcher tells them of new Matrix messages)"""
        with self.get_connection() as conn:
            rows = conn.execute(f"SELECT c.id, c.user_id FROM contacts c WHERE {self._COMPANION} ORDER BY c.id").fetchall()
            return [dict(row) for row in rows]

    def companion_email_accounts(self) -> list[dict]:
        """#338 the companions with a Proton Mail account of their own (contact_email_accounts, address and Bridge
        password set): contact_id, user_id, address, password, imap_host, imap_port, smtp_host, smtp_port.
        internal, holds the Bridge passwords (EmailWatcher)"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""
                SELECT a.* FROM contact_email_accounts a JOIN contacts c ON c.id = a.contact_id
                WHERE {self._COMPANION} AND a.address != '' AND a.password != '' ORDER BY a.contact_id
            """).fetchall()
            return [dict(row) for row in rows]

    def surveillance_companions(self) -> list[dict]:
        """#273 the companions that hear of the camera events (companion_settings.surveillance_events on) of users who may
        use the surveillance tool: id, user_id"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""
                SELECT c.id, c.user_id FROM contacts c JOIN users u ON u.id = c.user_id
                WHERE {self._COMPANION} AND (u.surveillance_allowed = 1 OR u.surveillance_manage_allowed = 1)
                AND json_extract(c.profile, '$.companion_settings.surveillance_events') = 'on' ORDER BY c.id
            """).fetchall()
            return [dict(row) for row in rows]

    def add_companion_row(self, contact_id: int, due_at: str, kind: str, note: str = "", recurrence: str = "",
                          alarm: bool = False, conversation_id: int | None = None) -> int:
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO companion_calendar (contact_id, due_at, kind, note, recurrence, alarm, conversation_id) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (contact_id, due_at, kind, note, recurrence, int(bool(alarm)), conversation_id))
            conn.commit()
            return cursor.lastrowid

    def due_companion_rows(self, now: str) -> list[dict]:
        """pending rows due at or before now, oldest first, with the contact's user_id"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""
                SELECT r.*, c.user_id FROM companion_calendar r JOIN contacts c ON c.id = r.contact_id
                WHERE r.status = 'pending' AND r.due_at <= ? AND {self._COMPANION}
                ORDER BY r.due_at, r.id
            """, (now,)).fetchall()
            return [dict(row) for row in rows]

    def next_companion_due(self) -> str | None:
        with self.get_connection() as conn:
            row = conn.execute(f"""
                SELECT MIN(r.due_at) AS due_at FROM companion_calendar r JOIN contacts c ON c.id = r.contact_id
                WHERE r.status = 'pending' AND {self._COMPANION}
            """).fetchone()
            return row["due_at"]

    def finish_companion_row(self, row_id: int, status: str, fired_at: str, result: str = "", message_id: int | None = None, next_due: str | None = None) -> bool:
        """next_due re-arms a recurring row (it stays pending), otherwise the row gets status.
        fired_at None (a missed row): the last run stays as it was"""
        with self.get_connection() as conn:
            if fired_at is None:
                cursor = conn.execute("UPDATE companion_calendar SET status = ?, due_at = COALESCE(?, due_at) WHERE id = ?",
                                      ("pending" if next_due else status, next_due, row_id))
                conn.commit()
                return cursor.rowcount == 1
            cursor = conn.execute("""
                UPDATE companion_calendar SET status = ?, due_at = COALESCE(?, due_at), fired_at = ?, result = ?, message_id = ?
                WHERE id = ?
            """, ("pending" if next_due else status, next_due, fired_at, result, message_id, row_id))
            conn.commit()
            return cursor.rowcount == 1

    def get_companion_day(self, contact_id: int, start: str, end: str) -> list[dict]:
        """the companion's own rows due or fired in [start, end), in time order (not the user's tasks)"""
        with self.get_connection() as conn:
            rows = conn.execute("""
                SELECT * FROM companion_calendar WHERE contact_id = ? AND kind != ?
                AND ((due_at >= ? AND due_at < ?) OR (fired_at >= ? AND fired_at < ?))
                ORDER BY COALESCE(fired_at, due_at), id
            """, (contact_id, self.TASK_KIND, start, end, start, end)).fetchall()
            return [dict(row) for row in rows]

    def last_companion_result(self, contact_id: int, kind: str) -> str:
        with self.get_connection() as conn:
            row = conn.execute("""
                SELECT result FROM companion_calendar WHERE contact_id = ? AND kind = ? AND fired_at IS NOT NULL AND result != ''
                ORDER BY fired_at DESC LIMIT 1
            """, (contact_id, kind)).fetchone()
            return row["result"] if row else ""

    def count_companion_messages(self, contact_id: int, since: str) -> int:
        """proactive messages sent since (the user's tasks are no proactive messages)"""
        with self.get_connection() as conn:
            row = conn.execute("""
                SELECT COUNT(*) FROM companion_calendar WHERE contact_id = ? AND message_id IS NOT NULL AND fired_at >= ? AND kind != ?
            """, (contact_id, since, self.TASK_KIND)).fetchone()
            return row[0]

    def count_pending_companion_rows(self, contact_id: int) -> int:
        with self.get_connection() as conn:
            row = conn.execute("SELECT COUNT(*) FROM companion_calendar WHERE contact_id = ? AND status = 'pending' AND recurrence = '' AND kind != ?",
                               (contact_id, self.TASK_KIND)).fetchone()
            return row[0]

    def has_companion_row(self, contact_id: int, due_at: str, kind: str, note: str) -> bool:
        """the same kind at the same time, or the same kind and note still pending: models like to plan things twice"""
        with self.get_connection() as conn:
            row = conn.execute("""
                SELECT 1 FROM companion_calendar WHERE contact_id = ? AND kind = ? AND (due_at = ? OR (status = 'pending' AND note = ?))
            """, (contact_id, kind, due_at, note)).fetchone()
            return row is not None

    COMPANION_LOG_KEEP = 50

    def add_companion_log(self, contact_id: int, at: str, record: dict) -> int:
        with self.get_connection() as conn:
            cursor = conn.execute("INSERT INTO companion_log (contact_id, at, record) VALUES (?, ?, ?)",
                                  (contact_id, at, json.dumps(record, ensure_ascii=False)))
            conn.execute("""
                DELETE FROM companion_log WHERE contact_id = ? AND id NOT IN
                (SELECT id FROM companion_log WHERE contact_id = ? ORDER BY id DESC LIMIT ?)
            """, (contact_id, contact_id, self.COMPANION_LOG_KEEP))
            conn.commit()
            return cursor.lastrowid

    def get_companion_log(self, contact_id: int | None = None, limit: int = 20) -> list[dict]:
        """the last entries, oldest first, of one contact or of all"""
        with self.get_connection() as conn:
            rows = conn.execute("""
                SELECT * FROM companion_log WHERE ? IS NULL OR contact_id = ? ORDER BY id DESC LIMIT ?
            """, (contact_id, contact_id, limit)).fetchall()
            return [{**dict(row), "record": json.loads(row["record"])} for row in reversed(rows)]

    def companion_contacts(self, user_name: str | None = None, contact_id: int | None = None) -> list[dict]:
        """one contact, all contacts of a user, or else the companions and contacts with a companion log"""
        with self.get_connection() as conn:
            rows = conn.execute(f"""
                SELECT c.id, c.name, c.user_id, u.username, {self._COMPANION} AS companion,
                    (SELECT COUNT(*) FROM companion_calendar r WHERE r.contact_id = c.id AND r.status = 'pending') AS pending,
                    (SELECT MAX(at) FROM companion_log l WHERE l.contact_id = c.id) AS last_pass
                FROM contacts c JOIN users u ON u.id = c.user_id
                WHERE CASE WHEN ? IS NOT NULL THEN c.id = ? WHEN ? IS NOT NULL THEN u.username = ?
                    ELSE {self._COMPANION} OR EXISTS (SELECT 1 FROM companion_log l WHERE l.contact_id = c.id) END
                ORDER BY c.id
            """, (contact_id, contact_id, user_name, user_name)).fetchall()
            return [dict(row) for row in rows]

    def pending_companion_rows(self, contact_id: int) -> list[dict]:
        with self.get_connection() as conn:
            rows = conn.execute("SELECT * FROM companion_calendar WHERE contact_id = ? AND status = 'pending' ORDER BY due_at, id",
                                (contact_id,)).fetchall()
            return [dict(row) for row in rows]

    ########### #170 the user's tasks: rows of kind TASK_KIND in the companion calendar, see app.companion.user_tasks

    def get_tasks(self, user_id: int, contact_id: int | None = None, task_id: int | None = None) -> list[dict]:
        """the user's open (pending) tasks, all, of one contact or one, next first, with contact_name"""
        with self.get_connection() as conn:
            rows = conn.execute("""
                SELECT r.*, c.name AS contact_name FROM companion_calendar r JOIN contacts c ON c.id = r.contact_id
                WHERE c.user_id = ? AND r.kind = ? AND r.status = 'pending' AND (? IS NULL OR r.contact_id = ?) AND (? IS NULL OR r.id = ?)
                ORDER BY r.due_at, r.id
            """, (user_id, self.TASK_KIND, contact_id, contact_id, task_id, task_id)).fetchall()
            return [dict(row) for row in rows]

    def count_tasks(self, user_id: int) -> int:
        """the user's open tasks over all contacts"""
        with self.get_connection() as conn:
            return conn.execute("""
                SELECT COUNT(*) FROM companion_calendar r JOIN contacts c ON c.id = r.contact_id
                WHERE c.user_id = ? AND r.kind = ? AND r.status = 'pending'
            """, (user_id, self.TASK_KIND)).fetchone()[0]

    def update_task(self, user_id: int, task_id: int, due_at: str, recurrence: str, note: str, alarm: bool) -> bool:
        """changes an open task of the user, False if there is none with that id"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                UPDATE companion_calendar SET due_at = ?, recurrence = ?, note = ?, alarm = ?
                WHERE id = ? AND kind = ? AND status = 'pending' AND contact_id IN (SELECT id FROM contacts WHERE user_id = ?)
            """, (due_at, recurrence, note, int(bool(alarm)), task_id, self.TASK_KIND, user_id))
            conn.commit()
            return cursor.rowcount == 1

    def adopt_tasks(self, contact_id: int, conversation_id: int) -> int:
        """the contact's open tasks without a conversation (it was deleted, or there was none) post into conversation_id"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                UPDATE companion_calendar SET conversation_id = ?
                WHERE contact_id = ? AND kind = ? AND status = 'pending' AND conversation_id IS NULL
            """, (conversation_id, contact_id, self.TASK_KIND))
            conn.commit()
            return cursor.rowcount

    def delete_task(self, user_id: int, task_id: int) -> bool:
        """cancels an open task of the user, False if there is none with that id"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                DELETE FROM companion_calendar
                WHERE id = ? AND kind = ? AND status = 'pending' AND contact_id IN (SELECT id FROM contacts WHERE user_id = ?)
            """, (task_id, self.TASK_KIND, user_id))
            conn.commit()
            return cursor.rowcount == 1


    def set_companion_row_message(self, row_id: int, message_id: int) -> bool:
        """the pass already finished; the message was posted later from a held reach-out (#167, in memory)"""
        with self.get_connection() as conn:
            cursor = conn.execute("UPDATE companion_calendar SET message_id = ? WHERE id = ?", (message_id, row_id))
            conn.commit()
            return cursor.rowcount == 1

    def last_user_message_time(self, contact_id: int) -> str | None:
        """UTC timestamp of the user's last message to this contact, any conversation"""
        with self.get_connection() as conn:
            row = conn.execute("""
                SELECT MAX(m.timestamp) FROM messages m JOIN conversations c ON c.id = m.conversation_id
                WHERE c.contact_id = ? AND m.role = 'user'
            """, (contact_id,)).fetchone()
            return row[0]


    # ---- #326 usage analytics: one row per finished LLM inference ----

    USAGE_RANGES = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "all": None}
    USAGE_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S+00:00"     # UTC, sorts as text like LlmTelemetry's created_at
    HEAVIEST_CONVERSATIONS = 50

    def _ensure_inference_usage_table(self, cursor) -> None:
        """the inference_usage table and its indexes, created when missing (additive, SCHEMA_VERSION stays)"""
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS inference_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                user_id INTEGER,
                conversation_id INTEGER,
                model TEXT NOT NULL DEFAULT '',
                llm TEXT NOT NULL DEFAULT '',
                stream INTEGER NOT NULL DEFAULT 0,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                latency_ms REAL,
                tokens_per_sec REAL,
                gpu_util_pct REAL
            )""")
        for column in ("created_at", "conversation_id", "user_id", "model"):
            cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_inference_usage_{column} ON inference_usage({column})")
        # per-host GPU, CPU and RAM utilization sampled at each inference end (one row per host and inference).
        # A separate table, so existing inference_usage rows and tables stay untouched; NULL = the host did not
        # report that value (no GPU, older agent without CPU utilization)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS inference_usage_hosts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usage_id INTEGER NOT NULL,
                node_id TEXT NOT NULL,
                hostname TEXT NOT NULL DEFAULT '',
                gpu_util_pct REAL,
                cpu_util_pct REAL,
                ram_util_pct REAL,
                ram_used_mb REAL,
                ram_total_mb REAL
            )""")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_inference_usage_hosts_usage ON inference_usage_hosts(usage_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_inference_usage_hosts_node ON inference_usage_hosts(node_id)")

    @classmethod
    def _usage_time(cls, value) -> str:
        """a timestamp as UTC text in USAGE_TIME_FORMAT (now when missing or unreadable)"""
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else datetime.now(timezone.utc)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.astimezone(timezone.utc).strftime(cls.USAGE_TIME_FORMAT)
        except (TypeError, ValueError):
            return datetime.now(timezone.utc).strftime(cls.USAGE_TIME_FORMAT)

    @staticmethod
    def _usage_int(value) -> int | None:
        try:
            return int(value) if value is not None and value != "" else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _usage_float(value) -> float | None:
        try:
            number = float(value) if value is not None else None
        except (TypeError, ValueError):
            return None
        return None if number is None or number != number else round(number, 2)

    def record_inference_usage(self, model: str = "", prompt_tokens: int = 0, completion_tokens: int = 0,
                               latency_ms: float | None = None, tokens_per_sec: float | None = None,
                               gpu_util_pct: float | None = None, created_at: str | None = None,
                               user_id: int | None = None, conversation_id: int | None = None,
                               llm: str = "", stream: bool = False) -> int | None:
        """#326 logs one finished LLM inference for the usage analytics. Without user_id, the user of conversation_id
        is used; a call without a conversation (background / system) or of a deleted conversation keeps user_id NULL.
        conversation_id -1 (no conversation) is stored as NULL. Returns the row id, None on error."""
        conversation_id = self._usage_int(conversation_id)
        if conversation_id is not None and conversation_id <= 0:
            conversation_id = None
        user_id = self._usage_int(user_id)
        prompt_tokens = max(0, self._usage_int(prompt_tokens) or 0)
        completion_tokens = max(0, self._usage_int(completion_tokens) or 0)
        try:
            with self.get_connection() as conn:
                if user_id is None and conversation_id is not None:
                    row = conn.execute("SELECT user_id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
                    user_id = row["user_id"] if row else None
                cursor = conn.execute("""
                    INSERT INTO inference_usage (created_at, user_id, conversation_id, model, llm, stream, prompt_tokens,
                                                 completion_tokens, total_tokens, latency_ms, tokens_per_sec, gpu_util_pct)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (self._usage_time(created_at), user_id, conversation_id, str(model or ""), str(llm or ""),
                      int(bool(stream)), prompt_tokens, completion_tokens, prompt_tokens + completion_tokens,
                      self._usage_float(latency_ms), self._usage_float(tokens_per_sec), self._usage_float(gpu_util_pct)))
                conn.commit()
                return cursor.lastrowid
        except Exception as e:
            logger.error(f"failed recording inference usage: {e}")
            return None

    def record_inference_usage_hosts(self, usage_id: int, hosts: list[dict]) -> int:
        """logs the per-host resource samples (node_id, hostname, gpu_util_pct, cpu_util_pct, ram_util_pct,
        ram_used_mb, ram_total_mb) taken at the end of inference usage_id. Returns how many rows were stored."""
        usage_id = self._usage_int(usage_id)
        if usage_id is None or not hosts:
            return 0
        rows = []
        for host in hosts:
            if not isinstance(host, dict) or not host.get("node_id"):
                continue
            rows.append((usage_id, str(host["node_id"]), str(host.get("hostname") or ""),
                         self._usage_float(host.get("gpu_util_pct")), self._usage_float(host.get("cpu_util_pct")),
                         self._usage_float(host.get("ram_util_pct")), self._usage_float(host.get("ram_used_mb")),
                         self._usage_float(host.get("ram_total_mb"))))
        if not rows:
            return 0
        try:
            with self.get_connection() as conn:
                conn.executemany("""
                    INSERT INTO inference_usage_hosts (usage_id, node_id, hostname, gpu_util_pct, cpu_util_pct,
                                                       ram_util_pct, ram_used_mb, ram_total_mb)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", rows)
                conn.commit()
            return len(rows)
        except Exception as e:
            logger.error(f"failed recording per-host inference usage: {e}")
            return 0

    def get_inference_usage_since(self, since: str) -> list[dict]:
        """the logged LLM inferences finished at or after since (UTC text in USAGE_TIME_FORMAT), oldest first:
        created_at, model, llm, completion_tokens, latency_ms and tokens_per_sec of each, for the Dashboard's
        24 hour LLM telemetry"""
        with self.get_connection() as conn:
            rows = conn.execute("""
                SELECT created_at, model, llm, completion_tokens, latency_ms, tokens_per_sec
                FROM inference_usage WHERE created_at >= ? ORDER BY created_at, id""", (since,)).fetchall()
        return [dict(r) for r in rows]

    @classmethod
    def usage_range_start(cls, range_key: str) -> str | None:
        """the first created_at of a usage range (24h, 7d, 30d), None for all; ValueError for another range"""
        if range_key not in cls.USAGE_RANGES:
            raise ValueError(f"unknown usage range {range_key!r}")
        span = cls.USAGE_RANGES[range_key]
        return None if span is None else (datetime.now(timezone.utc) - span).strftime(cls.USAGE_TIME_FORMAT)

    @staticmethod
    def _usage_round(value) -> float | None:
        return None if value is None else round(float(value), 1)

    def _usage_hosts(self, conn, where: str, args: tuple) -> list[dict]:
        """per-host averages of the GPU, CPU and RAM utilization sampled at inference end within the range, with
        the number of samples of each (NULL samples are left out of the average; a host without any GPU sample
        has avg_gpu_util_pct None). The hostname is the one of the host's latest sample."""
        hosts = []
        join_where = ("WHERE " + where[len("WHERE "):]) if where else ""
        for r in conn.execute(f"""
            SELECT h.node_id, h.hostname, COUNT(*) AS samples,
                   AVG(h.gpu_util_pct) AS avg_gpu_util_pct, COUNT(h.gpu_util_pct) AS gpu_samples,
                   AVG(h.cpu_util_pct) AS avg_cpu_util_pct, COUNT(h.cpu_util_pct) AS cpu_samples,
                   AVG(h.ram_util_pct) AS avg_ram_util_pct, COUNT(h.ram_util_pct) AS ram_samples,
                   AVG(h.ram_used_mb) AS avg_ram_used_mb, MAX(h.ram_total_mb) AS ram_total_mb
            FROM inference_usage_hosts h JOIN inference_usage u ON u.id = h.usage_id
            {join_where}
            GROUP BY h.node_id
            ORDER BY samples DESC, h.node_id""", args):
            latest = conn.execute(f"""
                SELECT h.hostname FROM inference_usage_hosts h JOIN inference_usage u ON u.id = h.usage_id
                {join_where + ' AND' if join_where else 'WHERE'} h.node_id = ?
                ORDER BY u.created_at DESC, h.id DESC LIMIT 1""", args + (r["node_id"],)).fetchone()
            hosts.append({
                "node_id": r["node_id"],
                "hostname": (latest["hostname"] if latest else "") or r["hostname"] or r["node_id"],
                "samples": r["samples"],
                "avg_gpu_util_pct": self._usage_round(r["avg_gpu_util_pct"]),
                "gpu_samples": r["gpu_samples"],
                "avg_cpu_util_pct": self._usage_round(r["avg_cpu_util_pct"]),
                "cpu_samples": r["cpu_samples"],
                "avg_ram_util_pct": self._usage_round(r["avg_ram_util_pct"]),
                "ram_samples": r["ram_samples"],
                "avg_ram_used_mb": self._usage_round(r["avg_ram_used_mb"]),
                "ram_total_mb": self._usage_round(r["ram_total_mb"]),
            })
        hosts.sort(key=lambda h: (h["hostname"].lower(), h["node_id"]))
        return hosts

    def get_usage_analytics(self, range_key: str = "7d") -> dict:
        """#326 usage analytics of a range: overall summary, per-model breakdown (models that dominate, by total
        tokens), per-user breakdown and the heaviest conversations (top HEAVIEST_CONVERSATIONS). ValueError for an
        unknown range."""
        since = self.usage_range_start(range_key)
        where = "WHERE u.created_at >= ?" if since else ""
        args = (since,) if since else ()
        sums = """COUNT(*) AS calls, COALESCE(SUM(u.prompt_tokens), 0) AS prompt_tokens,
                  COALESCE(SUM(u.completion_tokens), 0) AS completion_tokens, COALESCE(SUM(u.total_tokens), 0) AS total_tokens,
                  AVG(u.latency_ms) AS avg_latency_ms, AVG(u.tokens_per_sec) AS avg_tokens_per_sec,
                  AVG(u.gpu_util_pct) AS avg_gpu_util_pct"""
        with self.get_connection() as conn:
            row = conn.execute(f"SELECT {sums} FROM inference_usage u {where}", args).fetchone()
            summary = {
                "calls": row["calls"],
                "prompt_tokens": row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
                "total_tokens": row["total_tokens"],
                "avg_latency_ms": self._usage_round(row["avg_latency_ms"]),
                "avg_tokens_per_sec": self._usage_round(row["avg_tokens_per_sec"]),
                "avg_gpu_util_pct": self._usage_round(row["avg_gpu_util_pct"]),
            }
            overall = summary["total_tokens"]

            models = []
            for r in conn.execute(f"""SELECT u.model, {sums} FROM inference_usage u {where}
                                      GROUP BY u.model ORDER BY total_tokens DESC, calls DESC, u.model""", args):
                models.append({
                    "model": r["model"],
                    "calls": r["calls"],
                    "prompt_tokens": r["prompt_tokens"],
                    "completion_tokens": r["completion_tokens"],
                    "total_tokens": r["total_tokens"],
                    "token_share_pct": round(100.0 * r["total_tokens"] / overall, 1) if overall else 0.0,
                    "avg_latency_ms": self._usage_round(r["avg_latency_ms"]),
                    "avg_tokens_per_sec": self._usage_round(r["avg_tokens_per_sec"]),
                    "avg_gpu_util_pct": self._usage_round(r["avg_gpu_util_pct"]),
                })

            # the model with the most tokens per user / conversation
            top_models = f"""
                SELECT key, model FROM (
                    SELECT key, model, ROW_NUMBER() OVER (PARTITION BY key ORDER BY tokens DESC, model) AS rank FROM (
                        SELECT {{key}} AS key, u.model AS model, SUM(u.total_tokens) AS tokens
                        FROM inference_usage u {where} GROUP BY {{key}}, u.model))
                WHERE rank = 1"""

            users = []
            for r in conn.execute(f"""
                SELECT g.*, usr.username, t.model AS top_model FROM (
                    SELECT u.user_id, MAX(u.created_at) AS last_active, {sums}
                    FROM inference_usage u {where} GROUP BY u.user_id) g
                LEFT JOIN users usr ON usr.id = g.user_id
                LEFT JOIN ({top_models.format(key="u.user_id")}) t ON t.key IS g.user_id
                ORDER BY g.total_tokens DESC, g.calls DESC""", args * (2 if since else 1)):
                users.append({
                    "user_id": r["user_id"],
                    "username": r["username"],
                    "calls": r["calls"],
                    "prompt_tokens": r["prompt_tokens"],
                    "completion_tokens": r["completion_tokens"],
                    "total_tokens": r["total_tokens"],
                    "avg_latency_ms": self._usage_round(r["avg_latency_ms"]),
                    "avg_tokens_per_sec": self._usage_round(r["avg_tokens_per_sec"]),
                    "top_model": r["top_model"],
                    "last_active": r["last_active"],
                })

            conversations = []
            for r in conn.execute(f"""
                SELECT g.*, c.title, COALESCE(usr.username, owner.username) AS username, t.model AS top_model FROM (
                    SELECT u.conversation_id, MAX(u.user_id) AS user_id, MAX(u.created_at) AS last_active, {sums}
                    FROM inference_usage u {where} GROUP BY u.conversation_id) g
                LEFT JOIN conversations c ON c.id = g.conversation_id
                LEFT JOIN users usr ON usr.id = g.user_id
                LEFT JOIN users owner ON owner.id = c.user_id
                LEFT JOIN ({top_models.format(key="u.conversation_id")}) t ON t.key IS g.conversation_id
                ORDER BY g.total_tokens DESC, g.calls DESC LIMIT ?""",
                    args * (2 if since else 1) + (self.HEAVIEST_CONVERSATIONS,)):
                conversations.append({
                    "conversation_id": r["conversation_id"],
                    "title": r["title"],
                    "user_id": r["user_id"],
                    "username": r["username"],
                    "calls": r["calls"],
                    "prompt_tokens": r["prompt_tokens"],
                    "completion_tokens": r["completion_tokens"],
                    "total_tokens": r["total_tokens"],
                    "avg_latency_ms": self._usage_round(r["avg_latency_ms"]),
                    "avg_tokens_per_sec": self._usage_round(r["avg_tokens_per_sec"]),
                    "avg_gpu_util_pct": self._usage_round(r["avg_gpu_util_pct"]),
                    "top_model": r["top_model"],
                    "last_active": r["last_active"],
                })

            hosts = self._usage_hosts(conn, where, args)

        return {"range": range_key, "since": since, "summary": summary, "models": models,
                "users": users, "conversations": conversations, "hosts": hosts}

    ########### #289 the user's notes, lists and bookmarks, see app.utils.user_notes

    def add_note(self, user_id: int, contact_id: int, kind: str, title: str, content: str, tags: str, source: str,
                 conversation_id: int | None) -> int | None:
        """stores one entry of a contact, returns its id. None if the contact is not the user's (checked in the insert)"""
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO notes (user_id, contact_id, kind, title, content, tags, source, conversation_id)
                SELECT user_id, id, ?, ?, ?, ?, ?, ? FROM contacts WHERE id = ? AND user_id = ?
            """, (kind, title, content, tags, source, conversation_id, contact_id, user_id))
            conn.commit()
            return cursor.lastrowid if cursor.rowcount else None

    def get_notes(self, user_id: int, contact_id: int | None = None, kind: str | None = None, query: str | None = None,
                  note_id: int | None = None) -> list[dict]:
        """the user's entries, newest change first, each with its items and contact_name. query: in the title, content,
        tags or an item's text (case insensitive)"""
        like = f"%{query.replace('!', '!!').replace('%', '!%').replace('_', '!_')}%" if query else None
        with self.get_connection() as conn:
            rows = conn.execute("""
                SELECT n.*, c.name AS contact_name FROM notes n JOIN contacts c ON c.id = n.contact_id
                WHERE n.user_id = ? AND c.user_id = ? AND (? IS NULL OR n.contact_id = ?) AND (? IS NULL OR n.kind = ?)
                  AND (? IS NULL OR n.id = ?)
                  AND (? IS NULL OR n.title LIKE ? ESCAPE '!' OR n.content LIKE ? ESCAPE '!' OR n.tags LIKE ? ESCAPE '!'
                       OR EXISTS (SELECT 1 FROM note_items i WHERE i.note_id = n.id AND i.text LIKE ? ESCAPE '!'))
                ORDER BY n.updated_at DESC, n.id DESC
            """, (user_id, user_id, contact_id, contact_id, kind, kind, note_id, note_id,
                  like, like, like, like, like)).fetchall()
            entries = [dict(row) for row in rows]
            for entry in entries:
                entry["items"] = [{"id": r["id"], "text": r["text"], "checked": bool(r["checked"])}
                                  for r in conn.execute("SELECT id, text, checked FROM note_items WHERE note_id = ? ORDER BY position, id",
                                                        (entry["id"],))]
            return entries

    def update_note(self, user_id: int, note_id: int, title: str, content: str, tags: str) -> bool:
        with self.get_connection() as conn:
            cursor = conn.execute("""
                UPDATE notes SET title = ?, content = ?, tags = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
            """, (title, content, tags, note_id, user_id))
            conn.commit()
            return cursor.rowcount == 1

    def touch_note(self, note_id: int) -> None:
        """an item changed: the entry counts as changed now"""
        with self.get_connection() as conn:
            conn.execute("UPDATE notes SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (note_id,))
            conn.commit()

    def delete_note(self, user_id: int, note_id: int) -> bool:
        with self.get_connection() as conn:
            cursor = conn.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id))
            conn.commit()
            return cursor.rowcount == 1

    def add_note_item(self, note_id: int, text: str) -> int:
        with self.get_connection() as conn:
            cursor = conn.execute("""
                INSERT INTO note_items (note_id, text, position)
                VALUES (?, ?, (SELECT COALESCE(MAX(position), 0) + 1 FROM note_items WHERE note_id = ?))
            """, (note_id, text, note_id))
            conn.commit()
            return cursor.lastrowid

    def update_note_item(self, item_id: int, text: str | None = None, checked: int | None = None) -> None:
        with self.get_connection() as conn:
            conn.execute("UPDATE note_items SET text = COALESCE(?, text), checked = COALESCE(?, checked) WHERE id = ?",
                         (text, checked, item_id))
            conn.commit()

    def delete_note_item(self, item_id: int) -> None:
        with self.get_connection() as conn:
            conn.execute("DELETE FROM note_items WHERE id = ?", (item_id,))
            conn.commit()

    # ------------------------------------------------------------ #338 per-contact Proton Mail accounts

    def get_contact_email_account(self, contact_id: int) -> dict | None:
        """internal: returns the contact's email credentials including Bridge password, or None if not set"""
        with self.get_connection() as conn:
            row = conn.execute(
                """SELECT contact_id, address, password, imap_host, imap_port, smtp_host, smtp_port,
                          allowed_senders, updated_at
                   FROM contact_email_accounts WHERE contact_id = ?""",
                (contact_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_contact_email_public(self, contact_id: int) -> dict:
        """safe for API responses: masks the stored Bridge password as password_set"""
        row = self.get_contact_email_account(contact_id)
        if not row:
            return {
                "address": "",
                "password_set": False,
                "imap_host": "",
                "imap_port": None,
                "smtp_host": "",
                "smtp_port": None,
                "allowed_senders": "",
            }
        return {
            "address": row["address"] or "",
            "password_set": bool(row["password"]),
            "imap_host": row["imap_host"] or "",
            "imap_port": row["imap_port"],
            "smtp_host": row["smtp_host"] or "",
            "smtp_port": row["smtp_port"],
            "allowed_senders": row["allowed_senders"] or "",
        }

    def set_contact_email_account(self, contact_id: int, values: dict) -> dict:
        """stores or updates a contact's Proton Mail account. Blank password keeps the stored one unless clear_password=True."""
        existing = self.get_contact_email_account(contact_id) or {}
        address = str(values["address"]).strip() if "address" in values and values["address"] is not None else (existing.get("address") or "")
        if values.get("clear_password"):
            password = ""
        elif values.get("password"):
            password = str(values["password"])
        else:
            password = existing.get("password") or ""
        imap_host = str(values["imap_host"]).strip() if "imap_host" in values and values["imap_host"] is not None else (existing.get("imap_host") or "")
        imap_port = values["imap_port"] if "imap_port" in values else existing.get("imap_port")
        smtp_host = str(values["smtp_host"]).strip() if "smtp_host" in values and values["smtp_host"] is not None else (existing.get("smtp_host") or "")
        smtp_port = values["smtp_port"] if "smtp_port" in values else existing.get("smtp_port")
        allowed_senders = (
            str(values["allowed_senders"]).strip()
            if "allowed_senders" in values and values["allowed_senders"] is not None
            else (existing.get("allowed_senders") or "")
        )

        with self.get_connection() as conn:
            conn.execute(
                """INSERT INTO contact_email_accounts
                   (contact_id, address, password, imap_host, imap_port, smtp_host, smtp_port, allowed_senders, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(contact_id) DO UPDATE SET
                       address = excluded.address,
                       password = excluded.password,
                       imap_host = excluded.imap_host,
                       imap_port = excluded.imap_port,
                       smtp_host = excluded.smtp_host,
                       smtp_port = excluded.smtp_port,
                       allowed_senders = excluded.allowed_senders,
                       updated_at = excluded.updated_at""",
                (contact_id, address, password, imap_host, imap_port, smtp_host, smtp_port, allowed_senders, time.time()),
            )
            conn.commit()
        return self.get_contact_email_public(contact_id)

    def delete_contact_email_account(self, contact_id: int) -> None:
        with self.get_connection() as conn:
            conn.execute("DELETE FROM contact_email_accounts WHERE contact_id = ?", (contact_id,))
            conn.commit()

    # ------------------------------------------------------------ #338 #339 blocked non-whitelisted senders

    def record_blocked_sender(
        self,
        channel: str,
        sender: str,
        context: str = "",
        contact_id: int | None = None,
    ) -> int:
        """records a blocked incoming email/Matrix sender (metadata only, never message body).
        Repeat messages from the same (channel, contact_id, sender) increment count and update last_seen/context."""
        clean_channel = str(channel or "").strip().lower()
        clean_sender = str(sender or "").strip().lower()
        clean_context = str(context or "").strip()[:300]
        if not clean_channel or not clean_sender:
            return 0
        now = time.time()
        with self.get_connection() as conn:
            conn.execute(
                """INSERT INTO blocked_senders (channel, contact_id, sender, context, count, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(channel, COALESCE(contact_id, 0), sender) DO UPDATE SET
                       count = blocked_senders.count + 1,
                       last_seen = excluded.last_seen,
                       context = CASE WHEN excluded.context != '' THEN excluded.context ELSE blocked_senders.context END""",
                (clean_channel, contact_id, clean_sender, clean_context, now, now),
            )
            row = conn.execute(
                """SELECT id FROM blocked_senders
                   WHERE channel = ? AND COALESCE(contact_id, 0) = COALESCE(?, 0) AND sender = ?""",
                (clean_channel, contact_id, clean_sender),
            ).fetchone()
            conn.commit()
            return int(row["id"]) if row else 0

    def list_blocked_senders(self) -> list[dict]:
        """pending blocked senders for Hub Management review, most recently seen first"""
        with self.get_connection() as conn:
            rows = conn.execute(
                """SELECT b.id, b.channel, b.contact_id, COALESCE(c.name, '') AS contact_name,
                          b.sender, b.context, b.count, b.first_seen, b.last_seen
                   FROM blocked_senders b
                   LEFT JOIN contacts c ON c.id = b.contact_id
                   ORDER BY b.last_seen DESC, b.id DESC"""
            ).fetchall()
            return [dict(r) for r in rows]

    def get_blocked_sender(self, entry_id: int) -> dict | None:
        with self.get_connection() as conn:
            row = conn.execute(
                """SELECT b.id, b.channel, b.contact_id, COALESCE(c.name, '') AS contact_name,
                          b.sender, b.context, b.count, b.first_seen, b.last_seen
                   FROM blocked_senders b
                   LEFT JOIN contacts c ON c.id = b.contact_id
                   WHERE b.id = ?""",
                (entry_id,),
            ).fetchone()
            return dict(row) if row else None

    def delete_blocked_sender(self, entry_id: int) -> bool:
        with self.get_connection() as conn:
            cur = conn.execute("DELETE FROM blocked_senders WHERE id = ?", (entry_id,))
            conn.commit()
            return cur.rowcount > 0

