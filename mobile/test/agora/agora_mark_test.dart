import 'package:checks/checks.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:zulip/agora/widgets/agora_mark.dart';

void main() {
  testWidgets('AgoraMark has the 80:92 aspect ratio and a semantic label', (tester) async {
    await tester.pumpWidget(const Directionality(
      textDirection: TextDirection.ltr,
      child: Center(child: AgoraMark(size: 92))));
    final box = tester.getSize(find.byType(AgoraMark));
    check(box.height).equals(92);
    check(box.width).equals(80);
    expect(find.bySemanticsLabel('Agora'), findsOneWidget);
  });

  testWidgets('AgoraMark mono paints with one colour', (tester) async {
    await tester.pumpWidget(const Directionality(
      textDirection: TextDirection.ltr,
      child: Center(child: AgoraMark(mono: true, monoColor: Color(0xFF123456)))));
    final painter = tester.widget<CustomPaint>(find.descendant(
      of: find.byType(AgoraMark), matching: find.byType(CustomPaint))).painter
        as AgoraMarkPainter;
    check(painter.stroke).equals(const Color(0xFF123456));
    check(painter.dots).equals(const Color(0xFF123456));
  });
}
