"""Generic kernel L4 nftables MPTCP/UDP relay forwarding + TCP IP-options drop shield."""
import ipaddress
import re
import shutil
from .core import Error, atomic, read_json, run, write_json
from .platform import detect, service

STATE_PATH = '/etc/vps-toolkit/mptcp-fwd.json'
NFT_PATH = '/etc/nftables.d/mptcp-fwd.nft'
SYSCTL_PATH = '/etc/sysctl.d/99-mptcp-fwd.conf'
SERVICE_NAME = 'mptcp-fwd.service'
SERVICE_PATH = '/etc/systemd/system/' + SERVICE_NAME
TABLE_NAME = 'mptcp_fwd'


def _validate_ipv4(addr):
    try:
        ip = ipaddress.IPv4Address(str(addr).strip())
    except Exception:
        raise Error('无效的 IPv4 地址：{}'.format(addr))
    return str(ip)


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


def apply(ctx, target_ip, port_maps, enable_cve_shield=True, dry_run=False):
    target = _validate_ipv4(target_ip)
    maps = parse_port_maps(port_maps)
    nft_text = render_nft(target, maps, enable_cve_shield=enable_cve_shield)
    svc_text = render_service()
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
    return result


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
    }
