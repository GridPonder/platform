import 'dart:convert';
import 'package:crypto/crypto.dart';

/// Stable opaque labels shared by anonymous board and target descriptions.
/// Mirrors field_alias / anonymous_value in the Python engine.
String fieldAlias(String name, [String prefix = 'p']) =>
    prefix + sha256.convert(utf8.encode(name)).toString().substring(0, 12);

dynamic anonymousValue(dynamic value) {
  if (value is String) return fieldAlias(value, 'v');
  if (value is List) return value.map(anonymousValue).toList();
  if (value is Map) {
    return {for (final key in value.keys) fieldAlias(key as String): anonymousValue(value[key])};
  }
  return value;
}
