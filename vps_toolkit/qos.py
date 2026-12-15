"""Anti-throttling QoS suite: CAKE dynamic pacing, nftables shield, sysctl & Realm tuning."""
import json
import math
import os
from pathlib import Path
import re
import sys
from .core import Error, atomic, configuration, read_json, save_config, write_json
from .platform import detect, service
from .qos_templates import (
    DEFAULT_QOS,
    render_antithrottle_sysctl,
    render_initcwnd_script,
    render_initcwnd_service,
    render_limit_script,
    render_limit_service,
    render_qos_guard_service,
    render_qos_shield_loader,
    render_qos_shield_nft,
    render_qos_shield_service,
    render_realm_dropin,
    render_tcpfit_sysctl,
)

ASSETS = Path(__file__).resolve().parent / 'assets'
HHMM_RE = re.compile(r'^(?:[01]\d|2[0-3]):[0-5]\d$')


def validate(raw=None):
    cfg = dict(DEFAULT_QOS)
    if raw:
        cfg.update(raw)
    for key in ('normal_mbps', 'step1_mbps', 'step2_mbps', 'step3_mbps',
                'peak_normal_mbps', 'peak_step1_mbps', 'peak_step2_mbps', 'peak_step3_mbps',
                'cake_rtt_ms', 'udp_limit_mbps', 'udp_burst_kbytes',
                'conn_limit', 'syn_rate', 'syn_burst', 'step1_min_hold_sec', 'step2_min_hold_sec', 'step3_min_hold_sec',
                'retrans_window_sec', 'retrans_min_outsegs', 'retrans_trigger_hold_sec',
                'conn_soft_max', 'conn_target', 'conn_idle_sec', 'conn_check_interval_sec'):
        value = cfg.get(key)
        if type(value) is not int or value <= 0:
            raise Error('防限速参数 {} 须为正整数'.format(key))
    if not (cfg['step3_mbps'] <= cfg['step2_mbps'] <= cfg['step1_mbps'] <= cfg['normal_mbps'] <= 10000):
        raise Error('非高峰四档须满足 step3 ≤ step2 ≤ step1 ≤ normal ≤ 10000 Mbps')
    if not (cfg['peak_step3_mbps'] <= cfg['peak_step2_mbps'] <= cfg['peak_step1_mbps'] <= cfg['peak_normal_mbps'] <= 10000):
        raise Error('晚高峰四档须满足 peak_step3 ≤ peak_step2 ≤ peak_step1 ≤ peak_normal ≤ 10000 Mbps')
    for key in ('peak_start', 'peak_end'):
        if not isinstance(cfg.get(key), str) or not HHMM_RE.match(cfg[key]):
            raise Error('晚高峰时间 {} 须为 HH:MM 格式'.format(key))
    for key in ('peak_enabled', 'retrans_enabled', 'conn_guard_enabled'):
        if type(cfg.get(key)) is not bool:
            raise Error('{} 须为布尔值'.format(key))
    if cfg['conn_target'] >= cfg['conn_soft_max']:
        raise Error('空闲连接回收目标 conn_target 须小于触发上限 conn_soft_max')
    for key in ('retrans_trigger_pct', 'retrans_clear_pct', 'retrans_min_tx_15s_mbps'):
        value = cfg.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise Error('{} 须为有限非负数'.format(key))
    if cfg['retrans_clear_pct'] >= cfg['retrans_trigger_pct']:
        raise Error('重传解除阈值须小于触发阈值')
    return cfg


def load_settings(ctx):
    stored = read_json(ctx.path('/etc/qos-guard.json'), None)
    cfg = configuration(ctx).get('qos')
    merged = dict(DEFAULT_QOS)
    if isinstance(cfg, dict):
        merged.update(cfg)
    if isinstance(stored, dict):
        merged.update(stored)
    return validate(merged)


def _live_tune_realm(ctx):
    result = ctx.execute(['pidof', 'realm'])
    if result.returncode != 0 or not result.stdout.strip():
        return {'tuned': False, 'reason': '未发现运行中的 realm 进程（已写入持久化配置）'}
    pid = result.stdout.strip().split()[0]
    ctx.execute(['prlimit', '--pid', pid, '--nofile=1048576:1048576'])
    ctx.execute(['renice', '-n', '-10', '-p', pid])
    return {'tuned': True, 'pid': pid, 'nofile': 1048576, 'nice': -10}


