import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _ch = MethodChannel('mohammil/native');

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

// ---------- الجودات والصيغ ----------

const _videoTargets = [2160, 1440, 1080, 720, 480, 360];
const _videoNames = {2160: '4K', 1440: '2K', 1080: 'Full HD', 720: 'HD'};
const _audioOptions = [
  ('a_mp3_320', 'MP3 — 320kbps', 320),
  ('a_mp3_256', 'MP3 — 256kbps', 256),
  ('a_mp3_128', 'MP3 — 128kbps', 128),
  ('a_m4a', 'M4A (AAC) — أفضل جودة', 256),
];

final List<Map<String, dynamic>> _playlistOptions = [
  {'id': 'v1080', 'label': '1080p — Full HD'},
  {'id': 'v720', 'label': '720p — HD'},
  {'id': 'v480', 'label': '480p'},
  {'id': 'v360', 'label': '360p'},
  {'id': 'a_mp3_320', 'label': 'MP3 — 320kbps'},
  {'id': 'a_m4a', 'label': 'M4A (AAC)'},
];

bool isPlaylistUrl(String url) {
  final u = Uri.tryParse(url);
  if (u == null) return false;
  final p = u.path.toLowerCase();
  return p.startsWith('/playlist') || p.contains('/sets/') || p.contains('/album/');
}

List<Map<String, dynamic>> _playlistEntries(Map<String, dynamic> raw) {
  final yt = '${raw['extractor_key'] ?? raw['extractor'] ?? ''}'.toLowerCase().contains('youtube');
  final out = <Map<String, dynamic>>[];
  for (final e in (raw['entries'] as List?) ?? const []) {
    if (e is! Map) continue;
    var link = (e['url'] ?? e['webpage_url'])?.toString();
    if (link == null || !link.startsWith('http')) {
      final id = e['id']?.toString();
      if (id == null || !yt) continue;
      link = 'https://www.youtube.com/watch?v=$id';
    }
    out.add({'url': link, 'title': (e['title'] ?? 'بدون عنوان').toString()});
  }
  return out;
}

int? _size(Map<String, dynamic> f, num? duration) {
  final s = (f['filesize'] ?? f['filesize_approx']) as num?;
  if (s != null && s > 0) return s.toInt();
  final tbr = f['tbr'] as num?;
  if (tbr != null && duration != null) return (tbr * 1000 / 8 * duration).toInt();
  return null;
}

List<Map<String, dynamic>> buildOptions(Map<String, dynamic> info) {
  final duration = info['duration'] as num?;
  final formats = ((info['formats'] as List?) ?? [])
      .map((e) => Map<String, dynamic>.from(e as Map))
      .toList();
  bool has(dynamic c) => c != null && c != 'none';
  final videos = formats.where((f) => has(f['vcodec']) && f['height'] is num).toList();
  final audios = formats.where((f) => has(f['acodec']) && !has(f['vcodec'])).toList();

  var bestAudio = 0;
  for (final f in audios) {
    final s = _size(f, duration);
    if (s != null && s > bestAudio) bestAudio = s;
  }

  final options = <Map<String, dynamic>>[];
  if (videos.isNotEmpty) {
    final heights = videos.map((f) => (f['height'] as num).toInt()).toSet().toList()..sort();
    final top = heights.last;
    final wanted = <int>{..._videoTargets.where((t) => t <= top), top}.toList()
      ..sort((a, b) => b.compareTo(a));
    for (final h in wanted) {
      final below = heights.where((x) => x <= h);
      if (below.isEmpty) continue;
      final actual = below.reduce((a, b) => a > b ? a : b);
      int? est;
      for (final f in videos) {
        if ((f['height'] as num).toInt() == actual) {
          final s = _size(f, duration);
          if (s != null && (est == null || s > est)) est = s;
        }
      }
      final name = _videoNames[h];
      options.add({
        'id': 'v$h',
        'label': '${h}p${name != null ? ' — $name' : ''}',
        'container': 'MP4',
        'size': est == null ? null : est + bestAudio,
      });
    }
  }
  for (final (oid, label, kbps) in _audioOptions) {
    options.add({
      'id': oid,
      'label': label,
      'container': label.split(' ').first,
      'size': duration == null ? null : (duration * kbps * 1000 / 8).toInt(),
    });
  }
  return options;
}

