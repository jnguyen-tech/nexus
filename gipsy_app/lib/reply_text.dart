// Shows an agent's reply with simple formatting instead of raw markdown.
//
// The models write a little markdown (**bold**, *italic*, `code`,
// [label](link), "- " bullets, "# " headings). Before this, the app showed
// those characters as they were, so replies were full of ** and [..](..).
// This is a small renderer for just those pieces: no package needed, and
// anything it doesn't know is shown as plain text, so nothing gets lost.
//
// Links open in the browser (TradingView, sec.gov and so on).

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import 'theme.dart';

/// One piece of inline text and how it looks.
class MdSpan {
  const MdSpan(this.text, {this.bold = false, this.italic = false, this.code = false, this.link});
  final String text;
  final bool bold;
  final bool italic;
  final bool code;
  final String? link;

  @override
  String toString() => 'MdSpan($text${bold ? ', bold' : ''}${italic ? ', italic' : ''}'
      '${code ? ', code' : ''}${link != null ? ', $link' : ''})';
}

// [label](https://...)  |  `code`  |  **bold** / __bold__  |  *italic* / _italic_  |  bare https://...
final RegExp _inline = RegExp(
  r'\[([^\]\n]+)\]\((https?://[^)\s]+)\)'
  r'|`([^`\n]+)`'
  r'|\*\*(.+?)\*\*'
  r'|__(.+?)__'
  r'|(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])'
  r'|(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])'
  r'|(https?://[^\s<>()]+[^\s<>().,;:!?])',
);

/// Splits one line of text into styled pieces. Bold text may hold italic,
/// code or a link inside it (one level deep is all replies ever use).
List<MdSpan> parseInline(String text, {bool bold = false, bool italic = false}) {
  final out = <MdSpan>[];
  var pos = 0;
  for (final m in _inline.allMatches(text)) {
    if (m.start > pos) out.add(MdSpan(text.substring(pos, m.start), bold: bold, italic: italic));
    if (m.group(1) != null) {
      out.add(MdSpan(m.group(1)!, bold: bold, italic: italic, link: m.group(2)));
    } else if (m.group(3) != null) {
      out.add(MdSpan(m.group(3)!, bold: bold, italic: italic, code: true));
    } else if (m.group(4) != null || m.group(5) != null) {
      out.addAll(parseInline(m.group(4) ?? m.group(5)!, bold: true, italic: italic));
    } else if (m.group(6) != null || m.group(7) != null) {
      out.addAll(parseInline(m.group(6) ?? m.group(7)!, bold: bold, italic: true));
    } else if (m.group(8) != null) {
      out.add(MdSpan(m.group(8)!, bold: bold, italic: italic, link: m.group(8)));
    }
    pos = m.end;
  }
  if (pos < text.length) out.add(MdSpan(text.substring(pos), bold: bold, italic: italic));
  return out;
}

/// What a whole line is: a heading, a bullet, a numbered item or plain text.
class MdLine {
  const MdLine(this.text, {this.heading = 0, this.bullet, this.indent = 0});
  final String text;
  final int heading; // 1-3 for # / ## / ###, 0 for normal text
  final String? bullet; // "•" or "1." for list items
  final int indent; // nested list level
}

final RegExp _heading = RegExp(r'^(#{1,6})\s+(.*?)\s*#*\s*$');
final RegExp _bullet = RegExp(r'^(\s*)[-*+•]\s+(.*)$');
final RegExp _numbered = RegExp(r'^(\s*)(\d{1,3}[.)])\s+(.*)$');
final RegExp _rule = RegExp(r'^\s*([-*_])(\s*\1){2,}\s*$');

List<MdLine> parseLines(String text) {
  final out = <MdLine>[];
  for (final raw in text.split('\n')) {
    if (_rule.hasMatch(raw)) {
      out.add(const MdLine(''));
      continue;
    }
    final h = _heading.firstMatch(raw);
    if (h != null) {
      out.add(MdLine(h.group(2)!, heading: h.group(1)!.length.clamp(1, 3)));
      continue;
    }
    final b = _bullet.firstMatch(raw);
    if (b != null) {
      out.add(MdLine(b.group(2)!, bullet: '•', indent: b.group(1)!.length ~/ 2));
      continue;
    }
    final n = _numbered.firstMatch(raw);
    if (n != null) {
      out.add(MdLine(n.group(3)!, bullet: n.group(2)!, indent: n.group(1)!.length ~/ 2));
      continue;
    }
    out.add(MdLine(raw.startsWith('> ') ? raw.substring(2) : raw));
  }
  return out;
}

/// The reply, formatted and selectable (so you can still copy it).
class ReplyText extends StatefulWidget {
  const ReplyText(this.text, {super.key, this.style});
  final String text;
  final TextStyle? style;

  @override
  State<ReplyText> createState() => _ReplyTextState();
}

class _ReplyTextState extends State<ReplyText> {
  final List<TapGestureRecognizer> _taps = [];

  void _clearTaps() {
    for (final t in _taps) {
      t.dispose();
    }
    _taps.clear();
  }

  @override
  void dispose() {
    _clearTaps();
    super.dispose();
  }

  TextSpan _span(MdSpan s, TextStyle base) {
    var st = base;
    if (s.bold) st = st.copyWith(fontWeight: FontWeight.w700);
    if (s.italic) st = st.copyWith(fontStyle: FontStyle.italic);
    if (s.code) {
      st = st.copyWith(fontFamily: 'monospace', backgroundColor: NexusUi.field, fontSize: (base.fontSize ?? 15) - 1);
    }
    if (s.link == null) return TextSpan(text: s.text, style: st);
    final uri = Uri.tryParse(s.link!);
    final tap = TapGestureRecognizer()
      ..onTap = () {
        if (uri != null) launchUrl(uri, mode: LaunchMode.externalApplication);
      };
    _taps.add(tap);
    return TextSpan(
      text: s.text,
      style: st.copyWith(color: GipsyColors.amber, decoration: TextDecoration.underline, decorationColor: GipsyColors.amber),
      recognizer: tap,
      mouseCursor: SystemMouseCursors.click,
    );
  }

  @override
  Widget build(BuildContext context) {
    _clearTaps();
    final base = widget.style ?? const TextStyle(height: 1.5, fontSize: 15, color: NexusUi.text);
    final spans = <InlineSpan>[];
    final lines = parseLines(widget.text);
    for (var i = 0; i < lines.length; i++) {
      final l = lines[i];
      var st = base;
      if (l.heading > 0) {
        st = base.copyWith(fontWeight: FontWeight.w700, fontSize: (base.fontSize ?? 15) + (4 - l.heading) * 1.5);
      }
      if (l.bullet != null) {
        spans.add(TextSpan(text: '${'    ' * (l.indent + 1)}${l.bullet} ', style: base.copyWith(color: NexusUi.muted)));
      }
      for (final s in parseInline(l.text)) {
        spans.add(_span(s, st));
      }
      if (i < lines.length - 1) spans.add(TextSpan(text: '\n', style: base));
    }
    return SelectableText.rich(TextSpan(children: spans, style: base));
  }
}
