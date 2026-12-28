"""Private, local-only project knowledge conversations."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Mapping

from .repo_knowledge import RepoKnowledgeStore, query_repository_knowledge
from .repo_knowledge_answer import build_grounded_answer
from .repo_knowledge_privacy import contains_private_project_data

_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
_MAX_SESSIONS = 128
_MAX_TURNS = 100
_PAGE_TURNS = 4


def _encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value).encode("utf-8")).hexdigest()


class PrivateChatConflict(ValueError):
    pass


def chat_page(chat: dict[str, Any] | None, offset: int = -1) -> dict[str, Any] | None:
    if type(offset) is not int or offset < -1:
        raise ValueError("Invalid conversation offset")
    if chat is None:
        return None
    turns = chat["turns"]
    total = len(turns)
    if offset == -1:
        offset = max(0, (total - 1) // _PAGE_TURNS * _PAGE_TURNS)
    if offset > total:
        raise ValueError("Conversation offset is unavailable")
    return {**chat, "turns": turns[offset:offset + _PAGE_TURNS], "turn_offset": offset,
            "total_turns": total, "previous_offset": max(0, offset - _PAGE_TURNS) if offset else None,
            "next_offset": offset + _PAGE_TURNS if offset + _PAGE_TURNS < total else None}


class PrivateKnowledgeChat:
    def __init__(self, state_dir: Path, root: Path):
        project, _ = RepoKnowledgeStore(root, read_only=True).manifest()
        self.root = root
        self.scope = _digest([os.path.normcase(str(root)), project["project_id"]])
        self.path = state_dir / "private_knowledge_chat.sqlite3"

    def _connect(self, write: bool = False) -> sqlite3.Connection:
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(self.path, timeout=5)
            con.execute("PRAGMA secure_delete=ON")
            con.executescript("""
                CREATE TABLE IF NOT EXISTS chats (
                    scope TEXT NOT NULL, id TEXT NOT NULL, revision INTEGER NOT NULL,
                    updated REAL NOT NULL, turns TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(scope,id));
                CREATE TABLE IF NOT EXISTS operations (
                    scope TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    chat_id TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(scope,id));
            """)
            return con
        return sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)

    def list(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT id,revision,updated,title FROM chats WHERE scope=? ORDER BY updated DESC,id LIMIT ?",
                (self.scope, _MAX_SESSIONS),
            ).fetchall()
        return [{"id": row[0], "revision": row[1], "updated": row[2], "title": row[3]} for row in rows]

    def get(self, chat_id: str) -> dict[str, Any] | None:
        if not isinstance(chat_id, str) or not _ID.fullmatch(chat_id):
            raise ValueError("Invalid conversation ID")
        if not self.path.exists():
            return None
        with closing(self._connect()) as con:
            row = con.execute("SELECT revision,updated,turns FROM chats WHERE scope=? AND id=?",
                              (self.scope, chat_id)).fetchone()
        return None if row is None else {"id": chat_id, "revision": row[0], "updated": row[1],
                                         "turns": json.loads(row[2])}

    def change(self, config: Mapping[str, Any], action: str, chat_id: str, expected: int,
               operation_id: str, question: str = "", follow_up: bool = False,
               generated_search: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
        if (action not in {"ask", "delete"} or not isinstance(chat_id, str) or not _ID.fullmatch(chat_id)
                or not isinstance(operation_id, str) or not _ID.fullmatch(operation_id)
                or type(expected) is not int or expected < 0 or type(follow_up) is not bool):
            raise ValueError("Invalid conversation operation")
        if action == "ask" and (not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000
                                or contains_private_project_data(question)):
            raise ValueError("Question is empty, too long or contains recognizable credentials")
        fingerprint = _digest([action, chat_id, expected, question, follow_up])
        turn = None
        prior = self.get(chat_id)
        if (prior["revision"] if prior else 0) != expected:
            # A repeated operation is resolved inside the transaction below.
            pass
        elif action == "ask":
            turns = prior["turns"] if prior else []
            if len(turns) >= _MAX_TURNS:
                raise PrivateChatConflict("Conversation is full")
            query = question.strip()
            if follow_up and turns:
                query = (turns[-1]["question"] + " " + query)[:2000]
            result = query_repository_knowledge(config, {"root": str(self.root), "query": query, "limit": 8})
            if result.get("success") is not True:
                raise PrivateChatConflict("Knowledge query unavailable")
            answer = build_grounded_answer(result.get("records", []), selection_complete=(
                result.get("complete") is True and not result.get("truncated")))
            answer["statements"] = [item for item in answer["statements"]
                                    if not contains_private_project_data([item["title"], item["statement"]])]
            if generated_search is not None and len(answer["statements"]) < 8:
                from .knowledge_chat_candidates import draft_chat_statements

                draft_query = question.strip()
                if follow_up and turns:
                    # An explicitly requested follow-up can use the preceding
                    # question already loaded for this exact private chat.
                    # Put the current question first for the bounded anchors.
                    draft_query = (draft_query + " " + turns[-1]["question"])[:2000]
                drafts = generated_search(str(self.root), draft_query, 4, match_mode="relevant")
                answer["statements"].extend(draft_chat_statements(drafts, 8 - len(answer["statements"])))
                answer["generated_search_status"] = drafts.get("status", "unavailable")
            turn = {"question": question.strip(), "answer": answer, "created": time.time()}

        with closing(self._connect(write=True)) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                old_op = con.execute("SELECT fingerprint,chat_id,revision FROM operations WHERE scope=? AND id=?",
                                     (self.scope, operation_id)).fetchone()
                if old_op:
                    if old_op[0] != fingerprint:
                        raise PrivateChatConflict("Operation ID already used")
                    con.rollback()
                    return {"replayed": True, "id": old_op[1], "revision": old_op[2]}
                row = con.execute("SELECT revision,turns,title FROM chats WHERE scope=? AND id=?",
                                  (self.scope, chat_id)).fetchone()
                revision = row[0] if row else 0
                if revision != expected or (action == "delete" and row is None):
                    raise PrivateChatConflict("Conversation changed; reload before continuing")
                if action == "ask":
                    if row is None and con.execute(
                        "SELECT 1 FROM operations WHERE scope=? AND chat_id=? LIMIT 1", (self.scope, chat_id),
                    ).fetchone():
                        raise PrivateChatConflict("Deleted conversation IDs cannot be reused")
                    if row is None and con.execute("SELECT count(*) FROM chats WHERE scope=?",
                                                   (self.scope,)).fetchone()[0] >= _MAX_SESSIONS:
                        raise PrivateChatConflict("Conversation limit reached")
                    turns = json.loads(row[1]) if row else []
                    if len(turns) >= _MAX_TURNS or turn is None:
                        raise PrivateChatConflict("Conversation changed")
                    turns.append(turn)
                    revision += 1
                    title = row[2] if row else question.strip()[:80]
                    con.execute("INSERT OR REPLACE INTO chats VALUES (?,?,?,?,?,?)",
                                (self.scope, chat_id, revision, time.time(), _encoded(turns), title))
                else:
                    con.execute("DELETE FROM chats WHERE scope=? AND id=?", (self.scope, chat_id))
                con.execute("INSERT INTO operations VALUES (?,?,?,?,?)",
                            (self.scope, operation_id, fingerprint, chat_id, revision))
                con.commit()
            except BaseException:
                con.rollback()
                raise
        return {"replayed": False, "id": chat_id, "revision": revision}
