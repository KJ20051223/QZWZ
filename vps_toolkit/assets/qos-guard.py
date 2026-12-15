#!/usr/bin/env python3
"""Managed by vps-toolkit: Dynamic stepped CAKE QoS guard.

Features:
- Stepped egress CAKE pacing (normal -> step1 -> step2) with hysteresis recovery
- Beijing (Asia/Shanghai) peak-hour automatic tightening (19:30-23:30)
- 30s sliding TCP retransmission anomaly detection and proactive step-down
- Zero network sockets (only /sys/class/net, /proc/net/snmp, and tc)
"""
import collections
import datetime as dt
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

CONFIG_PATH = Path('/etc/qos-guard.json')
STATUS_DIR = Path('/run/qos-guard')
STATUS_PATH = STATUS_DIR / 'status.json'
LIMIT_SCRIPT = '/usr/local/bin/limit-200mbps.sh'
BJ_TZ = dt.timezone(dt.timedelta(hours=8))

DEFAULTS = {
    'normal_mbps': 150, 'step1_mbps': 85, 'step2_mbps': 50, 'step3_mbps': 32,
    'peak_enabled': True, 'peak_start': '19:30', 'peak_end': '23:30',
    'peak_normal_mbps': 110, 'peak_step1_mbps': 65, 'peak_step2_mbps': 40, 'peak_step3_mbps': 25,
    'sample_interval_sec': 1.0,
    'step1_trigger_45s_mbps': 65.0, 'peak_step1_trigger_45s_mbps': 50.0,
    'step1_fast_15s_mbps': 110.0, 'peak_step1_fast_15s_mbps': 85.0,
    'step1_fast_45s_mbps': 55.0, 'peak_step1_fast_45s_mbps': 42.0,
    'step2_trigger_60s_mbps': 60.0, 'peak_step2_trigger_60s_mbps': 48.0,
    'step2_trigger_5m_mbps': 50.0, 'peak_step2_trigger_5m_mbps': 38.0,
    'step3_trigger_10m_mbps': 42.0, 'peak_step3_trigger_10m_mbps': 32.0,
    'step3_min_hold_sec': 180, 'step2_min_hold_sec': 120, 'step1_min_hold_sec': 90,
    'step3_to_step2_5m_mbps': 28.0, 'peak_step3_to_step2_5m_mbps': 22.0,
    'step2_to_step1_60s_mbps': 38.0, 'peak_step2_to_step1_60s_mbps': 30.0,
    'step1_to_normal_60s_mbps': 45.0, 'peak_step1_to_normal_60s_mbps': 35.0,
    'step1_to_normal_15s_mbps': 55.0, 'peak_step1_to_normal_15s_mbps': 42.0,
    'retrans_enabled': True, 'retrans_window_sec': 30,
    'retrans_min_tx_15s_mbps': 8.0, 'retrans_min_outsegs': 500,
    'retrans_trigger_pct': 8.0, 'retrans_trigger_hold_sec': 15,
    'retrans_clear_pct': 3.0,
    'conn_guard_enabled': True, 'conn_soft_max': 46,
    'conn_target': 36, 'conn_idle_sec': 30, 'conn_check_interval_sec': 15,
}

IDLE_MS_RE = re.compile(r'\b(?:lastsnd|lastrcv):(\d+)\b')

running = True


def log(msg):
    ts = dt.datetime.now(BJ_TZ).strftime('%Y-%m-%d %H:%M:%S+08')
    print('[{}] {}'.format(ts, msg), flush=True)


def load_config():
    cfg = dict(DEFAULTS)
    try:
        if CONFIG_PATH.exists():
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding='utf-8')))
    except Exception as exc:
        log('WARN: failed to parse {}: {}, using defaults'.format(CONFIG_PATH, exc))
    return cfg


def parse_hhmm(value):
    hour, minute = value.strip().split(':')
    return int(hour) * 60 + int(minute)


