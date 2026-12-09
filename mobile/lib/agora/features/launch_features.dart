import 'package:flutter/foundation.dart';

import '../api/json_http.dart';

/// Modules that are on at launch (the founder, 2026-12-07: profile -> discovery/matching -> connect
/// request -> connection -> group + feed + chat). Mirrors the server's core list
/// (services/agora/core/release.py CORE_FALLBACK).
const coreFeatures = <String>{
  'account', 'bridge', 'chat', 'chatfilter', 'feed', 'governance', 'groups', 'integrations', 'matching', 'meet',
  'moderation', 'notifications', 'profile', 'requests', 'search', 'security', 'staffaudit',
  'reconcile', 'support', 'tripwire',
};

/// Non-core modules the phone has screens for (names = server module names, as in
/// web/src/lib/features.ts). Each is shown only when the server says it is enabled.
abstract final class Feature {
  static const overMyShoulder = 'overmyshoulder';
  static const secondOpinion = 'secondopinion';
  static const missingPiece = 'missingpiece';
  static const coldRead = 'coldread';
  static const frontDesk = 'frontdesk';
  static const vault = 'vault';
  static const assists = 'assists';
  static const agents = 'agents';
  static const bots = 'bots';
  static const workspaces = 'workspaces';
  static const payments = 'payments';
  static const escrow = 'escrow';

  /// Tiles in the Tools screen; the Tools button is hidden when none is enabled.
  static const tools = {overMyShoulder, secondOpinion, missingPiece, coldRead, frontDesk, vault,
    workspaces, payments, escrow};
}

/// Release-state label for a module's channel (Kimi V1 plan Phase 2 item 10): none for core and ga.
String? releaseLabel(String? channel) => switch (channel) {
  'labs' => 'Labs', 'alpha' => 'Alpha', 'beta' => 'Beta', _ => null };

/// THE feature-switch client: which features this member may see, and each one's release channel, from
/// `GET /v1/features` (services/agora/core/release_routes.py: `{"modules": {name: channel}, "staff": bool}`;
/// channel is core | ga | beta | alpha | labs; modules the caller may not use are absent).
///
/// Fail safe: until the answer arrives, when the endpoint is missing (older server), or on
/// any error, only [coreFeatures] are on. Hiding here is presentation only; the server
/// switches non-core routes off itself.
class LaunchFeatures extends ChangeNotifier {
  LaunchFeatures(this.http);

  final JsonHttp http;
  Map<String, String?> _channels = const {};
  Set<String> _enabled = coreFeatures;
  bool _staff = false;

  Set<String> get enabled => _enabled;

  /// {module: channel} as the server sent it (channel null when an older answer shape carried none).
  Map<String, String?> get channels => _channels;

  /// The caller is staff (sees every non-off module); from the same answer.
  bool get staff => _staff;

  bool isOn(String feature) => _enabled.contains(feature);

  bool anyOn(Iterable<String> features) => features.any(_enabled.contains);

  /// The module's release channel, `core` for the launch core when the server did not say.
  String? channelOf(String feature) =>
    _channels[feature] ?? (coreFeatures.contains(feature) ? 'core' : null);

  /// "Labs", "Alpha" or "Beta" for a tool still in testing; null for core, ga, or a feature that is off.
  String? labelOf(String feature) => isOn(feature) ? releaseLabel(channelOf(feature)) : null;

  Future<void> refresh() async {
    Map<String, String?> next;
    var staff = false;
    try {
      final body = await http.get('/v1/features');
      next = parseFeatureChannels(body);
      staff = body is Map && body['staff'] == true;
    } on Object catch (e) {
      debugPrint('Agora features: core only ($e)');
      next = const {};
    }
    _set(next, staff);
  }

  /// Sign-out: forget the previous member's features.
  void reset() => _set(const {}, false);

  void _set(Map<String, String?> channels, bool staff) {
    final enabled = {...coreFeatures, ...channels.keys};
    if (setEquals(enabled, _enabled) && mapEquals(channels, _channels) && staff == _staff) return;
    _channels = Map.unmodifiable(channels);
    _enabled = enabled;
    _staff = staff;
    notifyListeners();
  }
}

/// The enabled module names in a features answer (see [parseFeatureChannels]).
Set<String> parseEnabledFeatures(Object? body) => parseFeatureChannels(body).keys.toSet();

/// {module: channel} from a features answer. The server's shape is `{"modules": {name: channel}}`; also accepted
/// (older or test servers): a list of names; a list of `{name|key|module|slug, enabled, channel}` objects;
/// `{features|enabled|modules: <list or map>}`; or a bare map of name -> bool. In nested maps a string value is a
/// channel (the module is on), `true` or `{enabled: true}` means on with no channel. Anything else yields nothing (core only).
Map<String, String?> parseFeatureChannels(Object? body) {
  String? channelIn(Object? v) => v is Map && v['channel'] is String ? v['channel'] as String : null;
  Map<String, String?> fromList(List<Object?> l) => {
    for (final e in l)
      if (e is String) e: null
      else if (e is Map && e['enabled'] != false)
        if ((e['name'] ?? e['key'] ?? e['module'] ?? e['slug']) case final String n) n: channelIn(e),
  };
  Map<String, String?> fromMap(Map<Object?, Object?> m, {bool channels = true}) => {
    for (final e in m.entries)
      if (e.key is String)
        if (e.value case final String channel when channels && channel != 'off') e.key as String: channel
        else if (e.value == true || (e.value is Map && (e.value as Map)['enabled'] == true))
          e.key as String: channelIn(e.value),
  };
  if (body is List) return fromList(body);
  if (body is Map) {
    for (final k in const ['modules', 'features', 'enabled']) {
      final v = body[k];
      if (v is List) return fromList(v);
      if (v is Map) return fromMap(v);
    }
    return fromMap(body, channels: false); // a bare top-level map: only `name: true` (never e.g. `detail: "..."`)
  }
  return {};
}
