import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:url_launcher/url_launcher.dart';

import 'chat_store.dart';
import 'hub_client.dart';
import 'platform/platform.dart';
import 'settings.dart';
import 'visor.dart';
import 'voice.dart';

class ChatLine {
  ChatLine(this.role, this.text, {this.thinking = ''});
  final String role; // user | assistant | system
  String text;
  String thinking;

  /// Tools the hub used for this reply, e.g. "Checking the news: gold".
  final List<String> tools = [];

  /// Charts Striker sent with this reply (drawn by market_chart.dart).
  final List<Map<String, dynamic>> charts = [];

  /// The Nexus agent that answered, e.g. "Striker Eureka" (null = older hub).
  String? agentName;
  String? agentKey;
  bool get isUser => role == 'user';
}

/// Gipsy's behaviour: sleep -> "Hey Gipsy" -> listen -> think -> speak.
class GipsyBrain extends ChangeNotifier {
  GipsyBrain(this.settings) : hub = HubClient(settings);

  final GipsySettings settings;
  final HubClient hub;
  final Ears ears = Ears();
  final Mouth mouth = Mouth();

  GipsyMode mode = GipsyMode.sleeping;

  /// The Nexus agent whose helmet the visor wears ("gipsy", "striker", ...).
  /// It changes when the hub hands a question to another agent, and stays
  /// until the conversation drifts back to Gipsy.
  String activeAgent = 'gipsy';
  DateTime _driftEnds = DateTime(2000);

  /// True while the kaiju alert is playing (visor strobes, head shakes).
  bool kaijuActive = false;
  final List<ChatLine> lines = [];

  /// Past chats for the sidebar, saved on this device.
  final ChatStore history = ChatStore();

  /// Which saved chat is on screen (null = a new chat nobody has typed in yet).
  String? currentChatId;

  /// Projects from the hub (folders of chats with shared instructions,
  /// notes and files). Refreshed when you open the Projects page.
  List<Project> projects = [];

  /// The project the chat on screen belongs to, or null for a plain chat.
  /// Every question in it is sent with this id so agents get the context.
  String? currentProjectId;

  Project? get currentProject => projectById(currentProjectId);

  Project? projectById(String? id) {
    for (final p in projects) {
      if (p.id == id) return p;
    }
    return null;
  }

  Future<void> _loadProjectsQuietly() async {
    try {
      await loadProjects();
    } catch (_) {
      // An older hub without projects: the Projects page explains it.
    }
  }

  Future<void> loadProjects() async {
    projects = await hub.projects();
    notifyListeners();
  }

  /// Start a new, empty chat inside [project].
  void newChatInProject(Project project) {
    clearChat();
    currentProjectId = project.id;
    if (projectById(project.id) == null) projects = [project, ...projects];
    notifyListeners();
  }

  /// Deletes a project on the PC and its chats on this device.
  Future<void> deleteProject(String id) async {
    await hub.deleteProject(id);
    await history.deleteProjectChats(id);
    projects = projects.where((p) => p.id != id).toList();
    if (currentProjectId == id) clearChat();
    notifyListeners();
  }

  /// Agents switched on in the hub's agents.json. Empty = not known yet,
  /// so the agent menu treats them all as available.
  Map<String, bool> agentsOn = {};
  HubInfo? hubInfo;
  String status = 'Connecting...';
  bool micAllowed = true;

  bool _wakeLoopRunning = false;
  bool _disposed = false;
  bool _busy = false; // a reply is in progress
  Timer? _sleepTimer;
  int _generation = 0; // bumps on cancel, so old replies stop streaming

  /// The level the visor should react to right now.
  final ValueNotifier<double> visorLevel = ValueNotifier(0);

  Future<void> start() async {
    ears.level.addListener(_syncLevel);
    mouth.level.addListener(_syncLevel);
    await history.load();
    notifyListeners();
    await reconnect();
    micAllowed = await ears.hasPermission();
    _maybeStartWakeLoop();
  }

