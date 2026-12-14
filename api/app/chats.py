"""Chat history: one JSON file per chat in `data/chats`.

The web app owns the shape of `messages` (question, answer, citations, timings...). The server
only stores and returns it, so the UI can change without touching this file. The HTTP routes
are in `routes.py`.

shortcut: no per-user folders because there is a single login, and the whole file is rewritten on
every save. A real multi-user product would use a database and append messages.
"""

import json
import os
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

CHAT_ID = re.compile(r"^[0-9a-f]{32}$")  # a uuid4 without dashes, made by the browser
MAX_BYTES = 1_000_000


class ChatBody(BaseModel):
    title: str = Field(max_length=120)
    messages: list[dict[str, Any]] = Field(max_length=200)


class ChatSummary(BaseModel):
    id: str
    title: str
    updated_at: float


class ChatStore:
    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def _path(self, chat_id: str) -> Path:
        return self._folder / f"{chat_id}.json"

    def summaries(self) -> list[ChatSummary]:
        """Every saved chat, newest first. A file that cannot be read is skipped."""
        found = []
        for path in self._folder.glob("*.json"):
            try:
                data = json.loads(path.read_text())
                found.append(
                    ChatSummary(id=path.stem, title=data["title"], updated_at=data["updated_at"])
                )
            except (OSError, ValueError, KeyError):
                continue
        return sorted(found, key=lambda chat: chat.updated_at, reverse=True)

    def get(self, chat_id: str) -> dict[str, Any] | None:
        try:
            data: dict[str, Any] = json.loads(self._path(chat_id).read_text())
        except (OSError, ValueError):
            return None
        return data

    def put(self, chat_id: str, body: ChatBody, now: float) -> ChatSummary:
        self._folder.mkdir(parents=True, exist_ok=True)
        data = {
            "id": chat_id,
            "title": body.title,
            "updated_at": now,
            "messages": body.messages,
        }
        temporary = self._path(chat_id).with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False))
        os.replace(temporary, self._path(chat_id))  # atomic, so a crash never leaves half a chat
        return ChatSummary(id=chat_id, title=body.title, updated_at=now)

    def delete(self, chat_id: str) -> None:
        self._path(chat_id).unlink(missing_ok=True)
