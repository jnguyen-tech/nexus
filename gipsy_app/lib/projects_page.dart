import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import 'brain.dart';
import 'hub_client.dart';
import 'theme.dart';

/// All your projects, as cards. A project is a folder for chats with its own
/// instructions, notes and files, which every agent reads in its chats.
class ProjectsPage extends StatefulWidget {
  const ProjectsPage({super.key, required this.brain});
  final GipsyBrain brain;

  @override
  State<ProjectsPage> createState() => _ProjectsPageState();
}

class _ProjectsPageState extends State<ProjectsPage> {
  bool _loading = true;
  String? _error;

  GipsyBrain get brain => widget.brain;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      await brain.loadProjects();
    } catch (e) {
      _error = e.toString();
    }
    if (mounted) setState(() => _loading = false);
  }

  Future<void> _create() async {
    final made = await showDialog<Project>(
      context: context,
      builder: (_) => _NewProjectDialog(hub: brain.hub),
    );
    if (made == null || !mounted) return;
    await brain.loadProjects().catchError((_) {});
    if (!mounted) return;
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => ProjectPage(brain: brain, project: made),
      ),
    );
    if (mounted) setState(() {});
  }

  Future<void> _open(Project p) async {
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => ProjectPage(brain: brain, project: p),
      ),
    );
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final projects = brain.projects;
    return Scaffold(
      backgroundColor: NexusUi.page,
      appBar: AppBar(
        backgroundColor: NexusUi.page,
        title: const Text('Projects'),
        actions: [
          Padding(
            padding: const EdgeInsets.only(right: 12),
            child: FilledButton.icon(
              onPressed: _create,
              icon: const Icon(Icons.add, size: 18),
              label: const Text('New project'),
            ),
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
          ? _Message(
              icon: Icons.cloud_off,
              text: _error!,
              action: TextButton(onPressed: _load, child: const Text('Retry')),
            )
          : projects.isEmpty
          ? _Message(
              icon: Icons.folder_open,
              text:
                  'No projects yet.\nA project groups chats about one thing (a class, the robot build) and gives the '
                  'agents its instructions, notes and files.',
              action: FilledButton.icon(
                onPressed: _create,
                icon: const Icon(Icons.add),
                label: const Text('New project'),
              ),
            )
          : LayoutBuilder(
              builder: (context, box) {
                final columns = (box.maxWidth / 340).floor().clamp(1, 4);
                return GridView.builder(
                  padding: const EdgeInsets.all(20),
                  gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                    crossAxisCount: columns,
                    mainAxisSpacing: 14,
                    crossAxisSpacing: 14,
                    mainAxisExtent: 132,
                  ),
                  itemCount: projects.length,
                  itemBuilder: (_, i) {
                    final p = projects[i];
                    final chats = brain.history.chats.where((c) => c.projectId == p.id).length;
                    return _ProjectCard(project: p, chats: chats, onTap: () => _open(p));
                  },
                );
              },
            ),
    );
  }
}

class _ProjectCard extends StatelessWidget {
  const _ProjectCard({required this.project, required this.chats, required this.onTap});
  final Project project;
  final int chats;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final about = project.instructions.isNotEmpty ? project.instructions : project.notes;
    return Material(
      color: NexusUi.field,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: NexusUi.line),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.folder_outlined, size: 20, color: GipsyColors.amber),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      project.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: NexusUi.text),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Expanded(
                child: Text(
                  about.isEmpty ? 'No instructions yet' : about,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(color: NexusUi.muted, fontSize: 13),
                ),
              ),
              Text(
                '${_count(chats, 'chat')} · ${_count(project.files.length, 'file')}',
                style: const TextStyle(color: NexusUi.muted, fontSize: 12),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

String _count(int n, String word) => '$n ${n == 1 ? word : '${word}s'}';

class _Message extends StatelessWidget {
  const _Message({required this.icon, required this.text, required this.action});
  final IconData icon;
  final String text;
  final Widget action;

  @override
  Widget build(BuildContext context) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 420),
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 44, color: NexusUi.muted),
            const SizedBox(height: 14),
            Text(
              text,
              textAlign: TextAlign.center,
              style: const TextStyle(color: NexusUi.muted, height: 1.4),
            ),
            const SizedBox(height: 16),
            action,
          ],
        ),
      ),
    ),
  );
}

