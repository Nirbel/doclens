"""Uploaded documents on disk: one folder per document with the PDF and its metadata.

Vectors and passage text live in Qdrant; this folder holds only what Qdrant cannot give back,
the original PDF (for the viewer and the highlight) and a small status file. Ids are random
hex strings and are checked before they touch a path, so a crafted id cannot escape the folder.
"""

import re
import shutil
import time
import uuid
from pathlib import Path

from app.models import PUBLIC_WORKSPACE, DocMeta

_DOC_ID = re.compile(r"^[0-9a-f]{32}$")


def new_doc_id() -> str:
    return uuid.uuid4().hex


class DocStore:
    def __init__(self, root: Path) -> None:
        self._root = root
        root.mkdir(parents=True, exist_ok=True)

    def _folder(self, doc_id: str) -> Path | None:
        return self._root / doc_id if _DOC_ID.match(doc_id) else None

    def pdf_path(self, doc_id: str) -> Path | None:
        folder = self._folder(doc_id)
        return folder / "file.pdf" if folder else None

    def create(self, meta: DocMeta, pdf: bytes) -> None:
        folder = self._root / meta.doc_id
        folder.mkdir(parents=True)
        (folder / "file.pdf").write_bytes(pdf)
        self.save(meta)

    def save(self, meta: DocMeta) -> None:
        folder = self._root / meta.doc_id
        if not folder.exists():
            return  # deleted while a background job was still updating it
        temporary = folder / "meta.json.tmp"
        temporary.write_text(meta.model_dump_json())
        temporary.replace(folder / "meta.json")  # atomic, so a reader never sees half a file

    def get(self, doc_id: str) -> DocMeta | None:
        folder = self._folder(doc_id)
        if folder is None:
            return None
        try:
            return DocMeta.model_validate_json((folder / "meta.json").read_text())
        except (OSError, ValueError):
            return None

    def all(self) -> list[DocMeta]:
        found = (self.get(folder.name) for folder in self._root.iterdir() if folder.is_dir())
        return sorted((meta for meta in found if meta), key=lambda meta: meta.created_at)

    def visible_to(self, workspace_id: str) -> list[DocMeta]:
        """The workspace's own documents plus the public samples."""
        return [m for m in self.all() if m.workspace_id in (workspace_id, PUBLIC_WORKSPACE)]

    def count_owned_by(self, workspace_id: str) -> int:
        return sum(1 for m in self.all() if m.workspace_id == workspace_id)

    def can_read(self, doc_id: str, workspace_id: str) -> DocMeta | None:
        meta = self.get(doc_id)
        if meta and meta.workspace_id in (workspace_id, PUBLIC_WORKSPACE):
            return meta
        return None

    def delete(self, doc_id: str) -> None:
        folder = self._folder(doc_id)
        if folder and folder.exists():
            shutil.rmtree(folder, ignore_errors=True)

    def expired(self, now: float | None = None) -> list[DocMeta]:
        moment = time.time() if now is None else now
        return [m for m in self.all() if m.expires_at is not None and m.expires_at < moment]
