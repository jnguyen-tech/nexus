import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import 'theme.dart';

/// A market chart that Striker Eureka sends into the chat.
///
/// The hub (charts.py) sends the numbers, not a picture: every candle
/// (time, open, high, low, close, volume), the EMA lines, and a few stats.
/// We draw it here with a CustomPainter, which is Flutter's "give me a
/// canvas and I'll draw lines and rectangles myself" widget. Why draw it in
/// the app?
///   * It stays sharp at any size (phone, iPad, 4K monitor).
///   * No image files pile up on the PC.
///   * You can hover (or drag a finger) over a candle to read its numbers.
///
/// Two kinds come from the hub:
///   "price"   one market: candles or a line, EMAs, volume underneath.
///   "compare" two to five markets as % change from the start.
class MarketChart extends StatefulWidget {
  const MarketChart({super.key, required this.data});
  final Map<String, dynamic> data;

  @override
  State<MarketChart> createState() => _MarketChartState();
}

class _MarketChartState extends State<MarketChart> {
  int? _hover; // index of the bar under the mouse / finger

  Map<String, dynamic> get d => widget.data;
  bool get isCompare => d['kind'] == 'compare';
  List<num> _nums(String k) => (d[k] as List? ?? []).map((v) => (v as num?) ?? double.nan).toList();
  int get length => (d['t'] as List? ?? []).length;

  void _setHover(Offset local, double width) {
    final n = length;
    if (n == 0) return;
    final plotW = width - _ChartPainter.axisW;
    final i = (local.dx / plotW * n).floor().clamp(0, n - 1);
    if (i != _hover) setState(() => _hover = i);
  }

