"""Generic kernel L4 nftables MPTCP/UDP relay forwarding + backend endpoint & stability manager."""
import ipaddress
import re
import shutil
import socket
import time
from .core import Error, atomic, read_json, run, write_json
from .platform import detect, service

STATE_PATH = '/etc/vps-toolkit/mptcp-fwd.json'
NFT_PATH = '/etc/nftables.d/mptcp-fwd.nft'
SYSCTL_PATH = '/etc/sysctl.d/99-mptcp-fwd.conf'
SERVICE_NAME = 'mptcp-fwd.service'
SERVICE_PATH = '/etc/systemd/system/' + SERVICE_NAME
TABLE_NAME = 'mptcp_fwd'

BACKEND_STATE_PATH = '/etc/vps-toolkit/mptcp-backend.json'
BACKEND_SYSCTL_PATH = '/etc/sysctl.d/99-mptcp-backend.conf'
BACKEND_SERVICE_NAME = 'mptcp-backend.service'
BACKEND_SERVICE_PATH = '/etc/systemd/system/' + BACKEND_SERVICE_NAME


def _validate_ipv4(addr):
    try:
        ip = ipaddress.IPv4Address(str(addr).strip())
    except Exception:
        raise Error('无效的 IPv4 地址：{}'.format(addr))
    return str(ip)


def load_relay_settings(ctx):
    data = read_json(ctx.path(STATE_PATH), None)
    return data if isinstance(data, dict) else None


def load_backend_settings(ctx):
    data = read_json(ctx.path(BACKEND_STATE_PATH), None)
    return data if isinstance(data, dict) else None


def detect_port_conflicts(ctx, port_maps):
    if ctx.root != ctx.path('/') or not shutil.which('ss'):
        return []
    res = run(['ss', '-H', '-lntup'], check=False)
    if res.returncode != 0:
        return []
    listen_ports = {int(m['listen']) for m in parse_port_maps(port_maps)}
    conflicts = []
    seen = set()
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        proto = 'tcp' if parts[0].startswith('tcp') else ('udp' if parts[0].startswith('udp') else '')
        if not proto:
            continue
        m = re.search(r':(\d+)$', parts[4])
        if not m:
            continue
        port = int(m.group(1))
        if port in listen_ports and (proto, port) not in seen:
            seen.add((proto, port))
            proc = re.search(r'users:\(\("([^"]+)"', line)
            conflicts.append({'proto': proto, 'port': port, 'process': proc.group(1) if proc else 'unknown'})
    return conflicts


def probe_downstream(target_ip, port_maps, timeout=2.0):
    target = _validate_ipv4(target_ip)
    maps = parse_port_maps(port_maps)
    results = []
    seen = set()
    for m in maps:
        rp = m['remote']
        if rp in seen:
            continue
        seen.add(rp)
        t0 = time.monotonic()
        try:
            sock = socket.create_connection((target, rp), timeout=timeout)
            ms = round((time.monotonic() - t0) * 1000.0, 1)
            sock.close()
            results.append({'listen': m['listen'], 'remote': '{}:{}'.format(target, rp),
                            'label': m['label'], 'reachable': True, 'rtt_ms': ms})
        except OSError as exc:
            results.append({'listen': m['listen'], 'remote': '{}:{}'.format(target, rp),
                            'label': m['label'], 'reachable': False, 'error': str(exc)})
    return results


def parse_port_maps(raw_maps):
    if not raw_maps:
        raise Error('请至少提供一组端口映射（格式：--map 本地端口:远端端口[:标签]）')
    parsed = []
    seen = set()
    for entry in raw_maps:
        if isinstance(entry, dict):
            listen = int(entry['listen'])
            remote = int(entry['remote'])
            label = str(entry.get('label') or 'port-{}'.format(listen))
        else:
            parts = str(entry).strip().split(':')
            if len(parts) not in (2, 3):
                raise Error('端口映射格式应为 本地端口:远端端口[:标签]，收到：{}'.format(entry))
            listen, remote = int(parts[0]), int(parts[1])
            label = parts[2] if len(parts) == 3 and parts[2] else 'port-{}'.format(listen)
        if not (1 <= listen <= 65535 and 1 <= remote <= 65535):
            raise Error('端口超出 1-65535 范围：{}:{}'.format(listen, remote))
        if listen in seen:
            raise Error('重复的监听端口：{}'.format(listen))
        seen.add(listen)
        parsed.append({'listen': listen, 'remote': remote, 'label': label})
    return parsed


