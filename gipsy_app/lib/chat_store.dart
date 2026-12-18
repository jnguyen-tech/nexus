import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

/// One saved conversation in the sidebar's chat history.
class SavedChat {
  SavedChat({required this.id, required this.title, required this.updated, required this.lines, this.projectId});

  /// A unique name for the chat (the time it started, in milliseconds).
  final String id;

  /// The first thing you asked, shortened. Shown in the sidebar.
  String title;
  DateTime updated;

  /// Each message as {role, text, agentKey, agentName}.
  List<Map<String, String?>> lines;

  /// The project this chat belongs to (an id from the hub), or null.
  String? projectId;

  Map<String, dynamic> toJson() => {
    'id': id,
    'title': title,
    'updated': updated.millisecondsSinceEpoch,
    'lines': lines,
    'projectId': ?projectId,
  };

  static SavedChat fromJson(Map<String, dynamic> j) => SavedChat(
    id: j['id'] as String,
    title: j['title'] as String? ?? 'Chat',
    updated: DateTime.fromMillisecondsSinceEpoch(j['updated'] as int? ?? 0),
    projectId: j['projectId'] as String?,
    lines: [
      for (final l in (j['lines'] as List? ?? []).cast<Map<String, dynamic>>())
        l.map((k, v) => MapEntry(k, v as String?)),
    ],
  );

  /// True if [query] appears in the title or anywhere in the chat.
  bool matches(String query) {
    final q = query.trim().toLowerCase();
    if (q.isEmpty) return true;
    return title.toLowerCase().contains(q) || lines.any((l) => (l['text'] ?? '').toLowerCase().contains(q));
  }
}

/// Keeps your past chats on this device (not on the PC), newest first.
///
/// Why on the device: it works even when the hub is offline, and each
/// device (phone, laptop) keeps its own history, like a browser does.
/// Everything is saved as one JSON list in shared_preferences, the same
/// place the app keeps its Settings.
class ChatStore {
  static const _key = 'gipsy.chats';

  /// Older chats past this many are dropped so storage never grows forever.
  static const maxChats = 100;

  final List<SavedChat> chats = [];

  Future<void> load() async {
    final p = await SharedPreferences.getInstance();
    final raw = p.getString(_key);
    chats.clear();
    if (raw == null) return;
    try {
      chats.addAll((jsonDecode(raw) as List).cast<Map<String, dynamic>>().map(SavedChat.fromJson));
      chats.sort((a, b) => b.updated.compareTo(a.updated));
    } catch (_) {
      // A damaged history shouldn't stop the app from starting.
    }
  }

  Future<void> _save() async {
    final p = await SharedPreferences.getInstance();
    await p.setString(_key, jsonEncode(chats.map((c) => c.toJson()).toList()));
  }

  /// Adds or updates a chat and moves it to the top of the list.
  Future<void> put(SavedChat chat) async {
    chats.removeWhere((c) => c.id == chat.id);
    chats.insert(0, chat);
    if (chats.length > maxChats) chats.removeRange(maxChats, chats.length);
    await _save();
  }

  Future<void> delete(String id) async {
    chats.removeWhere((c) => c.id == id);
    await _save();
  }

  /// Removes every chat that belonged to a deleted project.
  Future<void> deleteProjectChats(String projectId) async {
    chats.removeWhere((c) => c.projectId == projectId);
    await _save();
  }

  SavedChat? byId(String? id) {
    for (final c in chats) {
      if (c.id == id) return c;
    }
    return null;
  }

  /// A short sidebar title from the first question.
  static String titleFrom(String text) {
    final t = text.trim().replaceAll(RegExp(r'\s+'), ' ');
    return t.length <= 42 ? t : '${t.substring(0, 40).trimRight()}…';
  }
}
