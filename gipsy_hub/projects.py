"""
Nexus projects: folders for chats that give every agent the same background.

A project has a name, instructions ("how to answer in this project"), notes
(facts to remember, like "My OU major is CS") and files (a syllabus, a
parts list, code). When a chat belongs to a project, the hub pastes that
project's instructions, notes and the parts of its files that match your
question into the prompt, as one extra system message. Every agent (Gipsy,
Striker, Cherno...) reads it, so you don't have to explain the project again
in each chat.

Why on the PC (and not on the phone like the chat history): the files have
to be read by the hub anyway, and keeping projects in one place means the
phone, laptop and PC all see the same projects.

On disk (DATA_DIR/projects/, git-ignored):
    projects/<id>/project.json   name, instructions, notes, dates
    projects/<id>/files/<name>   the files you uploaded, unchanged
    projects/<id>/text/<name>.txt  the readable text of each file (PDFs are
                                   turned into text once, on upload)

Small models have small memories (the "context window"), so a project can't
paste a whole textbook into every question. If the files are longer than
the budget, they are cut into pieces and only the pieces sharing the most
words with your question are sent: the same idea as the knowledge pack
(knowledge.py), with a simpler keyword score.
"""

from __future__ import annotations

import io
import json
import logging
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from knowledge import words

log = logging.getLogger("gipsy")

# Files whose bytes are already plain text.
TEXT_TYPES = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".log", ".py", ".dart", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".c", ".h", ".cpp",
    ".hpp", ".cs", ".java", ".kt", ".swift", ".go", ".rs", ".rb", ".php", ".sh", ".bat", ".ps1",
    ".sql", ".xml", ".ics", ".srt", ".tex",
}
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per file
PIECE_CHARS = 1200  # size of one file piece when only the best pieces fit

_SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()\-]+")


def safe_filename(name: str) -> str:
    """Keeps a file name harmless: no folders, no odd characters."""
    name = Path(name.replace("\\", "/")).name
    name = _SAFE_NAME.sub("_", name).strip(" .")
    return name[:120] or "file.txt"


def extract_text(name: str, data: bytes) -> str:
    """The readable text of an uploaded file, or raises ValueError."""
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover - only if requirements weren't installed
            raise ValueError("PDF support needs pypdf: run install_hub.bat again") from e
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as e:
            raise ValueError(f"Couldn't read that PDF ({e})") from e
        if not text.strip():
            raise ValueError("That PDF has no text in it (it may be scanned images)")
        return text
    if ext in TEXT_TYPES or not ext:
        for enc in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        raise ValueError("Couldn't read that file as text")
    raise ValueError(f"{ext} files aren't supported yet. Try PDF, text, Markdown, CSV or code files.")