def render_nft(target_ip, port_maps, enable_cve_shield=True):
    target = _validate_ipv4(target_ip)
    maps = parse_port_maps(port_maps)
    rports = ', '.join(str(m['remote']) for m in maps)
    lines = ['table ip {} {{'.format(TABLE_NAME)]
    if enable_cve_shield:
        lines += [
            '    chain raw_in {',
            '        type filter hook prerouting priority raw; policy accept;',
            '        ip protocol tcp ip hdrlength > 5 counter drop',
            '    }',
        ]
    lines += ['    chain prerouting {', '        type nat hook prerouting priority dstnat; policy accept;']
    for m in maps:
        lines.append('        tcp dport {} counter dnat to {}:{}'.format(m['listen'], target, m['remote']))
        lines.append('        udp dport {} counter dnat to {}:{}'.format(m['listen'], target, m['remote']))
    lines += [
        '    }',
        '    chain postrouting {',
        '        type nat hook postrouting priority srcnat; policy accept;',
        '        ip daddr {} tcp dport {{ {} }} counter masquerade'.format(target, rports),
        '        ip daddr {} udp dport {{ {} }} counter masquerade'.format(target, rports),
        '    }',
        '}',
        '',
    ]
    return '\n'.join(lines)


def render_service():
    return (
        '[Unit]\n'
        'Description=Kernel L4 nftables MPTCP/UDP Relay Forwarding\n'
        'After=network-online.target\n'
        'Wants=network-online.target\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        'ExecStart=/bin/sh -c "nft delete table ip {t} 2>/dev/null || true; nft -f {p}"\n'
        'ExecReload=/bin/sh -c "nft delete table ip {t} 2>/dev/null || true; nft -f {p}"\n'
        'ExecStop=/bin/sh -c "nft delete table ip {t} 2>/dev/null || true"\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
    ).format(t=TABLE_NAME, p=NFT_PATH)


def _save_text(ctx, path, text):
    target = ctx.path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic(target, text)


def apply(ctx, target_ip, port_maps, enable_cve_shield=True, dry_run=False, probe=False):
    target = _validate_ipv4(target_ip)
    maps = parse_port_maps(port_maps)
    nft_text = render_nft(target, maps, enable_cve_shield=enable_cve_shield)
    svc_text = render_service()
    conflicts = detect_port_conflicts(ctx, maps)
    settings = {
        'target_ip': target,
        'port_maps': maps,
        'enable_cve_shield': bool(enable_cve_shield),
    }
    if dry_run:
        return {
            'mptcp_view': True,
            'action': 'apply',
            'dry_run': True,
            'settings': settings,
            'conflicts': conflicts,
            'nft_preview': nft_text,
        }
    ctx.require_root()
    if not shutil.which('nft'):
        raise Error('未检测到 nft 命令，请先安装 nftables（apt install -y nftables）')
    _save_text(ctx, SYSCTL_PATH, 'net.ipv4.ip_forward = 1\n')
    _save_text(ctx, NFT_PATH, nft_text)
    _save_text(ctx, SERVICE_PATH, svc_text)
    write_json(ctx.path(STATE_PATH), settings)

    run(['sysctl', '-w', 'net.ipv4.ip_forward=1'], check=True)
    run(['nft', 'delete', 'table', 'ip', TABLE_NAME], check=False)
    run(['nft', '-f', NFT_PATH], check=True)
    if detect(ctx)['init'] == 'systemd':
        run(['systemctl', 'daemon-reload'], check=False)
        service(ctx, SERVICE_NAME, 'enable', check=False)
        service(ctx, SERVICE_NAME, 'restart', check=True)
    ctx.event('mptcp.apply', target_ip=target, ports=[m['listen'] for m in maps])
    result = status(ctx)
    result['action'] = 'apply'
    result['conflicts'] = conflicts
    if probe:
        result['probes'] = probe_downstream(target, maps)
    return result


def add_maps(ctx, raw_maps, target_ip=None, enable_cve_shield=None, dry_run=False, probe=False):
    saved = load_relay_settings(ctx) or {}
    target = target_ip or saved.get('target_ip')
    if not target:
        raise Error('尚未配置下游目标 IP，首次添加请指定 --target <IPv4>')
    shield = saved.get('enable_cve_shield', True) if enable_cve_shield is None else bool(enable_cve_shield)
    merged = {}
    order = []
    for item in (saved.get('port_maps') or []):
        listen = int(item['listen'])
        merged[listen] = dict(item)
        order.append(listen)
    for item in parse_port_maps(raw_maps):
        listen = item['listen']
        if listen not in merged:
            order.append(listen)
        merged[listen] = item
    maps = [merged[p] for p in order]
    res = apply(ctx, target, maps, enable_cve_shield=shield, dry_run=dry_run, probe=probe)
    res['action'] = 'add'
    return res