def apply(ctx, overrides=None, enable_shield=True, enable_sysctl=True, enable_realm_tuning=True, dry_run=False, reset_defaults=False):
    cfg = validate(DEFAULT_QOS) if reset_defaults else load_settings(ctx)
    if overrides:
        cfg = validate(dict(cfg, **{k: v for k, v in overrides.items() if v is not None}))
    plan_files = [
        '/etc/qos-guard.json',
        '/usr/local/bin/limit-200mbps.sh',
        '/usr/local/bin/qos-guard.py',
        '/etc/systemd/system/limit-200mbps.service',
        '/etc/systemd/system/qos-guard.service',
    ]
    if enable_shield:
        plan_files += ['/etc/nftables.d/qos-shield.nft', '/usr/local/bin/qos-shield-load.sh',
                       '/etc/systemd/system/qos-shield.service']
    if enable_sysctl:
        plan_files += ['/etc/sysctl.d/99-tcpfit.conf', '/etc/sysctl.d/99-z-antithrottle.conf',
                       '/etc/modules-load.d/nf_conntrack.conf', '/usr/local/sbin/tcpfit-initcwnd.sh',
                       '/etc/systemd/system/tcpfit-initcwnd.service']
    if enable_realm_tuning:
        plan_files.append('/etc/systemd/system/realm.service.d/10-tuning.conf')
    if dry_run:
        return {'qos_action': 'apply', 'dry_run': True, 'settings': cfg, 'files': plan_files,
                'components': {'cake_guard': True, 'nft_shield': enable_shield,
                               'sysctl_tuning': enable_sysctl, 'realm_tuning': enable_realm_tuning},
                'note': '仅预览防限速部署计划，未写入磁盘或改动系统服务；全程无 HTTP/HTTPS/TLS 监听。'}

    ctx.require_root()
    init = detect(ctx)['init']
    python_bin = sys.executable or '/usr/bin/python3'
    guard_src = (ASSETS / 'qos-guard.py').read_text(encoding='utf-8')
    atomic(ctx.path('/etc/qos-guard.json'), json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', 0o644)
    atomic(ctx.path('/usr/local/bin/limit-200mbps.sh'), render_limit_script(cfg['normal_mbps'], cfg['cake_rtt_ms']), 0o755)
    atomic(ctx.path('/usr/local/bin/qos-guard.py'), guard_src, 0o755)
    if init == 'systemd':
        atomic(ctx.path('/etc/systemd/system/limit-200mbps.service'), render_limit_service(cfg['normal_mbps']), 0o644)
        atomic(ctx.path('/etc/systemd/system/qos-guard.service'), render_qos_guard_service(python_bin), 0o644)

    shield_note = '未启用'
    if enable_shield:
        nft_text = render_qos_shield_nft(cfg['udp_limit_mbps'], cfg['udp_burst_kbytes'],
                                         cfg['conn_limit'], cfg['syn_rate'], cfg['syn_burst'])
        atomic(ctx.path('/etc/nftables.d/qos-shield.nft'), nft_text, 0o644)
        atomic(ctx.path('/usr/local/bin/qos-shield-load.sh'), render_qos_shield_loader(), 0o755)
        if init == 'systemd':
            atomic(ctx.path('/etc/systemd/system/qos-shield.service'), render_qos_shield_service(), 0o644)
        shield_note = '已写入独立表 inet qos_shield'

    sysctl_applied = []
    if enable_sysctl:
        has_conntrack = ctx.path('/proc/sys/net/netfilter/nf_conntrack_max').exists()
        atomic(ctx.path('/etc/sysctl.d/99-tcpfit.conf'), render_tcpfit_sysctl(), 0o644)
        atomic(ctx.path('/etc/sysctl.d/99-z-antithrottle.conf'), render_antithrottle_sysctl(has_conntrack), 0o644)
        atomic(ctx.path('/etc/modules-load.d/nf_conntrack.conf'), 'nf_conntrack\n', 0o644)
        atomic(ctx.path('/usr/local/sbin/tcpfit-initcwnd.sh'), render_initcwnd_script(), 0o755)
        if init == 'systemd':
            atomic(ctx.path('/etc/systemd/system/tcpfit-initcwnd.service'), render_initcwnd_service(), 0o644)
        for path in ('/etc/sysctl.d/99-tcpfit.conf', '/etc/sysctl.d/99-z-antithrottle.conf'):
            res = ctx.execute(['sysctl', '-p', path])
            sysctl_applied.append({'file': path, 'ok': res.returncode == 0})
        ctx.execute(['/usr/local/sbin/tcpfit-initcwnd.sh'])

    realm_live = {'tuned': False, 'reason': '未启用'}
    if enable_realm_tuning:
        atomic(ctx.path('/etc/systemd/system/realm.service.d/10-tuning.conf'), render_realm_dropin(), 0o644)
        realm_live = _live_tune_realm(ctx)

    services_state = {}
    if init == 'systemd':
        ctx.execute(['systemctl', 'daemon-reload'], check=True)
        svc_list = ['limit-200mbps.service', 'qos-guard.service']
        if enable_shield:
            svc_list.append('qos-shield.service')
        if enable_sysctl:
            svc_list.append('tcpfit-initcwnd.service')
        for name in svc_list:
            service(ctx, name, 'enable', check=False)
            res = service(ctx, name, 'restart', check=False)
            services_state[name] = 'active' if res.returncode == 0 else (res.stderr.strip() or 'failed')
    else:
        ctx.execute(['/usr/local/bin/limit-200mbps.sh', '{}mbit'.format(cfg['normal_mbps'])])
        if enable_shield:
            ctx.execute(['/usr/local/bin/qos-shield-load.sh'])

    full_config = configuration(ctx)
    full_config['qos'] = cfg
    save_config(ctx, full_config)
    ctx.event('qos.apply', normal_mbps=cfg['normal_mbps'], peak_enabled=cfg['peak_enabled'],
              shield=enable_shield, sysctl=enable_sysctl)
    return {
        'qos_action': 'apply', 'applied': True, 'settings': cfg, 'files': plan_files,
        'services': services_state, 'shield': shield_note, 'sysctl': sysctl_applied,
        'realm_tuning': realm_live,
        'note': '全套防限速规则已生效（无 ifb0、无 HTTP/HTTPS/TLS 监听、不中断现有 Realm 连接）。',
    }


def status(ctx):
    cfg = load_settings(ctx)
    live = read_json(ctx.path('/run/qos-guard/status.json'), None)
    init = detect(ctx)['init']
    svc_names = ('limit-200mbps.service', 'qos-guard.service', 'qos-shield.service', 'tcpfit-initcwnd.service')
    services_state = {}
    for name in svc_names:
        if init == 'systemd':
            res = service(ctx, name, 'is-active')
            services_state[name] = res.stdout.strip() or ('active' if res.returncode == 0 else 'inactive')
        else:
            services_state[name] = 'non-systemd'
    qdisc = ''
    route = ctx.execute(['ip', '-o', 'route', 'show', 'default'])
    iface = None
    if route.returncode == 0:
        tokens = route.stdout.split()
        for idx, tok in enumerate(tokens):
            if tok == 'dev' and idx + 1 < len(tokens):
                iface = tokens[idx + 1]
                break
    if iface:
        qres = ctx.execute(['tc', 'qdisc', 'show', 'dev', iface])
        qdisc = qres.stdout.strip() if qres.returncode == 0 else ''
    shield = ctx.execute(['nft', 'list', 'table', 'inet', 'qos_shield'])
    shield_out = shield.stdout.strip() if shield.returncode == 0 else '未加载'
    listeners = ctx.execute(['ss', '-tulpn'])
    web_ports = []
    if listeners.returncode == 0:
        for line in listeners.stdout.splitlines():
            if re.search(r':(80|443|8080|8443)\b', line):
                web_ports.append(line.strip())
    return {
        'qos_view': True,
        'settings': cfg,
        'live_guard': live,
        'services': services_state,
        'iface': iface,
        'qdisc': qdisc,
        'nft_shield': shield_out,
        'web_tls_listeners': web_ports,
        'web_tls_clean': len(web_ports) == 0,
        'note': '纯内核 CAKE + nftables 防限速；严禁 ifb0，严禁开放 80/443 等 Web/TLS 监听端口。',
    }


def disable(ctx):
    ctx.require_root()
    init = detect(ctx)['init']
    stopped = {}
    if init == 'systemd':
        for name in ('qos-guard.service', 'limit-200mbps.service', 'qos-shield.service'):
            service(ctx, name, 'stop')
            service(ctx, name, 'disable')
            stopped[name] = 'disabled'
    limit_bin = ctx.path('/usr/local/bin/limit-200mbps.sh')
    if limit_bin.exists():
        ctx.execute(['/usr/local/bin/limit-200mbps.sh', 'off'])
    shield_bin = ctx.path('/usr/local/bin/qos-shield-load.sh')
    if shield_bin.exists():
        ctx.execute(['/usr/local/bin/qos-shield-load.sh', 'off'])
    ctx.event('qos.disable')
    return {
        'qos_action': 'disable',
        'disabled': True,
        'services': stopped,
        'note': '已停用 CAKE 动态限速与 nftables 防护表；SSH、Realm 转发规则及流量账本均完整保留。',
    }
