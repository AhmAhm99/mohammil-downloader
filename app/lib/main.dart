import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';

void main() => runApp(const App());

class App extends StatelessWidget {
  const App({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'محمّل',
        debugShowCheckedModeBanner: false,
        theme: ThemeData(
          colorSchemeSeed: const Color(0xFF38BDF8),
          brightness: Brightness.dark,
          useMaterial3: true,
        ),
        builder: (context, child) =>
            Directionality(textDirection: TextDirection.rtl, child: child!),
        home: const HomePage(),
      );
}

/// عميل واجهة REST الخاصة بالخادم.
class Api {
  Api(this.base, this.key);
  final String base;
  final String key;

  Uri _u(String path, [Map<String, String>? query]) {
    final root = base.replaceAll(RegExp(r'/+$'), '');
    return Uri.parse('$root$path').replace(queryParameters: query);
  }

  Map<String, String> get _h => {
        'Content-Type': 'application/json',
        if (key.isNotEmpty) 'X-API-Key': key,
      };

  Future<dynamic> _send(Future<http.Response> request) async {
    final r = await request.timeout(const Duration(seconds: 90));
    dynamic data;
    if (r.bodyBytes.isNotEmpty) {
      try {
        data = jsonDecode(utf8.decode(r.bodyBytes));
      } catch (_) {}
    }
    if (r.statusCode >= 400) {
      final d = data is Map ? data['detail'] : null;
      throw Exception(d is String ? d : 'خطأ ${r.statusCode}');
    }
    return data;
  }

  Future<Map<String, dynamic>> analyze(String url) async {
    final d = await _send(
        http.post(_u('/api/analyze'), headers: _h, body: jsonEncode({'url': url})));
    return Map<String, dynamic>.from(d as Map);
  }

  Future<void> start(String url, String optionId, String? title, String? thumb) =>
      _send(http.post(_u('/api/downloads'),
          headers: _h,
          body: jsonEncode({
            'url': url,
            'option_id': optionId,
            'title': title,
            'thumbnail': thumb,
          })));

  Future<List<Map<String, dynamic>>> jobs() async {
    final d = await _send(http.get(_u('/api/downloads'), headers: _h));
    return (d as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
  }

  Future<void> cancel(String id) =>
      _send(http.post(_u('/api/downloads/$id/cancel'), headers: _h));

  Future<void> retry(String id) =>
      _send(http.post(_u('/api/downloads/$id/retry'), headers: _h));

  Future<void> remove(String id) =>
      _send(http.delete(_u('/api/downloads/$id'), headers: _h));

  Uri fileUrl(String path) => _u(path, key.isNotEmpty ? {'key': key} : null);
}

String fmtBytes(num? n) {
  if (n == null || n <= 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB'];
  var v = n.toDouble();
  var i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return '${v.toStringAsFixed(i == 0 ? 0 : 1)} ${units[i]}';
}

String fmtTime(num? s) {
  if (s == null) return '';
  final t = s.toInt();
  final m = t ~/ 60;
  final sec = (t % 60).toString().padLeft(2, '0');
  if (m >= 60) return '${m ~/ 60}:${(m % 60).toString().padLeft(2, '0')}:$sec';
  return '$m:$sec';
}

const statusLabels = {
  'queued': 'قيد الانتظار',
  'downloading': 'جاري التحميل',
  'processing': 'جاري المعالجة',
  'completed': 'مكتمل',
  'failed': 'فشل',
  'cancelled': 'أُلغي',
  'expired': 'انتهت الصلاحية',
};

const autoChoices = {
  'ask': 'اسألني كل مرة',
  'v1080': 'فيديو 1080p',
  'v720': 'فيديو 720p',
  'v480': 'فيديو 480p',
  'a_mp3_320': 'صوت MP3 320kbps',
};

class HomePage extends StatefulWidget {
  const HomePage({super.key});

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  static const _shareChannel = MethodChannel('mohammil/share');

  final _urlCtl = TextEditingController();
  Api? _api;
  String _auto = 'v1080';
  List<Map<String, dynamic>> _jobs = [];
  Map<String, dynamic>? _info;
  String? _error;
  bool _offline = false;
  bool _busy = false;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _init();
  }

  @override
  void dispose() {
    _timer?.cancel();
    _urlCtl.dispose();
    super.dispose();
  }

  Future<void> _init() async {
    final p = await SharedPreferences.getInstance();
    final base = p.getString('base') ?? '';
    final key = p.getString('key') ?? '';
    _auto = p.getString('auto') ?? 'v1080';
    if (base.isNotEmpty) {
      _api = Api(base, key);
    }
    _timer = Timer.periodic(const Duration(seconds: 2), (_) => _refresh());
    _refresh();

    _shareChannel.setMethodCallHandler((call) async {
      if (call.method == 'onShare') {
        _onShared(call.arguments as String?);
      }
    });
    String? initial;
    try {
      initial = await _shareChannel.invokeMethod<String>('getInitial');
    } catch (_) {}
    if (_api == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _settings());
    }
    if (initial != null) _onShared(initial);
  }