class Projects:
    def __init__(self, root: Path, budget_chars: int = 8000):
        self.root = root
        self.budget_chars = budget_chars
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ storage --

    def _dir(self, pid: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{8,32}", pid or ""):
            raise LookupError("No such project")
        return self.root / pid

    def _read(self, pid: str) -> dict[str, Any]:
        path = self._dir(pid) / "project.json"
        if not path.exists():
            raise LookupError("No such project")
        return json.loads(path.read_text(encoding="utf-8"))

    def _write(self, p: dict[str, Any]) -> None:
        d = self._dir(p["id"])
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "project.json.tmp"
        tmp.write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(d / "project.json")  # all-or-nothing, so a crash can't half-write it

    def _files(self, pid: str) -> list[dict[str, Any]]:
        files_dir = self._dir(pid) / "files"
        text_dir = self._dir(pid) / "text"
        out = []
        for f in sorted(files_dir.glob("*")) if files_dir.exists() else []:
            txt = text_dir / (f.name + ".txt")
            out.append({
                "name": f.name,
                "bytes": f.stat().st_size,
                "chars": txt.stat().st_size if txt.exists() else 0,
            })
        return out

    def get(self, pid: str) -> dict[str, Any]:
        p = self._read(pid)
        p["files"] = self._files(pid)
        return p

    def list(self) -> list[dict[str, Any]]:
        out = []
        for d in self.root.iterdir():
            if (d / "project.json").exists():
                try:
                    out.append(self.get(d.name))
                except Exception as e:
                    log.warning("Skipping damaged project %s: %s", d.name, e)
        out.sort(key=lambda p: p.get("updated", 0), reverse=True)
        return out

    def create(self, name: str, instructions: str = "", notes: str = "") -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("A project needs a name")
        now = int(time.time() * 1000)
        p = {
            "id": uuid.uuid4().hex[:12],
            "name": name[:80],
            "instructions": instructions.strip(),
            "notes": notes.strip(),
            "created": now,
            "updated": now,
        }
        self._write(p)
        log.info("Project created: %s", p["name"])
        return self.get(p["id"])

    def update(self, pid: str, **changes: Optional[str]) -> dict[str, Any]:
        p = self._read(pid)
        for key in ("name", "instructions", "notes"):
            value = changes.get(key)
            if value is not None:
                p[key] = value.strip()[:80] if key == "name" else value.strip()
        if not p["name"]:
            raise ValueError("A project needs a name")
        p["updated"] = int(time.time() * 1000)
        self._write(p)
        return self.get(pid)

    def delete(self, pid: str) -> bool:
        d = self._dir(pid)
        if not d.exists():
            return False
        shutil.rmtree(d)
        log.info("Project deleted: %s", pid)
        return True

    def add_file(self, pid: str, name: str, data: bytes) -> dict[str, Any]:
        self._read(pid)  # 404 if the project is gone
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("That file is over 10 MB")
        name = safe_filename(name)
        text = extract_text(name, data)
        d = self._dir(pid)
        (d / "files").mkdir(exist_ok=True)
        (d / "text").mkdir(exist_ok=True)
        (d / "files" / name).write_bytes(data)
        (d / "text" / (name + ".txt")).write_text(text, encoding="utf-8")
        return self.update(pid)  # bumps "updated"

    def delete_file(self, pid: str, name: str) -> bool:
        d = self._dir(pid)
        name = safe_filename(name)
        f = d / "files" / name
        if not f.exists():
            return False
        f.unlink()
        (d / "text" / (name + ".txt")).unlink(missing_ok=True)
        self.update(pid)
        return True

    # ------------------------------------------------------ prompt context --

    def _file_texts(self, pid: str) -> list[tuple[str, str]]:
        text_dir = self._dir(pid) / "text"
        out = []
        for t in sorted(text_dir.glob("*.txt")) if text_dir.exists() else []:
            out.append((t.name[:-4], t.read_text(encoding="utf-8", errors="replace")))
        return out

    def best_pieces(self, files: list[tuple[str, str]], question: str, budget: int) -> list[tuple[str, str]]:
        """Everything if it fits; otherwise the pieces that best match the question.

        Score = how many of the question's words appear in the piece (each
        word counted once). Pieces go back in their original order so the
        model reads them the way they were written.
        """
        if sum(len(t) for _, t in files) <= budget:
            return files
        q = set(words(question))
        pieces: list[tuple[int, int, str, str]] = []  # (score, order, file, text)
        order = 0
        for name, text in files:
            paragraphs = re.split(r"\n\s*\n", text)
            buf = ""
            for para in paragraphs:
                if buf and len(buf) + len(para) > PIECE_CHARS:
                    pieces.append((len(q & set(words(buf))), order, name, buf.strip()))
                    order += 1
                    buf = ""
                buf += para[: PIECE_CHARS * 2] + "\n\n"
            if buf.strip():
                pieces.append((len(q & set(words(buf))), order, name, buf.strip()))
                order += 1
        chosen, used = [], 0
        for score, o, name, text in sorted(pieces, key=lambda p: (-p[0], p[1])):
            if used + len(text) > budget:
                continue
            chosen.append((o, name, text))
            used += len(text)
        chosen.sort()
        return [(name, text) for _, name, text in chosen]

    def context(self, pid: str, question: str = "") -> Optional[tuple[str, str]]:
        """(project name, system message text) for a chat in this project."""
        try:
            p = self._read(pid)
        except LookupError:
            return None
        parts = [
            f'This chat is part of John\'s project "{p["name"]}". '
            "Use the project information below when it helps. "
            "If the files don't answer something, say so instead of guessing."
        ]
        if p.get("instructions"):
            parts.append("Project instructions (follow these):\n" + p["instructions"][:3000])
        if p.get("notes"):
            parts.append("Project notes:\n" + p["notes"][:3000])
        files = self._file_texts(pid)
        if files:
            budget = max(1000, self.budget_chars - sum(len(x) for x in parts))
            picked = self.best_pieces(files, question, budget)
            names = ", ".join(n for n, _ in files)
            parts.append(f"Project files: {names}")
            for name, text in picked:
                parts.append(f"--- from {name} ---\n{text}")
        return p["name"], "\n\n".join(parts)