class _NewProjectDialog extends StatefulWidget {
  const _NewProjectDialog({required this.hub});
  final HubClient hub;

  @override
  State<_NewProjectDialog> createState() => _NewProjectDialogState();
}

class _NewProjectDialogState extends State<_NewProjectDialog> {
  final _name = TextEditingController();
  final _instructions = TextEditingController();
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _instructions.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_name.text.trim().isEmpty) {
      setState(() => _error = 'Give it a name');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final p = await widget.hub.createProject(_name.text, instructions: _instructions.text);
      if (mounted) Navigator.pop(context, p);
    } catch (e) {
      if (mounted) {
        setState(() {
          _saving = false;
          _error = e.toString();
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    backgroundColor: NexusUi.field,
    title: const Text('New project'),
    content: SizedBox(
      width: 440,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          TextField(
            controller: _name,
            autofocus: true,
            decoration: const InputDecoration(labelText: 'Name', hintText: 'e.g. OU transfer, Desk robot build'),
            onSubmitted: (_) => _save(),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _instructions,
            minLines: 3,
            maxLines: 6,
            decoration: const InputDecoration(
              labelText: 'Instructions (optional)',
              hintText: 'How should the agents help in this project?',
              alignLabelWithHint: true,
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Text(_error!, style: const TextStyle(color: Color(0xFFFF7A6B))),
            ),
        ],
      ),
    ),
    actions: [
      TextButton(onPressed: _saving ? null : () => Navigator.pop(context), child: const Text('Cancel')),
      FilledButton(onPressed: _saving ? null : _save, child: Text(_saving ? 'Creating...' : 'Create')),
    ],
  );
}

// ------------------------------------------------------------ one project --

/// One project: start a chat in it, see its chats, and edit what the agents
/// get to read (instructions, notes, files).
class ProjectPage extends StatefulWidget {
  const ProjectPage({super.key, required this.brain, required this.project});
  final GipsyBrain brain;
  final Project project;

  @override
  State<ProjectPage> createState() => _ProjectPageState();
}

class _ProjectPageState extends State<ProjectPage> {
  late Project _p = widget.project;
  final _ask = TextEditingController();
  bool _uploading = false;

  GipsyBrain get brain => widget.brain;

  @override
  void dispose() {
    _ask.dispose();
    super.dispose();
  }

  void _snack(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  void _replace(Project p) {
    setState(() => _p = p);
    brain.projects = [for (final x in brain.projects) x.id == p.id ? p : x];
  }

  /// Starts a new chat in this project and goes back to the chat screen.
  void _startChat([String? text]) {
    brain.newChatInProject(_p);
    Navigator.of(context).popUntil((r) => r.isFirst);
    final t = (text ?? '').trim();
    if (t.isNotEmpty) brain.ask(t);
  }

  void _openChat(String id) {
    brain.openChat(id);
    Navigator.of(context).popUntil((r) => r.isFirst);
  }

  Future<void> _editText({
    required String title,
    required String hint,
    required String value,
    required bool isNotes,
  }) async {
    final controller = TextEditingController(text: value);
    final saved = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: NexusUi.field,
        title: Text(title),
        content: SizedBox(
          width: 560,
          child: TextField(
            controller: controller,
            autofocus: true,
            minLines: 8,
            maxLines: 16,
            decoration: InputDecoration(hintText: hint),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, controller.text), child: const Text('Save')),
        ],
      ),
    );
    controller.dispose();
    if (saved == null) return;
    try {
      _replace(
        await brain.hub.updateProject(_p.id, instructions: isNotes ? null : saved, notes: isNotes ? saved : null),
      );
    } catch (e) {
      _snack(e.toString());
    }
  }

  Future<void> _rename() async {
    final controller = TextEditingController(text: _p.name);
    final name = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: NexusUi.field,
        title: const Text('Rename project'),
        content: TextField(controller: controller, autofocus: true, onSubmitted: (v) => Navigator.pop(ctx, v)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, controller.text), child: const Text('Save')),
        ],
      ),
    );
    controller.dispose();
    if (name == null || name.trim().isEmpty) return;
    try {
      _replace(await brain.hub.updateProject(_p.id, name: name));
    } catch (e) {
      _snack(e.toString());
    }
  }

  Future<void> _delete() async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: NexusUi.field,
        title: const Text('Delete project?'),
        content: Text(
          '"${_p.name}", its files on the PC and its chats on this device will be deleted. This can\'t be undone.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete', style: TextStyle(color: Color(0xFFFF7A6B))),
          ),
        ],
      ),
    );
    if (yes != true) return;
    try {
      await brain.deleteProject(_p.id);
      if (mounted) Navigator.pop(context);
    } catch (e) {
      _snack(e.toString());
    }
  }

  Future<void> _addFiles() async {
    // Works the same on Windows, iPhone, Android and in the web app: we read
    // the file's bytes and upload them (a browser never gives a page the
    // file's real path on disk).
    final picked = await FilePicker.pickFiles();
    if (picked.isEmpty) return;
    setState(() => _uploading = true);
    for (final f in picked) {
      try {
        _replace(await brain.hub.addProjectFile(_p.id, f.name, await f.readAsBytes()));
      } catch (e) {
        _snack('${f.name}: $e');
      }
    }
    if (mounted) setState(() => _uploading = false);
  }

  Future<void> _removeFile(String name) async {
    try {
      await brain.hub.deleteProjectFile(_p.id, name);
      _replace(await brain.hub.updateProject(_p.id));
    } catch (e) {
      _snack(e.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.sizeOf(context).width >= 900;
    final chats = brain.history.chats.where((c) => c.projectId == _p.id).toList();

    final left = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TextField(
          controller: _ask,
          minLines: 1,
          maxLines: 5,
          textInputAction: TextInputAction.send,
          onSubmitted: _startChat,
          decoration: InputDecoration(
            hintText: 'Start a chat in ${_p.name}...',
            filled: true,
            fillColor: NexusUi.field,
            border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
            suffixIcon: IconButton(
              tooltip: 'Send',
              icon: const Icon(Icons.arrow_upward, color: GipsyColors.amber),
              onPressed: () => _startChat(_ask.text),
            ),
          ),
        ),
        const SizedBox(height: 22),
        const _Label('Chats in this project'),
        if (chats.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 8),
            child: Text(
              'No chats yet. Ask something above and the agents will read this project\'s instructions, notes and files first.',
              style: TextStyle(color: NexusUi.muted, fontSize: 13, height: 1.4),
            ),
          ),
        for (final c in chats)
          ListTile(
            contentPadding: const EdgeInsets.symmetric(horizontal: 8),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
            hoverColor: NexusUi.hover,
            leading: const Icon(Icons.chat_bubble_outline, size: 18, color: NexusUi.muted),
            title: Text(c.title, maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 14)),
            subtitle: Text(_ago(c.updated), style: const TextStyle(color: NexusUi.muted, fontSize: 12)),
            onTap: () => _openChat(c.id),
          ),
      ],
    );

    final right = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _Panel(
          title: 'Instructions',
          help: 'How the agents should answer in this project',
          onEdit: () => _editText(
            title: 'Instructions',
            hint: 'e.g. I\'m transferring to OU for Computer Science. Keep answers short and list deadlines first.',
            value: _p.instructions,
            isNotes: false,
          ),
          child: _PanelText(_p.instructions, empty: 'No instructions yet'),
        ),
        const SizedBox(height: 14),
        _Panel(
          title: 'Notes',
          help: 'Facts to remember in every chat here',
          onEdit: () => _editText(
            title: 'Notes',
            hint: 'e.g. Servos: MG90S x4. Board: ESP32-S3. Budget \$60.',
            value: _p.notes,
            isNotes: true,
          ),
          child: _PanelText(_p.notes, empty: 'No notes yet'),
        ),
        const SizedBox(height: 14),
        _Panel(
          title: 'Files',
          help: 'PDF, text, Markdown, CSV or code. Agents read the parts that match your question.',
          editIcon: _uploading ? null : Icons.upload_file,
          editLabel: 'Add files',
          onEdit: _uploading ? null : _addFiles,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_uploading) const LinearProgressIndicator(minHeight: 2),
              if (_p.files.isEmpty && !_uploading) const _PanelText('', empty: 'No files yet'),
              for (final f in _p.files)
                Row(
                  children: [
                    const Icon(Icons.description_outlined, size: 18, color: NexusUi.muted),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text(
                        f['name'] as String,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13.5),
                      ),
                    ),
                    Text(_size(f['bytes'] as int? ?? 0), style: const TextStyle(color: NexusUi.muted, fontSize: 12)),
                    IconButton(
                      tooltip: 'Remove file',
                      icon: const Icon(Icons.close, size: 16, color: NexusUi.muted),
                      onPressed: () => _removeFile(f['name'] as String),
                    ),
                  ],
                ),
            ],
          ),
        ),
      ],
    );

    return Scaffold(
      backgroundColor: NexusUi.page,
      appBar: AppBar(
        backgroundColor: NexusUi.page,
        title: Row(
          children: [
            const Icon(Icons.folder_outlined, color: GipsyColors.amber),
            const SizedBox(width: 10),
            Flexible(child: Text(_p.name, overflow: TextOverflow.ellipsis)),
          ],
        ),
        actions: [
          PopupMenuButton<String>(
            tooltip: 'Project options',
            onSelected: (v) => v == 'rename' ? _rename() : _delete(),
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'rename', child: Text('Rename')),
              PopupMenuItem(
                value: 'delete',
                child: Text('Delete project', style: TextStyle(color: Color(0xFFFF7A6B))),
              ),
            ],
          ),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 12, 20, 32),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 1100),
            child: wide
                ? Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(flex: 3, child: left),
                      const SizedBox(width: 28),
                      Expanded(flex: 2, child: right),
                    ],
                  )
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [left, const SizedBox(height: 24), right],
                  ),
          ),
        ),
      ),
    );
  }
}