  String _msg(Object e) => e.toString().replaceFirst('Exception: ', '');

  /// يُستدعى عند مشاركة رابط من تطبيق آخر.
  void _onShared(String? text) {
    if (text == null) return;
    final match = RegExp(r'https?://[^\s]+').firstMatch(text);
    if (match == null) return;
    if (!mounted) return;
    _urlCtl.text = match.group(0)!;
    if (_api == null) {
      _settings();
      return;
    }
    _analyze(auto: true);
  }

  String? _pick(List<Map<String, dynamic>> opts, String wanted) {
    final ids = opts.map((o) => o['id'] as String).toList();
    if (ids.contains(wanted)) return wanted;
    if (wanted.startsWith('v')) {
      final h = int.tryParse(wanted.substring(1)) ?? 720;
      final videos = ids.where((i) => i.startsWith('v')).toList()
        ..sort((a, b) => int.parse(b.substring(1)).compareTo(int.parse(a.substring(1))));
      for (final v in videos) {
        if (int.parse(v.substring(1)) <= h) return v;
      }
      if (videos.isNotEmpty) return videos.last;
    }
    return ids.isEmpty ? null : ids.first;
  }

  Future<void> _refresh() async {
    final api = _api;
    if (api == null) return;
    try {
      final jobs = await api.jobs();
      if (!mounted) return;
      setState(() {
        _jobs = jobs;
        _offline = false;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() => _offline = true);
    }
  }

  Future<void> _settings() async {
    final p = await SharedPreferences.getInstance();
    final baseCtl = TextEditingController(text: p.getString('base') ?? '');
    final keyCtl = TextEditingController(text: p.getString('key') ?? '');
    var auto = _auto;
    if (!mounted) return;
    final ok = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        title: const Text('الإعدادات'),
        content: StatefulBuilder(
          builder: (ctx, setLocal) => SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              TextField(
                controller: baseCtl,
                keyboardType: TextInputType.url,
                textDirection: TextDirection.ltr,
                decoration: const InputDecoration(
                  labelText: 'عنوان الخادم',
                  hintText: 'https://xxxx-8000.app.github.dev',
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: keyCtl,
                textDirection: TextDirection.ltr,
                decoration: const InputDecoration(labelText: 'مفتاح API (اختياري)'),
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                value: auto,
                decoration:
                    const InputDecoration(labelText: 'عند المشاركة من تطبيق آخر'),
                items: [
                  for (final e in autoChoices.entries)
                    DropdownMenuItem(value: e.key, child: Text(e.value)),
                ],
                onChanged: (v) => setLocal(() => auto = v ?? 'ask'),
              ),
            ]),
          ),
        ),
        actions: [
          FilledButton(
              onPressed: () => Navigator.pop(ctx, true), child: const Text('حفظ')),
        ],
      ),
    );
    if (ok != true) return;
    var base = baseCtl.text.trim();
    if (base.isNotEmpty && !base.startsWith('http')) base = 'http://$base';
    final key = keyCtl.text.trim();
    await p.setString('base', base);
    await p.setString('key', key);
    await p.setString('auto', auto);
    if (!mounted) return;
    final hadUrl = _urlCtl.text.trim().isNotEmpty;
    setState(() {
      _auto = auto;
      _api = base.isEmpty ? null : Api(base, key);
      _jobs = [];
      _offline = false;
    });
    _refresh();
    if (hadUrl && _api != null) _analyze(auto: true);
  }

  Future<void> _paste() async {
    final data = await Clipboard.getData(Clipboard.kTextPlain);
    final text = data?.text?.trim();
    if (text != null && text.isNotEmpty) {
      _urlCtl.text = text;
      _analyze();
    }
  }

  Future<void> _analyze({bool auto = false}) async {
    final api = _api;
    final url = _urlCtl.text.trim();
    if (api == null || url.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
      _info = null;
    });
    try {
      final info = await api.analyze(url);
      if (!mounted) return;
      setState(() => _info = info);
      if (auto && _auto != 'ask') {
        final opts = (info['options'] as List)
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
        final id = _pick(opts, _auto);
        if (id != null) {
          await _start(id);
          if (mounted) {
            ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(content: Text('بدأ التحميل ✅')),
            );
          }
        }
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _start(String optionId) async {
    final api = _api;
    final info = _info;
    if (api == null || info == null) return;
    try {
      await api.start(info['url'] as String, optionId, info['title'] as String?,
          info['thumbnail'] as String?);
      if (!mounted) return;
      setState(() {
        _info = null;
        _urlCtl.clear();
      });
      _refresh();
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = _msg(e));
    }
  }

  Future<void> _act(Future<void> Function() action) async {
    try {
      await action();
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    }
    _refresh();
  }

  Future<void> _save(Map<String, dynamic> job) async {
    final api = _api;
    final path = job['file_url'] as String?;
    if (api == null || path == null) return;
    await launchUrl(api.fileUrl(path), mode: LaunchMode.externalApplication);
  }

  Widget _infoCard(Map<String, dynamic> info) {
    final opts = (info['options'] as List)
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final thumb = info['thumbnail'] as String?;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            if (thumb != null)
              Padding(
                padding: const EdgeInsetsDirectional.only(end: 12),
                child: Image.network(thumb,
                    width: 110,
                    height: 62,
                    fit: BoxFit.cover,
                    errorBuilder: (_, __, ___) => const SizedBox(width: 110, height: 62)),
              ),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(info['title'] as String? ?? '',
                    maxLines: 3, overflow: TextOverflow.ellipsis),
                Text(fmtTime(info['duration'] as num?),
                    style: const TextStyle(color: Colors.grey)),
              ]),
            ),
          ]),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final o in opts)
              OutlinedButton(
                onPressed: () => _start(o['id'] as String),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  Text(o['label'] as String),
                  Text('≈ ${fmtBytes(o['estimated_size'] as num?)}',
                      style: const TextStyle(fontSize: 11, color: Colors.grey)),
                ]),
              ),
          ]),
        ]),
      ),
    );
  }

  Widget _jobCard(Map<String, dynamic> j) {
    final api = _api!;
    final id = j['id'] as String;
    final status = j['status'] as String;
    final active = const ['queued', 'downloading', 'processing'].contains(status);
    final progress = (j['progress'] as num?)?.toDouble() ?? 0;
    final parts = <String>[statusLabels[status] ?? status];
    if (status == 'downloading') {
      parts.add('${progress.round()}%');
      final speed = j['speed'] as num?;
      if (speed != null && speed > 0) parts.add('${fmtBytes(speed)}/ث');
      final eta = j['eta'] as num?;
      if (eta != null && eta > 0) parts.add('متبقي ${fmtTime(eta)}');
    }
    if (status == 'completed') parts.add(fmtBytes(j['filesize'] as num?));
    final error = j['error'] as String?;

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text((j['title'] as String?) ?? (j['url'] as String),
              maxLines: 2, overflow: TextOverflow.ellipsis),
          const SizedBox(height: 8),
          LinearProgressIndicator(value: progress / 100),
          const SizedBox(height: 6),
          Text(parts.join(' • '), style: const TextStyle(color: Colors.grey)),
          if (error != null && status != 'completed')
            Text(error, style: const TextStyle(color: Colors.redAccent)),
          const SizedBox(height: 8),
          Wrap(spacing: 8, children: [
            if (j['file_url'] != null)
              FilledButton(onPressed: () => _save(j), child: const Text('حفظ الملف')),
            if (active)
              OutlinedButton(
                  onPressed: () => _act(() => api.cancel(id)),
                  child: const Text('إلغاء')),
            if (const ['failed', 'cancelled', 'expired'].contains(status))
              FilledButton(
                  onPressed: () => _act(() => api.retry(id)),
                  child: const Text('إعادة المحاولة')),
            if (!active)
              OutlinedButton(
                  onPressed: () => _act(() => api.remove(id)),
                  child: const Text('حذف')),
          ]),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('محمّل الوسائط'),
        actions: [
          IconButton(icon: const Icon(Icons.settings), onPressed: _settings),
        ],
      ),
      body: ListView(padding: const EdgeInsets.all(12), children: [
        if (_api == null)
          const Card(
              child: Padding(
                  padding: EdgeInsets.all(12),
                  child: Text('اضغط على أيقونة الإعدادات وأدخل عنوان الخادم.'))),
        if (_offline)
          const Card(
              child: Padding(
                  padding: EdgeInsets.all(12),
                  child: Text('تعذّر الاتصال بالخادم، تحقق من العنوان والشبكة.',
                      style: TextStyle(color: Colors.orangeAccent)))),
        Row(children: [
          Expanded(
            child: TextField(
              controller: _urlCtl,
              keyboardType: TextInputType.url,
              textDirection: TextDirection.ltr,
              decoration: const InputDecoration(
                  hintText: 'الصق الرابط هنا', border: OutlineInputBorder()),
              onSubmitted: (_) => _analyze(),
            ),
          ),
          IconButton(icon: const Icon(Icons.content_paste), onPressed: _paste),
          FilledButton(
            onPressed: _busy ? null : _analyze,
            child: _busy
                ? const SizedBox(
                    width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                : const Text('تحليل'),
          ),
        ]),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(_error!, style: const TextStyle(color: Colors.redAccent)),
          ),
        if (_info != null) _infoCard(_info!),
        const SizedBox(height: 16),
        const Text('التحميلات', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        if (_jobs.isEmpty && _api != null)
          const Text('لا توجد تحميلات بعد.', style: TextStyle(color: Colors.grey)),
        for (final j in _jobs) _jobCard(j),
        const SizedBox(height: 24),
        const Text(
          'حمّل فقط المحتوى الذي تملكه أو لديك إذن بتحميله.',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 11, color: Colors.grey),
        ),
      ]),
    );
  }
}
