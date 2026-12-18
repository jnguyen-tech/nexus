"""Tests for Nexus projects (projects.py) and their use in chats.

Run from gipsy_hub/:   python -m unittest discover tests
"""

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tests"))

from fastapi.testclient import TestClient  # noqa: E402

import gipsy_hub  # noqa: E402
from projects import Projects, safe_filename  # noqa: E402

from test_hub import PORT, SEEN, collect, run  # noqa: E402  (starts the fake Ollama)


def tiny_pdf(text: str) -> bytes:
    """A minimal one-page PDF with [text] on it, built by hand."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{n:010d} 00000 n \n".encode() for n in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


class ProjectStoreTests(unittest.TestCase):
    def setUp(self):
        self.p = Projects(Path(tempfile.mkdtemp()), budget_chars=2000)

    def test_create_update_delete(self):
        made = self.p.create("OU transfer", instructions="Be brief", notes="Major: CS")
        self.assertEqual(self.p.list()[0]["name"], "OU transfer")
        self.p.update(made["id"], notes="Major: Computer Science")
        self.assertEqual(self.p.get(made["id"])["notes"], "Major: Computer Science")
        self.assertTrue(self.p.delete(made["id"]))
        self.assertEqual(self.p.list(), [])

    def test_needs_a_name(self):
        with self.assertRaises(ValueError):
            self.p.create("   ")

    def test_bad_ids_cant_escape_the_folder(self):
        with self.assertRaises(LookupError):
            self.p.get("../../etc")
        self.assertEqual(safe_filename("..\\..\\evil/../x.txt"), "x.txt")

    def test_files_text_and_pdf(self):
        pid = self.p.create("Class")["id"]
        self.p.add_file(pid, "syllabus.md", b"# CS 1323\nExam on Friday.")
        self.p.add_file(pid, "notes.pdf", tiny_pdf("Midterm covers recursion"))
        names = [f["name"] for f in self.p.get(pid)["files"]]
        self.assertEqual(names, ["notes.pdf", "syllabus.md"])
        _, text = self.p.context(pid, "when is the exam")
        self.assertIn("Exam on Friday", text)
        self.assertIn("recursion", text)
        self.assertTrue(self.p.delete_file(pid, "notes.pdf"))
        with self.assertRaises(ValueError):
            self.p.add_file(pid, "photo.png", b"\x89PNG")

    def test_only_matching_pieces_when_files_are_long(self):
        pid = self.p.create("Big")["id"]
        filler = "\n\n".join(f"Paragraph {i} about nothing special at all." * 5 for i in range(80))
        self.p.add_file(pid, "big.txt", (filler + "\n\nThe kaiju bunker code is 4471.\n\n" + filler).encode())
        _, text = self.p.context(pid, "what is the bunker code")
        self.assertIn("4471", text)
        self.assertLess(len(text), 2600)


class ProjectChatTests(unittest.TestCase):
    def setUp(self):
        gipsy_hub.CFG["ollama_url"] = f"http://127.0.0.1:{PORT}"
        gipsy_hub.AGENTS.last_agent = None
        gipsy_hub.MEMORY.folder = Path(tempfile.mkdtemp())
        gipsy_hub.PROJECTS = Projects(Path(tempfile.mkdtemp()))
        SEEN.clear()

    def test_api_and_chat_use_project(self):
        client = TestClient(gipsy_hub.app)
        made = client.post("/api/projects", json={"name": "Desk robot", "instructions": "Answer like a build log."})
        self.assertEqual(made.status_code, 200, made.text)
        pid = made.json()["id"]
        up = client.post(f"/api/projects/{pid}/files", files={"file": ("parts.txt", b"Servo: MG90S x4")})
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(up.json()["files"][0]["name"], "parts.txt")
        bad = client.post(f"/api/projects/{pid}/files", files={"file": ("a.exe", b"MZ")})
        self.assertEqual(bad.status_code, 400)

        evs = run(collect(gipsy_hub.ChatIn(messages=[{"role": "user", "content": "hi"}], project=pid)))
        self.assertIn("Using project: Desk robot", [e.get("text") for e in evs if e["type"] == "tool"])
        system_text = "\n".join(m["content"] for m in SEEN[0]["messages"] if m["role"] == "system")
        self.assertIn("Answer like a build log.", system_text)
        self.assertIn("MG90S", system_text)

        self.assertTrue(client.delete(f"/api/projects/{pid}").json()["deleted"])
        self.assertEqual(client.get(f"/api/projects/{pid}").status_code, 404)

    def test_unknown_project_is_ignored(self):
        evs = run(collect(gipsy_hub.ChatIn(messages=[{"role": "user", "content": "hi"}], project="abcdef123456")))
        self.assertEqual(evs[-1]["type"], "done")


if __name__ == "__main__":
    unittest.main()
