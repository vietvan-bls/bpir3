import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../main.dart';
import '../util.dart';

/// Mở cổng (port forwarding) cho thiết bị trong LAN — server/ports.py.
class PortsScreen extends StatefulWidget {
  const PortsScreen({super.key});

  @override
  State<PortsScreen> createState() => _PortsScreenState();
}

class _PortsScreenState extends State<PortsScreen> {
  Map? _r;
  Object? _err;
  bool _busy = false;
  final _ip = TextEditingController(), _ports = TextEditingController(), _name = TextEditingController();
  String _proto = 'both';
  bool _wan = true, _tn = false, _static = true;

  Api get api => ApiScope.read(context);

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await api.get('/api/ports', timeout: const Duration(seconds: 40)) as Map;
      if (mounted) {
        setState(() {
          _r = r;
          _err = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _err = e);
    }
  }

  Future<void> _add() async {
    if (_ip.text.trim().isEmpty || _ports.text.trim().isEmpty) return toast(context, 'Nhập IP thiết bị và cổng');
    setState(() => _busy = true);
    try {
      final r = await api.post('/api/ports/add', {
        'ip': _ip.text.trim(),
        'ports': _ports.text.trim(),
        'proto': _proto,
        'name': _name.text.trim(),
        'wan': _wan,
        'tailnet': _tn,
        'static': _static,
      }, timeout: const Duration(seconds: 90)) as Map;
      final st = (r['static_added'] as Map?) ?? {};
      if (mounted) {
        setState(() => _r = r);
        toast(context,
            'Đã mở cổng${st['added'] == true ? ' · đã giữ IP cố định' : st['error'] != null ? ' · ${st['error']}' : ''}'
            '${'${r['tailnet_error'] ?? ''}'.isNotEmpty ? ' · Tailscale lỗi: ${r['tailnet_error']}' : ''}');
      }
    } catch (e) {
      if (mounted) toast(context, 'Lỗi: $e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _del(Map body) async {
    if (!await confirm(context, 'Đóng cổng này?', 'Thiết bị sẽ không nhận kết nối qua cổng này nữa.', ok: 'Đóng')) return;
    try {
      final r = await api.post('/api/ports/delete', body, timeout: const Duration(seconds: 90)) as Map;
      if (mounted) {
        setState(() => _r = r);
        toast(context, 'Đã đóng');
      }
    } catch (e) {
      if (mounted) toast(context, 'Lỗi: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final r = _r;
    final rules = ((r?['rules'] as List?) ?? const []).cast<Map>();
    final tn = ((r?['tailnet'] as List?) ?? const []).cast<Map>();
    final devs = ((r?['devices'] as List?) ?? const []).cast<Map>();
    final static = (r?['static'] as Map?) ?? {};
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(padding: const EdgeInsets.all(16), children: [
        if (_err != null) Text('Lỗi: $_err'),
        if (r == null && _err == null) const LinearProgressIndicator(),
        Text('Cổng đang mở', style: t.textTheme.titleMedium),
        if (r != null && rules.isEmpty && tn.isEmpty) const Padding(padding: EdgeInsets.all(8), child: Text('Chưa mở cổng nào')),
        for (final x in rules)
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.router_outlined),
            title: Text('${x['port']} → ${x['ip']}  (${'${x['proto']}'.toUpperCase()})'),
            subtitle: Text([
              '${x['name']}',
              if ('${x['device']}'.isNotEmpty) '${x['device']}',
              'WAN ${r?['wan_ip'] ?? ''}',
              if (static.containsKey(x['ip'])) 'IP cố định',
            ].join(' · ')),
            trailing: TextButton(onPressed: () => _del({'id': x['id']}), child: const Text('Đóng')),
          ),
        for (final x in tn)
          ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.hub_outlined),
            title: Text('${x['port']} → ${x['to']}  (TCP)'),
            subtitle: Text('Tailscale ${r?['tailnet_ip'] ?? ''}'),
            trailing: TextButton(onPressed: () => _del({'tailnet_port': x['port']}), child: const Text('Đóng')),
          ),
        const Divider(height: 32),
        Text('Mở cổng mới', style: t.textTheme.titleMedium),
        const SizedBox(height: 8),
        Autocomplete<String>(
          optionsBuilder: (v) => devs
              .map((d) => '${d['ip']}')
              .where((ip) => ip.contains(v.text.trim()) || v.text.trim().isEmpty),
          displayStringForOption: (o) => o,
          fieldViewBuilder: (c, ctrl, focus, _) {
            ctrl.addListener(() => _ip.text = ctrl.text);
            return TextField(
                controller: ctrl,
                focusNode: focus,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(labelText: 'IP thiết bị (vd 192.168.2.126)', border: OutlineInputBorder()));
          },
          onSelected: (v) => _ip.text = v,
        ),
        const SizedBox(height: 8),
        TextField(
            controller: _ports,
            decoration: const InputDecoration(labelText: 'Cổng (vd 5555, 5556 hoặc 6000-6010)', border: OutlineInputBorder())),
        const SizedBox(height: 8),
        Row(children: [
          Expanded(
            child: DropdownButtonFormField<String>(
              initialValue: _proto,
              decoration: const InputDecoration(labelText: 'Giao thức', border: OutlineInputBorder(), isDense: true),
              items: const [
                DropdownMenuItem(value: 'both', child: Text('TCP + UDP')),
                DropdownMenuItem(value: 'tcp', child: Text('TCP')),
                DropdownMenuItem(value: 'udp', child: Text('UDP')),
              ],
              onChanged: (v) => setState(() => _proto = v ?? 'both'),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
              child: TextField(
                  controller: _name,
                  decoration: const InputDecoration(labelText: 'Tên gợi nhớ', border: OutlineInputBorder(), isDense: true))),
        ]),
        SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _wan,
            onChanged: (v) => setState(() => _wan = v),
            title: const Text('Mở trên WAN (mạng nhà)'),
            subtitle: Text('Máy trong mạng nhà vào ${r?['wan_ip'] ?? 'IP WAN của board'}:<cổng>')),
        SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _tn,
            onChanged: (v) => setState(() => _tn = v),
            title: const Text('Qua Tailscale'),
            subtitle: Text('Máy của bạn vào ${r?['tailnet_ip'] ?? '100.x'}:<cổng> từ mọi nơi (chỉ TCP)')),
        SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _static,
            onChanged: (v) => setState(() => _static = v),
            title: const Text('Giữ IP cố định cho thiết bị')),
        FilledButton.icon(
            onPressed: _busy ? null : _add, icon: const Icon(Icons.lock_open), label: const Text('Mở cổng')),
        const SizedBox(height: 8),
        Text('Board nằm sau router nhà: muốn vào từ Internet thì router nhà phải mở tiếp cổng tới ${r?['wan_ip'] ?? 'board'}.',
            style: t.textTheme.bodySmall),
      ]),
    );
  }
}
