import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'agent_look.dart';
import 'theme.dart';

enum GipsyMode { sleeping, idle, listening, thinking, speaking }

/// The animated head on the home screen. Each mode has its own look:
///  sleeping  - visor dark, a faint slow "breath" line
///  idle      - visor lit, gentle shimmer
///  listening - visor brightness follows your voice, sound rings at the ears
///  thinking  - a scanner light sweeps back and forth across the visor
///  speaking  - equaliser bars in the visor bounce with the voice
///
/// It also wears the helmet of whichever Nexus agent is answering. When
/// [agent] changes, it plays the drift: the agent's node on the Nexus logo
/// lights up, the visor flickers, a scan line wipes the new helmet in from
/// the top and the new colour takes over.
class Visor extends StatefulWidget {
  const Visor({
    super.key,
    required this.mode,
    required this.level,
    this.size = 260,
    this.alert = false,
    this.agent = 'gipsy',
  });
  final GipsyMode mode;

  /// Kaiju alert: red-amber strobe, shaking head and hazard rings.
  final bool alert;

  /// 0..1 mic level when listening, voice level when speaking.
  final ValueNotifier<double> level;
  final double size;

  /// Which agent's helmet to wear: "gipsy", "striker", "cherno", "crimson", "coyote".
  final String agent;

  /// How long the drift (helmet swap) takes. The app waits for it before
  /// the new agent starts talking.
  static const driftDuration = Duration(milliseconds: 1500);

  @override
  State<Visor> createState() => _VisorState();
}

class _VisorState extends State<Visor> with TickerProviderStateMixin {
  late final AnimationController _clock = AnimationController(vsync: this, duration: const Duration(seconds: 60))
    ..repeat();
  // Smooths the on/off of the visor so waking up looks like powering up.
  // Power 0..1. Going up plays the boot sequence (flicker, scan line, pods
  // lighting in order); going down plays the CRT-style shutdown.
  late final AnimationController _power = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 1600),
    reverseDuration: const Duration(milliseconds: 900),
    value: widget.mode == GipsyMode.sleeping ? 0 : 1,
  );
  // A quick bloom flash whenever the mode changes.
  late final AnimationController _flash = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 500),
    value: 1,
  );
  // The drift: 0 = just started, 1 = done (the new helmet is on).
  late final AnimationController _drift = AnimationController(vsync: this, duration: Visor.driftDuration, value: 1);
  late AgentLook _from = AgentLook.of(widget.agent);
  late AgentLook _to = _from;
  double _smoothLevel = 0;

  @override
  void didUpdateWidget(covariant Visor old) {
    super.didUpdateWidget(old);
    if (old.mode != widget.mode && widget.mode != GipsyMode.sleeping && old.mode != GipsyMode.sleeping) {
      _flash.forward(from: 0);
    }
    if (widget.mode == GipsyMode.sleeping) {
      _power.reverse();
    } else {
      _power.forward();
    }
    final next = AgentLook.of(widget.agent);
    if (next.key != _to.key) {
      // Drift from whatever is on screen now to the new agent.
      _from = _drift.value < 0.45 ? _from : _to;
      _to = next;
      _drift.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _clock.dispose();
    _power.dispose();
    _flash.dispose();
    _drift.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return RepaintBoundary(
      child: AnimatedBuilder(
        animation: Listenable.merge([_clock, _power, _flash, _drift, widget.level]),
        builder: (context, _) {
          _smoothLevel = _smoothLevel * 0.6 + widget.level.value * 0.4;
          return CustomPaint(
            size: Size(widget.size, widget.size * 0.86),
            painter: HelmetPainter(
              mode: widget.mode,
              t: _clock.value * 60, // seconds
              power: _power.value,
              booting: _power.status == AnimationStatus.forward,
              flash: 1 - Curves.easeOut.transform(_flash.value),
              alert: widget.alert,
              level: _smoothLevel,
              from: _from,
              to: _to,
              drift: _drift.value,
            ),
          );
        },
      ),
    );
  }
}

/// Draws the head. Public so tool/helmet_gallery.dart can render stills.
class HelmetPainter extends CustomPainter {
  HelmetPainter({
    required this.mode,
    required this.t,
    required double power,
    required this.booting,
    required this.flash,
    required this.alert,
    required this.level,
    AgentLook? from,
    AgentLook? to,
    this.drift = 1,
  }) : rawPower = power,
       from = from ?? to ?? AgentLook.gipsy,
       to = to ?? from ?? AgentLook.gipsy,
       // While booting the visor flickers like a failing tube before it holds.
       power = booting && power < 0.45
           ? (_hash((t * 22).floor()) > 0.45 ? power * 1.6 : 0.04)
           : Curves.easeOut.transform(power);
  final GipsyMode mode;
  final double t;
  final double rawPower;
  final double power;
  final bool booting;
  final double flash;
  final bool alert;
  final double level;

  /// The agent we're drifting away from and the one we're drifting to.
  final AgentLook from, to;

  /// 0..1 progress of the drift; 1 when nothing is happening.
  final double drift;

  // Drift timeline (fractions of Visor.driftDuration):
  //  0.00-0.35  the agent's node lights on the Nexus logo, visor flickers
  //  0.30-0.62  a scan line wipes the new helmet in from the top
  //  0.25-0.65  the accent colour blends into the new agent's
  //  0.60-1.00  bloom flash, rings spin down, everything settles
  static const _swapStart = 0.30, _swapEnd = 0.62;
  bool get drifting => drift < 1;
  double get _swap => ((drift - _swapStart) / (_swapEnd - _swapStart)).clamp(0.0, 1.0);
  double get _mix => Curves.easeInOut.transform(((drift - 0.25) / 0.40).clamp(0.0, 1.0));
  double get _bloom => drifting && drift > 0.58 ? (1 - (drift - 0.58) / 0.42).clamp(0.0, 1.0) : 0;

  late final Color accent = Color.lerp(from.accent, to.accent, _mix)!;
  late final Color hot = Color.lerp(from.hot, to.hot, _mix)!;
  late final Color deep = Color.lerp(from.deep, to.deep, _mix)!;

  /// Visor brightness: power, plus a hard flicker at the start of a drift.
  late final double glass = () {
    if (!drifting) return power;
    if (drift < _swapStart) return power * (_hash((t * 30).floor() + 7) > 0.42 ? 1.0 : 0.12);
    if (drift < _swapEnd) return power * 0.55;
    return power;
  }();

  static double _hash(int n) {
    final x = math.sin(n * 12.9898) * 43758.5453;
    return x - x.floorToDouble();
  }

  bool get awake => mode != GipsyMode.sleeping;

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width, h = size.height;
    final cx = w / 2;

    _paintBackdrop(canvas, size);

