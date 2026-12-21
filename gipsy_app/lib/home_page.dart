import 'package:flutter/material.dart';

import 'agent_look.dart';
import 'brain.dart';
import 'market_chart.dart';
import 'projects_page.dart';
import 'settings_page.dart';
import 'theme.dart';
import 'visor.dart';
import 'week_page.dart';

/// The Nexus dashboard.
///
/// Layout (wide screens: laptop, desktop, landscape iPad):
///
///   +-----------+------------------------------------------+
///   | sidebar   |                            [NEXUS logo]  |
///   | New chat  |              (helmet visor)              |
///   | Projects  |        Good evening. What's the mission? |
///   | This week |                                          |
///   | Settings  |      [ message box  | agent v | brain v ]|
///   | Chats...  |          suggestions                     |
///   +-----------+------------------------------------------+
///
/// Phones and portrait iPad get the same page, with the sidebar tucked into
/// a slide-out drawer behind the menu button.
class HomePage extends StatefulWidget {
  const HomePage({super.key, required this.brain});
  final GipsyBrain brain;

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  final _input = TextEditingController();
  final _inputFocus = FocusNode();
  final _scroll = ScrollController();
  final _scaffold = GlobalKey<ScaffoldState>();

  /// Wide screens can hide the sidebar with the button at its top.
  bool _sidebarOpen = true;

  GipsyBrain get brain => widget.brain;

  @override
  void initState() {
    super.initState();
    brain.addListener(_onChange);
  }