def remove_ports(ctx, ports, dry_run=False):
    saved = load_relay_settings(ctx)
    if not saved or not saved.get('port_maps'):
        raise Error('当前未配置任何 MPTCP 端口映射')
    drop_set = set()
    for p in ports:
        num = int(str(p).strip())
        if not (1 <= num <= 65535):
            raise Error('无效端口：{}'.format(p))
        drop_set.add(num)
    kept = [m for m in saved['port_maps'] if int(m['listen']) not in drop_set]
    if len(kept) == len(saved['port_maps']):
        raise Error('未找到匹配的本地监听端口：{}'.format(', '.join(str(x) for x in sorted(drop_set))))
    if not kept:
        raise Error('删除后已无剩余映射；如需彻底关闭请执行 wz mptcp disable')
    res = apply(ctx, saved['target_ip'], kept, enable_cve_shield=saved.get('enable_cve_shield', True), dry_run=dry_run)
    res['action'] = 'remove'
    res['removed_ports'] = sorted(drop_set)
    return res


def check(ctx, target_ip=None, port_maps=None, timeout=2.0):
    saved = load_relay_settings(ctx) or {}
    target = target_ip or saved.get('target_ip')
    maps = port_maps or saved.get('port_maps')
    if not target or not maps:
        raise Error('尚未配置本机 MPTCP 转发，无法执行自检（请先启用或传入 --target 与 --map）')
    parsed = parse_port_maps(maps)
    return {
        'mptcp_view': True,
        'action': 'check',
        'target_ip': _validate_ipv4(target),
        'conflicts': detect_port_conflicts(ctx, parsed),
        'probes': probe_downstream(target, parsed, timeout=timeout),
    }


def disable(ctx, dry_run=False):
    if dry_run:
        return {'mptcp_view': True, 'action': 'disable', 'dry_run': True}
    ctx.require_root()
    if detect(ctx)['init'] == 'systemd':
        service(ctx, SERVICE_NAME, 'stop', check=False)
        service(ctx, SERVICE_NAME, 'disable', check=False)
    if shutil.which('nft'):
        run(['nft', 'delete', 'table', 'ip', TABLE_NAME], check=False)
    for p in (SERVICE_PATH, NFT_PATH, SYSCTL_PATH, STATE_PATH):
        fp = ctx.path(p)
        if fp.exists():
            fp.unlink()
    if detect(ctx)['init'] == 'systemd':
        run(['systemctl', 'daemon-reload'], check=False)
    ctx.event('mptcp.disable')
    return {
        'mptcp_view': True,
        'action': 'disable',
        'active': False,
        'note': '已停用本机 MPTCP/UDP 转发并清理 nftables 与开机服务（SSH / Realm / QoS 已保留）',
    }


def status(ctx):
    saved = read_json(ctx.path(STATE_PATH), None)
    nft_exists = ctx.path(NFT_PATH).exists()
    ip_fwd = None
    fwd_file = ctx.path('/proc/sys/net/ipv4/ip_forward')
    if fwd_file.exists():
        ip_fwd = fwd_file.read_text(encoding='utf-8', errors='replace').strip() == '1'
    svc_state = 'unknown'
    if detect(ctx)['init'] == 'systemd':
        svc_state = 'active' if service(ctx, SERVICE_NAME, 'is-active').returncode == 0 else 'inactive'
    rules = []
    cve_drops = None
    table_loaded = False
    if ctx.root == ctx.path('/') and shutil.which('nft'):
        res = run(['nft', 'list', 'table', 'ip', TABLE_NAME], check=False)
        if res.returncode == 0:
            table_loaded = True
            for m in re.finditer(
                r'(tcp|udp) dport (\d+) counter packets (\d+) bytes (\d+) dnat to ([0-9.]+):(\d+)',
                res.stdout,
            ):
                rules.append({
                    'proto': m.group(1), 'listen': int(m.group(2)),
                    'packets': int(m.group(3)), 'bytes': int(m.group(4)),
                    'remote': '{}:{}'.format(m.group(5), m.group(6)),
                })
            cm = re.search(r'ip hdrlength > 5 counter packets (\d+) bytes (\d+)', res.stdout)
            if cm:
                cve_drops = {'packets': int(cm.group(1)), 'bytes': int(cm.group(2))}
    return {
        'mptcp_view': True,
        'action': 'status',
        'active': bool(table_loaded or (svc_state == 'active' and nft_exists)),
        'service': svc_state,
        'ip_forward': ip_fwd,
        'table_loaded': table_loaded,
        'cve_shield': cve_drops,
        'settings': saved,
        'rules': rules,
        'backend': backend_status(ctx, nested=True),
    }