    // "Camera": a slow hover bob, a shake during a kaiju alert or a drift,
    // and a slight push-in while booting.
    canvas.save();
    final bob = math.sin(t * 1.1) * h * 0.012 * (awake ? 1 : 0.4);
    final jolt = drifting && drift < _swapEnd ? (1 - drift / _swapEnd) * 0.6 : 0.0;
    final shakeAmt = alert ? 1.0 : jolt;
    final shake = shakeAmt > 0
        ? Offset(math.sin(t * 61) * w * 0.008, math.cos(t * 47) * h * 0.006) * shakeAmt
        : Offset.zero;
    final zoom = 1 + 0.04 * (1 - Curves.easeOutCubic.transform(rawPower.clamp(0, 1))) * (booting ? 1 : 0);
    canvas.translate(cx + shake.dx, h / 2 + bob + shake.dy);
    canvas.scale(zoom);
    canvas.translate(-cx, -h / 2);

    if (!drifting || drift < _swapStart) {
      _helmet(canvas, size, drifting ? from : to);
    } else if (drift >= _swapEnd) {
      _helmet(canvas, size, to);
    } else {
      // The swap: above the scan line is the new helmet, below it the old one.
      final y = h * Curves.easeInOut.transform(_swap);
      canvas.save();
      canvas.clipRect(Rect.fromLTWH(0, y, w, h - y));
      _helmet(canvas, size, from);
      canvas.restore();
      canvas.save();
      canvas.clipRect(Rect.fromLTWH(0, 0, w, y));
      _helmet(canvas, size, to);
      canvas.restore();
      // the scan line itself, in the new agent's colour
      canvas.drawRect(
        Rect.fromLTWH(w * 0.05, y - h * 0.012, w * 0.9, h * 0.024),
        Paint()
          ..color = to.accent.withValues(alpha: 0.9)
          ..maskFilter = MaskFilter.blur(BlurStyle.normal, w * 0.012),
      );
      canvas.drawLine(
        Offset(w * 0.08, y),
        Offset(w * 0.92, y),
        Paint()
          ..strokeWidth = w * 0.004
          ..color = Colors.white.withValues(alpha: 0.95),
      );
    }
    canvas.restore();