/// وسائط yt-dlp الخاصة بالخيار المختار.
List<List<String>> ydlArgs(String id) {
  final common = <List<String>>[
    ['--no-playlist'],
    ['--windows-filenames'],
    ['--concurrent-fragments', '4'],
    ['--retries', '10'],
    ['--fragment-retries', '10'],
    ['--socket-timeout', '20'],
  ];
  final v = RegExp(r'^v(\d{3,4})$').firstMatch(id);
  if (v != null) {
    final h = int.parse(v.group(1)!);
    final sel =
        'bv[height<=$h][vcodec^=avc1]+ba[ext=m4a]/bv[height<=$h]+ba/b[height<=$h]/b';
    return [
      ...common,
      ['-f', sel],
      ['--merge-output-format', 'mp4/mkv'],
    ];
  }
  final m = RegExp(r'^a_mp3_(128|256|320)$').firstMatch(id);
  if (m != null) {
    return [
      ...common,
      ['-f', 'bestaudio/best'],
      ['-x'],
      ['--audio-format', 'mp3'],
      ['--audio-quality', '${m.group(1)}K'],
    ];
  }
  if (id == 'a_m4a') {
    return [
      ...common,
      ['-f', 'bestaudio[ext=m4a]/bestaudio/best'],
      ['-x'],
      ['--audio-format', 'm4a'],
    ];
  }
  throw ArgumentError('خيار غير صالح');
}