def _parse_relay_ips(raw_ips):
    if not raw_ips:
        raise Error('请至少提供 1 个前置公网 IPv4（格式：--relay <IPv4>）')
    ips = []
    seen = set()
    for raw in raw_ips:
        for part in str(raw).split(','):
            part = part.strip()
            if not part:
                continue
            ip = _validate_ipv4(part)
            if ip not in seen:
                seen.add(ip)
                ips.append(ip)
    if not ips:
        raise Error('未解析到有效的前置 IPv4 地址')
    return ips


def render_backend_sysctl(enable_stability=True):
    lines = [
        '# Managed by vps-toolkit (MPTCP backend)',
        'net.mptcp.enabled = 1',
        'net.mptcp.pm_type = 0',
    ]
    if enable_stability:
        lines += [
            '# Prevent single-subflow MSS collapse / stall deadlock',
            'net.ipv4.tcp_mtu_probing = 0',
            'net.ipv4.tcp_min_snd_mss = 536',
            'net.ipv4.tcp_retries2 = 8',
            'net.mptcp.stale_loss_cnt = 2',
            'net.core.rmem_max = 8388608',
            'net.core.wmem_max = 8388608',
            'net.ipv4.tcp_rmem = 4096 131072 8388608',
            'net.ipv4.tcp_wmem = 4096 131072 8388608',
        ]
    return '\n'.join(lines) + '\n'


def render_backend_service(relay_ips, subflows=None):
    ips = _parse_relay_ips(relay_ips)
    sf = int(subflows) if subflows else min(max(len(ips) + 1, 2), 8)
    if not (1 <= sf <= 8):
        raise Error('subflows 超出内核允许范围（1-8）：{}'.format(sf))
    add_cmds = '; '.join('ip mptcp endpoint add {} signal'.format(ip) for ip in ips)
    exec_start = 'ip mptcp endpoint flush; ip mptcp limits set add_addr_accepted 0 subflows {}; {}'.format(sf, add_cmds)
    return (
        '[Unit]\n'
        'Description=MPTCP Backend Signal Endpoints and Limits\n'
        'After=network-online.target\n'
        'Wants=network-online.target\n\n'
        '[Service]\n'
        'Type=oneshot\n'
        'RemainAfterExit=yes\n'
        'ExecStart=/bin/sh -c "{start}"\n'
        'ExecReload=/bin/sh -c "{start}"\n'
        'ExecStop=/bin/sh -c "ip mptcp endpoint flush 2>/dev/null || true"\n\n'
        '[Install]\n'
        'WantedBy=multi-user.target\n'
    ).format(start=exec_start)


def backend_apply(ctx, relay_ips, enable_stability=True, subflows=None, dry_run=False):
    ips = _parse_relay_ips(relay_ips)
    sf = int(subflows) if subflows else min(max(len(ips) + 1, 2), 8)
    sysctl_text = render_backend_sysctl(enable_stability=enable_stability)
    svc_text = render_backend_service(ips, subflows=sf)
    settings = {'relay_ips': ips, 'subflows': sf, 'enable_stability': bool(enable_stability)}
    if dry_run:
        return {
            'mptcp_view': True,
            'action': 'backend_apply',
            'dry_run': True,
            'settings': settings,
            'sysctl_preview': sysctl_text,
            'service_preview': svc_text,
        }
    ctx.require_root()
    if not ctx.path('/proc/sys/net/mptcp/enabled').exists():
        raise Error('当前内核不支持 MPTCP（缺少 /proc/sys/net/mptcp/enabled，请升级至 Linux 5.10+ 内核）')
    if not shutil.which('ip'):
        raise Error('未检测到 ip 命令（iproute2）')
    _save_text(ctx, BACKEND_SYSCTL_PATH, sysctl_text)
    _save_text(ctx, BACKEND_SERVICE_PATH, svc_text)
    write_json(ctx.path(BACKEND_STATE_PATH), settings)
    run(['sysctl', '-e', '-p', BACKEND_SYSCTL_PATH], check=False)
    run(['sysctl', '-w', 'net.mptcp.enabled=1'], check=True)
    run(['ip', 'mptcp', 'endpoint', 'flush'], check=False)
    run(['ip', 'mptcp', 'limits', 'set', 'add_addr_accepted', '0', 'subflows', str(sf)], check=True)
    for ip in ips:
        run(['ip', 'mptcp', 'endpoint', 'add', ip, 'signal'], check=True)
    if detect(ctx)['init'] == 'systemd':
        run(['systemctl', 'daemon-reload'], check=False)
        service(ctx, BACKEND_SERVICE_NAME, 'enable', check=False)
        service(ctx, BACKEND_SERVICE_NAME, 'restart', check=True)
    ctx.event('mptcp.backend.apply', relays=ips, subflows=sf)
    result = backend_status(ctx)
    result['action'] = 'backend_apply'
    return result


