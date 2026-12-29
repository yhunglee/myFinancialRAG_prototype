"""Chainlit 2.11 個人版 SQLite 對話紀錄。執行 python chat_history.py 設定密碼。"""
import argparse
import asyncio
import getpass
import json
import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import bcrypt
from chainlit.data.base import BaseDataLayer
from chainlit.data.utils import queue_until_user_message
from chainlit.types import PageInfo, PaginatedResponse
from chainlit.user import PersistedUser


DEFAULT_PATH = Path(__file__).resolve().with_name("history.sqlite3")


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def restore_turns(thread):
    # 略過啟動畫面、工具訊息、錯誤和未完成的問答。
    turns, question = [], None
    for step in thread["steps"]:
        if step["type"] == "user_message":
            question = step["output"]
        elif step["type"] == "assistant_message" and question:
            if not step.get("isError") and step.get("output"):
                turns.extend([{"role": "user", "content": question},
                              {"role": "assistant", "content": step["output"]}])
            question = None
    return turns


class History(BaseDataLayer):
    def __init__(self, path=None):
        self.path = Path(path or os.getenv("RAG_HISTORY_DB") or DEFAULT_PATH).expanduser()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = asyncio.Lock()
        self._execute(lambda db: db.executescript("""
            CREATE TABLE IF NOT EXISTS profile(
                id INTEGER PRIMARY KEY CHECK(id=1), created TEXT NOT NULL,
                password_hash BLOB NOT NULL, secret TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS threads(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, created TEXT NOT NULL,
                updated TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS steps(
                id TEXT PRIMARY KEY, thread TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
                created TEXT NOT NULL, body TEXT NOT NULL, evidence TEXT, feedback TEXT);
            CREATE INDEX IF NOT EXISTS step_order ON steps(thread,created);
            CREATE INDEX IF NOT EXISTS recent ON threads(updated DESC,id DESC);
        """))
        if os.name != "nt":
            self.path.chmod(0o600)

    def _execute(self, fn):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            return fn(db)

    async def _run(self, fn):
        # Chainlit 會並行排程步驟寫入，依序處理以免較早的 Running 覆蓋完成狀態。
        async with self.lock:
            return await asyncio.to_thread(self._execute, fn)

    def has_login(self):
        return self._execute(lambda db: db.execute("SELECT 1 FROM profile WHERE id=1").fetchone() is not None)

    def setup(self, password, *, reset=True):
        if not 12 <= len(password.encode()) <= 72:
            raise ValueError("密碼需為 12–72 bytes")
        digest = bcrypt.hashpw(password.encode(), bcrypt.gensalt())
        # 兩個視窗同時首次啟動時，只允許先完成的設定生效。
        sql = "INSERT INTO profile VALUES(1,?,?,?) ON CONFLICT(id) DO "
        sql += "UPDATE SET password_hash=excluded.password_hash, secret=excluded.secret" if reset else "NOTHING"
        return self._execute(lambda db: db.execute(sql, (now(), digest, secrets.token_urlsafe(48))).rowcount == 1)

    def profile(self):
        row = self._execute(lambda db: db.execute("SELECT * FROM profile").fetchone())
        if not row:
            raise RuntimeError("請先執行 python chat_history.py 設定本機帳號 local 的密碼")
        return row

    def authenticate(self, username, password):
        return (username == "local" and len(password.encode()) <= 72
                and bcrypt.checkpw(password.encode(), self.profile()["password_hash"]))

    async def get_user(self, identifier):
        if identifier == "local":
            return PersistedUser(id="local", identifier="local", createdAt=self.profile()["created"])

    async def create_user(self, user):
        return await self.get_user(user.identifier)

    async def update_thread(self, thread_id, name=None, user_id=None, metadata=None, tags=None):
        # 不保存整份 user_session；斷線回呼不得重建已刪除的對話。
        if user_id not in (None, "local") or (name is None and tags is None):
            return
        def update(db):
            if user_id == "local":
                db.execute("INSERT OR IGNORE INTO threads(id,title,created,updated) VALUES(?,?,?,?)",
                           (thread_id, "新對話", now(), now()))
            db.execute("UPDATE threads SET title=coalesce(?,title),tags=coalesce(?,tags) WHERE id=?",
                       (name[:100] if name else None, json.dumps(tags) if tags is not None else None, thread_id))
        await self._run(update)

    async def save_step(self, step, evidence=None):
        def save(db):
            tid = step["threadId"]
            stamp = step.get("createdAt") or now()
            # 首則訊息可能早於 Chainlit 的 init_thread；以訊息 ID 去重。
            if step["type"] == "user_message":
                db.execute("INSERT OR IGNORE INTO threads(id,title,created,updated) VALUES(?,?,?,?)",
                           (tid, step["output"][:100], stamp, stamp))
            db.execute("""INSERT INTO steps(id,thread,created,body,evidence)
                SELECT ?,?,?,?,? WHERE EXISTS(SELECT 1 FROM threads WHERE id=?)
                ON CONFLICT(id) DO UPDATE SET body=excluded.body,
                evidence=coalesce(excluded.evidence,steps.evidence) WHERE steps.thread=excluded.thread""",
                (step["id"], tid, stamp, json.dumps(step, ensure_ascii=False, default=str),
                 json.dumps(evidence, ensure_ascii=False, default=str) if evidence is not None else None, tid))
            db.execute("UPDATE threads SET updated=max(updated,?) WHERE id=?", (stamp, tid))
        await self._run(save)

    @queue_until_user_message()
    async def create_step(self, step_dict):
        await self.save_step(step_dict)

    async def update_step(self, step_dict):
        await self.save_step(step_dict)

    async def delete_step(self, step_id):
        await self._run(lambda db: db.execute("DELETE FROM steps WHERE id=?", (step_id,)))

    async def evidence(self, thread_id, step_id):
        row = await self._run(lambda db: db.execute(
            "SELECT evidence FROM steps WHERE thread=? AND id=?", (thread_id, step_id)).fetchone())
        return json.loads(row[0]) if row and row[0] else []

    @staticmethod
    def _thread(row):
        return dict(id=row["id"], name=row["title"], createdAt=row["created"], userId="local",
                    userIdentifier="local", tags=json.loads(row["tags"]), metadata={}, steps=[], elements=[])

    async def get_thread(self, thread_id):
        def load(db):
            row = db.execute("SELECT * FROM threads WHERE id=?", (thread_id,)).fetchone()
            if not row:
                return None
            thread = self._thread(row)
            for body, feedback in db.execute(
                    "SELECT body,feedback FROM steps WHERE thread=? ORDER BY created,rowid", (thread_id,)):
                step = json.loads(body)
                if feedback:
                    step["feedback"] = json.loads(feedback)
                thread["steps"].append(step)
            return thread
        return await self._run(load)

    async def list_threads(self, pagination, filters):
        limit = max(1, min(100, pagination.first))
        def page(db):
            if filters.userId != "local":
                return []
            sql, args = "SELECT * FROM threads WHERE 1", []
            if pagination.cursor:
                sql += " AND (updated,id)<(SELECT updated,id FROM threads WHERE id=?)"
                args.append(pagination.cursor)
            if filters.search:
                sql += """ AND (instr(lower(title), lower(?)) OR EXISTS(SELECT 1 FROM steps
                    WHERE thread=threads.id AND json_extract(body,'$.type') IN ('user_message','assistant_message')
                    AND instr(lower(json_extract(body,'$.output')),lower(?))))"""
                args.extend([filters.search, filters.search])
            if filters.feedback is not None:
                sql += " AND EXISTS(SELECT 1 FROM steps WHERE thread=threads.id AND json_extract(feedback,'$.value')=?)"
                args.append(filters.feedback)
            return [self._thread(r) for r in db.execute(sql + " ORDER BY updated DESC,id DESC LIMIT ?", args+[limit+1])]
        rows = await self._run(page)
        data = rows[:limit]
        return PaginatedResponse(pageInfo=PageInfo(hasNextPage=len(rows)>limit,
            startCursor=data[0]["id"] if data else None, endCursor=data[-1]["id"] if data else None), data=data)

    async def get_thread_author(self, thread_id):
        row = await self._run(lambda db: db.execute("SELECT 1 FROM threads WHERE id=?", (thread_id,)).fetchone())
        return "local" if row else ""

    async def delete_thread(self, thread_id):
        await self._run(lambda db: db.execute("DELETE FROM threads WHERE id=?", (thread_id,)))

    async def upsert_feedback(self, feedback):
        data = asdict(feedback)
        data["id"] = feedback.id or str(uuid4())
        await self._run(lambda db: db.execute("UPDATE steps SET feedback=? WHERE id=?", (json.dumps(data), feedback.forId)))
        return data["id"]

    async def delete_feedback(self, feedback_id):
        return await self._run(lambda db: db.execute(
            "UPDATE steps SET feedback=NULL WHERE json_extract(feedback,'$.id')=?", (feedback_id,)).rowcount > 0)

    async def get_favorite_steps(self, user_id):
        if user_id != "local":
            return []
        return await self._run(lambda db: [json.loads(r[0]) for r in db.execute(
            "SELECT body FROM steps WHERE json_extract(body,'$.metadata.favorite')=1 ORDER BY created DESC")])

    # 本專案只處理文字問答，不保存附件或外部追蹤連結。
    async def create_element(self, element):
        return None

    async def get_element(self, thread_id, element_id):
        return None

    async def delete_element(self, element_id, thread_id=None):
        return None

    async def build_debug_url(self):
        return ""

    async def close(self):
        return None  # 每次交易結束即關閉連線


