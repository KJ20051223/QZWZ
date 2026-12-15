"""Templates for Aliyun/lightweight anti-throttling QoS, nftables shield, and kernel tuning."""

DEFAULT_QOS = {
    'normal_mbps': 150,
    'step1_mbps': 85,
    'step2_mbps': 50,
    'step3_mbps': 32,
    'peak_enabled': True,
    'peak_start': '19:30',
    'peak_end': '23:30',
    'peak_normal_mbps': 110,
    'peak_step1_mbps': 65,
    'peak_step2_mbps': 40,
    'peak_step3_mbps': 25,
    'sample_interval_sec': 1.0,
    'step1_trigger_45s_mbps': 65.0,
    'peak_step1_trigger_45s_mbps': 50.0,
    'step1_fast_15s_mbps': 110.0,
    'peak_step1_fast_15s_mbps': 85.0,
    'step1_fast_45s_mbps': 55.0,
    'peak_step1_fast_45s_mbps': 42.0,
    'step2_trigger_60s_mbps': 60.0,
    'peak_step2_trigger_60s_mbps': 48.0,
    'step2_trigger_5m_mbps': 50.0,
    'peak_step2_trigger_5m_mbps': 38.0,
    'step3_trigger_10m_mbps': 42.0,
    'peak_step3_trigger_10m_mbps': 32.0,
    'step3_min_hold_sec': 180,
    'step2_min_hold_sec': 120,
    'step1_min_hold_sec': 90,
    'step3_to_step2_5m_mbps': 28.0,
    'peak_step3_to_step2_5m_mbps': 22.0,
    'step2_to_step1_60s_mbps': 38.0,
    'peak_step2_to_step1_60s_mbps': 30.0,
    'step1_to_normal_60s_mbps': 45.0,
    'peak_step1_to_normal_60s_mbps': 35.0,
    'step1_to_normal_15s_mbps': 55.0,
    'peak_step1_to_normal_15s_mbps': 42.0,
    'retrans_enabled': True,
    'retrans_window_sec': 30,
    'retrans_min_tx_15s_mbps': 8.0,
    'retrans_min_outsegs': 500,
    'retrans_trigger_pct': 8.0,
    'retrans_trigger_hold_sec': 15,
    'retrans_clear_pct': 3.0,
    'cake_rtt_ms': 50,
    'udp_limit_mbps': 45,
    'udp_burst_kbytes': 512,
    'conn_limit': 200,
    'syn_rate': 120,
    'syn_burst': 240,
    'conn_guard_enabled': True,
    'conn_soft_max': 46,
    'conn_target': 36,
    'conn_idle_sec': 30,
    'conn_check_interval_sec': 15,
}


def render_limit_script(normal_mbps=150, rtt_ms=50):
    return '''#!/bin/bash
# Managed by vps-toolkit (CAKE egress + native ingress police, no ifb0)
set -euo pipefail

DEV=$(ip -o route show default | awk '{{for(i=1;i<=NF;i++) if($i=="dev"){{print $(i+1); exit}}}}')
[ -n "$DEV" ] || {{ echo "找不到默认路由网卡"; exit 1; }}

if [[ "${{1:-}}" == "off" ]]; then
  tc qdisc del dev "$DEV" root 2>/dev/null || true
  tc qdisc del dev "$DEV" ingress 2>/dev/null || true
  ip link set dev ifb0 down 2>/dev/null || true
  ip link del dev ifb0 2>/dev/null || true
  rmmod ifb 2>/dev/null || true
  exit 0
fi

if [[ "${{1:-}}" == "set-egress" ]]; then
  RATE="${{2:-{normal}mbit}}"
  if tc qdisc show dev "$DEV" root | grep -q 'qdisc cake'; then
    tc qdisc change dev "$DEV" root cake bandwidth "$RATE" besteffort triple-isolate nonat nowash no-ack-filter split-gso rtt {rtt}ms ethernet
  else
    modprobe sch_cake 2>/dev/null || true
    tc qdisc replace dev "$DEV" root cake bandwidth "$RATE" besteffort triple-isolate nonat nowash no-ack-filter split-gso rtt {rtt}ms ethernet
  fi
  exit 0
fi

RATE="${{1:-{normal}mbit}}"
ip link set dev ifb0 down 2>/dev/null || true
ip link del dev ifb0 2>/dev/null || true
rmmod ifb 2>/dev/null || true

modprobe sch_cake 2>/dev/null || true
tc qdisc replace dev "$DEV" root cake bandwidth "$RATE" besteffort triple-isolate nonat nowash no-ack-filter split-gso rtt {rtt}ms ethernet

modprobe act_police 2>/dev/null || true
tc qdisc del dev "$DEV" ingress 2>/dev/null || true
tc qdisc add dev "$DEV" handle ffff: ingress
tc filter add dev "$DEV" parent ffff: protocol all u32 match u32 0 0 police rate "$RATE" burst 256k mtu 65535 drop flowid :1
'''.format(normal=int(normal_mbps), rtt=int(rtt_ms))