  void _syncLevel() {
    visorLevel.value = mode == GipsyMode.speaking ? mouth.level.value : ears.level.value;
  }

  /// Switches helmets. The visor plays the drift animation; voices wait for
  /// it (see [_afterDrift]) so you see the swap before the new agent talks.
  void _driftTo(String? agent) {
    if (agent == null || agent.isEmpty || agent == activeAgent) return;
    activeAgent = agent;
    _driftEnds = DateTime.now().add(Visor.driftDuration);
    notifyListeners();
  }

  /// Waits until [part] (0..1) of the current drift has played.
  Future<void> _afterDrift(double part) async {
    final start = _driftEnds.subtract(Visor.driftDuration);
    final at = start.add(Visor.driftDuration * part);
    final wait = at.difference(DateTime.now());
    if (wait > Duration.zero) await Future.delayed(wait);
  }

  void _setMode(GipsyMode m) {
    if (_disposed) return;
    mode = m;
    _syncLevel();
    notifyListeners();
  }

  Future<void> reconnect() async {
    status = 'Connecting...';
    notifyListeners();
    if (!settings.isConfigured) {
      status = 'Add your PC address in Settings';
      hubInfo = null;
      notifyListeners();
      return;
    }
    try {
      hubInfo = await hub.connect();
      if (hubInfo == null && await _startHubHere()) {
        // The Windows app just woke the hub up. Give it up to a minute to load.
        for (var i = 0; i < 30 && hubInfo == null && !_disposed; i++) {
          await Future.delayed(const Duration(seconds: 2));
          hubInfo = await hub.connect();
        }
      }
      if (hubInfo == null) {
        status = "Can't reach your PC";
      } else if (!hubInfo!.ollamaUp) {
        status = 'Hub is up, but Ollama is not running';
      } else {
        status = 'Online via ${settings.candidateUrls.length > 1 ? settings.describe(hubInfo!.url) : hubInfo!.url}';
        _lastWarm = null; // a fresh connection always warms
        warmUp('app opened');
        unawaited(_loadAgents());
        unawaited(_loadProjectsQuietly());
        final problems = hubInfo!.problems;
        if (problems.containsKey('hearing')) status += ' · hearing is broken: ${problems['hearing']}';
        if (problems.containsKey('voice')) status += ' · voice problem: ${problems['voice']}';
      }
    } catch (e) {
      status = e.toString();
      hubInfo = null;
    }
    notifyListeners();
  }

  DateTime? _lastHubStart;
  DateTime? _lastWarm;

  /// Ask the hub to load the model now, because John is about to ask
  /// something: the app opened, "Hey Gipsy" was heard, the visor was
  /// tapped, or he started typing. Loading a model takes a few seconds, and
  /// this way it happens while he's still talking or typing. At most once
  /// every 45 seconds (the hub ignores it in game mode anyway).
  void warmUp(String reason) {
    if (hubInfo == null) return;
    final last = _lastWarm;
    if (last != null && DateTime.now().difference(last) < const Duration(seconds: 45)) return;
    _lastWarm = DateTime.now();
    unawaited(hub.warm(agent: settings.agent, reason: reason));
  }


  /// On the PC with the hub installed, starts the hub (hidden) when the app
  /// can't reach it, so John never has to run start_hub.bat by hand. Only
  /// tries once every 2 minutes, so a broken hub doesn't get started over
  /// and over. Returns true if it started one.
  Future<bool> _startHubHere() async {
    final last = _lastHubStart;
    if (last != null && DateTime.now().difference(last) < const Duration(minutes: 2)) return false;
    _lastHubStart = DateTime.now();
    final started = await startLocalHub();
    if (started) {
      status = 'Starting the hub on this PC...';
      notifyListeners();
    }
    return started;
  }

