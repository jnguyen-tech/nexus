import 'package:flutter/material.dart';

import 'theme.dart';

/// Which helmet a Nexus agent wears. Every one is an original design in the
/// same family (dark steel plates, sharp facets, no side fins); only the
/// silhouette, the visor shape and the accent colour change.
enum HelmetStyle {
  /// Gipsy Danger: the original angular battle helmet with a heavy brow.
  vanguard,

  /// Striker Eureka (markets): a tall arrowhead with a rising chevron visor
  /// and three "chart bars" on the forehead.
  arrowhead,

  /// Cherno Alpha (memory + school): a broad, squared vault with a visor
  /// split into memory cells and data lights on the crown.
  vault,

  /// Crimson Typhoon (schedule): an octagonal face with a round lens ringed
  /// by twelve clock ticks.
  dial,

  /// Coyote Tango (scout): a low, compact wedge with a thin slit visor and a
  /// short antenna mast on the crown.
  scout,
}

/// Everything that makes an agent look like itself on screen: its helmet,
/// its accent colour (visor glow, halo, rings, badge, reply border) and its
/// place on the five-node Nexus logo.
class AgentLook {
  const AgentLook({
    required this.key,
    required this.name,
    required this.role,
    required this.style,
    required this.accent,
    required this.hot,
    required this.deep,
    required this.icon,
    required this.node,
  });

  final String key;
  final String name;

  /// What the agent is for, in a few words (shown in the agent menu).
  final String role;
  final HelmetStyle style;

  /// Main glow colour, a brighter "hot" centre and a darker edge.
  final Color accent;
  final Color hot;
  final Color deep;
  final IconData icon;

  /// Which node of the Nexus logo lights up: 0 = top, then clockwise.
  final int node;

  static const gipsy = AgentLook(
    key: 'gipsy',
    name: 'Gipsy Danger',
    role: 'Everyday chat and voice',
    style: HelmetStyle.vanguard,
    accent: GipsyColors.amber,
    hot: GipsyColors.amberHot,
    deep: GipsyColors.amberDeep,
    icon: Icons.hub,
    node: 0,
  );

  // The four specialists keep the badge colours they had in PR #11.
  static const striker = AgentLook(
    key: 'striker',
    name: 'Striker Eureka',
    role: 'Markets and stocks',
    style: HelmetStyle.arrowhead,
    accent: Color(0xFF6FCF97), // markets: green
    hot: Color(0xFFC4F5D8),
    deep: Color(0xFF2E9A5C),
    icon: Icons.show_chart,
    node: 1,
  );
  static const cherno = AgentLook(
    key: 'cherno',
    name: 'Cherno Alpha',
    role: 'Memory and school',
    style: HelmetStyle.vault,
    accent: Color(0xFFB59CFF), // memory + school: violet
    hot: Color(0xFFE6DCFF),
    deep: Color(0xFF7356D6),
    icon: Icons.menu_book,
    node: 2,
  );
  static const crimson = AgentLook(
    key: 'crimson',
    name: 'Crimson Typhoon',
    role: 'Schedule and reminders',
    style: HelmetStyle.dial,
    accent: Color(0xFFFF7A6B), // schedule: coral
    hot: Color(0xFFFFCFC6),
    deep: Color(0xFFD2412F),
    icon: Icons.event_note,
    node: 3,
  );
  static const coyote = AgentLook(
    key: 'coyote',
    name: 'Coyote Tango',
    role: 'Always-on scout',
    style: HelmetStyle.scout,
    accent: Color(0xFF7FB8E6), // scout: sky blue
    hot: Color(0xFFD3EAFB),
    deep: Color(0xFF3F7FB5),
    icon: Icons.radar,
    node: 4,
  );

  static const all = [gipsy, striker, cherno, crimson, coyote];

  /// The look for an agent key from the hub ("striker"), or Gipsy's.
  static AgentLook of(String? key) {
    for (final a in all) {
      if (a.key == key) return a;
    }
    return gipsy;
  }
}
