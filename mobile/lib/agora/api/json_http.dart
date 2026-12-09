import 'dart:convert';

import 'package:http/http.dart' as http;

import '../auth/token_provider.dart';

/// Error from an Agora or Mastodon HTTP call.
class AgoraApiException implements Exception {
  AgoraApiException(this.statusCode, this.message, [this.detail]);

  final int statusCode;
  final String message;

  /// The server's `detail` when it is structured (a JSON object), e.g.
  /// `{"code": "reauth_required", ...}`; null otherwise.
  final Json? detail;

  /// `detail.code` when the server sent one.
  String? get code => detail?['code'] is String ? detail!['code'] as String : null;

  bool get isUnauthorized => statusCode == 401;

  @override
  String toString() => 'AgoraApiException($statusCode): $message';
}

typedef Json = Map<String, Object?>;

/// Small JSON-over-HTTP helper with bearer auth and one retry after 401.
class JsonHttp {
  JsonHttp({required this.baseUrl, required this.tokens, http.Client? client})
    : _client = client ?? http.Client();

  final Uri baseUrl;
  final TokenProvider tokens;
  final http.Client _client;

  Uri url(String path, [Map<String, Object?>? query]) {
    final base = baseUrl.toString().replaceAll(RegExp(r'/+$'), '');
    final q = <String, String>{
      for (final e in (query ?? const <String, Object?>{}).entries)
        if (e.value != null) e.key: '${e.value}',
    };
    final u = Uri.parse('$base$path');
    return q.isEmpty ? u : u.replace(queryParameters: q);
  }

  Future<Object?> get(String path, {Map<String, Object?>? query}) =>
    send('GET', path, query: query);

  Future<Object?> post(String path, {Object? body, Map<String, Object?>? query}) =>
    send('POST', path, body: body, query: query);

  Future<Object?> put(String path, {Object? body}) => send('PUT', path, body: body);

  Future<Object?> patch(String path, {Object? body}) => send('PATCH', path, body: body);

  Future<Object?> delete(String path, {Map<String, Object?>? query}) =>
    send('DELETE', path, query: query);

  Future<Object?> send(String method, String path,
      {Object? body, Map<String, Object?>? query}) async {
    var resp = await _once(method, path, body, query);
    if (resp.statusCode == 401 && await tokens.refresh()) {
      resp = await _once(method, path, body, query);
    }
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw AgoraApiException(resp.statusCode, _errorMessage(resp), _errorDetail(resp));
    }
    if (resp.body.isEmpty) return null;
    return jsonDecode(utf8.decode(resp.bodyBytes));
  }

  Future<http.Response> _once(
      String method, String path, Object? body, Map<String, Object?>? query) async {
    final req = http.Request(method, url(path, query));
    req.headers['Accept'] = 'application/json';
    final token = await tokens.accessToken();
    if (token != null) req.headers['Authorization'] = 'Bearer $token';
    if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body);
    }
    return http.Response.fromStream(await _client.send(req));
  }

  static Json? _errorDetail(http.Response resp) {
    try {
      final decoded = jsonDecode(resp.body);
      final d = decoded is Map ? decoded['detail'] : null;
      return d is Map ? d.cast<String, Object?>() : null;
    } on FormatException {
      return null;
    }
  }

  static String _errorMessage(http.Response resp) {
    try {
      final decoded = jsonDecode(resp.body);
      if (decoded is Map) {
        final d = decoded['detail'] ?? decoded['error'] ?? decoded['message'];
        if (d is Map && d['message'] is String) return d['message'] as String;
        if (d != null) return '$d';
      }
    } on FormatException {
      // fall through
    }
    return 'HTTP ${resp.statusCode}';
  }
}

// Tolerant readers for JSON fields (servers are still being written).
String str(Object? v, [String fallback = '']) => v == null ? fallback : '$v';

String? strOrNull(Object? v) => v == null ? null : '$v';

bool boolean(Object? v) => v == true;

int integer(Object? v) => v is num ? v.toInt() : int.tryParse('${v ?? ''}') ?? 0;

double number(Object? v) => v is num ? v.toDouble() : double.tryParse('${v ?? ''}') ?? 0;

List<String> strList(Object? v) =>
  v is List ? [for (final x in v) if (x != null) '$x'] : const [];

Json obj(Object? v) => v is Map ? v.cast<String, Object?>() : <String, Object?>{};

List<Json> objList(Object? v) => v is List ? [for (final x in v) obj(x)] : const [];

DateTime? date(Object? v) => v == null ? null : DateTime.tryParse('$v');