  @override
  Widget build(BuildContext context) {
    if (length < 2) return const SizedBox.shrink();
    return ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 720),
      child: Container(
        margin: const EdgeInsets.only(bottom: 10),
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
        decoration: BoxDecoration(
          color: NexusUi.sidebar,
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: NexusUi.line),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _header(),
            const SizedBox(height: 8),
            _legend(),
            const SizedBox(height: 6),
            LayoutBuilder(
              builder: (context, box) => MouseRegion(
                onHover: (e) => _setHover(e.localPosition, box.maxWidth),
                onExit: (_) => setState(() => _hover = null),
                child: GestureDetector(
                  onPanDown: (e) => _setHover(e.localPosition, box.maxWidth),
                  onPanUpdate: (e) => _setHover(e.localPosition, box.maxWidth),
                  onPanEnd: (_) => setState(() => _hover = null),
                  child: SizedBox(
                    height: 260,
                    width: double.infinity,
                    child: CustomPaint(painter: _ChartPainter(d, _hover)),
                  ),
                ),
              ),
            ),
            _footer(),
          ],
        ),
      ),
    );
  }

  // ---------------------------------------------------------------- parts --

  Widget _header() {
    final i = _hover;
    if (isCompare) {
      final series = (d['series'] as List).cast<Map<String, dynamic>>();
      return Text(
        '${series.map(_seriesName).join('  vs  ')}  ·  ${_rangeName(d['range'])}',
        style: const TextStyle(color: NexusUi.text, fontWeight: FontWeight.w700, fontSize: 14),
      );
    }
    final stats = (d['stats'] as Map?)?.cast<String, dynamic>() ?? {};
    final change = '${stats['change'] ?? ''}';
    final up = !change.startsWith('-');
    final c = _nums('c');
    final price = i == null ? '${stats['last'] ?? ''}' : _fmtNum(c[i].toDouble(), d['yield'] == true);
    return Wrap(
      crossAxisAlignment: WrapCrossAlignment.end,
      spacing: 10,
      runSpacing: 4,
      children: [
        Text(
          '${d['name']}',
          style: const TextStyle(color: NexusUi.text, fontWeight: FontWeight.w700, fontSize: 14),
        ),
        Text('${d['symbol']}', style: const TextStyle(color: NexusUi.muted, fontSize: 12.5)),
        Text(
          price,
          style: const TextStyle(color: NexusUi.text, fontWeight: FontWeight.w600, fontSize: 14),
        ),
        if (i == null)
          Text(
            '$change  ${_rangeName(d['range'])}',
            style: TextStyle(color: up ? _up : _down, fontSize: 12.5, fontWeight: FontWeight.w600),
          ),
        if (i != null) Text(_ohlcLine(i), style: const TextStyle(color: NexusUi.muted, fontSize: 12)),
      ],
    );
  }

  String _ohlcLine(int i) {
    final y = d['yield'] == true;
    String f(String k) => _fmtNum(_nums(k)[i].toDouble(), y);
    final when = _dateLabel(_nums('t')[i].toInt(), '${d['interval']}', long: true);
    return '$when   O ${f('o')}  H ${f('h')}  L ${f('l')}  C ${f('c')}';
  }

  Widget _legend() {
    final items = <Widget>[];
    void chip(String label, Color color, String value) {
      items.add(
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(width: 10, height: 3, color: color),
            const SizedBox(width: 5),
            Text(value.isEmpty ? label : '$label $value', style: TextStyle(color: color, fontSize: 11.5)),
          ],
        ),
      );
    }

    final i = _hover;
    if (isCompare) {
      for (final s in (d['series'] as List).cast<Map<String, dynamic>>()) {
        final vals = (s['values'] as List).map((v) => (v as num?)?.toDouble()).toList();
        final v = vals[i ?? vals.length - 1];
        chip(_seriesName(s), _color(s['color']), v == null ? '' : '${v >= 0 ? '+' : ''}${v.toStringAsFixed(1)}%');
      }
    } else {
      for (final l in (d['lines'] as List? ?? []).cast<Map<String, dynamic>>()) {
        final vals = (l['values'] as List).map((v) => (v as num?)?.toDouble()).toList();
        final v = vals[i ?? vals.length - 1];
        chip('${l['label']}', _color(l['color']), v == null ? '' : _fmtNum(v, d['yield'] == true));
      }
      final rsi = (d['stats'] as Map?)?['rsi14'];
      if (rsi != null) chip('RSI', NexusUi.muted, '$rsi');
    }
    return Wrap(spacing: 14, runSpacing: 4, children: items);
  }

  Widget _footer() {
    final links = <(String, String)>[];
    if (isCompare) {
      final corr = (d['correlation'] as Map?)?.cast<String, dynamic>() ?? {};
      for (final s in (d['series'] as List).cast<Map<String, dynamic>>()) {
        if (s['tradingview'] != null) links.add((_seriesName(s), '${s['tradingview']}'));
      }
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (corr.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                'Correlation of daily moves: ${corr.entries.map((e) => '${e.key} ${e.value}').join(' · ')}',
                style: const TextStyle(color: NexusUi.muted, fontSize: 11.5),
              ),
            ),
          Wrap(spacing: 4, children: [for (final l in links) _tvButton(l.$2, 'TradingView: ${l.$1}')]),
        ],
      );
    }
    return Align(alignment: Alignment.centerLeft, child: _tvButton('${d['tradingview'] ?? ''}', 'Open in TradingView'));
  }

  Widget _tvButton(String url, String label) {
    if (url.isEmpty) return const SizedBox.shrink();
    return TextButton.icon(
      style: TextButton.styleFrom(
        foregroundColor: GipsyColors.amber,
        padding: const EdgeInsets.symmetric(horizontal: 6),
        visualDensity: VisualDensity.compact,
      ),
      onPressed: () => launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication),
      icon: const Icon(Icons.open_in_new, size: 15),
      label: Text(label, style: const TextStyle(fontSize: 12.5)),
    );
  }
}

// ------------------------------------------------------------- painter ----

const _up = Color(0xFF26A69A); // TradingView-style green
const _down = Color(0xFFEF5350); // and red

/// "Gold" reads better than Yahoo's "GC=F"; fall back to the symbol.
String _seriesName(Map<String, dynamic> s) {
  final name = '${s['name'] ?? ''}'.trim();
  return name.isEmpty || name.length > 28 ? '${s['label']}' : name;
}

Color _color(Object? hex) {
  final s = '${hex ?? ''}'.replaceAll('#', '');
  final v = int.tryParse(s, radix: 16);
  return v == null ? GipsyColors.amber : Color(0xFF000000 | v);
}

String _rangeName(Object? r) => switch ('$r') {
  '1d' => 'today',
  '5d' => '5 days',
  '1mo' => '1 month',
  '3mo' => '3 months',
  '6mo' => '6 months',
  'ytd' => 'year to date',
  '1y' => '1 year',
  '2y' => '2 years',
  '5y' => '5 years',
  '10y' => '10 years',
  'max' => 'all time',
  _ => '$r',
};

String _fmtNum(double v, bool isYield) {
  if (v.isNaN) return '';
  if (isYield) return '${v.toStringAsFixed(2)}%';
  final a = v.abs();
  if (a >= 10000) return _commas(v.round());
  if (a >= 1) return v.toStringAsFixed(2);
  return v.toStringAsFixed(4);
}