def backend_disable(ctx, dry_run=False):
    if dry_run:
        return {'mptcp_view': True, 'action': 'backend_disable', 'dry_run': True}
    ctx.require_root()
    if detect(ctx)['init'] == 'systemd':
        service(ctx, BACKEND_SERVICE_NAME, 'stop', check=False)
        service(ctx, BACKEND_SERVICE_NAME, 'disable', check=False)
    if shutil.which('ip'):
        run(['ip', 'mptcp', 'endpoint', 'flush'], check=False)
    for p in (BACKEND_SERVICE_PATH, BACKEND_SYSCTL_PATH, BACKEND_STATE_PATH):
        fp = ctx.path(p)
        if fp.exists():
            fp.unlink()
    if detect(ctx)['init'] == 'systemd':
        run(['systemctl', 'daemon-reload'], check=False)
    ctx.event('mptcp.backend.disable')
    return {
        'mptcp_view': True,
        'action': 'backend_disable',
        'active': False,
        'note': '已停用本机 MPTCP 落地端端点广播并清理开机服务与调优配置',
    }


def backend_status(ctx, nested=False):
    saved = load_backend_settings(ctx)
    mptcp_file = ctx.path('/proc/sys/net/mptcp/enabled')
    mptcp_enabled = None
    if mptcp_file.exists():
        mptcp_enabled = mptcp_file.read_text(encoding='utf-8', errors='replace').strip() == '1'
    svc_state = 'unknown'
    if detect(ctx)['init'] == 'systemd':
        svc_state = 'active' if service(ctx, BACKEND_SERVICE_NAME, 'is-active').returncode == 0 else 'inactive'
    limits_out = ''
    endpoints = []
    if ctx.root == ctx.path('/') and shutil.which('ip'):
        r_lim = run(['ip', 'mptcp', 'limits', 'show'], check=False)
        if r_lim.returncode == 0:
            limits_out = ' '.join(r_lim.stdout.split())
        r_ep = run(['ip', 'mptcp', 'endpoint', 'show'], check=False)
        if r_ep.returncode == 0:
            endpoints = [line.strip() for line in r_ep.stdout.splitlines() if line.strip()]
    active = bool(endpoints or (svc_state == 'active' and saved))
    data = {
        'active': active,
        'service': svc_state,
        'mptcp_enabled': mptcp_enabled,
        'limits': limits_out,
        'endpoints': endpoints,
        'settings': saved,
        'stability_configured': ctx.path(BACKEND_SYSCTL_PATH).exists(),
    }
    if not nested:
        data['mptcp_view'] = True
        data['action'] = 'backend_status'
    return data


def guide(ctx):
    relay = load_relay_settings(ctx)
    backend = load_backend_settings(ctx)
    relay_ips = (backend or {}).get('relay_ips') or ['198.51.100.11', '198.51.100.12']
    sf = max(len(relay_ips), 2)
    sample_port = (relay.get('port_maps') or [{}])[0].get('listen', 20001) if relay else 20001
    return {
        'mptcp_view': True,
        'action': 'guide',
        'steps': [
            {
                'role': '1. 前置机（可多台，L4 透传不解包）',
                'cmd': 'sudo wz mptcp apply --target 203.0.113.10 --map {}:30001'.format(sample_port),
                'note': '多台前置都映射同一个本地端口（如 {}）指向下游同一目标端口，以便客户端 ADD_ADDR 自动建子流。'.format(sample_port),
            },
            {
                'role': '2. 落地机（广播所有前置公网 IP + 防死锁调优）',
                'cmd': 'sudo wz mptcp backend apply ' + ' '.join('--relay ' + ip for ip in relay_ips),
                'note': '监听程序需开启 MPTCP（如 shadowsocks-rust / Go mptcp-relay），内核需 Linux 5.10+。',
            },
            {
                'role': '3. 客户端 / 软路由（OpenWrt / Linux）',
                'cmd': 'sysctl -w net.mptcp.enabled=1 && ip mptcp limits set add_addr_accepted {n} subflows {n}'.format(n=sf),
                'note': '代理节点配置开启 mptcp: true；建议同步关闭 tcp_mtu_probing=0 并设置 tcp_min_snd_mss=536 防止弱子流死锁。',
            },
        ],
    }