def render_limit_service(normal_mbps=150):
    return '''# Managed by vps-toolkit
[Unit]
Description=Limit egress and ingress baseline to {normal}Mbps (CAKE + ingress police, no ifb0)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/limit-200mbps.sh {normal}mbit
ExecStop=/usr/local/bin/limit-200mbps.sh off
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
'''.format(normal=int(normal_mbps))


def render_qos_guard_service(python='/usr/bin/python3'):
    return '''# Managed by vps-toolkit
[Unit]
Description=Dynamic stepped CAKE QoS guard (anti-throttling, zero network sockets)
After=network-online.target limit-200mbps.service
Wants=limit-200mbps.service

[Service]
Type=simple
ExecStart={python} -u /usr/local/bin/qos-guard.py
Restart=always
RestartSec=3s
RuntimeDirectory=qos-guard
RuntimeDirectoryMode=0755
Nice=-5
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
RestrictAddressFamilies=AF_NETLINK AF_UNIX
MemoryMax=64M
CPUQuota=10%
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
'''.format(python=python)


def render_qos_shield_nft(udp_mbps=45, udp_burst_kb=512, conn_limit=200, syn_rate=120, syn_burst=240):
    udp_kbytes = max(1, int(round(float(udp_mbps) * 125.0)))
    return '''# Managed by vps-toolkit (isolated table, never touches realm_acct / port_traffic_monitor)
table inet qos_shield {{
    set conn_v4 {{
        type ipv4_addr
        flags dynamic
    }}
    set conn_v6 {{
        type ipv6_addr
        flags dynamic
    }}
    set synrate_v4 {{
        type ipv4_addr
        flags dynamic,timeout
        timeout 60s
    }}
    set synrate_v6 {{
        type ipv6_addr
        flags dynamic,timeout
        timeout 60s
    }}

    chain input {{
        type filter hook input priority filter + 10; policy accept;
        iif "lo" accept
        tcp dport 22 accept
        udp dport != {{ 53, 67, 68, 123 }} udp sport != {{ 53, 67, 68, 123 }} limit rate over {udp_kb} kbytes/second burst {burst_kb} kbytes counter drop
        ct state established,related accept
        tcp flags syn ct state new add @conn_v4 {{ ip saddr ct count over {conn} }} counter drop
        tcp flags syn ct state new add @conn_v6 {{ ip6 saddr ct count over {conn} }} counter drop
        tcp flags syn ct state new add @synrate_v4 {{ ip saddr limit rate over {syn}/second burst {sburst} packets }} counter drop
        tcp flags syn ct state new add @synrate_v6 {{ ip6 saddr limit rate over {syn}/second burst {sburst} packets }} counter drop
    }}

    chain output {{
        type filter hook output priority filter + 10; policy accept;
        oif "lo" accept
        udp dport != {{ 53, 67, 68, 123 }} udp sport != {{ 53, 67, 68, 123 }} limit rate over {udp_kb} kbytes/second burst {burst_kb} kbytes counter drop
    }}
}}
'''.format(udp_kb=udp_kbytes, burst_kb=int(udp_burst_kb), conn=int(conn_limit), syn=int(syn_rate), sburst=int(syn_burst))


def render_qos_shield_loader():
    return '''#!/bin/bash
# Managed by vps-toolkit
set -euo pipefail
CONF="/etc/nftables.d/qos-shield.nft"
if [[ "${1:-}" == "off" ]]; then
  nft delete table inet qos_shield 2>/dev/null || true
  exit 0
fi
nft -c -f "$CONF"
nft delete table inet qos_shield 2>/dev/null || true
nft -f "$CONF"
'''