String friendly(String raw) {
  final clean = raw.replaceAll(RegExp(r'\x1b\[[0-9;]*m'), '').trim();
  final low = clean.toLowerCase();
  bool any(List<String> k) => k.any((s) => low.contains(s));
  if (any(['unsupported url'])) return 'الرابط غير مدعوم';
  if (any(['no space left'])) return 'مساحة التخزين ممتلئة';
  if (any(['drm'])) return 'المحتوى محمي (DRM) ولا يمكن تحميله';
  if (any(['requested format', 'format is not available'])) {
    return 'الجودة المطلوبة غير متوفرة لهذا المصدر';
  }
  if (any(['private video', 'sign in', 'log in', 'login required', 'members-only'])) {
    return 'المحتوى خاص أو يتطلب تسجيل الدخول';
  }
  if (any(['unavailable', 'has been removed', 'not available', 'does not exist'])) {
    return 'المحتوى غير متاح أو تم حذفه';
  }
  if (any(['timed out', 'timeout', 'connection', 'network', 'reset by peer'])) {
    return 'انقطع الاتصال بالشبكة';
  }
  return clean.length > 220 ? clean.substring(clean.length - 220) : clean;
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
  'completed': 'مكتمل',
  'failed': 'فشل',
  'cancelled': 'أُلغي',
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
  final _urlCtl = TextEditingController();
  String _auto = 'v1080';
  List<Map<String, dynamic>> _jobs = [];
  Map<String, dynamic>? _info;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _init();
  }

  @override
  void dispose() {
    _urlCtl.dispose();
    super.dispose();
  }

  Future<void> _init() async {
    final p = await SharedPreferences.getInstance();
    _auto = p.getString('auto') ?? 'v1080';
    final raw = p.getString('jobs');
    if (raw != null) {
      try {
        final list = (jsonDecode(raw) as List)
            .map((e) => Map<String, dynamic>.from(e as Map))
            .toList();
        for (final j in list) {
          if (j['status'] == 'queued' || j['status'] == 'downloading') {
            j['status'] = 'failed';
            j['error'] = 'توقف التحميل، اضغط إعادة المحاولة';
          }
        }
        _jobs = list;
      } catch (_) {}
    }
    if (mounted) setState(() {});

    _ch.setMethodCallHandler(_onNative);
    String? initial;
    try {
      initial = await _ch.invokeMethod<String>('getInitial');
    } catch (_) {}
    if (initial != null) _onShared(initial);
  }

  String _msg(Object e) {
    final raw = e is PlatformException ? (e.message ?? '') : e.toString();
    return friendly(raw.replaceFirst('Exception: ', ''));
  }

  Future<void> _saveJobs() async {
    final p = await SharedPreferences.getInstance();
    await p.setString('jobs', jsonEncode(_jobs));
  }

  void _update(String id, Map<String, dynamic> fields) {
    final i = _jobs.indexWhere((j) => j['id'] == id);
    if (i < 0 || !mounted) return;
    setState(() => _jobs[i] = {..._jobs[i], ...fields});
    final s = _jobs[i]['status'];
    if (s != 'downloading') _saveJobs();
  }

  Future<dynamic> _onNative(MethodCall call) async {
    final a = call.arguments;
    if (call.method == 'onShare') {
      _onShared(a as String?);
      return null;
    }
    if (a is! Map) return null;
    final m = Map<String, dynamic>.from(a);
    final id = m['id'] as String;
    if (call.method == 'progress') {
      final i = _jobs.indexWhere((j) => j['id'] == id);
      if (i < 0) return null;
      final old = (_jobs[i]['progress'] as num?)?.toDouble() ?? 0;
      final p = ((m['progress'] as num?)?.toDouble() ?? 0).clamp(0.0, 99.0);
      _update(id, {
        'status': 'downloading',
        'progress': p > old ? p : old,
        'eta': m['eta'],
      });
    } else if (call.method == 'done') {
      _update(id, {
        'status': 'completed',
        'progress': 100.0,
        'uri': m['uri'],
        'mime': m['mime'],
        'size': m['size'],
        'error': null,
      });
    } else if (call.method == 'failed') {
      _update(id, {'status': 'failed', 'error': friendly('${m['error']}')});
    } else if (call.method == 'cancelled') {
      _update(id, {'status': 'cancelled'});
    }
    return null;
  }

  void _onShared(String? text) {
    if (text == null || !mounted) return;
    final match = RegExp(r'https?://[^\s]+').firstMatch(text);
    if (match == null) return;
    _urlCtl.text = match.group(0)!;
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

  Future<void> _settings() async {
    final p = await SharedPreferences.getInstance();
    var auto = _auto;
    if (!mounted) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('الإعدادات'),
        content: StatefulBuilder(
          builder: (ctx, setLocal) => DropdownButtonFormField<String>(
            value: auto,
            decoration: const InputDecoration(labelText: 'عند المشاركة من تطبيق آخر'),
            items: [
              for (final e in autoChoices.entries)
                DropdownMenuItem(value: e.key, child: Text(e.value)),
            ],
            onChanged: (v) => setLocal(() => auto = v ?? 'ask'),
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('إلغاء')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('حفظ')),
        ],
      ),
    );
    if (ok != true) return;
    await p.setString('auto', auto);
    if (mounted) setState(() => _auto = auto);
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
    final url = _urlCtl.text.trim();
    if (url.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
      _info = null;
    });
    try {
      final out = await _ch.invokeMethod<String>(
          'analyze', {'url': url, 'playlist': isPlaylistUrl(url)});
      final lines = (out ?? '').split('\n').where((l) => l.trimLeft().startsWith('{'));
      if (lines.isEmpty) throw Exception('تعذر قراءة بيانات الرابط');
      final raw = Map<String, dynamic>.from(jsonDecode(lines.last) as Map);

      Map<String, dynamic> info;
      var opts = <Map<String, dynamic>>[];
      if (raw['_type'] == 'playlist') {
        final entries = _playlistEntries(raw);
        if (entries.isEmpty) throw Exception('القائمة فارغة أو غير متاحة');
        info = {
          'url': url,
          'title': raw['title'] ?? 'قائمة تشغيل',
          'thumbnail': null,
          'duration': null,
          'playlist': true,
          'entries': entries,
          'options': _playlistOptions,
        };
      } else {
        opts = buildOptions(raw);
        info = {
          'url': url,
          'title': raw['title'] ?? 'بدون عنوان',
          'thumbnail': raw['thumbnail'],
          'duration': raw['duration'],
          'playlist': false,
          'options': opts,
        };
      }
      if (!mounted) return;
      setState(() => _info = info);
      if (auto && _auto != 'ask' && info['playlist'] != true) {
        final id = _pick(opts, _auto);
        if (id != null) {
          await _start(id);
          if (mounted) {
            ScaffoldMessenger.of(context)
                .showSnackBar(const SnackBar(content: Text('بدأ التحميل ✅')));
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
    final info = _info;
    if (info == null) return;
    final job = <String, dynamic>{
      'id': DateTime.now().microsecondsSinceEpoch.toString(),
      'url': info['url'],
      'title': info['title'],
      'thumbnail': info['thumbnail'],
      'option': optionId,
      'status': 'queued',
      'progress': 0.0,
    };
    setState(() {
      _jobs.insert(0, job);
      _info = null;
      _urlCtl.clear();
    });
    await _run(job);
  }

  Future<void> _startPlaylist(String optionId) async {
    final info = _info;
    if (info == null) return;
    final entries = (info['entries'] as List).cast<Map<String, dynamic>>();
    final stamp = DateTime.now().microsecondsSinceEpoch;
    final created = <Map<String, dynamic>>[];
    for (var i = 0; i < entries.length; i++) {
      created.add({
        'id': '${stamp + i}',
        'url': entries[i]['url'],
        'title': entries[i]['title'],
        'thumbnail': null,
        'option': optionId,
        'status': 'queued',
        'progress': 0.0,
      });
    }
    setState(() {
      _jobs.insertAll(0, created);
      _info = null;
      _urlCtl.clear();
    });
    await _saveJobs();
    for (final j in created) {
      await _run(j);
    }
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('أُضيف ${created.length} عنصر إلى التحميلات ✅')));
    }
  }

  Future<void> _run(Map<String, dynamic> j) async {
    final id = j['id'] as String;
    _update(id, {'status': 'queued', 'error': null, 'progress': 0.0});
    try {
      await _ch.invokeMethod('download', {
        'id': id,
        'url': j['url'],
        'args': ydlArgs(j['option'] as String),
      });
    } catch (e) {
      _update(id, {'status': 'failed', 'error': _msg(e)});
    }
  }

  Widget _infoCard(Map<String, dynamic> info) {
    final opts = (info['options'] as List).cast<Map<String, dynamic>>();
    final thumb = info['thumbnail'] as String?;
    final isPl = info['playlist'] == true;
    final count = isPl ? (info['entries'] as List).length : 0;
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
                Text(
                    isPl
                        ? 'قائمة تشغيل: $count عنصر. سيتم تحميلها كلها بالجودة المختارة'
                        : fmtTime(info['duration'] as num?),
                    style: const TextStyle(color: Colors.grey)),
              ]),
            ),
          ]),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final o in opts)
              OutlinedButton(
                onPressed: () =>
                    isPl ? _startPlaylist(o['id'] as String) : _start(o['id'] as String),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  Text(o['label'] as String),
                  if (!isPl)
                    Text('≈ ${fmtBytes(o['size'] as num?)}',
                        style: const TextStyle(fontSize: 11, color: Colors.grey)),
                ]),
              ),
          ]),
        ]),
      ),
    );
  }

  Widget _jobCard(Map<String, dynamic> j) {
    final id = j['id'] as String;
    final status = j['status'] as String;
    final active = status == 'queued' || status == 'downloading';
    final progress = (j['progress'] as num?)?.toDouble() ?? 0;
    final parts = <String>[statusLabels[status] ?? status];
    if (status == 'downloading') {
      parts.add('${progress.round()}%');
      final eta = j['eta'] as num?;
      if (eta != null && eta > 0) parts.add('متبقي ${fmtTime(eta)}');
    }
    if (status == 'completed') parts.add(fmtBytes(j['size'] as num?));
    final error = j['error'] as String?;

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text((j['title'] as String?) ?? (j['url'] as String),
              maxLines: 2, overflow: TextOverflow.ellipsis),
          const SizedBox(height: 8),
          LinearProgressIndicator(value: status == 'queued' ? null : progress / 100),
          const SizedBox(height: 6),
          Text(parts.join(' • '), style: const TextStyle(color: Colors.grey)),
          if (error != null && status != 'completed')
            Text(error, style: const TextStyle(color: Colors.redAccent)),
          if (status == 'completed')
            const Text('المحفوظ في: التنزيلات / Mohammil',
                style: TextStyle(fontSize: 11, color: Colors.grey)),
          const SizedBox(height: 8),
          Wrap(spacing: 8, children: [
            if (status == 'completed')
              FilledButton(
                onPressed: () => _ch.invokeMethod('open', {'uri': j['uri'], 'mime': j['mime']}),
                child: const Text('فتح'),
              ),
            if (active)
              OutlinedButton(
                onPressed: () => _ch.invokeMethod('cancel', {'id': id}),
                child: const Text('إلغاء'),
              ),
            if (status == 'failed' || status == 'cancelled')
              FilledButton(onPressed: () => _run(j), child: const Text('إعادة المحاولة')),
            if (!active)
              OutlinedButton(
                onPressed: () {
                  setState(() => _jobs.removeWhere((x) => x['id'] == id));
                  _saveJobs();
                },
                child: const Text('حذف من القائمة'),
              ),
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
        if (_busy)
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: Text('جاري التحليل... أول مرة قد يستغرق وقتاً أطول.',
                style: TextStyle(color: Colors.grey)),
          ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(_error!, style: const TextStyle(color: Colors.redAccent)),
          ),
        if (_info != null) _infoCard(_info!),
        const SizedBox(height: 16),
        const Text('التحميلات', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        if (_jobs.isEmpty)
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
