import 'dart:math' as math;

import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'package:zulip/agora/theme.dart';

double _lum(Color c) {
  double ch(double v) => v <= 0.03928 ? v / 12.92 : math.pow((v + 0.055) / 1.055, 2.4).toDouble();
  return 0.2126 * ch(c.r) + 0.7152 * ch(c.g) + 0.0722 * ch(c.b);
}

double contrast(Color a, Color b) {
  final la = _lum(a), lb = _lum(b);
  return (math.max(la, lb) + 0.05) / (math.min(la, lb) + 0.05);
}

void main() {
  for (final b in Brightness.values) {
    final p = AgoraPalette.of(b);
    group('Agora Dusk ${b.name}', () {
      test('colour scheme and font', () {
        final t = AgoraBrand.theme(b);
        expect(t.brightness, b);
        expect(t.colorScheme.primary, p.primary);
        expect(t.colorScheme.onPrimary, p.onPrimary);
        expect(t.colorScheme.secondary, p.pink);
        expect(t.colorScheme.tertiary, p.orange);
        expect(t.colorScheme.error, p.danger);
        expect(t.colorScheme.onSurface, p.text);
        expect(t.colorScheme.onSurfaceVariant, p.muted);
        expect(t.colorScheme.outline, p.borderStrong);
        expect(t.colorScheme.outlineVariant, p.border);
        expect(t.scaffoldBackgroundColor, p.bg);
        expect(t.textTheme.bodyMedium?.fontFamily, 'JetBrains Mono');
        expect(t.extension<AgoraColors>()?.green, p.green);
      });

      test('text contrast >= 4.5:1 on bg, surface, surface2', () {
        for (final bg in [p.bg, p.surface, p.surface2]) {
          for (final fg in [p.text, p.muted, p.primary, p.danger]) {
            expect(contrast(fg, bg), greaterThanOrEqualTo(4.5), reason: '$fg on $bg');
          }
        }
        expect(contrast(p.onPrimary, p.primary), greaterThanOrEqualTo(4.5));
        expect(contrast(p.borderStrong, p.bg), greaterThanOrEqualTo(3.0));
      });
    });
  }

  testWidgets('themed widgets build', (tester) async {
    await tester.pumpWidget(MaterialApp(
      theme: AgoraBrand.theme(Brightness.light),
      darkTheme: AgoraBrand.theme(Brightness.dark),
      themeMode: ThemeMode.dark,
      home: Scaffold(
        appBar: AppBar(title: const Text('Agora')),
        body: Column(children: [
          FilledButton(onPressed: () {}, child: const Text('Go')),
          const Card(child: Text('card')),
          const TextField(decoration: InputDecoration(labelText: 'x')),
        ]))));
    final ctx = tester.element(find.text('card'));
    expect(Theme.of(ctx).brightness, Brightness.dark);
    expect(Theme.of(ctx).extension<AgoraColors>()!.pink, AgoraPalette.dark.pink);
  });
}