  String get modelLabel {
    final m = settings.model;
    if (m == 'daily') return 'Daily · ${hubInfo?.dailyModel ?? 'qwen3:8b'}';
    if (m == 'deep') return 'Deep · ${hubInfo?.deepModel ?? 'qwen3:14b'}';
    return m;
  }

  Future<void> _loadAgents() async {
    try {
      agentsOn = await hub.agents();
      notifyListeners();
    } catch (_) {
      // Older hub without /api/agents: every agent stays selectable.
    }
  }

  /// False only for agents the hub says are switched off (Coyote Tango
  /// until the mini PC exists).
  bool agentAvailable(String key) => agentsOn[key] ?? true;

  /// Pick who answers from the agent menu: "auto" or an agent key.
  /// Choosing an agent also swaps the visor to its helmet straight away.
  Future<void> setAgent(String key) async {
    settings.agent = key;
    await settings.save();
    _driftTo(key == 'auto' ? 'gipsy' : key);
    // Striker uses a different model than Gipsy: start loading it now.
    _lastWarm = null;
    warmUp('picked ${key == 'auto' ? 'Nexus' : key}');
    notifyListeners();
  }

  Future<void> setModel(String m) async {
    settings.model = m;
    await settings.save();
    notifyListeners();
  }

  // ---------------------------------------------------------------- wake ----

  void _maybeStartWakeLoop() {
    if (_wakeLoopRunning || !settings.wakeWord || !micAllowed || _disposed) return;
    _wakeLoopRunning = true;
    unawaited(_wakeLoop());
  }

  /// While asleep, keep cutting phrases from the mic and check each one
  /// for "Hey Gipsy". Only phrases with real sound are sent to the PC.
  Future<void> _wakeLoop() async {
    while (!_disposed && settings.wakeWord && mode == GipsyMode.sleeping && micAllowed) {
      String? clip;
      try {
        clip = await ears.listenOnce(
          waitForSpeech: const Duration(seconds: 10),
          maxPhrase: const Duration(seconds: 8),
          endSilence: const Duration(milliseconds: 700),
        );
      } catch (e) {
        debugPrint('Wake mic error: $e');
        micAllowed = false;
        break;
      }
      if (clip == null || mode != GipsyMode.sleeping) continue;
      String heard;
      try {
        heard = await hub.transcribe(clip);
      } catch (_) {
        await Future.delayed(const Duration(seconds: 3));
        continue;
      }
      final rest = afterWakePhrase(heard);
      if (rest == null) continue;
      _wakeLoopRunning = false;
      warmUp('wake word');
      if (rest.split(RegExp(r'\s+')).where((w) => w.isNotEmpty).length >= 2) {
        // "Hey Gipsy, what's the weather" -> answer straight away
        _setMode(GipsyMode.idle);
        await ask(rest, spoken: true);
      } else {
        await wakeAndListen();
      }
      return;
    }
    _wakeLoopRunning = false;
  }

  // ------------------------------------------------------------ actions ----

  /// Tap on the visor, or "Hey Gipsy" on its own: wake and listen.
  Future<void> wakeAndListen() async {
    _sleepTimer?.cancel();
    warmUp('listening');
    await mouth.stop();
    await ears.stop();
    if (!micAllowed) {
      micAllowed = await ears.hasPermission();
      if (!micAllowed) {
        _setMode(GipsyMode.idle);
        _system(micProblem() ?? 'Microphone access is off. Allow it in Settings to talk to Gipsy.');
        _scheduleSleep();
        return;
      }
    }
    _setMode(GipsyMode.listening);
    final clip = await ears.listenOnce(waitForSpeech: const Duration(seconds: 7));
    if (clip == null) {
      _setMode(GipsyMode.idle);
      _scheduleSleep(seconds: 8);
      return;
    }
    _setMode(GipsyMode.thinking);
    String heard;
    try {
      heard = await hub.transcribe(clip);
    } catch (e) {
      _system(e.toString());
      _setMode(GipsyMode.idle);
      _scheduleSleep();
      return;
    }
    heard = afterWakePhrase(heard) ?? heard;
    if (heard.isEmpty) {
      _setMode(GipsyMode.idle);
      _scheduleSleep(seconds: 8);
      return;
    }
    await ask(heard, spoken: true);
  }