    _paintNexus(canvas, size);
    _paintHud(canvas, size);
  }

  // ------------------------------------------------------------ helmets ----

  void _helmet(Canvas canvas, Size size, AgentLook look) {
    switch (look.style) {
      case HelmetStyle.vanguard:
        _vanguard(canvas, size);
      case HelmetStyle.arrowhead:
        _arrowhead(canvas, size);
      case HelmetStyle.vault:
        _vault(canvas, size);
      case HelmetStyle.dial:
        _dial(canvas, size);
      case HelmetStyle.scout:
        _scout(canvas, size);
    }
  }

  Path _poly(Size s, List<double> xy) {
    final p = Path()..moveTo(s.width * xy[0], s.height * xy[1]);
    for (var i = 2; i < xy.length; i += 2) {
      p.lineTo(s.width * xy[i], s.height * xy[i + 1]);
    }
    return p..close();
  }

  /// Same shape mirrored left-right around the centre line.
  Path _mirror(Size s, Path p) => p.transform(
    (Matrix4.identity()
          ..translateByDouble(s.width, 0, 0, 1)
          ..scaleByDouble(-1, 1, 1, 1))
        .storage,
  );

  Paint _plate(Size s, List<Color> c, {Alignment begin = Alignment.topLeft, Alignment end = Alignment.bottomRight}) =>
      Paint()..shader = LinearGradient(begin: begin, end: end, colors: c).createShader(Offset.zero & s);

  Paint _edge(Size s) => Paint()
    ..style = PaintingStyle.stroke
    ..strokeWidth = s.width * 0.007
    ..strokeJoin = StrokeJoin.miter
    ..color = const Color(0xFF8C9DC2).withValues(alpha: 0.75);

  void _armor(
    Canvas canvas,
    Size s,
    Path p,
    List<Color> c, {
    Alignment begin = Alignment.topLeft,
    Alignment end = Alignment.bottomRight,
  }) {
    canvas.drawPath(p, _plate(s, c, begin: begin, end: end));
    canvas.drawPath(p, _edge(s));
  }

  static const _shellColors = [Color(0xFF55688F), Color(0xFF34446A), Color(0xFF1A2337)];
  static const _crownColors = [Color(0xFF6E81AA), Color(0xFF41527A)];
  static const _jawColors = [Color(0xFF2E3B5C), Color(0xFF151C2C)];
  static const _browColors = [Color(0xFF6A7DA6), Color(0xFF2C3A5C)];

  /// Armoured collar with hazard striping in the agent's colour.
  void _collar(Canvas canvas, Size s, {double top = 0.86, double inset = 0.22, double flare = 0.06}) {
    final w = s.width, h = s.height, cx = w / 2;
    final collar = _poly(s, [inset, top, 1 - inset, top, 1 - inset + flare, 0.99, inset - flare, 0.99]);
    canvas.drawPath(collar, Paint()..color = const Color(0xFF262B38));
    canvas.save();
    canvas.clipPath(collar);
    for (var i = -10; i < 10; i++) {
      final x0 = cx + i * w * 0.05;
      if (i.isEven) {
        canvas.drawPath(
          Path()
            ..moveTo(x0, h * 0.99)
            ..lineTo(x0 + w * 0.025, h * 0.99)
            ..lineTo(x0 + w * 0.055, h * top)
            ..lineTo(x0 + w * 0.03, h * top)
            ..close(),
          Paint()..color = deep.withValues(alpha: 0.55),
        );
      }
    }
    canvas.restore();
    canvas.drawPath(collar, _edge(s));
  }

  /// A small accent light (running lights, data lights, antenna tip).
  void _lamp(Canvas canvas, Offset c, double r, double on) {
    final a = (0.15 + 0.85 * on * power).clamp(0.0, 1.0);
    canvas.drawCircle(
      c,
      r * 2.2,
      Paint()
        ..color = accent.withValues(alpha: a * 0.35)
        ..maskFilter = MaskFilter.blur(BlurStyle.normal, r * 1.5),
    );
    canvas.drawCircle(c, r, Paint()..color = Color.lerp(accent, hot, on * 0.5)!.withValues(alpha: a));
  }

  void _scratches(Canvas canvas, Size s, List<double> xy) {
    final p = Paint()
      ..strokeWidth = s.width * 0.004
      ..color = const Color(0xFFB8C3DD).withValues(alpha: 0.35);
    for (var i = 0; i + 3 < xy.length; i += 4) {
      canvas.drawLine(
        Offset(s.width * xy[i], s.height * xy[i + 1]),
        Offset(s.width * xy[i + 2], s.height * xy[i + 3]),
        p,
      );
    }
  }

  /// Sensor pods at the sides of the head. They glow, and send sound rings
  /// out while listening. [sides] 0 = round, otherwise a polygon.
  void _pods(Canvas canvas, Size s, double dx, double y, {double r = 0.055, int sides = 6, double turn = math.pi / 6}) {
    final w = s.width, cx = w / 2;
    for (final side in [-1.0, 1.0]) {
      final c = Offset(cx + side * w * dx, s.height * y);
      final Path shape;
      if (sides == 0) {
        shape = Path()..addOval(Rect.fromCircle(center: c, radius: w * r));
      } else {
        shape = Path();
        for (var k = 0; k < sides; k++) {
          final ang = turn + k * 2 * math.pi / sides;
          final pt = c + Offset(math.cos(ang), math.sin(ang)) * (w * r);
          k == 0 ? shape.moveTo(pt.dx, pt.dy) : shape.lineTo(pt.dx, pt.dy);
        }
        shape.close();
      }
      canvas.drawPath(shape, Paint()..color = const Color(0xFF1C2438));
      canvas.drawPath(shape, _edge(s));
      final podOn = booting ? ((rawPower - (side < 0 ? 0.45 : 0.6)) / 0.15).clamp(0.0, 1.0) : 1.0;
      final glow = mode == GipsyMode.sleeping
          ? 0.08
          : (0.35 + 0.65 * glass * (mode == GipsyMode.listening ? level : 0.3)) * podOn;
      canvas.drawCircle(c, w * r * 0.36, Paint()..color = accent.withValues(alpha: glow.clamp(0.0, 1.0)));

      if (mode == GipsyMode.listening) {
        for (var k = 0; k < 3; k++) {
          final phase = ((t * 1.2) + k / 3) % 1.0;
          final rr = w * (0.07 + phase * 0.13);
          canvas.drawArc(
            Rect.fromCircle(center: c, radius: rr),
            side < 0 ? math.pi * 0.70 : -math.pi * 0.30,
            math.pi * 0.60,
            false,
            Paint()
              ..style = PaintingStyle.stroke
              ..strokeWidth = w * 0.008
              ..color = accent.withValues(alpha: (1 - phase) * (0.3 + level * 0.7)),
          );
        }
      }
    }
  }

  /// Gipsy Danger: heavy armour plates, an overhanging brow and a narrow
  /// visor slit. Original design: own silhouette, no centre stripe, no numbers.
  void _vanguard(Canvas canvas, Size s) {
    final w = s.width, h = s.height, cx = w / 2;
    _collar(canvas, s);
    // main skull: faceted, wide at the cheeks, tapering to a sharp jaw
    _armor(
      canvas,
      s,
      _poly(s, [
        0.40,
        0.02,
        0.60,
        0.02,
        0.78,
        0.10,
        0.87,
        0.30,
        0.88,
        0.56,
        0.78,
        0.76,
        0.60,
        0.89,
        0.40,
        0.89,
        0.22,
        0.76,
        0.12,
        0.56,
        0.13,
        0.30,
        0.22,
        0.10,
      ]),
      _shellColors,
    );
    // crown plate with twin running lights
    _armor(
      canvas,
      s,
      _poly(s, [0.40, 0.02, 0.60, 0.02, 0.66, 0.22, 0.5, 0.27, 0.34, 0.22]),
      _crownColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (final side in [-1.0, 1.0]) {
      canvas.drawLine(
        Offset(cx + side * w * 0.05, h * 0.07),
        Offset(cx + side * w * 0.065, h * 0.19),
        Paint()
          ..strokeWidth = w * 0.012
          ..strokeCap = StrokeCap.round
          ..color = accent.withValues(alpha: 0.2 + 0.7 * power),
      );
    }
    // side armour slabs (temples) with vents
    final seam = Paint()
      ..strokeWidth = w * 0.009
      ..color = const Color(0xFF0D121D);
    for (final side in [-1.0, 1.0]) {
      double x(double f) => cx + side * w * f;
      final slab = Path()
        ..moveTo(x(0.23), h * 0.12)
        ..lineTo(x(0.37), h * 0.30)
        ..lineTo(x(0.38), h * 0.56)
        ..lineTo(x(0.30), h * 0.66)
        ..lineTo(x(0.37), h * 0.30)
        ..close();
      canvas.drawPath(slab, Paint()..color = Colors.black.withValues(alpha: 0.18));
      for (var i = 0; i < 3; i++) {
        canvas.drawLine(
          Offset(x(0.27 + i * 0.03), h * 0.20 + i * h * 0.02),
          Offset(x(0.30 + i * 0.03), h * 0.30),
          seam,
        );
      }
    }
    // jaw: sharp chin guard with intake slits
    _armor(
      canvas,
      s,
      _poly(s, [0.27, 0.66, 0.73, 0.66, 0.62, 0.86, 0.38, 0.86]),
      _jawColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (var i = 0; i < 5; i++) {
      final x = cx + (i - 2) * w * 0.045;
      canvas.drawLine(
        Offset(x, h * 0.71),
        Offset(x + (i - 2) * w * 0.006, h * 0.81),
        Paint()
          ..strokeWidth = w * 0.014
          ..strokeCap = StrokeCap.round
          ..color = const Color(0xFF0A0E16),
      );
    }
    _scratches(canvas, s, [0.70, 0.12, 0.76, 0.20, 0.72, 0.13, 0.765, 0.185, 0.20, 0.62, 0.25, 0.66]);
    _pods(canvas, s, 0.43, 0.47);

    final visor = _poly(s, [0.17, 0.38, 0.83, 0.38, 0.79, 0.54, 0.62, 0.58, 0.38, 0.58, 0.21, 0.54]);
    _glass(canvas, s, visor);
    // heavy brow plate overhanging the visor (drawn on top)
    _armor(
      canvas,
      s,
      _poly(s, [0.13, 0.30, 0.87, 0.30, 0.85, 0.37, 0.60, 0.40, 0.5, 0.43, 0.40, 0.40, 0.15, 0.37]),
      _browColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    _visorEdge(canvas, s, visor);
  }

  /// Striker Eureka (markets): a tall arrowhead helmet. The crown rises to a
  /// point with a raised spine, the visor is a rising chevron, and three
  /// "chart bars" on each side of the brow climb towards the centre.
  void _arrowhead(Canvas canvas, Size s) {
    final w = s.width, h = s.height, cx = w / 2;
    _collar(canvas, s, inset: 0.26, flare: 0.05);
    _armor(
      canvas,
      s,
      _poly(s, [
        0.5,
        0.0,
        0.66,
        0.07,
        0.81,
        0.25,
        0.85,
        0.50,
        0.77,
        0.70,
        0.61,
        0.88,
        0.39,
        0.88,
        0.23,
        0.70,
        0.15,
        0.50,
        0.19,
        0.25,
        0.34,
        0.07,
      ]),
      _shellColors,
    );
    // swept cheek facets, darker, giving the head a forward lean
    for (final p in [
      _poly(s, [0.19, 0.25, 0.34, 0.33, 0.30, 0.62, 0.23, 0.70, 0.15, 0.50]),
    ]) {
      canvas.drawPath(p, Paint()..color = Colors.black.withValues(alpha: 0.22));
      canvas.drawPath(_mirror(s, p), Paint()..color = Colors.black.withValues(alpha: 0.22));
    }
    // raised spine
    _armor(
      canvas,
      s,
      _poly(s, [0.5, 0.01, 0.555, 0.13, 0.5, 0.31, 0.445, 0.13]),
      _crownColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    // rising chart bars on the brow
    for (final side in [-1.0, 1.0]) {
      for (var i = 0; i < 3; i++) {
        final x = cx + side * w * (0.17 - i * 0.04);
        final top = h * (0.27 - i * 0.045);
        final on = 0.5 + 0.5 * math.sin(t * 2.2 - i * 0.9);
        canvas.drawRRect(
          RRect.fromRectAndRadius(
            Rect.fromLTRB(x - w * 0.011, top, x + w * 0.011, h * 0.31),
            Radius.circular(w * 0.004),
          ),
          Paint()..color = accent.withValues(alpha: (0.25 + 0.6 * on * power).clamp(0.0, 1.0)),
        );
      }
    }
    // jaw: a sharp keel with three intakes
    _armor(
      canvas,
      s,
      _poly(s, [0.33, 0.66, 0.67, 0.66, 0.58, 0.85, 0.5, 0.88, 0.42, 0.85]),
      _jawColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (var i = -1; i <= 1; i++) {
      canvas.drawLine(
        Offset(cx + i * w * 0.05, h * 0.70),
        Offset(cx + i * w * 0.04, h * 0.80),
        Paint()
          ..strokeWidth = w * 0.013
          ..strokeCap = StrokeCap.round
          ..color = const Color(0xFF0A0E16),
      );
    }
    _scratches(canvas, s, [0.66, 0.16, 0.71, 0.24, 0.29, 0.58, 0.33, 0.63]);
    _pods(canvas, s, 0.36, 0.55, r: 0.045, sides: 4, turn: 0);

    final visor = _poly(s, [0.19, 0.47, 0.5, 0.34, 0.81, 0.47, 0.78, 0.60, 0.5, 0.50, 0.22, 0.60]);
    _glass(canvas, s, visor);
    _visorEdge(canvas, s, visor);
  }

  /// Cherno Alpha (memory + school): a broad, squared vault of a helmet.
  /// Data lights blink along the crown, and the wide visor is split into
  /// six memory cells.
  void _vault(Canvas canvas, Size s) {
    final w = s.width, h = s.height, cx = w / 2;
    _collar(canvas, s, inset: 0.20, flare: 0.04);
    _armor(
      canvas,
      s,
      _poly(s, [0.21, 0.04, 0.79, 0.04, 0.89, 0.15, 0.89, 0.64, 0.77, 0.86, 0.23, 0.86, 0.11, 0.64, 0.11, 0.15]),
      _shellColors,
    );
    // flat crown plate with a row of data lights
    _armor(
      canvas,
      s,
      _poly(s, [0.27, 0.04, 0.73, 0.04, 0.69, 0.20, 0.31, 0.20]),
      _crownColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (var i = 0; i < 6; i++) {
      final on = _hash((t * 3).floor() * 7 + i) > 0.45 ? 1.0 : 0.15;
      final x = w * (0.355 + i * 0.058);
      canvas.drawRect(
        Rect.fromCenter(center: Offset(x, h * 0.12), width: w * 0.03, height: h * 0.04),
        Paint()..color = accent.withValues(alpha: (0.15 + 0.75 * on * power).clamp(0.0, 1.0)),
      );
    }
    // rivets in the corners
    for (final p in [
      [0.17, 0.20],
      [0.83, 0.20],
      [0.17, 0.58],
      [0.83, 0.58],
    ]) {
      canvas.drawCircle(
        Offset(w * p[0], h * p[1]),
        w * 0.011,
        Paint()..color = const Color(0xFF8C9DC2).withValues(alpha: 0.6),
      );
      canvas.drawCircle(Offset(w * p[0], h * p[1]), w * 0.006, Paint()..color = const Color(0xFF1A2337));
    }
    // heavy jaw block with a horizontal grille
    _armor(
      canvas,
      s,
      _poly(s, [0.25, 0.60, 0.75, 0.60, 0.70, 0.84, 0.30, 0.84]),
      _jawColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (var i = 0; i < 4; i++) {
      final y = h * (0.66 + i * 0.045);
      canvas.drawLine(
        Offset(cx - w * (0.17 - i * 0.015), y),
        Offset(cx + w * (0.17 - i * 0.015), y),
        Paint()
          ..strokeWidth = h * 0.016
          ..strokeCap = StrokeCap.round
          ..color = const Color(0xFF0A0E16),
      );
    }
    _scratches(canvas, s, [0.73, 0.24, 0.79, 0.30, 0.22, 0.66, 0.27, 0.70]);
    _pods(canvas, s, 0.43, 0.43, r: 0.05, sides: 4, turn: math.pi / 4);

    final visor = _poly(s, [0.16, 0.36, 0.84, 0.36, 0.84, 0.50, 0.80, 0.54, 0.20, 0.54, 0.16, 0.50]);
    _glass(canvas, s, visor);
    // the memory-cell dividers
    for (var i = 1; i < 6; i++) {
      final x = w * (0.16 + i * 0.68 / 6);
      canvas.drawLine(
        Offset(x, h * 0.36),
        Offset(x, h * 0.54),
        Paint()
          ..strokeWidth = w * 0.009
          ..color = const Color(0xFF111725),
      );
    }
    // flat brow bar
    _armor(
      canvas,
      s,
      _poly(s, [0.11, 0.26, 0.89, 0.26, 0.87, 0.34, 0.13, 0.34]),
      _browColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    _visorEdge(canvas, s, visor);
  }

  /// Crimson Typhoon (schedule): an octagonal face with one round lens,
  /// ringed by twelve clock ticks. One tick travels around like a second hand.
  void _dial(Canvas canvas, Size s) {
    final w = s.width, h = s.height, cx = w / 2;
    _collar(canvas, s, top: 0.87, inset: 0.24, flare: 0.05);
    _armor(
      canvas,
      s,
      _poly(s, [
        0.34,
        0.02,
        0.66,
        0.02,
        0.86,
        0.17,
        0.89,
        0.50,
        0.77,
        0.74,
        0.61,
        0.88,
        0.39,
        0.88,
        0.23,
        0.74,
        0.11,
        0.50,
        0.14,
        0.17,
      ]),
      _shellColors,
    );
    // split crest: two raised plates with a lit notch between them
    final crest = _poly(s, [0.36, 0.03, 0.475, 0.03, 0.475, 0.13, 0.40, 0.17]);
    _armor(canvas, s, crest, _crownColors, begin: Alignment.topCenter, end: Alignment.bottomCenter);
    _armor(canvas, s, _mirror(s, crest), _crownColors, begin: Alignment.topCenter, end: Alignment.bottomCenter);
    _lamp(canvas, Offset(cx, h * 0.09), w * 0.009, 0.6 + 0.4 * math.sin(t * 3));
    // cheek plates
    for (final p in [
      _poly(s, [0.14, 0.50, 0.27, 0.62, 0.32, 0.78, 0.23, 0.74]),
    ]) {
      canvas.drawPath(p, Paint()..color = Colors.black.withValues(alpha: 0.22));
      canvas.drawPath(_mirror(s, p), Paint()..color = Colors.black.withValues(alpha: 0.22));
    }
    // mouth grille
    _armor(
      canvas,
      s,
      _poly(s, [0.37, 0.74, 0.63, 0.74, 0.58, 0.86, 0.42, 0.86]),
      _jawColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (var i = 0; i < 3; i++) {
      final y = h * (0.775 + i * 0.03);
      canvas.drawLine(
        Offset(cx - w * (0.09 - i * 0.012), y),
        Offset(cx + w * (0.09 - i * 0.012), y),
        Paint()
          ..strokeWidth = h * 0.012
          ..strokeCap = StrokeCap.round
          ..color = const Color(0xFF0A0E16),
      );
    }
    _scratches(canvas, s, [0.70, 0.12, 0.75, 0.19, 0.24, 0.60, 0.28, 0.66]);
    _pods(canvas, s, 0.40, 0.52, r: 0.045, sides: 0);

    // twelve clock ticks around the lens
    final c = Offset(cx, h * 0.45);
    final lensR = w * 0.185;
    final hand = (t * 1.0).floor() % 12; // one tick a second
    for (var i = 0; i < 12; i++) {
      final a = -math.pi / 2 + i * math.pi / 6;
      final d = Offset(math.cos(a), math.sin(a));
      final major = i % 3 == 0;
      final lit = i == hand && awake;
      canvas.drawLine(
        c + d * (lensR + w * 0.025),
        c + d * (lensR + w * (major ? 0.065 : 0.05)),
        Paint()
          ..strokeWidth = w * (major ? 0.014 : 0.009)
          ..strokeCap = StrokeCap.butt
          ..color = lit ? hot.withValues(alpha: (0.5 + 0.5 * power).clamp(0.0, 1.0)) : const Color(0xFF0D121D),
      );
    }
    final visor = Path()..addOval(Rect.fromCircle(center: c, radius: lensR));
    _glass(canvas, s, visor);
    _visorEdge(canvas, s, visor);
  }

  /// Coyote Tango (scout): a low, compact wedge with a thin slit visor and a
  /// short antenna mast on the crown whose tip blinks.
  void _scout(Canvas canvas, Size s) {
    final w = s.width, h = s.height, cx = w / 2;
    _collar(canvas, s, inset: 0.24, flare: 0.05);
    // antenna mast (behind the shell)
    canvas.drawLine(
      Offset(w * 0.61, h * 0.20),
      Offset(w * 0.655, h * 0.02),
      Paint()
        ..strokeWidth = w * 0.012
        ..strokeCap = StrokeCap.round
        ..color = const Color(0xFF8C9DC2),
    );
    final ping = (t * 0.8) % 1.0;
    _lamp(canvas, Offset(w * 0.655, h * 0.02), w * 0.011, ping < 0.15 ? 1.0 : 0.2);
    if (awake) {
      canvas.drawCircle(
        Offset(w * 0.655, h * 0.02),
        w * (0.02 + 0.10 * ping),
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = w * 0.004
          ..color = accent.withValues(alpha: (0.6 * (1 - ping) * power).clamp(0.0, 1.0)),
      );
    }
    _armor(
      canvas,
      s,
      _poly(s, [
        0.31,
        0.15,
        0.69,
        0.15,
        0.85,
        0.29,
        0.90,
        0.52,
        0.80,
        0.72,
        0.62,
        0.86,
        0.38,
        0.86,
        0.20,
        0.72,
        0.10,
        0.52,
        0.15,
        0.29,
      ]),
      _shellColors,
    );
    // antenna base block
    _armor(canvas, s, _poly(s, [0.57, 0.15, 0.66, 0.15, 0.67, 0.21, 0.56, 0.21]), _crownColors);
    // forehead chevrons
    for (var i = 0; i < 3; i++) {
      final y = h * (0.21 + i * 0.04);
      canvas.drawPath(
        Path()
          ..moveTo(cx - w * 0.10, y)
          ..lineTo(cx, y + h * 0.035)
          ..lineTo(cx + w * 0.10, y),
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = w * 0.008
          ..color = i == 0 ? accent.withValues(alpha: (0.25 + 0.6 * power).clamp(0.0, 1.0)) : const Color(0xFF0D121D),
      );
    }
    // jaw with side vents
    _armor(
      canvas,
      s,
      _poly(s, [0.31, 0.60, 0.69, 0.60, 0.60, 0.82, 0.40, 0.82]),
      _jawColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    for (final side in [-1.0, 1.0]) {
      for (var i = 0; i < 3; i++) {
        canvas.drawLine(
          Offset(cx + side * w * 0.05, h * (0.65 + i * 0.05)),
          Offset(cx + side * w * 0.13, h * (0.65 + i * 0.05)),
          Paint()
            ..strokeWidth = h * 0.014
            ..strokeCap = StrokeCap.round
            ..color = const Color(0xFF0A0E16),
        );
      }
    }
    _scratches(canvas, s, [0.72, 0.26, 0.77, 0.33, 0.22, 0.60, 0.26, 0.65]);
    _pods(canvas, s, 0.42, 0.53, r: 0.04, sides: 0);

    final visor = _poly(s, [0.15, 0.44, 0.85, 0.44, 0.81, 0.53, 0.19, 0.53]);
    _glass(canvas, s, visor);
    // visor hood
    _armor(
      canvas,
      s,
      _poly(s, [0.13, 0.36, 0.87, 0.36, 0.86, 0.43, 0.5, 0.46, 0.14, 0.43]),
      _browColors,
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
    );
    _visorEdge(canvas, s, visor);
  }

  // -------------------------------------------------------------- visor ----

  /// Everything inside the visor glass: the mode animation, boot scan line,
  /// kaiju strobe, bloom flash, scan lines and the glow bleeding outwards.
  /// Works for any visor shape; the effects are clipped to it.
  void _glass(Canvas canvas, Size size, Path visor) {
    final w = size.width;
    final power = glass;
    canvas.drawPath(
      visor,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = w * 0.03
        ..strokeJoin = StrokeJoin.miter
        ..color = const Color(0xFF111725),
    );
    final vRect = visor.getBounds();

    // dark glass
    canvas.drawPath(visor, Paint()..color = const Color(0xFF05070D));

    canvas.save();
    canvas.clipPath(visor);

    switch (mode) {
      case GipsyMode.sleeping:
        // Shutdown: the glow collapses to a bright line, then a dot, like an
        // old CRT switching off.
        if (rawPower > 0.01) {
          final p = Curves.easeIn.transform(rawPower);
          final r = Rect.fromCenter(
            center: vRect.center,
            width: vRect.width * (p > 0.35 ? 1.0 : 0.05 + p / 0.35 * 0.95),
            height: vRect.height * math.max(0.06, (p - 0.35).clamp(0.0, 1.0) / 0.65),
          );
          canvas.drawRRect(
            RRect.fromRectAndRadius(r, Radius.circular(r.height / 2)),
            Paint()
              ..color = Color.lerp(accent, Colors.white, 1 - p)!.withValues(alpha: 0.95)
              ..maskFilter = MaskFilter.blur(BlurStyle.normal, w * 0.01),
          );
          break;
        }
        // A barely-there line that breathes slowly, like a standby LED.
        final breathe = 0.10 + 0.08 * (0.5 + 0.5 * math.sin(t * 1.3));
        _glowBar(
          canvas,
          Rect.fromCenter(center: vRect.center, width: vRect.width * 0.5, height: vRect.height * 0.08),
          Color.lerp(GipsyColors.navyGlow, accent, 0.25)!.withValues(alpha: breathe),
        );
        break;

      case GipsyMode.idle:
        _fill(canvas, vRect, 0.80 * power);
        // slow shimmer sweeping across
        final x = vRect.left + ((t * 0.25) % 1.4 - 0.2) * vRect.width;
        canvas.drawRect(
          vRect,
          Paint()
            ..shader = LinearGradient(
              colors: [
                Colors.white.withValues(alpha: 0),
                Colors.white.withValues(alpha: 0.25 * power),
                Colors.white.withValues(alpha: 0),
              ],
            ).createShader(Rect.fromLTWH(x - 30, vRect.top, 60, vRect.height)),
        );
        break;

      case GipsyMode.listening:
        // dim glow + a live waveform that follows your voice
        _fill(canvas, vRect, power * (0.20 + 0.25 * level));
        final wave = Path();
        final amp = vRect.height * (0.06 + 0.40 * level);
        for (var i = 0; i <= 80; i++) {
          final f = i / 80;
          final env = math.sin(f * math.pi); // taper at the ends
          final y = vRect.center.dy + amp * env * (math.sin(f * 14 + t * 9) * 0.7 + math.sin(f * 31 - t * 13) * 0.3);
          final x = vRect.left + vRect.width * f;
          i == 0 ? wave.moveTo(x, y) : wave.lineTo(x, y);
        }
        canvas.drawPath(
          wave,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = w * 0.02
            ..color = accent.withValues(alpha: 0.6 * power)
            ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 4),
        );
        canvas.drawPath(
          wave,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = w * 0.008
            ..color = hot.withValues(alpha: power),
        );
        break;

      case GipsyMode.thinking:
        _fill(canvas, vRect, 0.25 * power);
        // scanner light that sweeps side to side with a trail
        final p = 0.5 + 0.5 * math.sin(t * 3.2);
        final rr = math.min(vRect.height, w * 0.16);
        for (var i = 0; i < 8; i++) {
          final lag = 0.5 + 0.5 * math.sin(t * 3.2 - i * 0.12);
          final x = vRect.left + vRect.width * (0.08 + 0.84 * lag);
          canvas.drawCircle(
            Offset(x, vRect.center.dy),
            rr * (0.42 - i * 0.03),
            Paint()
              ..color = hot.withValues(alpha: (0.9 - i * 0.11) * power)
              ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 6),
          );
        }
        final x = vRect.left + vRect.width * (0.08 + 0.84 * p);
        canvas.drawCircle(
          Offset(x, vRect.center.dy),
          rr * 0.22,
          Paint()..color = Colors.white.withValues(alpha: 0.9 * power),
        );
        break;

      case GipsyMode.speaking:
        _fill(canvas, vRect, 0.30 * power);
        // equaliser bars, tallest in the middle, driven by the voice
        const bars = 11;
        final bw = vRect.width / (bars * 1.5);
        final maxH = math.min(vRect.height, w * 0.2);
        for (var i = 0; i < bars; i++) {
          final centre = 1 - ((i - (bars - 1) / 2).abs() / (bars / 2));
          final wobble = 0.55 + 0.45 * math.sin(t * 17 + i * 1.7);
          final amp = (0.18 + 0.82 * math.sqrt(level) * (0.45 + 0.55 * centre) * wobble).clamp(0.12, 1.0);
          final bh = maxH * 0.92 * amp;
          final x = vRect.left + vRect.width * 0.1 + i * (vRect.width * 0.8 / (bars - 1));
          canvas.drawRRect(
            RRect.fromRectAndRadius(
              Rect.fromCenter(center: Offset(x, vRect.center.dy), width: bw, height: bh),
              Radius.circular(bw / 2),
            ),
            Paint()..color = Color.lerp(accent, Colors.white, amp * 0.6)!.withValues(alpha: power),
          );
        }
        break;
    }

    // boot: a bright scan line sweeps down the glass
    if (booting && rawPower > 0.3 && rawPower < 0.95) {
      final y = vRect.top + vRect.height * ((rawPower - 0.3) / 0.65);
      canvas.drawRect(
        Rect.fromLTWH(vRect.left, y - vRect.height * 0.08, vRect.width, vRect.height * 0.16),
        Paint()
          ..color = Colors.white.withValues(alpha: 0.85)
          ..maskFilter = MaskFilter.blur(BlurStyle.normal, w * 0.008),
      );
    }
    // drift: static noise in the glass while the visor flickers
    if (drifting && drift < _swapEnd) {
      final noise = Paint()..color = to.hot.withValues(alpha: 0.35);
      for (var i = 0; i < 6; i++) {
        final y = vRect.top + vRect.height * _hash((t * 40).floor() * 13 + i);
        canvas.drawRect(Rect.fromLTWH(vRect.left, y, vRect.width, vRect.height * 0.05), noise);
      }
    }
    // kaiju alert: the glass strobes red-amber
    if (alert && awake) {
      final strobe = (math.sin(t * 9) > 0) ? 0.55 : 0.15;
      canvas.drawRect(vRect, Paint()..color = const Color(0xFFFF3B1F).withValues(alpha: strobe));
    }
    // bloom flash on a mode change, and when the new helmet locks in
    final bloom = math.max(flash, _bloom);
    if (bloom > 0.01 && awake) {
      canvas.drawRect(
        vRect,
        Paint()..color = Color.lerp(Colors.white, hot, _bloom > flash ? 0.4 : 0)!.withValues(alpha: 0.5 * bloom),
      );
    }

    // scan lines on the glass
    final scan = Paint()..color = Colors.black.withValues(alpha: 0.18);
    for (var y = vRect.top; y < vRect.bottom; y += 3) {
      canvas.drawLine(Offset(vRect.left, y), Offset(vRect.right, y), scan);
    }
    canvas.restore();

    // outer glow bleeding onto the helmet when lit
    if (mode != GipsyMode.sleeping) {
      final glow = switch (mode) {
        GipsyMode.listening => 0.25 + 0.5 * level,
        GipsyMode.speaking => 0.25 + 0.45 * level,
        GipsyMode.thinking => 0.25,
        _ => 0.4,
      };
      canvas.drawPath(
        visor,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = w * 0.02
          ..color = (alert ? const Color(0xFFFF5A1F) : accent).withValues(
            alpha: ((glow + 0.5 * bloom) * power).clamp(0.0, 1.0),
          )
          ..maskFilter = MaskFilter.blur(BlurStyle.normal, w * (0.04 + 0.03 * bloom)),
      );
    }
  }

  void _visorEdge(Canvas canvas, Size s, Path visor) {
    canvas.drawPath(
      visor,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = s.width * 0.01
        ..color = GipsyColors.armorEdge,
    );
  }

  // ----------------------------------------------------------- backdrop ----

  /// Behind the head: a soft glow, slowly turning holographic rings and
  /// drifting embers, all in the agent's colour. Rings spin faster while
  /// thinking or drifting; everything turns red-amber in a kaiju alert.
  void _paintBackdrop(Canvas canvas, Size size) {
    final w = size.width, h = size.height;
    final c = Offset(w / 2, h * 0.48);
    final tint = alert ? const Color(0xFFFF4A1F) : (awake ? accent : Color.lerp(GipsyColors.navyGlow, accent, 0.3)!);
    final surge = drifting ? math.sin(drift * math.pi) : 0.0;
    final energy = (awake ? (0.35 + 0.65 * power) : 0.25) + 0.6 * surge;

    // halo
    final pulse = 0.5 + 0.5 * math.sin(t * (alert ? 9 : 1.4));
    canvas.drawCircle(
      c,
      w * 0.62,
      Paint()
        ..shader = RadialGradient(
          colors: [
            tint.withValues(alpha: ((0.10 + 0.10 * pulse + 0.25 * level * (awake ? 1 : 0)) * energy).clamp(0.0, 1.0)),
            tint.withValues(alpha: 0),
          ],
        ).createShader(Rect.fromCircle(center: c, radius: w * 0.62)),
    );

    // holographic rings: dashed arcs turning in opposite directions
    final spin = (mode == GipsyMode.thinking ? 2.4 : (alert ? 3.0 : 0.25)) + 4.0 * surge;
    for (var ring = 0; ring < 3; ring++) {
      final r = w * (0.50 + ring * 0.07);
      final dir = ring.isEven ? 1 : -1;
      final segs = 10 + ring * 6;
      final paint = Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = w * (0.006 - ring * 0.0012)
        ..color = tint.withValues(alpha: ((0.22 - ring * 0.05) * energy).clamp(0.0, 1.0));
      for (var i = 0; i < segs; i++) {
        if ((i + ring) % 3 == 0) continue;
        final a0 = dir * t * spin * (0.5 + ring * 0.25) + i * 2 * math.pi / segs;
        canvas.drawArc(Rect.fromCircle(center: c, radius: r), a0, 2 * math.pi / segs * 0.6, false, paint);
      }
    }
    // tick marks on the inner ring, like a targeting reticle
    final tick = Paint()
      ..strokeWidth = w * 0.004
      ..color = tint.withValues(alpha: (0.35 * energy).clamp(0.0, 1.0));
    for (var i = 0; i < 4; i++) {
      final a = i * math.pi / 2 + t * spin * 0.3;
      final d = Offset(math.cos(a), math.sin(a));
      canvas.drawLine(c + d * (w * 0.44), c + d * (w * 0.48), tick);
    }

    // drifting embers rising past the head
    final ember = Paint();
    for (var i = 0; i < 26; i++) {
      final seed = _hash(i * 7 + 3);
      final speed = (0.04 + 0.06 * _hash(i * 13 + 1)) * (alert ? 3 : 1) * (1 + 2 * surge);
      final life = (t * speed + seed) % 1.0;
      final x = w * (0.05 + 0.9 * _hash(i * 31 + 5)) + math.sin(t * 0.7 + i) * w * 0.02;
      final y = h * (1.05 - life * 1.15);
      final a = math.sin(life * math.pi) * (0.25 + 0.5 * _hash(i * 17)) * energy;
      ember.color = tint.withValues(alpha: a.clamp(0.0, 1.0));
      canvas.drawCircle(Offset(x, y), w * (0.003 + 0.004 * _hash(i * 5)), ember);
    }
  }

  /// The five-node Nexus mark in the top-left corner of the HUD: a core
  /// (the router) linked to one node per agent. The active agent's node is
  /// lit. During a drift the mark grows, a pulse runs from the core out to
  /// the new agent's node, and that node flares.
  void _paintNexus(Canvas canvas, Size size) {
    final w = size.width, h = size.height;
    final surge = drifting ? math.sin(drift * math.pi) : 0.0;
    final r = w * (0.055 + 0.03 * surge);
    final c = Offset(w * 0.115, h * 0.135);
    final dim = awake ? 0.55 : 0.3;
    Offset node(int i) {
      final a = -math.pi / 2 + i * 2 * math.pi / 5;
      return c + Offset(math.cos(a), math.sin(a)) * r;
    }

    final link = Paint()
      ..strokeWidth = w * 0.004
      ..color = GipsyColors.steel.withValues(alpha: 0.35 * dim + 0.3 * surge);
    for (var i = 0; i < 5; i++) {
      canvas.drawLine(c, node(i), link);
      canvas.drawLine(
        node(i),
        node((i + 1) % 5),
        link..color = GipsyColors.steel.withValues(alpha: 0.18 * dim + 0.2 * surge),
      );
    }
    // pulse from the core to the new agent's node
    if (drifting && drift < 0.40) {
      final p = Curves.easeOut.transform((drift / 0.35).clamp(0.0, 1.0));
      final tip = Offset.lerp(c, node(to.node), p)!;
      canvas.drawLine(
        c,
        tip,
        Paint()
          ..strokeWidth = w * 0.008
          ..strokeCap = StrokeCap.round
          ..color = to.accent.withValues(alpha: 0.9)
          ..maskFilter = MaskFilter.blur(BlurStyle.normal, w * 0.004),
      );
      canvas.drawCircle(tip, w * 0.01, Paint()..color = Colors.white);
    }
    // nodes: the active one lit in its own colour
    final lit = drifting && drift < 0.33 ? from : to;
    for (final a in AgentLook.all) {
      final p = node(a.node);
      final on = a.key == lit.key;
      final arrived = drifting && on && a.key == to.key ? (1 - drift).clamp(0.0, 1.0) : 0.0;
      if (on) {
        canvas.drawCircle(
          p,
          w * (0.022 + 0.03 * arrived),
          Paint()
            ..color = a.accent.withValues(alpha: (0.35 * dim + 0.6 * arrived).clamp(0.0, 1.0))
            ..maskFilter = MaskFilter.blur(BlurStyle.normal, w * 0.012),
        );
      }
      canvas.drawCircle(p, w * 0.012, Paint()..color = const Color(0xFF0D121D));
      canvas.drawCircle(
        p,
        w * 0.012,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = w * 0.004
          ..color = (on ? a.accent : GipsyColors.steel).withValues(alpha: on ? 0.95 : 0.4 * dim),
      );
      if (on) canvas.drawCircle(p, w * 0.006, Paint()..color = a.hot.withValues(alpha: 0.6 + 0.4 * dim));
    }
    // the core: Gipsy, the router, always orange
    canvas.drawCircle(c, w * 0.014, Paint()..color = GipsyColors.amber.withValues(alpha: 0.5 + 0.5 * dim));
    canvas.drawCircle(c, w * 0.007, Paint()..color = GipsyColors.amberHot);
  }

  /// Corner brackets that snap in during boot, like a targeting HUD.
  void _paintHud(Canvas canvas, Size size) {
    if (!awake && rawPower < 0.01) return;
    final w = size.width, h = size.height;
    final settle = Curves.easeOutBack.transform(rawPower.clamp(0.0, 1.0));
    final inset = w * (0.02 + 0.10 * (1 - settle));
    final len = w * 0.08;
    final surge = drifting ? math.sin(drift * math.pi) : 0.0;
    final col = (alert ? const Color(0xFFFF4A1F) : accent).withValues(
      alpha: (((booting ? 0.9 : 0.35) + 0.5 * surge) * rawPower.clamp(0.0, 1.0)).clamp(0.0, 1.0),
    );
    final p = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = w * 0.006
      ..color = col;
    final r = Rect.fromLTRB(inset, inset * 0.6, w - inset, h - inset * 0.6);
    for (final corner in [r.topLeft, r.topRight, r.bottomLeft, r.bottomRight]) {
      final sx = corner.dx < w / 2 ? 1.0 : -1.0;
      final sy = corner.dy < h / 2 ? 1.0 : -1.0;
      canvas.drawPath(
        Path()
          ..moveTo(corner.dx, corner.dy + sy * len)
          ..lineTo(corner.dx, corner.dy)
          ..lineTo(corner.dx + sx * len, corner.dy),
        p,
      );
    }
  }

  void _fill(Canvas canvas, Rect r, double a) {
    canvas.drawRect(
      r,
      Paint()
        ..shader = RadialGradient(
          colors: [
            hot.withValues(alpha: a.clamp(0, 1)),
            accent.withValues(alpha: (a * 0.75).clamp(0, 1)),
            deep.withValues(alpha: (a * 0.55).clamp(0, 1)),
          ],
          radius: 1.2,
        ).createShader(r),
    );
  }

  void _glowBar(Canvas canvas, Rect r, Color c) {
    canvas.drawRRect(
      RRect.fromRectAndRadius(r, Radius.circular(r.height)),
      Paint()
        ..color = c
        ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 3),
    );
  }

  @override
  bool shouldRepaint(covariant HelmetPainter old) => true;
}

/// The Reactor Core logo, spinning, used as the "AI is working" indicator.
class ReactorSpinner extends StatefulWidget {
  const ReactorSpinner({super.key, this.size = 28, this.active = true});
  final double size;
  final bool active;
  @override
  State<ReactorSpinner> createState() => _ReactorSpinnerState();
}

class _ReactorSpinnerState extends State<ReactorSpinner> with SingleTickerProviderStateMixin {
  late final AnimationController _c = AnimationController(vsync: this, duration: const Duration(seconds: 2))..repeat();
  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final img = ClipOval(
      child: Image.asset('assets/brand/reactor_core.png', width: widget.size, height: widget.size, fit: BoxFit.cover),
    );
    if (!widget.active) return Opacity(opacity: 0.35, child: img);
    return AnimatedBuilder(
      animation: _c,
      builder: (_, child) => Transform.rotate(
        angle: _c.value * 2 * math.pi,
        child: Container(
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            boxShadow: [
              BoxShadow(
                color: GipsyColors.amber.withValues(alpha: 0.35 + 0.3 * math.sin(_c.value * 2 * math.pi).abs()),
                blurRadius: widget.size * 0.6,
              ),
            ],
          ),
          child: child,
        ),
      ),
      child: img,
    );
  }
}

/// A still, small picture of an agent's helmet, for menus and lists.
///
/// It uses the same [HelmetPainter] as the big animated visor, just frozen
/// (no clock, fully powered, idle). So the menu always matches the head on
/// screen, stays sharp at any size, and needs no extra image files.
class HelmetIcon extends StatelessWidget {
  const HelmetIcon({super.key, required this.agent, this.size = 32, this.dim = false});
  final String agent;
  final double size;

  /// Draw it asleep (dark visor), e.g. for an agent that is switched off.
  final bool dim;

  @override
  Widget build(BuildContext context) {
    final look = AgentLook.of(agent);
    return SizedBox(
      width: size,
      height: size,
      child: FittedBox(
        child: CustomPaint(
          size: const Size(120, 120 * 0.86),
          painter: HelmetPainter(
            mode: dim ? GipsyMode.sleeping : GipsyMode.idle,
            t: 1.2,
            power: dim ? 0 : 1,
            booting: false,
            flash: 0,
            alert: false,
            level: 0,
            from: look,
            to: look,
          ),
        ),
      ),
    );
  }
}
