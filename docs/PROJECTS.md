# Projects

A project is a folder for chats about one thing, like a class or the desk robot build. Each project has:

* **Instructions**: how the agents should answer in it ("I'm in CS 1323. List deadlines first.").
* **Notes**: facts to remember in every chat ("Midterm Friday Oct 9").
* **Files**: PDF, text, Markdown, CSV or code files (up to 10 MB each).

Every chat you start inside a project sends the project's id with each question. The hub then adds the instructions, the notes and the parts of the files that match your question to the prompt, so Gipsy, Striker, Cherno and the others all know the background without you explaining it again.

![The Projects page](images/projects/projects.png)

![One project: start a chat, see its chats, edit instructions, notes and files](images/projects/project-page.png)

![A chat inside a project. The chip above the box shows which project the agents are reading](images/projects/project-chat.png)

## How to use it

1. Sidebar > **Projects** > **New project**. Give it a name and, if you like, instructions.
2. On the project page, use **Edit** to change the instructions or notes, and **Add files** to upload files.
3. Type in "Start a chat in ..." to begin a chat in that project. It also shows in the sidebar with a small folder icon.
4. The chip above the message box shows the project. Tap the x to leave it and start a plain chat.
5. The menu (top right of the project page) renames or deletes the project. Deleting removes its files on the PC and its chats on that device.

## How it works (for learning)

* **Where things live.** Projects are saved on the PC in `gipsy_hub/projects/` (or `docker-data/hub/projects/` in Docker), one folder each: `project.json` plus the files you uploaded and their text. Chats stay on each device like before; a chat just remembers its project's id.
* **Why on the PC.** The hub has to read the files anyway, and this way the phone, laptop and PC all see the same projects.
* **PDFs.** On upload the hub pulls the text out of the PDF once with `pypdf` and keeps it as a `.txt` next to the file. Scanned PDFs (pictures of pages) have no text, so they are refused with a message.
* **The context budget.** A local model can only read so much at once (its "context window", 16384 tokens here). So each question gets at most `project_context_chars` characters (8000 by default, about 2000 tokens) of project information. If the files are longer, they're cut into pieces of about 1200 characters, and the pieces that share the most words with your question are sent. It's the same open-book idea as the knowledge pack, with a simpler keyword score.
* **The prompt.** The project goes in as a second system message, after the agent's own prompt, so the agent keeps its personality and tools and also follows the project's instructions.

Code: `gipsy_hub/projects.py` (storage and picking file pieces), the `/api/projects` routes in `gipsy_hub/gipsy_hub.py`, and `gipsy_app/lib/projects_page.dart` in the app.

## API

| Method | Path | Does |
|---|---|---|
| GET | `/api/projects` | List projects (with file names) |
| POST | `/api/projects` | Create `{name, instructions, notes}` |
| GET / PUT / DELETE | `/api/projects/{id}` | Read, change or delete one |
| POST | `/api/projects/{id}/files` | Upload a file (form field `file`) |
| DELETE | `/api/projects/{id}/files/{name}` | Remove a file |
| POST | `/api/chat` | Add `"project": "<id>"` to use a project |