String _commas(int v) {
  final s = v.abs().toString();
  final b = StringBuffer(v < 0 ? '-' : '');
  for (var i = 0; i < s.length; i++) {
    if (i > 0 && (s.length - i) % 3 == 0) b.write(',');
    b.write(s[i]);
  }
  return b.toString();
}

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

String _dateLabel(int epoch, String interval, {bool long = false}) {
  final t = DateTime.fromMillisecondsSinceEpoch(epoch * 1000);
  final hm = '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';
  final md = '${_months[t.month - 1]} ${t.day}';
  if (interval.endsWith('m') && !interval.endsWith('mo')) return long ? '$md $hm' : hm;
  if (interval == '1mo') return '${_months[t.month - 1]} ${t.year}';
  return long ? '$md ${t.year}' : md;
}

class _ChartPainter extends CustomPainter {
  _ChartPainter(this.d, this.hover);
  final Map<String, dynamic> d;
  final int? hover;

  static const axisW = 58.0; // price labels on the right, like TradingView
  static const dateH = 18.0;

  List<double> _nums(Object? list) => (list as List? ?? []).map((v) => (v as num?)?.toDouble() ?? double.nan).toList();

  @override
  void paint(Canvas canvas, Size size) {
    final compare = d['kind'] == 'compare';
    final n = (d['t'] as List).length;
    final plot = Rect.fromLTWH(0, 0, size.width - axisW, size.height - dateH);
    final candles = !compare && d['style'] != 'line';
    final volH = compare ? 0.0 : plot.height * 0.16;
    final priceRect = Rect.fromLTRB(plot.left, plot.top + 4, plot.right, plot.bottom - volH - 6);

    // 1. Work out the lowest and highest value on screen, so everything fits.
    final everything = <double>[];
    final lines = <(List<double>, Color, double)>[];
    if (compare) {
      for (final s in (d['series'] as List).cast<Map<String, dynamic>>()) {
        final v = _nums(s['values']);
        everything.addAll(v);
        lines.add((v, _color(s['color']), 2.0));
      }
      everything.add(0);
    } else {
      everything
        ..addAll(_nums(d['h']))
        ..addAll(_nums(d['l']));
      if (!candles) everything.addAll(_nums(d['c']));
      for (final l in (d['lines'] as List? ?? []).cast<Map<String, dynamic>>()) {
        final v = _nums(l['values']);
        everything.addAll(v);
        lines.add((v, _color(l['color']), 1.4));
      }
    }
    final finite = everything.where((v) => v.isFinite).toList();
    if (finite.isEmpty) return;
    var lo = finite.reduce(math.min), hi = finite.reduce(math.max);
    if (hi == lo) {
      hi += 1;
      lo -= 1;
    }
    final pad = (hi - lo) * 0.06;
    lo -= pad;
    hi += pad;

    final step = plot.width / n;
    double x(int i) => plot.left + step * (i + 0.5);
    double y(double v) => priceRect.bottom - (v - lo) / (hi - lo) * priceRect.height;

    // 2. Grid lines and price labels on the right.
    final grid = Paint()
      ..color = NexusUi.line.withValues(alpha: 0.6)
      ..strokeWidth = 1;
    final isYield = d['yield'] == true;
    for (final v in _niceTicks(lo, hi, 5)) {
      final yy = y(v);
      if (yy < priceRect.top - 2 || yy > priceRect.bottom + 2) continue;
      canvas.drawLine(Offset(plot.left, yy), Offset(plot.right, yy), grid);
      final label = compare ? '${v >= 0 ? '+' : ''}${v.toStringAsFixed(v.abs() < 10 ? 1 : 0)}%' : _fmtNum(v, isYield);
      _text(canvas, label, Offset(plot.right + 6, yy - 7), NexusUi.muted, 10.5);
    }
    if (compare) {
      canvas.drawLine(
        Offset(plot.left, y(0)),
        Offset(plot.right, y(0)),
        Paint()..color = NexusUi.muted.withValues(alpha: 0.5),
      );
    }

    // 3. Date labels along the bottom (about five of them).
    final times = _nums(d['t']);
    final every = math.max(1, (n / 5).ceil());
    for (var i = 0; i < n; i += every) {
      _text(
        canvas,
        _dateLabel(times[i].toInt(), '${d['interval']}'),
        Offset(x(i) - 16, plot.bottom + 3),
        NexusUi.muted,
        10,
      );
    }

    if (!compare) {
      final o = _nums(d['o']), h = _nums(d['h']), l = _nums(d['l']), c = _nums(d['c']), v = _nums(d['v']);

      // 4. Volume bars along the bottom of the chart.
      final maxV = v.where((e) => e.isFinite).fold<double>(0, math.max);
      if (maxV > 0) {
        for (var i = 0; i < n; i++) {
          final hgt = v[i] / maxV * volH;
          final colour = (c[i] >= o[i] ? _up : _down).withValues(alpha: 0.35);
          canvas.drawRect(
            Rect.fromLTWH(x(i) - step * 0.35, plot.bottom - hgt, step * 0.7, hgt),
            Paint()..color = colour,
          );
        }
      }

      // 5. Candles: a thin wick from high to low, a thick body from open to
      //    close. Green when it closed higher than it opened, red when lower.
      if (candles) {
        final body = math.max(1.0, step * 0.7);
        for (var i = 0; i < n; i++) {
          if (!c[i].isFinite) continue;
          final colour = c[i] >= o[i] ? _up : _down;
          final p = Paint()
            ..color = colour
            ..strokeWidth = math.max(1.0, step * 0.12);
          canvas.drawLine(Offset(x(i), y(h[i])), Offset(x(i), y(l[i])), p);
          final top = y(math.max(o[i], c[i])), bottom = y(math.min(o[i], c[i]));
          canvas.drawRect(Rect.fromLTRB(x(i) - body / 2, top, x(i) + body / 2, math.max(bottom, top + 1)), p);
        }
      } else {
        lines.insert(0, (c, NexusUi.text, 1.8));
      }
    }

    // 6. Lines: EMAs on a price chart, each market on a comparison chart.
    for (final (vals, colour, width) in lines) {
      final path = Path();
      var started = false;
      for (var i = 0; i < vals.length && i < n; i++) {
        if (!vals[i].isFinite) continue;
        final p = Offset(x(i), y(vals[i]));
        started ? path.lineTo(p.dx, p.dy) : path.moveTo(p.dx, p.dy);
        started = true;
      }
      canvas.drawPath(
        path,
        Paint()
          ..color = colour
          ..strokeWidth = width
          ..style = PaintingStyle.stroke
          ..strokeJoin = StrokeJoin.round,
      );
    }

    // 7. Last value tag on the right edge (orange, like TradingView's).
    final lastVals = compare
        ? <(double, Color)>[for (final l in lines) (l.$1.last, l.$2)]
        : [(_nums(d['c']).last, GipsyColors.amber)];
    for (final (v, colour) in lastVals) {
      if (!v.isFinite) continue;
      final yy = y(v);
      final r = Rect.fromLTWH(plot.right + 2, yy - 8, axisW - 4, 16);
      canvas.drawRRect(RRect.fromRectAndRadius(r, const Radius.circular(3)), Paint()..color = colour);
      final label = compare ? '${v >= 0 ? '+' : ''}${v.toStringAsFixed(1)}%' : _fmtNum(v, isYield);
      _text(canvas, label, Offset(r.left + 4, yy - 7), NexusUi.sidebar, 10.5, bold: true);
    }

    // 8. Crosshair under the mouse / finger.
    final i = hover;
    if (i != null && i < n) {
      final cross = Paint()
        ..color = NexusUi.muted.withValues(alpha: 0.7)
        ..strokeWidth = 1;
      canvas.drawLine(Offset(x(i), plot.top), Offset(x(i), plot.bottom), cross);
    }
  }

  void _text(Canvas canvas, String s, Offset at, Color color, double size, {bool bold = false}) {
    final tp = TextPainter(
      text: TextSpan(
        text: s,
        style: TextStyle(color: color, fontSize: size, fontWeight: bold ? FontWeight.w700 : FontWeight.w400),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    tp.paint(canvas, at);
  }

  /// Round numbers for the grid (e.g. 180, 190, 200) instead of 183.27.
  List<double> _niceTicks(double lo, double hi, int count) {
    final raw = (hi - lo) / count;
    final mag = math.pow(10, (math.log(raw) / math.ln10).floor()).toDouble();
    final norm = raw / mag;
    final nice = norm < 1.5 ? 1 : (norm < 3 ? 2 : (norm < 7 ? 5 : 10));
    final step = nice * mag;
    final out = <double>[];
    for (var v = (lo / step).ceil() * step; v <= hi; v += step) {
      out.add(v);
    }
    return out;
  }

  @override
  bool shouldRepaint(_ChartPainter old) => old.d != d || old.hover != hover;
}