def is_peak_now(cfg):
    now_bj = dt.datetime.now(BJ_TZ)
    bj_str = now_bj.strftime('%Y-%m-%dT%H:%M:%S+08:00')
    if not cfg.get('peak_enabled', True):
        return False, bj_str
    cur_m = now_bj.hour * 60 + now_bj.minute
    start_m = parse_hhmm(cfg['peak_start'])
    end_m = parse_hhmm(cfg['peak_end'])
    peak = (start_m <= cur_m < end_m) if start_m <= end_m else (cur_m >= start_m or cur_m < end_m)
    return peak, bj_str


def detect_iface():
    out = subprocess.check_output(['ip', '-o', 'route', 'show', 'default'], text=True)
    tokens = out.split()
    for i, token in enumerate(tokens):
        if token == 'dev' and i + 1 < len(tokens):
            return tokens[i + 1]
    raise RuntimeError('No default route interface found')


def read_bytes(iface):
    base = Path('/sys/class/net/{}/statistics'.format(iface))
    rx = int((base / 'rx_bytes').read_text().strip())
    tx = int((base / 'tx_bytes').read_text().strip())
    return rx, tx


def read_tcp_snmp():
    headers = None
    with open('/proc/net/snmp', 'r', encoding='utf-8') as handle:
        for line in handle:
            if line.startswith('Tcp: '):
                parts = line.split()
                if headers is None:
                    headers = parts
                else:
                    kv = dict(zip(headers, parts))
                    return int(kv.get('OutSegs', 0)), int(kv.get('RetransSegs', 0))
    return 0, 0


def apply_egress_rate(rate_mbps):
    try:
        subprocess.run(
            [LIMIT_SCRIPT, 'set-egress', '{}mbit'.format(int(rate_mbps))],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=5,
        )
        return True
    except Exception as exc:
        log('ERROR: failed to set egress rate {}mbit: {}'.format(rate_mbps, exc))
        return False


def ensure_cake(iface, current_mbps, base_mbps):
    try:
        out = subprocess.check_output(['tc', 'qdisc', 'show', 'dev', iface, 'root'], text=True, timeout=5)
        if 'qdisc cake' not in out:
            log('WARN: CAKE qdisc missing, restoring baseline and current tier')
            subprocess.run([LIMIT_SCRIPT, '{}mbit'.format(int(base_mbps))], check=False, timeout=5)
            if current_mbps != base_mbps:
                apply_egress_rate(current_mbps)
    except Exception as exc:
        log('WARN: qdisc check error: {}'.format(exc))


def _split_endpoint(ep):
    if ep.startswith('[') and ']:' in ep:
        host, port = ep.rsplit(':', 1)
        return host.strip('[]'), port
    if ':' not in ep:
        return ep, ''
    return ep.rsplit(':', 1)


def _is_loopback(ip):
    raw = ip.lower()
    if raw.startswith('::ffff:'):
        raw = raw[7:]
    return raw.startswith('127.') or raw == '::1'


def parse_established_tcp(text):
    conns = []
    cur = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if line[0].isspace():
            if cur is not None:
                vals = [int(m) for m in IDLE_MS_RE.findall(line)]
                if vals:
                    cur['idle_ms'] = min(vals)
            continue
        parts = line.split()
        if len(parts) < 4:
            cur = None
            continue
        lip, lport = _split_endpoint(parts[2])
        pip, pport = _split_endpoint(parts[3])
        if _is_loopback(lip) or _is_loopback(pip):
            cur = None
            continue
        cur = {'lip': lip, 'lport': lport, 'pip': pip, 'pport': pport, 'idle_ms': 0}
        conns.append(cur)
    return conns