String _size(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).round()} KB';
  return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
}

String _ago(DateTime t) {
  final d = DateTime.now().difference(t);
  if (d.inMinutes < 1) return 'just now';
  if (d.inHours < 1) return '${d.inMinutes} min ago';
  if (d.inDays < 1) return '${d.inHours} h ago';
  if (d.inDays < 30) return '${_count(d.inDays, 'day')} ago';
  return '${t.year}-${t.month.toString().padLeft(2, '0')}-${t.day.toString().padLeft(2, '0')}';
}

class _Label extends StatelessWidget {
  const _Label(this.text);
  final String text;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 6),
    child: Text(
      text,
      style: const TextStyle(color: NexusUi.muted, fontSize: 12.5, fontWeight: FontWeight.w600),
    ),
  );
}

class _Panel extends StatelessWidget {
  const _Panel({
    required this.title,
    required this.help,
    required this.child,
    this.onEdit,
    this.editIcon = Icons.edit_outlined,
    this.editLabel = 'Edit',
  });
  final String title;
  final String help;
  final Widget child;
  final VoidCallback? onEdit;
  final IconData? editIcon;
  final String editLabel;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.fromLTRB(16, 12, 8, 14),
    decoration: BoxDecoration(
      color: NexusUi.field,
      borderRadius: BorderRadius.circular(14),
      border: Border.all(color: NexusUi.line),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(title, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15)),
            ),
            if (editIcon != null)
              TextButton.icon(onPressed: onEdit, icon: Icon(editIcon, size: 16), label: Text(editLabel)),
          ],
        ),
        Padding(
          padding: const EdgeInsets.only(right: 8, bottom: 8),
          child: Text(help, style: const TextStyle(color: NexusUi.muted, fontSize: 12)),
        ),
        Padding(padding: const EdgeInsets.only(right: 8), child: child),
      ],
    ),
  );
}

class _PanelText extends StatelessWidget {
  const _PanelText(this.text, {required this.empty});
  final String text;
  final String empty;

  @override
  Widget build(BuildContext context) => Text(
    text.isEmpty ? empty : text,
    maxLines: 8,
    overflow: TextOverflow.ellipsis,
    style: TextStyle(color: text.isEmpty ? NexusUi.muted : NexusUi.text, fontSize: 13.5, height: 1.4),
  );
}