def render_qos_shield_service():
    return '''# Managed by vps-toolkit
[Unit]
Description=QoS Shield nftables rules (UDP anti-burst + per-IP connlimit)
After=network-pre.target realm-acct.service
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/bin/qos-shield-load.sh
ExecStop=/usr/local/bin/qos-shield-load.sh off

[Install]
WantedBy=multi-user.target
'''


def render_tcpfit_sysctl():
    return '''# Managed by vps-toolkit (BBR + large buffer + fast start)
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.core.rmem_default = 4194304
net.core.wmem_default = 4194304
net.ipv4.tcp_rmem = 4096 4194304 16777216
net.ipv4.tcp_wmem = 4096 4194304 16777216
net.ipv4.tcp_mem = 30720 61440 122880
net.ipv4.tcp_window_scaling = 1
net.ipv4.tcp_moderate_rcvbuf = 1
net.ipv4.tcp_adv_win_scale = 1
net.core.netdev_max_backlog = 16384
net.core.netdev_budget = 600
net.core.optmem_max = 65536
net.core.somaxconn = 8192
net.ipv4.tcp_max_syn_backlog = 8192
net.ipv4.tcp_slow_start_after_idle = 0
net.ipv4.tcp_no_metrics_save = 0
net.ipv4.tcp_mtu_probing = 1
net.ipv4.tcp_sack = 1
net.ipv4.tcp_dsack = 1
net.ipv4.tcp_timestamps = 1
net.ipv4.tcp_fastopen = 3
net.ipv4.tcp_syncookies = 1
net.ipv4.tcp_tw_reuse = 1
net.ipv4.tcp_fin_timeout = 10
net.ipv4.tcp_keepalive_time = 120
net.ipv4.tcp_keepalive_intvl = 30
net.ipv4.tcp_keepalive_probes = 3
net.ipv4.ip_local_port_range = 1024 65535
vm.min_free_kbytes = 32768
fs.file-max = 1000000
'''


def render_antithrottle_sysctl(include_conntrack=True):
    lines = [
        '# Managed by vps-toolkit (anti-microburst pacing + ECN + low latency)',
        'net.ipv4.tcp_pacing_ss_ratio = 120',
        'net.ipv4.tcp_pacing_ca_ratio = 110',
        'net.ipv4.tcp_ecn = 1',
        'net.ipv4.tcp_notsent_lowat = 16384',
        'net.ipv4.tcp_autocorking = 0',
        'net.ipv4.tcp_max_tw_buckets = 65536',
        'net.ipv4.tcp_max_orphans = 16384',
        'net.ipv4.tcp_retries2 = 8',
    ]
    if include_conntrack:
        lines += [
            'net.netfilter.nf_conntrack_max = 262144',
            'net.netfilter.nf_conntrack_tcp_timeout_established = 600',
            'net.netfilter.nf_conntrack_tcp_timeout_time_wait = 10',
            'net.netfilter.nf_conntrack_tcp_timeout_close_wait = 15',
            'net.netfilter.nf_conntrack_tcp_timeout_fin_wait = 15',
            'net.netfilter.nf_conntrack_udp_timeout = 30',
            'net.netfilter.nf_conntrack_udp_timeout_stream = 120',
        ]
    return '\n'.join(lines) + '\n'


def render_initcwnd_script():
    return '''#!/bin/bash
# Managed by vps-toolkit (initcwnd/initrwnd=32)
ROUTE=$(ip -o route show default | head -n1 | sed 's/ proto [^ ]*//g; s/ metric [^ ]*//g')
[ -n "$ROUTE" ] && ip route replace $ROUTE initcwnd 32 initrwnd 32 2>/dev/null || true
'''


def render_initcwnd_service():
    return '''# Managed by vps-toolkit
[Unit]
Description=Restore initcwnd/initrwnd 32
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/tcpfit-initcwnd.sh
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
'''


def render_realm_dropin():
    return '''# Managed by vps-toolkit
[Service]
LimitNOFILE=1048576
LimitNPROC=65535
Nice=-10
'''