  /// Send a message (typed or spoken) and handle the reply.
  /// [spoken] is true when it came from the mic, so the reply can be read
  /// aloud only when you talked (see Settings > Speak replies).
  Future<void> ask(String text, {bool spoken = false}) async {
    text = text.trim();
    if (text.isEmpty) return;
    if (_busy) await cancel();
    _sleepTimer?.cancel();
    await ears.stop();
    final gen = ++_generation;
    _busy = true;

    if (kaijuPhrase.hasMatch(text)) {
      await _kaijuAlert(text, gen);
      return;
    }

    lines.add(ChatLine('user', text));
    final reply = ChatLine('assistant', '');
    lines.add(reply);
    _setMode(GipsyMode.thinking);

    final history = lines
        .where((l) => l.role != 'system' && l != reply && l.text.isNotEmpty)
        .map((l) => {'role': l.role, 'content': l.text})
        .toList();

    final splitter = SentenceSplitter();
    final speak = settings.shouldSpeak(spoken: spoken);
    var gotError = false;

    // Keep sentence order: chain TTS requests one after another.
    // "Drifting to Striker Eureka." is said in Gipsy's voice once the visor
    // starts swapping helmets; the agent's own words come after the swap,
    // in the agent's voice.
    var ttsChain = Future<void>.value();
    String? handoff;
    var handoffSaid = false;
    void sayInOrder(String s) {
      final isHandoff = s == handoff;
      final voice = isHandoff ? null : reply.agentKey;
      ttsChain = ttsChain.then((_) async {
        if (gen != _generation || !speak) return;
        try {
          final wavFuture = hub.speak(s, agent: voice);
          await _afterDrift(isHandoff ? 0.35 : 1.0);
          final wav = await wavFuture;
          if (gen != _generation) return;
          mouth.enqueue(wav);
          if (mode != GipsyMode.speaking) _setMode(GipsyMode.speaking);
        } catch (e) {
          debugPrint('TTS: $e');
        }
      });
    }

    try {
      await for (final ev in hub.chat(
        history,
        model: settings.model,
        agent: settings.agent,
        project: currentProjectId,
      )) {
        if (gen != _generation) return;
        switch (ev.type) {
          case 'thinking':
            reply.thinking += ev.text;
            notifyListeners();
          case 'token':
            reply.text += ev.text;
            // strip any <think> blocks some models put inline
            reply.text = reply.text.replaceAll(RegExp(r'<think>[\s\S]*?</think>\s*'), '');
            if (handoff != null && !handoffSaid && ev.text.trim() == handoff) {
              // Said on its own, so it never merges with the agent's first words.
              handoffSaid = true;
              sayInOrder(handoff);
            } else {
              for (final s in splitter.add(ev.text)) {
                sayInOrder(s);
              }
            }
            notifyListeners();
          case 'tool':
            reply.tools.add(ev.text);
            notifyListeners();
          case 'chart':
            if (ev.chart != null) reply.charts.add(ev.chart!);
            notifyListeners();
          case 'start' || 'agent':
            // The hub names the agent at the very start of the stream, before
            // the model has loaded, so the helmet swap plays first.
            if (ev.agent != null) {
              reply.agentName = ev.agentName ?? reply.agentName;
              reply.agentKey = ev.agent;
              if (ev.type == 'agent' && ev.text.trim().isNotEmpty) handoff = ev.text.trim();
              _driftTo(ev.agent);
            }
            notifyListeners();
          case 'error':
            gotError = true;
            reply.text = ev.text;
            notifyListeners();
          default:
            break;
        }
      }
    } catch (e) {
      gotError = true;
      reply.text = e.toString();
      notifyListeners();
    }
    if (gen != _generation) return;

    if (!gotError) sayInOrder(splitter.flush());
    if (reply.text.isEmpty) reply.text = '(no reply)';
    notifyListeners();
    unawaited(_saveChat());

    await ttsChain;
    if (gen != _generation) return;
    if (mode == GipsyMode.thinking && !mouth.speaking.value) _setMode(GipsyMode.idle);
    await mouth.finished;
    if (gen != _generation) return;
    _busy = false;
    _setMode(GipsyMode.idle);

    if (!gotError && speak && settings.conversationMode && micAllowed) {
      // Follow-up without the wake word. Goes back to sleep if you're quiet.
      await Future.delayed(const Duration(milliseconds: 250));
      if (gen == _generation && mode == GipsyMode.idle) await wakeAndListen();
    } else {
      _scheduleSleep();
    }
  }