def ensure_login(store, *, reset=False):
    print(f"對話資料庫：{store.path}")
    if store.has_login() and not reset:
        print("已設定 local 帳號，沿用原有密碼及歷史對話。")
        return
    print("請設定 Chainlit 帳號 local 的登入密碼（輸入時不顯示，非 SQLite 檔案加密）。")
    while True:
        password = getpass.getpass("輸入密碼（UTF-8 12–72 bytes）：")
        if not 12 <= len(password.encode()) <= 72:
            print("長度不符，請重新輸入。")
            continue
        if password != getpass.getpass("再次輸入密碼："):
            print("兩次密碼不一致，請重新輸入。")
            continue
        if not store.setup(password, reset=reset):
            raise SystemExit("另一個視窗已完成設定，未覆寫密碼。")
        print("帳號 local 已設定。")
        return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="初始化 Chainlit 對話資料庫及本機帳號")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ensure", action="store_true", help="只在未設定時引導建立密碼")
    group.add_argument("--reset", action="store_true", help="重設密碼並使舊登入失效")
    args = parser.parse_args()
    try:
        ensure_login(History(), reset=args.reset)
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("已取消設定，未啟動 Chainlit。")
    except (sqlite3.Error, OSError) as error:
        raise SystemExit(f"無法開啟或寫入資料庫，請檢查路徑、權限及鎖定狀態：{error}")
