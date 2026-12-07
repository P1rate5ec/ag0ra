import 'package:material_ui/material_ui.dart';

/// The Agora mark: the Eridian glyph for "stars". Vector master:
/// infra/branding/logo/agora-mark-dusk.svg (viewBox 80 x 92). Painted, so no
/// SVG dependency is needed. [mono] draws everything in [monoColor].
class AgoraMark extends StatelessWidget {
  const AgoraMark({
    super.key,
    this.size = 48,
    this.mono = false,
    this.monoColor,
    this.semanticLabel = 'Agora',
  });

  /// Height in logical pixels; width is 80/92 of it.
  final double size;
  final bool mono;
  final Color? monoColor;
  final String semanticLabel;

  static const Color lavender = Color(0xFFBB9AF7);
  static const Color pink = Color(0xFFF479B8);

  @override
  Widget build(BuildContext context) {
    final color = monoColor ?? IconTheme.of(context).color ?? const Color(0xFFBB9AF7);
    return Semantics(
      label: semanticLabel,
      image: true,
      child: ExcludeSemantics(
        child: CustomPaint(
          size: Size(size * 80 / 92, size),
          painter: AgoraMarkPainter(
            stroke: mono ? color : lavender,
            dots: mono ? color : pink),
        ),
      ),
    );
  }
}

class AgoraMarkPainter extends CustomPainter {
  const AgoraMarkPainter({required this.stroke, required this.dots});

  final Color stroke, dots;

  @override
  void paint(Canvas canvas, Size size) {
    canvas.scale(size.width / 80, size.height / 92);
    final line = Paint()
      ..color = stroke
      ..style = PaintingStyle.stroke
      ..strokeWidth = 8
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    canvas.drawPath(Path()
      ..moveTo(24.5, 28)..lineTo(45.5, 85)..lineTo(53, 6), line);
    canvas.drawPath(Path()..moveTo(6, 51.5)..lineTo(32, 53), line);
    final dot = Paint()..color = dots;
    canvas.drawCircle(const Offset(69, 34.5), 5.2, dot);
    canvas.drawCircle(const Offset(67, 54.5), 5.2, dot);
  }

  @override
  bool shouldRepaint(AgoraMarkPainter old) => old.stroke != stroke || old.dots != dots;
}