  @override
  void dispose() {
    brain.removeListener(_onChange);
    _input.dispose();
    _inputFocus.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _onChange() {
    if (!mounted) return;
    setState(() {});
    // Keep the newest message in view while a reply streams in.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(
          _scroll.position.maxScrollExtent,
          duration: const Duration(milliseconds: 200),
          curve: Curves.easeOut,
        );
      }
    });
  }

  void _send([String? text]) {
    final t = text ?? _input.text;
    _input.clear();
    brain.ask(t);
  }

  /// Puts text in the box without sending, for prompts you finish yourself.
  void _prefill(String text) {
    _input.text = text;
    _input.selection = TextSelection.collapsed(offset: text.length);
    _inputFocus.requestFocus();
  }

  void _tapVisor() {
    if (brain.mode == GipsyMode.speaking || brain.mode == GipsyMode.thinking) {
      brain.cancel();
    } else {
      brain.wakeAndListen();
    }
  }

  Future<void> _openSettings() async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => SettingsPage(brain: brain)));
    await brain.settingsChanged();
  }

  void _openProjects() => Navigator.of(context).push(MaterialPageRoute(builder: (_) => ProjectsPage(brain: brain)));

  void _openWeek() => Navigator.of(context).push(MaterialPageRoute(builder: (_) => WeekPage(hub: brain.hub)));

  String get _modeLabel {
    final who = brain.activeAgent == 'gipsy' ? '' : '${AgentLook.of(brain.activeAgent).name} · ';
    return switch (brain.mode) {
      GipsyMode.sleeping =>
        brain.settings.wakeWord && brain.micAllowed ? 'Asleep · say "Hey Gipsy" or tap' : 'Asleep · tap to wake',
      GipsyMode.idle => '${who}Awake',
      GipsyMode.listening => '${who}Listening...',
      GipsyMode.thinking => '${who}Thinking...',
      GipsyMode.speaking => '${who}Speaking',
    };
  }

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.sizeOf(context).width >= 820;
    final sidebar = _Sidebar(
      brain: brain,
      onNewChat: () {
        brain.clearChat();
        _closeDrawer();
        _inputFocus.requestFocus();
      },
      onOpenChat: (id) {
        brain.openChat(id);
        _closeDrawer();
      },
      onProjects: () {
        _closeDrawer();
        _openProjects();
      },
      onWeek: () {
        _closeDrawer();
        _openWeek();
      },
      onSettings: () {
        _closeDrawer();
        _openSettings();
      },
      onCollapse: wide ? () => setState(() => _sidebarOpen = false) : _closeDrawer,
    );

    return Scaffold(
      key: _scaffold,
      backgroundColor: NexusUi.page,
      // On phones the sidebar slides in from the left.
      drawer: wide ? null : Drawer(backgroundColor: NexusUi.sidebar, width: 290, child: sidebar),
      body: SafeArea(
        child: Row(
          children: [
            if (wide && _sidebarOpen) ...[
              SizedBox(width: 272, child: sidebar),
              const VerticalDivider(width: 1, thickness: 1, color: NexusUi.line),
            ],
            Expanded(
              child: _main(showMenuButton: !wide || !_sidebarOpen, wide: wide),
            ),
          ],
        ),
      ),
    );
  }

  void _closeDrawer() {
    if (_scaffold.currentState?.isDrawerOpen ?? false) Navigator.of(context).pop();
  }

  Widget _main({required bool showMenuButton, required bool wide}) {
    final chatting = brain.lines.isNotEmpty;
    final project = brain.currentProject;
    final box = _Composer(brain: brain, input: _input, focus: _inputFocus, onSend: _send);
    // In a project chat, a chip above the box says which project the agents
    // are reading. The x leaves the project (starts a plain new chat).
    final Widget composer = project == null
        ? box
        : Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Padding(
                padding: const EdgeInsets.only(bottom: 8, left: 4),
                child: InputChip(
                  avatar: const Icon(Icons.folder_outlined, size: 16, color: GipsyColors.amber),
                  label: Text(project.name, style: const TextStyle(fontSize: 12.5)),
                  tooltip: 'Agents read this project\'s instructions, notes and files',
                  backgroundColor: NexusUi.field,
                  side: const BorderSide(color: NexusUi.line),
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => ProjectPage(brain: brain, project: project),
                    ),
                  ),
                  onDeleted: brain.clearChat,
                  deleteButtonTooltipMessage: 'Leave project',
                ),
              ),
              box,
            ],
          );
    return Column(
      children: [
        _TopBar(
          brain: brain,
          showMenuButton: showMenuButton,
          onMenu: () => wide ? setState(() => _sidebarOpen = true) : _scaffold.currentState?.openDrawer(),
          // Once you're chatting, the visor moves up here so it's always visible.
          visor: chatting
              ? GestureDetector(
                  onTap: _tapVisor,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Visor(
                        mode: brain.mode,
                        level: brain.visorLevel,
                        size: 58,
                        alert: brain.kaijuActive,
                        agent: brain.activeAgent,
                      ),
                      const SizedBox(width: 8),
                      Flexible(
                        child: _StatusText(brain: brain, label: _modeLabel),
                      ),
                    ],
                  ),
                )
              : null,
        ),
        Expanded(
          child: chatting
              ? Column(
                  children: [
                    Expanded(
                      child: ListView.builder(
                        controller: _scroll,
                        padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
                        itemCount: brain.lines.length,
                        itemBuilder: (_, i) => _Centered(
                          child: _Message(line: brain.lines[i], showThinking: brain.settings.showThinking),
                        ),
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
                      child: _Centered(child: composer),
                    ),
                  ],
                )
              : _Welcome(
                  brain: brain,
                  modeLabel: _modeLabel,
                  onTapVisor: _tapVisor,
                  composer: composer,
                  onSuggestion: _send,
                  onPrefill: _prefill,
                ),
        ),
      ],
    );
  }
}

/// Keeps the chat in a readable column in the middle of big screens.
class _Centered extends StatelessWidget {
  const _Centered({required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) => Center(
    child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 760), child: child),
  );
}

// ------------------------------------------------------------- top bar ----

