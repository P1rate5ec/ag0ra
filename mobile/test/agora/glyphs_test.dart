import 'dart:convert';
import 'dart:io';

import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/glyphs.dart';
import 'package:zulip/agora/widgets/agora_glyph.dart';

void main() {
  test('glyphs.dart matches infra/branding/glyphs.json (run infra/branding/scripts/gen-glyphs.mjs)', () {
    final src = jsonDecode(File('../infra/branding/glyphs.json').readAsStringSync()) as Map<String, dynamic>;
    final glyphs = (src['glyphs'] as Map<String, dynamic>).map((k, v) =>
      MapEntry(k, '${(v as Map)['kanji']}|${v['en']}'));
    check(agoraGlyphs.map((k, v) => MapEntry(k, '${v.kanji}|${v.en}'))).deepEquals(glyphs);
    check(agoraRouteGlyphs).deepEquals(Map<String, String>.from(src['routes'] as Map));
    check(agoraGroupGlyphs).deepEquals(Map<String, String>.from(src['groups'] as Map));
    check(agoraStatusGlyphs).deepEquals(Map<String, String>.from(src['status'] as Map));
  });

  testWidgets('AgoraGlyph draws the kanji in the icon colour, decorative by default', (tester) async {
    await tester.pumpWidget(const Directionality(textDirection: TextDirection.ltr,
      child: IconTheme(data: IconThemeData(color: Color(0xFF123456), size: 30),
        child: Center(child: AgoraGlyph('seek')))));
    final text = tester.widget<Text>(find.text('探'));
    check(text.style!.color).equals(const Color(0xFF123456));
    check(text.locale).equals(const Locale('ja'));
    check(tester.getSize(find.byType(AgoraGlyph))).equals(const Size(30, 30));
    expect(find.bySemanticsLabel('探'), findsNothing);
  });

  testWidgets('AgoraGlyph with a label is announced by that label', (tester) async {
    await tester.pumpWidget(Directionality(textDirection: TextDirection.ltr,
      child: Center(child: AgoraGlyph.route('/settings', semanticLabel: 'Settings'))));
    expect(find.text('設'), findsOneWidget);
    expect(find.bySemanticsLabel('Settings'), findsOneWidget);
  });
}