  /// "Hey Gipsy, there's a kaiju": battle line in Gipsy's voice, then the
  /// battle song from the PC. Tap the visor to stop it.
  Future<void> _kaijuAlert(String text, int gen) async {
    kaijuActive = true;
    try {
      await _kaijuAlertInner(text, gen);
    } finally {
      kaijuActive = false;
      if (!_disposed) notifyListeners();
    }
  }

  Future<void> _kaijuAlertInner(String text, int gen) async {
    lines.add(ChatLine('user', text));
    final reply = ChatLine('assistant', '');
    lines.add(reply);
    _setMode(GipsyMode.thinking);
    try {
      final info = await hub.kaijuInfo();
      final line = (info['line'] as String?) ?? 'Kaiju sighted. Suit up.';
      reply.text = '⚠ KAIJU ALERT\n$line';
      notifyListeners();
      if (settings.speakReplies != 'off') {
        // the battle line is the point, so typed alerts speak too
        final wav = await hub.speak(line);
        if (gen != _generation) return;
        mouth.enqueue(wav);
        _setMode(GipsyMode.speaking);
      }
      if (info['has_song'] == true) {
        final song = await hub.kaijuSong();
        if (gen != _generation) return;
        _setMode(GipsyMode.speaking);
        await mouth.playMusic(
          song,
          (info['song_ext'] as String?) ?? '.mp3',
          rate: (info['rate'] as num?)?.toDouble() ?? 1.0,
          start: (info['start'] as num?)?.toDouble() ?? 0,
          duration: (info['duration'] as num?)?.toDouble() ?? 0,
        );
      } else if ((info['song_url'] as String? ?? '').isNotEmpty) {
        // Open the song in YouTube / the browser once Gipsy has finished talking.
        await mouth.finished;
        if (gen != _generation) return;
        final ok = await launchUrl(Uri.parse(info['song_url'] as String), mode: LaunchMode.externalApplication);
        if (!ok) {
          reply.text += '\n(Couldn\'t open the battle song link.)';
          notifyListeners();
        }
      } else {
        reply.text += '\n(No battle song set yet. Add kaiju_song_path or kaiju_song_url to the hub\'s config.json.)';
        notifyListeners();
        await mouth.finished;
      }
    } catch (e) {
      reply.text = e.toString();
      notifyListeners();
    }
    if (gen != _generation) return;
    _busy = false;
    _setMode(GipsyMode.idle);
    _scheduleSleep();
  }

  /// Stop talking/thinking right now.
  Future<void> cancel() async {
    _generation++;
    _busy = false;
    kaijuActive = false; // stop the red strobe and shaking straight away
    await mouth.stop();
    await ears.stop();
    _setMode(GipsyMode.idle);
    _scheduleSleep();
  }