class _TopBar extends StatelessWidget {
  const _TopBar({required this.brain, required this.showMenuButton, required this.onMenu, this.visor});
  final GipsyBrain brain;
  final bool showMenuButton;
  final VoidCallback onMenu;
  final Widget? visor;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 64,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12),
        child: Row(
          children: [
            if (showMenuButton)
              IconButton(
                tooltip: 'Open sidebar',
                icon: const Icon(Icons.menu, color: NexusUi.muted),
                onPressed: onMenu,
              ),
            const SizedBox(width: 4),
            Expanded(child: visor ?? const SizedBox()),
            const SizedBox(width: 12),
            // The Nexus logo, top-right on every screen.
            Tooltip(
              message: 'Nexus · local multi-agent AI',
              child: Image.asset('assets/brand/nexus_lockup.png', height: 26, filterQuality: FilterQuality.medium),
            ),
            const SizedBox(width: 8),
          ],
        ),
      ),
    );
  }
}

class _StatusText extends StatelessWidget {
  const _StatusText({required this.brain, required this.label});
  final GipsyBrain brain;
  final String label;

  @override
  Widget build(BuildContext context) {
    final asleep = brain.mode == GipsyMode.sleeping;
    return Text(
      label,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(
        fontSize: 13,
        fontWeight: FontWeight.w600,
        color: asleep ? NexusUi.muted : AgentLook.of(brain.activeAgent).accent,
      ),
    );
  }
}

// ------------------------------------------------------------- sidebar ----

class _Sidebar extends StatefulWidget {
  const _Sidebar({
    required this.brain,
    required this.onNewChat,
    required this.onOpenChat,
    required this.onProjects,
    required this.onWeek,
    required this.onSettings,
    required this.onCollapse,
  });
  final GipsyBrain brain;
  final VoidCallback onNewChat;
  final ValueChanged<String> onOpenChat;
  final VoidCallback onProjects;
  final VoidCallback onWeek;
  final VoidCallback onSettings;
  final VoidCallback onCollapse;

  @override
  State<_Sidebar> createState() => _SidebarState();
}

class _SidebarState extends State<_Sidebar> {
  bool _searching = false;
  final _search = TextEditingController();

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final brain = widget.brain;
    final chats = brain.history.chats.where((c) => c.matches(_search.text)).toList();
    final online = brain.hubInfo?.ollamaUp == true;