def run_conn_guard(cfg):
    try:
        out = subprocess.check_output(['ss', '-tinH', 'state', 'established'], text=True, timeout=5)
    except Exception:
        return 0, 0
    conns = parse_established_tcp(out)
    total = len(conns)
    soft_max = int(cfg.get('conn_soft_max', 46))
    target = int(cfg.get('conn_target', 36))
    idle_ms_min = int(cfg.get('conn_idle_sec', 30)) * 1000
    if not cfg.get('conn_guard_enabled', True) or total <= soft_max:
        return total, 0
    cands = [c for c in conns if c['lport'] != '22' and c['pport'] != '22' and c['idle_ms'] >= idle_ms_min]
    cands.sort(key=lambda c: c['idle_ms'], reverse=True)
    reaped = 0
    for item in cands[:max(0, total - target)]:
        lfmt = '[{}]'.format(item['lip']) if ':' in item['lip'] else item['lip']
        pfmt = '[{}]'.format(item['pip']) if ':' in item['pip'] else item['pip']
        res = subprocess.run(
            ['ss', '-K', 'src', lfmt, 'sport', '=', ':' + item['lport'],
             'dst', pfmt, 'dport', '=', ':' + item['pport']],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=False,
        )
        if res.returncode == 0:
            reaped += 1
    if reaped > 0:
        log('CONN GUARD: tcp {} -> {} (reaped {} idle >={}s)'.format(
            total, max(0, total - reaped), reaped, int(cfg.get('conn_idle_sec', 30))))
    return max(0, total - reaped), reaped


def write_status(data):
    try:
        STATUS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        os.replace(str(tmp), str(STATUS_PATH))
    except Exception:
        pass


def handle_sig(signum, _frame):
    global running
    log('Received signal {}, exiting...'.format(signum))
    running = False


def avg_last(buf, n):
    if not buf:
        return 0.0
    items = list(buf)[-n:]
    return sum(items) / len(items)


def profile_params(cfg, peak):
    p = 'peak_' if peak else ''
    return {
        'rates': {
            'normal': int(cfg[p + 'normal_mbps']),
            'step1': int(cfg[p + 'step1_mbps']),
            'step2': int(cfg[p + 'step2_mbps']),
            'step3': int(cfg.get(p + 'step3_mbps', DEFAULTS[p + 'step3_mbps'])),
        },
        's1_45': float(cfg[p + 'step1_trigger_45s_mbps']),
        's1_f15': float(cfg[p + 'step1_fast_15s_mbps']),
        's1_f45': float(cfg[p + 'step1_fast_45s_mbps']),
        's2_60': float(cfg[p + 'step2_trigger_60s_mbps']),
        's2_5m': float(cfg.get(p + 'step2_trigger_5m_mbps', DEFAULTS[p + 'step2_trigger_5m_mbps'])),
        's3_10m': float(cfg.get(p + 'step3_trigger_10m_mbps', DEFAULTS[p + 'step3_trigger_10m_mbps'])),
        's3_to_s2_5m': float(cfg.get(p + 'step3_to_step2_5m_mbps', DEFAULTS[p + 'step3_to_step2_5m_mbps'])),
        's2_to_s1': float(cfg[p + 'step2_to_step1_60s_mbps']),
        's1_to_n60': float(cfg[p + 'step1_to_normal_60s_mbps']),
        's1_to_n15': float(cfg[p + 'step1_to_normal_15s_mbps']),
    }