  void sleepNow() {
    _sleepTimer?.cancel();
    _generation++;
    _busy = false;
    kaijuActive = false;
    mouth.stop();
    ears.stop();
    _setMode(GipsyMode.sleeping);
    Future.delayed(const Duration(milliseconds: 300), _maybeStartWakeLoop);
  }

  void _scheduleSleep({int seconds = 20}) {
    _sleepTimer?.cancel();
    _sleepTimer = Timer(Duration(seconds: seconds), () {
      if (mode == GipsyMode.idle && !_busy) sleepNow();
    });
  }

  void _system(String text) {
    lines.add(ChatLine('system', text));
    notifyListeners();
  }

  /// Start a new, empty chat. The old one is already in the history.
  void clearChat() {
    if (_busy) cancel();
    lines.clear();
    currentChatId = null;
    currentProjectId = null;
    _driftTo(settings.agent == 'auto' ? 'gipsy' : settings.agent);
    notifyListeners();
  }

  /// Open a chat from the sidebar so you can read it or keep going.
  void openChat(String id) {
    final saved = history.byId(id);
    if (saved == null) return;
    if (_busy) cancel();
    lines
      ..clear()
      ..addAll(
        saved.lines.map((l) {
          final line = ChatLine(l['role'] ?? 'assistant', l['text'] ?? '');
          line.agentKey = l['agentKey'];
          line.agentName = l['agentName'];
          final charts = l['charts'];
          if (charts != null && charts.isNotEmpty) {
            try {
              line.charts.addAll((jsonDecode(charts) as List).cast<Map<String, dynamic>>());
            } catch (_) {}
          }
          return line;
        }),
      );
    currentChatId = id;
    currentProjectId = saved.projectId;
    // Wear the helmet of whoever answered last in that chat.
    final last = lines.lastWhere((l) => l.agentKey != null, orElse: () => ChatLine('assistant', ''));
    _driftTo(last.agentKey ?? 'gipsy');
    notifyListeners();
  }

  Future<void> deleteChat(String id) async {
    await history.delete(id);
    if (currentChatId == id) {
      clearChat();
    } else {
      notifyListeners();
    }
  }

  /// Saves the chat on screen into the history after each reply.
  Future<void> _saveChat() async {
    final kept = lines.where((l) => l.role != 'system' && l.text.isNotEmpty).toList();
    final firstQuestion = kept.where((l) => l.isUser).firstOrNull;
    if (firstQuestion == null) return;
    currentChatId ??= DateTime.now().millisecondsSinceEpoch.toString();
    final old = history.byId(currentChatId);
    await history.put(
      SavedChat(
        id: currentChatId!,
        title: old?.title ?? ChatStore.titleFrom(firstQuestion.text),
        updated: DateTime.now(),
        projectId: currentProjectId,
        lines: [
          for (final l in kept)
            {
              'role': l.role,
              'text': l.text,
              'agentKey': l.agentKey,
              'agentName': l.agentName,
              // Saved as one JSON string, because saved lines are text-only.
              if (l.charts.isNotEmpty) 'charts': jsonEncode(l.charts),
            },
        ],
      ),
    );
    notifyListeners();
  }

  /// Call after Settings change.
  Future<void> settingsChanged() async {
    await reconnect();
    if (!settings.wakeWord) {
      if (mode == GipsyMode.sleeping) await ears.stop();
    } else if (mode == GipsyMode.sleeping) {
      _maybeStartWakeLoop();
    }
  }

  /// App went to background: release the mic.
  Future<void> pause() async {
    _generation++;
    kaijuActive = false;
    await ears.stop();
    await mouth.stop();
    _wakeLoopRunning = false;
    _setMode(GipsyMode.sleeping);
  }

  void resume() {
    _maybeStartWakeLoop();
    reconnect();
  }

  @override
  void dispose() {
    _disposed = true;
    _sleepTimer?.cancel();
    ears.dispose();
    mouth.dispose();
    super.dispose();
  }
}