    return ColoredBox(
      color: NexusUi.sidebar,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(8, 10, 8, 6),
            child: Row(
              children: [
                IconButton(
                  tooltip: 'Close sidebar',
                  icon: const Icon(Icons.view_sidebar_outlined, color: NexusUi.muted, size: 20),
                  onPressed: widget.onCollapse,
                ),
                const Spacer(),
                IconButton(
                  tooltip: 'Search chats',
                  icon: Icon(
                    _searching ? Icons.close : Icons.search,
                    color: _searching ? GipsyColors.amber : NexusUi.muted,
                    size: 20,
                  ),
                  onPressed: () => setState(() {
                    _searching = !_searching;
                    if (!_searching) _search.clear();
                  }),
                ),
              ],
            ),
          ),
          if (_searching)
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
              child: TextField(
                controller: _search,
                autofocus: true,
                onChanged: (_) => setState(() {}),
                style: const TextStyle(fontSize: 14),
                decoration: InputDecoration(
                  hintText: 'Search chats',
                  prefixIcon: const Icon(Icons.search, size: 18, color: NexusUi.muted),
                  isDense: true,
                  filled: true,
                  fillColor: NexusUi.field,
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(10),
                    borderSide: const BorderSide(color: NexusUi.line),
                  ),
                  enabledBorder: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(10),
                    borderSide: const BorderSide(color: NexusUi.line),
                  ),
                ),
              ),
            ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10),
            child: _NewChatButton(onTap: widget.onNewChat),
          ),
          const SizedBox(height: 8),
          _NavItem(icon: Icons.folder_outlined, label: 'Projects', onTap: widget.onProjects),
          _NavItem(icon: Icons.calendar_month_outlined, label: 'This week', onTap: widget.onWeek),
          _NavItem(icon: Icons.tune, label: 'Settings', onTap: widget.onSettings),
          const Padding(
            padding: EdgeInsets.fromLTRB(20, 20, 20, 6),
            child: Text(
              'Chats',
              style: TextStyle(color: NexusUi.muted, fontSize: 12.5, fontWeight: FontWeight.w600),
            ),
          ),
          Expanded(
            child: chats.isEmpty
                ? Padding(
                    padding: const EdgeInsets.fromLTRB(20, 4, 20, 0),
                    child: Text(
                      _search.text.isEmpty ? 'No chats yet' : 'No chats match "${_search.text}"',
                      style: const TextStyle(color: NexusUi.muted, fontSize: 13),
                    ),
                  )
                : ListView.builder(
                    padding: const EdgeInsets.symmetric(horizontal: 8),
                    itemCount: chats.length,
                    itemBuilder: (_, i) => _ChatTile(
                      title: chats[i].title,
                      project: brain.projectById(chats[i].projectId)?.name,
                      selected: chats[i].id == brain.currentChatId,
                      onTap: () => widget.onOpenChat(chats[i].id),
                      onDelete: () => brain.deleteChat(chats[i].id),
                    ),
                  ),
          ),
          const Divider(height: 1, color: NexusUi.line),
          // Hub status: green dot = your PC and Ollama are reachable. Tap to retry.
          Padding(
            padding: const EdgeInsets.fromLTRB(8, 6, 8, 8),
            child: Row(
              children: [
                Expanded(
                  child: InkWell(
                    borderRadius: BorderRadius.circular(8),
                    onTap: brain.reconnect,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                      child: Row(
                        children: [
                          Icon(
                            Icons.circle,
                            size: 8,
                            color: online ? const Color(0xFF5EE6A0) : const Color(0xFFFF5D5D),
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              brain.status,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(color: NexusUi.muted, fontSize: 12),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
                IconButton(
                  tooltip: 'Put Gipsy to sleep',
                  icon: const Icon(Icons.bedtime_outlined, color: NexusUi.muted, size: 20),
                  onPressed: brain.sleepNow,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _NewChatButton extends StatelessWidget {
  const _NewChatButton({required this.onTap});
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Material(
    color: NexusUi.field,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(12),
      side: const BorderSide(color: NexusUi.line),
    ),
    child: InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: onTap,
      child: const Padding(
        padding: EdgeInsets.symmetric(horizontal: 12, vertical: 11),
        child: Row(
          children: [
            Icon(Icons.add_circle, color: GipsyColors.amber, size: 20),
            SizedBox(width: 10),
            Text(
              'New chat',
              style: TextStyle(color: NexusUi.text, fontSize: 14, fontWeight: FontWeight.w500),
            ),
          ],
        ),
      ),
    ),
  );
}

class _NavItem extends StatelessWidget {
  const _NavItem({required this.icon, required this.label, required this.onTap});
  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 8),
    child: InkWell(
      borderRadius: BorderRadius.circular(10),
      hoverColor: NexusUi.hover,
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        child: Row(
          children: [
            Icon(icon, size: 19, color: NexusUi.muted),
            const SizedBox(width: 12),
            Text(label, style: const TextStyle(color: NexusUi.text, fontSize: 14)),
          ],
        ),
      ),
    ),
  );
}

/// One past chat. The "..." menu appears on hover (or on the open chat).
/// On a phone or tablet (no mouse to hover), press and hold a chat instead.
class _ChatTile extends StatefulWidget {
  const _ChatTile({
    required this.title,
    this.project,
    required this.selected,
    required this.onTap,
    required this.onDelete,
  });
  final String title;

  /// Name of the project this chat is in, shown as a small folder icon.
  final String? project;
  final bool selected;
  final VoidCallback onTap;
  final VoidCallback onDelete;

  @override
  State<_ChatTile> createState() => _ChatTileState();
}

class _ChatTileState extends State<_ChatTile> {
  bool _hover = false;

  /// Asks "Delete this chat?" first, because a deleted chat can't come back.
  Future<void> _confirmDelete() async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: NexusUi.field,
        title: const Text('Delete chat?'),
        content: Text('"${widget.title}" will be removed from this device.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete', style: TextStyle(color: Color(0xFFFF7A6B))),
          ),
        ],
      ),
    );
    if (yes == true) widget.onDelete();
  }

  @override
  Widget build(BuildContext context) {
    final showMenuButton = _hover || widget.selected;
    return MouseRegion(
      onEnter: (_) => setState(() => _hover = true),
      onExit: (_) => setState(() => _hover = false),
      child: Material(
        color: widget.selected ? NexusUi.hover : Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          hoverColor: NexusUi.hover,
          onTap: widget.onTap,
          onLongPress: _confirmDelete,
          child: Padding(
            padding: const EdgeInsets.only(left: 12),
            child: SizedBox(
              height: 40,
              child: Row(
                children: [
                  if (widget.project != null)
                    Padding(
                      padding: const EdgeInsets.only(right: 6),
                      child: Tooltip(
                        message: widget.project!,
                        child: const Icon(Icons.folder_outlined, size: 14, color: NexusUi.muted),
                      ),
                    ),
                  Expanded(
                    child: Text(
                      widget.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(color: widget.selected ? NexusUi.text : const Color(0xFFC3C8D2), fontSize: 13.5),
                    ),
                  ),
                  // Why Visibility and not "if (hover)": opening the menu moves
                  // the mouse "off" the tile, which used to remove this button
                  // from the screen. A removed PopupMenuButton ignores the item
                  // you pick, so Delete did nothing. Visibility only hides the
                  // button; it stays alive and still hears your choice.
                  Visibility(
                    visible: showMenuButton,
                    maintainState: true,
                    maintainAnimation: true,
                    maintainSize: true,
                    child: PopupMenuButton<String>(
                      tooltip: 'Chat options',
                      icon: const Icon(Icons.more_horiz, size: 18, color: NexusUi.muted),
                      onSelected: (choice) {
                        if (choice == 'delete') _confirmDelete();
                      },
                      itemBuilder: (_) => const [
                        PopupMenuItem(
                          value: 'delete',
                          child: Row(
                            children: [
                              Icon(Icons.delete_outline, size: 18, color: Color(0xFFFF7A6B)),
                              SizedBox(width: 10),
                              Text('Delete'),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

// ------------------------------------------------------------- welcome ----

/// The empty-chat screen: helmet, greeting, message box, quick starts.
class _Welcome extends StatelessWidget {
  const _Welcome({
    required this.brain,
    required this.modeLabel,
    required this.onTapVisor,
    required this.composer,
    required this.onSuggestion,
    required this.onPrefill,
  });
  final GipsyBrain brain;
  final String modeLabel;
  final VoidCallback onTapVisor;
  final Widget composer;
  final ValueChanged<String> onSuggestion;
  final ValueChanged<String> onPrefill;

  static String get _greeting {
    final h = DateTime.now().hour;
    if (h < 5) return 'Up late?';
    if (h < 12) return 'Good morning.';
    if (h < 18) return 'Good afternoon.';
    return 'Good evening.';
  }

  @override
  Widget build(BuildContext context) {
    final size = MediaQuery.sizeOf(context);
    final visorSize = size.height < 700 ? 140.0 : (size.width < 600 ? 170.0 : 200.0);
    final pinned = brain.settings.agent != 'auto';
    final look = AgentLook.of(brain.settings.agent);

    return LayoutBuilder(
      builder: (context, box) => SingleChildScrollView(
        padding: const EdgeInsets.symmetric(horizontal: 16),
        child: ConstrainedBox(
          constraints: BoxConstraints(minHeight: box.maxHeight),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 720),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  GestureDetector(
                    onTap: onTapVisor,
                    child: Visor(
                      mode: brain.mode,
                      level: brain.visorLevel,
                      size: visorSize,
                      alert: brain.kaijuActive,
                      agent: brain.activeAgent,
                    ),
                  ),
                  const SizedBox(height: 6),
                  _StatusText(brain: brain, label: modeLabel),
                  const SizedBox(height: 22),
                  Text(
                    "$_greeting What's the mission?",
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: NexusUi.text,
                      fontSize: size.width < 600 ? 24 : 30,
                      fontWeight: FontWeight.w600,
                      letterSpacing: -0.3,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    pinned
                        ? '${look.name} will answer · ${look.role}'
                        : 'Nexus picks the right agent for each question',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: pinned ? look.accent : NexusUi.muted, fontSize: 13.5),
                  ),
                  const SizedBox(height: 22),
                  composer,
                  const SizedBox(height: 14),
                  _Suggestion(
                    icon: Icons.calendar_month_outlined,
                    label: 'Plan my week',
                    onTap: () => onSuggestion("What's on my plate this week?"),
                  ),
                  _Suggestion(
                    icon: Icons.show_chart,
                    label: 'Check gold, silver and bonds',
                    onTap: () => onSuggestion('How are gold, silver and bonds doing today?'),
                  ),
                  _Suggestion(
                    icon: Icons.menu_book_outlined,
                    label: 'What school work is due soon?',
                    onTap: () => onSuggestion('What school work is due soon?'),
                  ),
                  _Suggestion(icon: Icons.alarm, label: 'Remind me to...', onTap: () => onPrefill('Remind me to ')),
                  const SizedBox(height: 24),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _Suggestion extends StatelessWidget {
  const _Suggestion({required this.icon, required this.label, required this.onTap});
  final IconData icon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Align(
    alignment: Alignment.centerLeft,
    child: InkWell(
      borderRadius: BorderRadius.circular(10),
      hoverColor: NexusUi.hover,
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 18, color: NexusUi.muted),
            const SizedBox(width: 12),
            Text(label, style: const TextStyle(color: Color(0xFFC3C8D2), fontSize: 14)),
          ],
        ),
      ),
    ),
  );
}

// ------------------------------------------------------------ composer ----

/// The message box: text, agent menu, brain menu, mic and send.
class _Composer extends StatelessWidget {
  const _Composer({required this.brain, required this.input, required this.focus, required this.onSend});
  final GipsyBrain brain;
  final TextEditingController input;
  final FocusNode focus;
  final VoidCallback onSend;

  @override
  Widget build(BuildContext context) {
    final pinned = brain.settings.agent != 'auto';
    final listening = brain.mode == GipsyMode.listening;
    return Container(
      decoration: BoxDecoration(
        color: NexusUi.field,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: NexusUi.line),
      ),
      padding: const EdgeInsets.fromLTRB(6, 4, 8, 8),
      child: Column(
        children: [
          TextField(
            controller: input,
            focusNode: focus,
            minLines: 1,
            maxLines: 6,
            textInputAction: TextInputAction.send,
            onSubmitted: (_) => onSend(),
            // First keystroke: start loading the model while John types.
            onChanged: (t) {
              if (t.isNotEmpty) brain.warmUp('typing');
            },
            style: const TextStyle(fontSize: 15, color: NexusUi.text),
            decoration: InputDecoration(
              hintText: pinned ? 'Message ${AgentLook.of(brain.settings.agent).name}' : 'Ask Nexus anything',
              hintStyle: const TextStyle(color: NexusUi.muted),
            ),
          ),
          Row(
            children: [
              _AgentMenu(brain: brain),
              const SizedBox(width: 4),
              _BrainMenu(brain: brain),
              const Spacer(),
              IconButton(
                tooltip: listening ? 'Stop listening' : 'Talk',
                onPressed: listening ? brain.cancel : brain.wakeAndListen,
                icon: Icon(listening ? Icons.stop_circle_outlined : Icons.mic_none, color: NexusUi.muted),
              ),
              const SizedBox(width: 2),
              IconButton.filled(
                tooltip: 'Send',
                style: IconButton.styleFrom(
                  backgroundColor: GipsyColors.amber,
                  foregroundColor: const Color(0xFF1A0E00),
                  fixedSize: const Size(38, 38),
                  minimumSize: const Size(38, 38),
                ),
                onPressed: onSend,
                icon: const Icon(Icons.arrow_upward, size: 20),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

/// A small rounded button with a menu, like "Gipsy Danger v".
class _Chip extends StatelessWidget {
  const _Chip({required this.leading, required this.label, this.color = NexusUi.text});
  final Widget leading;
  final String label;
  final Color color;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        leading,
        const SizedBox(width: 7),
        Text(
          label,
          style: TextStyle(color: color, fontSize: 13.5, fontWeight: FontWeight.w600),
        ),
        const Icon(Icons.keyboard_arrow_down, size: 18, color: NexusUi.muted),
      ],
    ),
  );
}

/// Choose who answers: Auto (the hub's router decides) or one agent.
/// Each agent is shown with its own helmet, name and job.
class _AgentMenu extends StatelessWidget {
  const _AgentMenu({required this.brain});
  final GipsyBrain brain;

  @override
  Widget build(BuildContext context) {
    final current = brain.settings.agent;
    final look = AgentLook.of(current);
    final narrow = MediaQuery.sizeOf(context).width < 420;
    return PopupMenuButton<String>(
      tooltip: 'Choose agent',
      initialValue: current,
      onSelected: brain.setAgent,
      color: NexusUi.field,
      position: PopupMenuPosition.under,
      constraints: const BoxConstraints(minWidth: 290),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: NexusUi.line),
      ),
      itemBuilder: (_) => [
        PopupMenuItem(
          value: 'auto',
          child: _AgentRow(
            picture: ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: Image.asset('assets/brand/nexus.png', width: 40, height: 40),
            ),
            name: 'Auto',
            role: 'Nexus picks the best agent',
            color: NexusUi.text,
            selected: current == 'auto',
          ),
        ),
        const PopupMenuDivider(),
        for (final a in AgentLook.all)
          PopupMenuItem(
            value: a.key,
            enabled: brain.agentAvailable(a.key),
            child: _AgentRow(
              picture: HelmetIcon(agent: a.key, size: 40, dim: !brain.agentAvailable(a.key)),
              name: a.name,
              role: brain.agentAvailable(a.key) ? a.role : '${a.role} · switched off',
              color: brain.agentAvailable(a.key) ? a.accent : NexusUi.muted,
              selected: current == a.key,
            ),
          ),
      ],
      child: _Chip(
        leading: current == 'auto'
            ? ClipRRect(
                borderRadius: BorderRadius.circular(5),
                child: Image.asset('assets/brand/nexus.png', width: 22, height: 22),
              )
            : HelmetIcon(agent: current, size: 24),
        label: current == 'auto' ? 'Auto' : (narrow ? look.name.split(' ').first : look.name),
        color: current == 'auto' ? NexusUi.text : look.accent,
      ),
    );
  }
}

class _AgentRow extends StatelessWidget {
  const _AgentRow({
    required this.picture,
    required this.name,
    required this.role,
    required this.color,
    required this.selected,
  });
  final Widget picture;
  final String name;
  final String role;
  final Color color;
  final bool selected;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 4),
    child: Row(
      children: [
        SizedBox(width: 44, height: 40, child: Center(child: picture)),
        const SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                name,
                style: TextStyle(color: color, fontWeight: FontWeight.w600, fontSize: 14),
              ),
              const SizedBox(height: 2),
              Text(role, style: const TextStyle(color: NexusUi.muted, fontSize: 12)),
            ],
          ),
        ),
        if (selected) const Icon(Icons.check, size: 18, color: GipsyColors.amber),
      ],
    ),
  );
}

/// Daily (fast qwen3:8b) or Deep (smarter qwen3:14b) brain.
class _BrainMenu extends StatelessWidget {
  const _BrainMenu({required this.brain});
  final GipsyBrain brain;

  @override
  Widget build(BuildContext context) {
    final current = brain.settings.model;
    final extra = (brain.hubInfo?.models ?? [])
        .where((m) => m != brain.hubInfo?.dailyModel && m != brain.hubInfo?.deepModel)
        .where((m) => !m.contains('embed'))
        .toList();
    final label = switch (current) {
      'daily' => 'Daily',
      'deep' => 'Deep',
      _ => current,
    };
    return PopupMenuButton<String>(
      tooltip: 'Choose brain',
      initialValue: current,
      onSelected: brain.setModel,
      color: NexusUi.field,
      position: PopupMenuPosition.under,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: NexusUi.line),
      ),
      itemBuilder: (_) => [
        PopupMenuItem(
          value: 'daily',
          child: ListTile(
            leading: const Icon(Icons.bolt),
            title: const Text('Daily'),
            subtitle: Text('${brain.hubInfo?.dailyModel ?? 'qwen3:8b'} · fast'),
          ),
        ),
        PopupMenuItem(
          value: 'deep',
          child: ListTile(
            leading: const Icon(Icons.psychology),
            title: const Text('Deep'),
            subtitle: Text('${brain.hubInfo?.deepModel ?? 'qwen3:14b'} · smarter, slower'),
          ),
        ),
        if (extra.isNotEmpty) const PopupMenuDivider(),
        for (final m in extra) PopupMenuItem(value: m, child: Text(m)),
      ],
      child: _Chip(
        leading: Icon(
          current == 'deep' ? Icons.psychology_outlined : Icons.bolt,
          size: 18,
          color: current == 'deep' ? GipsyColors.amberHot : GipsyColors.amber,
        ),
        label: label,
        color: NexusUi.muted,
      ),
    );
  }
}

// ------------------------------------------------------------ messages ----

class _Message extends StatelessWidget {
  const _Message({required this.line, required this.showThinking});
  final ChatLine line;
  final bool showThinking;

  @override
  Widget build(BuildContext context) {
    if (line.role == 'system') {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 8),
        child: Text(
          line.text,
          textAlign: TextAlign.center,
          style: const TextStyle(color: Colors.orangeAccent, fontSize: 12.5),
        ),
      );
    }

    // Your messages: a rounded bubble on the right.
    if (line.isUser) {
      return Align(
        alignment: Alignment.centerRight,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: Container(
            margin: const EdgeInsets.symmetric(vertical: 10),
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 11),
            decoration: BoxDecoration(color: NexusUi.field, borderRadius: BorderRadius.circular(18)),
            child: SelectableText(line.text, style: const TextStyle(height: 1.4, fontSize: 15, color: NexusUi.text)),
          ),
        ),
      );
    }

    // Agent replies: plain text on the page, with who answered on top.
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (line.agentName != null) AgentBadge(name: line.agentName!, agentKey: line.agentKey),
          for (final t in line.tools)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.travel_explore, size: 14, color: GipsyColors.amber),
                  const SizedBox(width: 6),
                  Flexible(
                    child: Text(t, style: const TextStyle(color: GipsyColors.amber, fontSize: 12.5)),
                  ),
                ],
              ),
            ),
          if (showThinking && line.thinking.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                line.thinking.trim(),
                style: const TextStyle(color: NexusUi.muted, fontSize: 12.5, fontStyle: FontStyle.italic),
              ),
            ),
          for (final c in line.charts) MarketChart(data: c),
          if (line.text.isEmpty)
            const Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                ReactorSpinner(size: 20),
                SizedBox(width: 8),
                Text('Thinking...', style: TextStyle(color: NexusUi.muted)),
              ],
            )
          else
            SelectableText(line.text, style: const TextStyle(height: 1.5, fontSize: 15, color: NexusUi.text)),
        ],
      ),
    );
  }
}

/// Small tag on a reply that says which Nexus agent answered it,
/// with that agent's helmet.
class AgentBadge extends StatelessWidget {
  const AgentBadge({super.key, required this.name, this.agentKey});
  final String name;
  final String? agentKey;

  @override
  Widget build(BuildContext context) {
    final known = AgentLook.all.any((a) => a.key == agentKey);
    final c = known ? AgentLook.of(agentKey).accent : NexusUi.muted;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (known) HelmetIcon(agent: agentKey!, size: 22) else Icon(Icons.smart_toy, size: 16, color: c),
          const SizedBox(width: 8),
          Text(
            name,
            style: TextStyle(color: c, fontSize: 13, fontWeight: FontWeight.w700),
          ),
        ],
      ),
    );
  }
}