def decide_tier(tier, hold, n_samples, tx_15, tx_45, tx_60, tx_5m, tx_10m, pp, cfg, retrans_triggered, retrans_alert, retrans_pct):
    if retrans_triggered:
        if tier == 'normal':
            return 'step1', 'retrans {:.2f}%'.format(retrans_pct)
        if tier == 'step1' and hold >= 45:
            return 'step2', 'persistent retrans {:.2f}%'.format(retrans_pct)
        if tier == 'step2' and hold >= 45:
            return 'step3', 'sustained retrans {:.2f}%'.format(retrans_pct)
    if tier == 'normal':
        if tx_10m >= pp['s3_10m']:
            return 'step3', '10m bucket={:.1f}M'.format(tx_10m)
        if tx_5m >= pp['s2_5m']:
            return 'step2', '5m bucket={:.1f}M'.format(tx_5m)
        if n_samples >= 45 and tx_45 >= pp['s1_45']:
            return 'step1', '45s tx={:.1f}M'.format(tx_45)
        if n_samples >= 15 and tx_15 >= pp['s1_f15'] and tx_45 >= pp['s1_f45']:
            return 'step1', 'burst 15s={:.1f}M 45s={:.1f}M'.format(tx_15, tx_45)
    elif tier == 'step1':
        if tx_10m >= pp['s3_10m']:
            return 'step3', '10m bucket={:.1f}M'.format(tx_10m)
        if tx_5m >= pp['s2_5m']:
            return 'step2', '5m bucket={:.1f}M'.format(tx_5m)
        if hold >= 60 and tx_60 >= pp['s2_60']:
            return 'step2', '60s tx={:.1f}M'.format(tx_60)
        if not retrans_alert and hold >= cfg['step1_min_hold_sec'] and tx_60 <= pp['s1_to_n60'] and tx_15 <= pp['s1_to_n15'] and tx_5m < pp['s2_5m'] * 0.8:
            return 'normal', 'cooled 60s={:.1f}M'.format(tx_60)
    elif tier == 'step2':
        if tx_10m >= pp['s3_10m']:
            return 'step3', '10m bucket={:.1f}M'.format(tx_10m)
        if not retrans_alert and hold >= cfg['step2_min_hold_sec'] and tx_60 <= pp['s2_to_s1'] and tx_5m <= pp['s2_5m'] * 0.8:
            return 'step1', 'cooled 60s={:.1f}M 5m={:.1f}M'.format(tx_60, tx_5m)
    elif tier == 'step3':
        s3_hold = int(cfg.get('step3_min_hold_sec', DEFAULTS['step3_min_hold_sec']))
        if not retrans_alert and hold >= s3_hold and tx_5m <= pp['s3_to_s2_5m'] and tx_60 <= pp['s2_to_s1']:
            return 'step2', 'cooled 5m={:.1f}M 10m={:.1f}M'.format(tx_5m, tx_10m)
    return tier, ''


