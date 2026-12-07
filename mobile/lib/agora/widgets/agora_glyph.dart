import 'package:material_ui/material_ui.dart';

import '../glyphs.dart';

/// An Agora typographic icon: one kanji from the shared glyph map
/// (infra/branding/glyphs.json -> lib/agora/glyphs.dart), set like text in the
/// surrounding icon colour, with no box or fill. Drop-in for an [Icon]: it reads
/// [IconTheme] for size and colour, so NavigationBar's selected/unselected
/// colours and ListTile's leading colour apply.
///
/// Decorative by default (the destination or tile already names it). Pass
/// [semanticLabel] when the glyph stands for something on its own.
///
/// Font: no CJK font is bundled. Android (Noto Sans CJK) and iOS (Hiragino /
/// PingFang) system fallback cover these common joyo kanji; [locale] ja makes
/// the engine pick Japanese glyph forms.
class AgoraGlyph extends StatelessWidget {
  const AgoraGlyph(this.name, {super.key, this.size, this.color, this.semanticLabel});

  /// A glyph for a web route such as '/discover' (see agoraRouteGlyphs).
  factory AgoraGlyph.route(String route, {Key? key, double? size, Color? color, String? semanticLabel}) =>
    AgoraGlyph(agoraRouteGlyphs[route] ?? 'tool', key: key, size: size, color: color, semanticLabel: semanticLabel);

  /// Name in [agoraGlyphs], e.g. 'seek' (探).
  final String name;
  final double? size;
  final Color? color;
  final String? semanticLabel;

  static const locale = Locale('ja');

  @override
  Widget build(BuildContext context) {
    final g = agoraGlyphs[name];
    assert(g != null, 'unknown Agora glyph: $name');
    final icon = IconTheme.of(context);
    final box = size ?? icon.size ?? 24;
    final text = Text(g?.kanji ?? '',
      locale: locale,
      textScaler: TextScaler.noScaling, // sized like an icon; labels next to it still scale
      textAlign: TextAlign.center,
      style: TextStyle(
        inherit: false,
        fontSize: box * 0.86,
        height: 1,
        fontWeight: FontWeight.w700,
        color: color ?? icon.color ?? DefaultTextStyle.of(context).style.color,
        fontFamilyFallback: const ['Noto Sans CJK JP', 'Noto Sans JP', 'Hiragino Sans', 'Yu Gothic'],
      ));
    final child = SizedBox.square(dimension: box, child: Center(child: text));
    final label = semanticLabel;
    return label == null
      ? ExcludeSemantics(child: child)
      : Semantics(label: label, child: ExcludeSemantics(child: child));
  }
}
