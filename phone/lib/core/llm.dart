/// The four model calls the chat loop makes — decide, plan, phrase,
/// acknowledge — run on the paired desktop's local model, using its exact prompt files (vendored under
/// assets/prompts, drift-checked by tests/test_phone_prompts_in_sync.py). The
/// model only routes/extracts/plans/phrases; dates, retrieval and identity
/// stay deterministic Dart (rules/llm-boundaries.md).
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/services.dart' show rootBundle;
import 'package:http/http.dart' as http;
import 'home_server.dart';
import 'plan.dart';

abstract class PromptSource {
  Future<String> load(String name);
}

class AssetPromptSource implements PromptSource {
  @override
  Future<String> load(String name) => rootBundle.loadString('assets/prompts/$name');
}

/// No desktop is paired, so there is no model to ask.
class NotPaired implements Exception {
  @override
  String toString() => 'IO on this phone is not paired with a desktop yet.';
}

/// The paired desktop couldn't run the call; [message] is shown as the reply.
class ModelUnavailable implements Exception {
  final String message;
  ModelUnavailable(this.message);
  @override
  String toString() => message;
}

/// Python's str.format for our prompts: `{{`/`}}` are literal braces and
/// `{name}` is substituted. Substituted values are never re-scanned, so JSON
/// in them (rows, schema) passes through untouched.
String renderPrompt(String template, Map<String, String> vars) {
  const lb = '\u0001', rb = '\u0002';
  var s = template.replaceAll('{{', lb).replaceAll('}}', rb);
  vars.forEach((k, v) => s = s.replaceAll('{$k}', v));
  return s.replaceAll(lb, '{').replaceAll(rb, '}');
}

String renderContext(String? context) =>
    (context == null || context.isEmpty) ? '' : 'Recent conversation:\n$context\n\n';

abstract class Llm {
  Future<Plan> decide(String utterance, DateTime now, {String? context});
  Future<Map<String, Object?>> plan(String question, DateTime now, {String? context});
  Future<String> phrase(String question, List<Map<String, Object?>> rows, String shape,
      {String? context});
  Future<String> acknowledge(String facts, {String? context});
}

const _unreachable = "I couldn't reach your desktop. Is IO open on it, and are both "
    'devices on the same private network (e.g. Tailscale)?';

/// The phone has no model of its own and never calls a cloud AI: every model
/// call is the same prompt, sent to the paired desktop, which runs it on its
/// local model (POST /phone/complete, bearer token). The phone still renders
/// the prompts and does everything else (dates, retrieval, identity) itself.
class HomeLlm implements Llm {
  final http.Client _http;
  final PromptSource prompts;
  final Future<HomeServer?> Function() home;
  final Duration timeout;
  HomeLlm({
    required http.Client http, required this.prompts, required this.home,
    this.timeout = const Duration(seconds: 120),
  }) : _http = http;

  Future<String> _complete(String system, String user, {bool json = false}) async {
    final h = await home();
    if (h == null || h.baseUrl.isEmpty) throw NotPaired();
    final http.Response r;
    try {
      r = await _http
          .post(Uri.parse('${h.baseUrl}/phone/complete'),
              headers: {
                'authorization': 'Bearer ${h.token}',
                'content-type': 'application/json',
              },
              body: jsonEncode({'system': system, 'user': user, 'json': json}))
          .timeout(timeout);
    } on http.ClientException {
      throw ModelUnavailable(_unreachable);
    } on SocketException {
      throw ModelUnavailable(_unreachable);
    } on TimeoutException {
      throw ModelUnavailable(_unreachable);
    }
    switch (r.statusCode) {
      case 200:
        // bodyBytes + utf8: `body` falls back to Latin-1 without a charset,
        // which garbles any non-ASCII name or dash in an answer.
        final j = jsonDecode(utf8.decode(r.bodyBytes));
        return (j is Map ? '${j['text'] ?? ''}' : '').trim();
      case 401:
        throw ModelUnavailable('Your desktop rejected the token. Pair again in Settings.');
      case 404:
        throw ModelUnavailable('Your desktop IO is too old to answer for the phone. Update it.');
      case 503:
        throw ModelUnavailable("Your desktop's local model isn't running. Check IO on your computer.");
      default:
        throw ModelUnavailable('Your desktop returned an error (HTTP ${r.statusCode}).');
    }
  }

  @override
  Future<Plan> decide(String utterance, DateTime now, {String? context}) async {
    final schema = await prompts.load('schema.txt');
    final system = "You are IO's turn planner. Output one JSON object and nothing "
        'else.\n\nCapabilities:\n  (none)\n\nEXTRACTION schema:\n$schema';
    final user = renderPrompt(await prompts.load('decide.txt'), {
      'capabilities': '  (none)', 'schema': '(see system)',
      'context': renderContext(context), 'now': now.toIso8601String(),
      'utterance': utterance,
    });
    return parsePlan(await _complete(system, user, json: true));
  }

  @override
  Future<Map<String, Object?>> plan(String question, DateTime now, {String? context}) async {
    final user = renderPrompt(await prompts.load('plan.txt'), {
      'context': renderContext(context), 'now': now.toIso8601String(),
      'question': question,
    });
    final out = await _complete(
        'You convert a question into a retrieval plan. Output one JSON object and nothing else.',
        user, json: true);
    final data = decodeJson(out, 'plan');
    if (data is! Map) throw PlanParseError('plan is not an object');
    return data.cast<String, Object?>();
  }

  @override
  Future<String> phrase(String question, List<Map<String, Object?>> rows, String shape,
      {String? context}) async {
    final user = renderPrompt(await prompts.load('respond.txt'), {
      'context': renderContext(context), 'question': question,
      'rows': jsonEncode(rows), 'shape': shape,
    });
    return _complete('You answer strictly from the provided rows.', user);
  }

  @override
  Future<String> acknowledge(String facts, {String? context}) async {
    final user = renderPrompt(await prompts.load('acknowledge.txt'), {
      'context': renderContext(context), 'facts': facts,
    });
    return _complete('You confirm saved items as a calm personal assistant.', user);
  }
}