def main():
    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)
    cfg = load_config()
    iface = detect_iface()
    peak, bj_str = is_peak_now(cfg)
    pp = profile_params(cfg, peak)
    tier = 'normal'
    current_cap = pp['rates'][tier]
    tier_since = time.monotonic()
    transitions = 0
    retrans_alerts_total = 0
    retrans_alert = False
    retrans_high_since = None
    last_check = time.monotonic()
    last_conn_check = 0.0
    last_status = 0.0
    tcp_established = 0
    conn_trimmed_total = 0

    apply_egress_rate(current_cap)
    log('Started qos-guard on {} | profile={} | active_cap={}M'.format(
        iface, 'peak' if peak else 'offpeak', current_cap))

    tx_hist = collections.deque(maxlen=600)
    rx_hist = collections.deque(maxlen=60)
    rw = max(10, int(cfg.get('retrans_window_sec', 30)))
    out_hist = collections.deque(maxlen=rw)
    ret_hist = collections.deque(maxlen=rw)
    prev_rx, prev_tx = read_bytes(iface)
    prev_out, prev_ret = read_tcp_snmp()
    prev_t = time.monotonic()
    interval = max(0.5, float(cfg['sample_interval_sec']))

    while running:
        time.sleep(interval)
        if not running:
            break
        now = time.monotonic()
        dt_sec = now - prev_t
        if dt_sec <= 0:
            continue
        cur_rx, cur_tx = read_bytes(iface)
        cur_out, cur_ret = read_tcp_snmp()
        d_rx, d_tx = max(0, cur_rx - prev_rx), max(0, cur_tx - prev_tx)
        d_out, d_ret = max(0, cur_out - prev_out), max(0, cur_ret - prev_ret)
        prev_rx, prev_tx, prev_out, prev_ret, prev_t = cur_rx, cur_tx, cur_out, cur_ret, now

        tx_mbps = (d_tx * 8.0) / (dt_sec * 1e6)
        rx_mbps = (d_rx * 8.0) / (dt_sec * 1e6)
        tx_hist.append(tx_mbps)
        rx_hist.append(rx_mbps)
        out_hist.append(d_out)
        ret_hist.append(d_ret)
        tx_15, tx_45, tx_60, rx_60 = avg_last(tx_hist, 15), avg_last(tx_hist, 45), avg_last(tx_hist, 60), avg_last(rx_hist, 60)
        tx_5m = sum(list(tx_hist)[-300:]) / 300.0
        tx_10m = sum(tx_hist) / 600.0
        win_out, win_ret = sum(out_hist), sum(ret_hist)
        retrans_pct = (win_ret * 100.0 / win_out) if win_out > 0 else 0.0

        new_peak, bj_str = is_peak_now(cfg)
        if new_peak != peak:
            peak = new_peak
            pp = profile_params(cfg, peak)
            target_cap = pp['rates'][tier]
            if target_cap != current_cap and apply_egress_rate(target_cap):
                log('Schedule switch -> {} | tier={} cap {}M -> {}M'.format('peak' if peak else 'offpeak', tier, current_cap, target_cap))
                current_cap = target_cap

        retrans_triggered = False
        if cfg.get('retrans_enabled', True):
            active_flow = tx_15 >= cfg['retrans_min_tx_15s_mbps'] and win_out >= cfg['retrans_min_outsegs']
            if active_flow and retrans_pct >= cfg['retrans_trigger_pct']:
                if retrans_high_since is None:
                    retrans_high_since = now
                elif now - retrans_high_since >= cfg['retrans_trigger_hold_sec'] and not retrans_alert:
                    retrans_alert, retrans_triggered = True, True
                    retrans_alerts_total += 1
                    log('RETRANS ALERT: 30s retrans={:.2f}% (out={}, ret={}, tx15={:.1f}M)'.format(retrans_pct, win_out, win_ret, tx_15))
            else:
                retrans_high_since = None
                if retrans_alert and (retrans_pct <= cfg['retrans_clear_pct'] or not active_flow):
                    retrans_alert = False
                    log('RETRANS CLEARED: 30s retrans={:.2f}%'.format(retrans_pct))

        hold, n_samples = now - tier_since, len(tx_hist)
        new_tier, reason = decide_tier(
            tier, hold, n_samples, tx_15, tx_45, tx_60, tx_5m, tx_10m,
            pp, cfg, retrans_triggered, retrans_alert, retrans_pct,
        )

        if new_tier != tier:
            target_cap = pp['rates'][new_tier]
            if apply_egress_rate(target_cap):
                log('Tier switch [{}]: {}({}M) -> {}({}M) | {}'.format('peak' if peak else 'offpeak', tier, current_cap, new_tier, target_cap, reason))
                tier, current_cap, tier_since, transitions = new_tier, target_cap, now, transitions + 1

        if now - last_check >= 60.0:
            ensure_cake(iface, current_cap, int(cfg['normal_mbps']))
            last_check = now
        conn_iv = max(5.0, float(cfg.get('conn_check_interval_sec', 15)))
        if now - last_conn_check >= conn_iv:
            tcp_established, reaped = run_conn_guard(cfg)
            conn_trimmed_total += reaped
            last_conn_check = now
        if now - last_status >= 5.0:
            write_status({
                'iface': iface, 'profile': 'peak' if peak else 'offpeak', 'tier': tier,
                'egress_cap_mbps': current_cap, 'ingress_cap_mbps': int(cfg['normal_mbps']),
                'tx_1s_mbps': round(tx_mbps, 2), 'tx_15s_mbps': round(tx_15, 2),
                'tx_45s_mbps': round(tx_45, 2), 'tx_60s_mbps': round(tx_60, 2),
                'tx_5m_mbps': round(tx_5m, 2), 'tx_10m_mbps': round(tx_10m, 2),
                'rx_60s_mbps': round(rx_60, 2), 'retrans_30s_pct': round(retrans_pct, 2),
                'retrans_30s_outsegs': win_out, 'retrans_alert': retrans_alert,
                'retrans_alerts_total': retrans_alerts_total, 'hold_sec': int(now - tier_since),
                'transitions': transitions, 'beijing_time': bj_str,
                'conn_guard_enabled': bool(cfg.get('conn_guard_enabled', True)),
                'tcp_established': tcp_established,
                'conn_soft_max': int(cfg.get('conn_soft_max', 46)),
                'conn_target': int(cfg.get('conn_target', 36)),
                'conn_trimmed_total': conn_trimmed_total,
            })
            last_status = now

    apply_egress_rate(int(cfg['normal_mbps']))
    log('Stopped qos-guard, restored egress cap to {}M'.format(cfg['normal_mbps']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
