"""Readable terminal reports; JSON remains available to command-line automation."""
import datetime as dt
import json
import re
from . import __version__


CLOUDS = {'aliyun': '阿里云', 'tencent': '腾讯云', 'huawei': '华为云', 'baidu': '百度云',
          'ucloud': 'UCloud', 'jdcloud': '京东云', 'generic': '通用服务器', 'unknown': '未能识别'}
AGENTS = {'aliyun-assist': '阿里云助手', 'aegis': '阿里云安全中心', 'cloudmonitor': '阿里云监控',
          'tat': '腾讯云自动化助手 TAT', 'barad': '腾讯云监控 Barad', 'sgagent': '腾讯云 Stargate',
          'yunjing': '腾讯云主机安全', 'cloud-init': 'cloud-init 初始化组件'}
STATES = {'completed': '已完成', 'running': '运行中', 'failed': '失败', 'paused': '已暂停',
          'stopped': '已停止', 'interrupted': '已中断', 'budget_exhausted': '预算已用完',
          'ratio_satisfied': '比例已满足，无需继续下载', 'quota': '固定额度', 'ratio': '累计比例补下行',
          'follow': '按分钟跟随', 'random': '全天随机分散', 'cn': '中国大陆', 'overseas': '海外',
          'pause': '暂停下载', 'resume': '解除暂停', 'stop': '停止当前下载'}
STATES.update({'ready': '可执行', 'blocked': '未满足执行条件', 'excluded': '未选择', 'not_detected': '未确认安装',
               'removed': '已卸载', 'residual': '仍有残留/需复核', 'disabled_only': '仅禁用下次启动，未完全卸载',
               'idle': '等待下次任务', 'connecting': '正在连接', 'receiving': '正在下载',
               'between_requests': '分块已结算，准备下一块', 'not_run': '未执行'})
STATES['cooldown'] = '任务间隔：随机等待'
STATES.update({'congestion': '疑似限速/拥塞长退避', 'congestion_cooldown': '疑似限速/拥塞长退避',
               'region_mismatch': '非目标地区或 DNS 污染', 'unreachable': '预检不可连通'})
LABELS = {'saved': '已保存至', 'exported': '已导出至', 'archive': '备份文件', 'files': '文件数量/列表',
          'output': '执行输出', 'returncode': '退出状态', 'note': '说明', 'reason': '原因', 'action': '操作',
          'version': '版本', 'installed': '当前版本', 'available': '可用版本', 'sha256': 'SHA256',
          'component': '组件', 'official_document': '官方文档', 'impact': '操作影响', 'at': '时间', 'operation': '操作',
          'console_precondition': '需要先在控制台授权', 'command': '官方执行命令', 'skipped': '已跳过',
          'verified': '复核结果', 'reinstall': '重装参考', 'simulation': '卸载模拟结果',
          'simulation_returncode': '模拟退出状态', 'persistent_network_files': '网络持久化配置',
          'requires_second_confirmation': '需要独立确认', 'preserved_network_files': '已保留网络配置',
          'route_unchanged': '默认路由未改变', 'applied': '已应用', 'uninstalled': '已卸载',
          'preserved': '已保留', 'binary': '程序路径', 'config': '配置文件', 'error': '错误',
          'config_error': '配置错误', 'service': '服务状态', 'logs': '最近日志', 'listeners': '监听端口',
          'architecture': 'CPU 架构', 'package_manager': '包管理器', 'init': '服务管理器',
          'libc': 'C 运行库', 'libc_version': '运行库版本', 'warnings': '提示', 'id': '编号',
          'state': '状态', 'paths': '发现路径', 'processes': '相关进程', 'services': '相关服务',
          'packages': '相关软件包', 'protection': '自保护状态', 'startup_or_install_records': '启动/安装记录',
          'existing_daily_counts_preserved': '已有用量已保留', 'acceptance': '最终检查', 'backup': '备份',
          'rules': '转发规则', 'elf': '程序兼容信息', 'machine_traffic': '整机累计流量',
          'needed_bytes': '待补下行', 'upload_bytes': '累计上行', 'download_bytes': '累计下行',
          'target_download_bytes': '目标下行', 'deficit_bytes': '原始缺口', 'target_ratio': '目标上行:下行',
          'actual_down_per_up': '当前下行/上行', 'interfaces': '计量网卡', 'calibrated': '已人工校准',
          'started': '开始时间', 'sampled_at': '采样时间', 'fillable_now_bytes': '剩余预算内可补',
          'limited_by_budget': '缺口受预算限制', 'readable': '可读取', 'ok': '正常',
          'baseline_persisted': '累计计量基线已保存',
          'confidence': '识别依据强度', 'evidence': '识别依据', 'instance_type': '实例类型',
          'remote': '目标地址', 'listen': '监听地址', 'network': '网络设置', 'endpoints': '转发规则',
          'no_tcp': '关闭 TCP', 'use_udp': '启用 UDP', 'extra_remotes': '额外后端', 'balance': '负载策略',
          'enabled': '新调度入口已启用', 'paused': '下载已暂停', 'timezone': '时区', 'mbps': '限速 Mbps',
          'daily_bytes': '每日补下载上限', 'monthly_bytes': '每月补下载上限', 'task_bytes': '单任务上限',
          'max_runtime': '单任务最长秒数', 'max_concurrency': '并发上限', 'link_mbps': '链路带宽 Mbps',
          'reserve_mbps': '业务预留 Mbps', 'authorized_urls': '已授权下载地址', 'region': '目标地区',
          'state_dir': '统计目录', 'times': '固定时刻', 'window': '允许时段', 'hourly_weights': '小时权重',
          'strategy': '下载策略', 'ratio': '目标上行:下行', 'ratio_interface': '计量网卡设置',
          'ratio_tolerance_pct': '比例容差 %', 'ratio_schedule': '补流调度', 'legacy_timer_preserved': '检测到旧定时配置',
          'rate_jitter': '每批速率随机抖动', 'rate_jitter_min_ratio': '抖动下限比例',
          'adaptive_concurrency': '低速自动低并发', 'congestion_backoff_enabled': '疑似限速/拥塞长退避',
          'congestion_speed_ratio': '拥塞低速阈值比例', 'congestion_slow_batches': '连续低速批数阈值',
          'congestion_retry_threshold': '临时重试触发阈值', 'congestion_cooldown_min_seconds': '拥塞退避最少秒数',
          'congestion_cooldown_max_seconds': '拥塞退避最多秒数', 'source_health': '下载源预检与冷却',
          'congestion_health': '速率健康度与退避状态', 'cooldown_reason': '退避类型',
          'cooldown_remaining_seconds': '退避剩余秒数', 'cooldown_detail': '退避说明',
          'consecutive_slow_batches': '连续低速批数', 'consecutive_transient_retries': '累计临时重试次数',
          'last_effective_mbps': '最近有效负载 Mbps', 'last_target_mbps': '最近目标限速 Mbps',
          'address': '解析 IP', 'country': 'IP 归属'}


def clean(value):
    text = str(value)
    text = re.sub(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))', '', text)
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', text)


def scalar(value):
    if value is None:
        return '未提供'
    if type(value) is bool:
        return '是' if value else '否'
    return clean(STATES.get(value, value) if isinstance(value, str) else value)


def size(value):
    value = int(value)
    return '{:.3f} GB'.format(value / 1e9) if abs(value) >= 1e9 else '{:.2f} MB'.format(value / 1e6)


def row(label, value):
    print('  {}：{}'.format(label, scalar(value)))


def section(title, text=None):
    print('\n【{}】'.format(title))
    if text is not None:
        for line in clean(text).splitlines() or ['暂无内容']:
            print('  ' + line)


def tree(value, indent=2):
    prefix = ' ' * indent
    if isinstance(value, dict):
        if not value:
            print(prefix + '暂无内容')
        for key, entry in value.items():
            label = LABELS.get(key, key)
            if isinstance(entry, (dict, list)) and entry:
                print(prefix + clean(label) + '：')
                tree(entry, indent + 2)
            else:
                shown = size(entry) if key.endswith('_bytes') and type(entry) is int else scalar(entry) if not isinstance(entry, (dict, list)) else '暂无'
                if key in ('started', 'sampled_at') and type(entry) in (int, float):
                    shown = dt.datetime.fromtimestamp(entry).astimezone().isoformat(timespec='seconds')
                print(prefix + clean(label) + '：' + shown)
    elif isinstance(value, list):
        for entry in value:
            if isinstance(entry, (list, dict)):
                print(prefix + '—')
                tree(entry, indent + 2)
            else:
                print(prefix + '• ' + scalar(entry))
    else:
        for line in scalar(value).splitlines():
            print(prefix + line)


def cloud(value):
    row('云平台', CLOUDS.get(value.get('provider'), value.get('provider', 'unknown')))
    for key in ('confidence', 'instance_type'):
        row(LABELS[key], value.get(key))
    row('识别依据', '；'.join(value.get('evidence', [])))


def health(value, module):
    platform = value.get('platform', {})
    release = platform.get('os', {})
    section('系统概况')
    row('操作系统', release.get('PRETTY_NAME') or '{} {}'.format(release.get('ID', '未知'), release.get('VERSION_ID', '')))
    for key in ('architecture', 'package_manager', 'init'):
        row(LABELS[key], platform.get(key))
    row('运行库', '{} {}'.format(platform.get('libc', ''), platform.get('libc_version', '')))
    cloud(value.get('cloud', {}))
    for warning in platform.get('warnings', []):
        row('提示', warning)
    titles = {'interfaces': '网卡地址', 'routes': '默认路由', 'listeners': '监听端口', 'ssh': '连接与 SSH',
              'virtualization': '虚拟化环境', 'memory': '内存（MB）', 'disk': '磁盘空间'}
    keys = ('memory', 'disk', 'virtualization') if module == 'info' else tuple(titles)
    for key in keys:
        result = value.get(key, {})
        section(titles[key] + (' · 正常' if result.get('ok') else ' · 未能读取'), result.get('details', '').strip() or '暂无输出')
    if module != 'info':
        section('DNS', '\n'.join(value.get('dns', [])) or '未读取到 DNS 配置')
    if value.get('existing'):
        section('已有组件')
        labels = {'pf': 'PF 入口', 'realm': 'Realm 程序', 'realm_config': 'Realm 配置',
                  'traffic_scheduler': '兼容下载入口', 'traffic_config': '原下载配置', 'backup': '备份目录'}
        for key, exists in value['existing'].items():
            row(labels.get(key, key), '已发现' if exists else '未发现')


def agents(value):
    cloud(value.get('cloud', {}))
    detected, clean_list = [], []
    for c in value.get('components', []):
        label = AGENTS.get(c['id'], c['id'])
        if c['state'] == 'not_detected':
            clean_list.append(label)
        else:
            detected.append((label, c))
    section('监控 / Agent 检测')
    if not detected:
        row('检测结果', '未发现云厂商监控或 Agent 组件')
    for label, c in detected:
        brief = []
        if c.get('services'):
            brief.append('服务:' + ','.join(c['services'][:3]))
        if c.get('processes'):
            brief.append('进程:' + str(len(c['processes'])) + '个')
        row(label, scalar(c['state']) + ('（' + ' / '.join(brief) + '）' if brief else ''))
    if clean_list:
        row('未检测到', '、'.join(clean_list))


def traffic_settings(item):
    st = '已暂停' if item.get('paused') else ('已启用' if item.get('enabled') else '未启用')
    row('模式与状态', '{} · {}'.format(scalar(item.get('strategy', 'quota')), st))
    row('限速与额度', '{} Mbps · 日上限 {} · 月上限 {} · {} 并发'.format(
        item.get('mbps'), size(item.get('daily_bytes', 0)), size(item.get('monthly_bytes', 0)), item.get('max_concurrency', 2)))
    if item.get('strategy') == 'ratio':
        row('比例与源站', '目标 {}（{}）· {} 个源（{}）'.format(
            item.get('ratio'), scalar(item.get('ratio_schedule', 'random')),
            len(item.get('authorized_urls', [])), scalar(item.get('region', 'cn'))))
    else:
        row('源站与时段', '{} 个源（{}）· 时段 {}'.format(
            len(item.get('authorized_urls', [])), scalar(item.get('region', 'cn')),
            '-'.join(item.get('window', ['00:00', '23:59']))))
    flags = []
    if item.get('rate_jitter', True):
        flags.append('速率抖动')
    if item.get('congestion_backoff_enabled', True):
        flags.append('拥塞退避')
    if item.get('link_mbps') is not None:
        flags.append('业务避让({}/{}M)'.format(item['link_mbps'], item.get('reserve_mbps', 0)))
    row('保护与时区', '{} · {}'.format(' + '.join(flags) or '无', item.get('timezone', 'Asia/Shanghai')))


def traffic_status(value):
    section('补流设置')
    traffic_settings(value['settings'])
    section('用量与比例')
    row('今日已下 / 剩余预算', '{} / {}（本月剩余 {}）'.format(
        size(value['today_bytes']), size(value['remaining_bytes']), size(value['monthly_remaining'])))
    m = value.get('machine_traffic')
    if m:
        up, dn = m.get('upload_bytes', 0), m.get('download_bytes', 0)
        act = m.get('actual_down_per_up')
        ratio_txt = '1:{:.2f}'.format(act) if isinstance(act, (int, float)) else '-'
        row('整机累计', '上行 {} / 下行 {}（当前 {}）· 待补 {}'.format(
            size(up), size(dn), ratio_txt, size(m.get('needed_bytes', 0))))
    hs = value.get('congestion_health') or {}
    if hs.get('cooldown_remaining_seconds', 0) > 0:
        row('退避等待', '{} · 剩余 {:.0f} 秒'.format(scalar(hs.get('cooldown_reason')), hs['cooldown_remaining_seconds']))
    if value.get('source_health'):
        section('已跳过/冷却中的下载源')
        for url, info in value['source_health'].items():
            row(url, '{} · {}'.format(scalar(info.get('reason') or '冷却中'), info.get('error', '')))


def rules(value):
    endpoints = value.get('endpoints', [])
    if not endpoints:
        print('  暂无转发规则。')
    for index, endpoint in enumerate(endpoints):
        network = endpoint.get('network', value.get('network', {}))
        protocols = 'UDP' if network.get('no_tcp') else 'TCP + UDP' if network.get('use_udp') else 'TCP'
        row('规则 {}'.format(index), '{} → {}  [{}]'.format(endpoint.get('listen'), endpoint.get('remote'), protocols))
        extras = {k: v for k, v in endpoint.items() if k not in ('listen', 'remote', 'network')}
        if extras:
            tree(extras, 4)


def render_progress(value):
    row('状态', '{} · {}'.format(scalar(value['status']), value['entry']))
    if value.get('requested_bytes'):
        percent = value.get('percent') or 0
        filled = int(percent * 20 / 100)
        row('进度', '[{}{}] {:.1f}% ({} / {})'.format(
            '#' * filled, '-' * (20 - filled), percent, size(value['received_bytes']), size(value['requested_bytes'])))
    rate_info = '{:.2f} Mbps（限速 {} Mbps'.format(value['speed_mbps'], value['configured_mbps'])
    if value.get('effective_rate_mbps') is not None:
        rate_info += ' · 当批 {:.2f}M'.format(value['effective_rate_mbps'])
    rate_info += '）'
    row('实时速率', rate_info)
    if value.get('cooldown_remaining_seconds', 0) > 0:
        label = '疑似限速/拥塞长退避剩余' if value.get('cooldown_reason') == 'congestion' else '等待下批剩余'
        row(label, '{:.1f} 秒{}'.format(value['cooldown_remaining_seconds'],
                                        '（' + value['cooldown_detail'] + '）' if value.get('cooldown_detail') else ''))
    row('今日已下 / 上限', '{}（今日已结算 {}）/ {}（剩余 {}）'.format(
        size(value['today_bytes']), size(value['today_settled_bytes']), size(value['daily_limit_bytes']), size(value['remaining_bytes'])))
    machine = value.get('machine_traffic')
    if machine:
        if 'needed_bytes' in machine:
            row('达到比例还需补下载（含容差）', size(machine['needed_bytes']))
            row('当前预算内最多可补', size(machine['fillable_now_bytes']))
        if 'upload_bytes' in machine and 'download_bytes' in machine:
            act = machine.get('actual_down_per_up')
            r_txt = '1:{:.2f}'.format(act) if isinstance(act, (int, float)) else '-'
            row('整机累计', '上行 {} / 下行 {}（当前 {}）'.format(
                size(machine['upload_bytes']), size(machine['download_bytes']), r_txt))
        elif machine.get('note'):
            row('整机计量', machine['note'])


def render_batch(value):
    if value.get('batch_plan'):
        row('本次范围', '全部云 Agent（含 cloud-init）' if value['scope'] == 'all' and value['include_cloud_init'] else '本次指定组件')
        row('影响', value['impact'])
        for item in value['entries']:
            if item['status'] == 'not_detected':
                continue
            section(AGENTS.get(item['id'], item['id']) + ' · ' + scalar(item['status']))
            if item['reason']:
                row('说明', item['reason'])
            if item.get('fallback_disable'):
                row('卸载失败备选', '使用 cloud-init 官方标记禁用下次启动；会明确报告仅禁用')
            for step in item['steps']:
                row('将执行', ' '.join(step['argv']) if step.get('argv') else
                    '清理云助手官方指定目录' if step['kind'] == 'cleanup_assist' else '创建 cloud-init 官方禁用标记')
                if step.get('sha256'):
                    row('确认后变更校验 SHA256', step['sha256'])
            row('官方文档', item['official_document'])
        row('说明', value['note'])
    else:
        for item in value['results']:
            if item['status'] == 'not_detected':
                continue
            section(AGENTS.get(item['id'], item['id']) + ' · ' + scalar(item['status']))
            if item.get('reason'):
                row('说明', item['reason'])
            if item.get('output'):
                section('官方程序输出', item['output'])
        row('完整报告', value['report_file'])
        row('总体结果', '已完成本次可确认的卸载' if value['returncode'] == 0 else '部分项目未完成，请查看上方原因')


def render_qos(value):
    if value.get('qos_action') == 'disable':
        row('状态', '已停用防限速规则（SSH 与 Realm 已保留）')
        return
    cfg = value.get('settings', {})
    section('防限速配置')
    peak_txt = '晚高峰({}-{}) {}/{}/{}/{}M'.format(
        cfg.get('peak_start'), cfg.get('peak_end'),
        cfg.get('peak_normal_mbps'), cfg.get('peak_step1_mbps'), cfg.get('peak_step2_mbps'), cfg.get('peak_step3_mbps', 25)) if cfg.get('peak_enabled') else '晚高峰关闭'
    row('阶梯限速', '非高峰 {}/{}/{}/{}M · {} · rtt {}ms'.format(
        cfg.get('normal_mbps'), cfg.get('step1_mbps'), cfg.get('step2_mbps'), cfg.get('step3_mbps', 32), peak_txt, cfg.get('cake_rtt_ms', 50)))
    row('防护阈值', 'UDP {}M · 单IP {} 硬上限 · 重传自保 {}%'.format(
        cfg.get('udp_limit_mbps'), cfg.get('conn_limit'), cfg.get('retrans_trigger_pct')))
    conn_txt = '开启（TCP > {} 时清理空闲 ≥{}s 至 {}）'.format(
        cfg.get('conn_soft_max', 46), cfg.get('conn_idle_sec', 30), cfg.get('conn_target', 36)) if cfg.get('conn_guard_enabled', True) else '关闭'
    row('连接管控', conn_txt)
    if 'web_tls_clean' in value:
        row('80/443 监听', '无（安全）' if value['web_tls_clean'] else '发现监听，请核查！')
    if value.get('services'):
        row('服务状态', ' | '.join('{}:{}'.format(k.replace('.service', ''), v) for k, v in value['services'].items()))
    live = value.get('live_guard')
    if isinstance(live, dict):
        row('当前实时', '{}/{} ({}M) · 出站 60s {}M / 5m {}M / 10m {}M · 入站 60s {}M · 重传 {}% · TCP {} (已清理 {})'.format(
            live.get('profile'), live.get('tier'), live.get('egress_cap_mbps'),
            live.get('tx_60s_mbps'), live.get('tx_5m_mbps', '-'), live.get('tx_10m_mbps', '-'),
            live.get('rx_60s_mbps'), live.get('retrans_30s_pct'),
            live.get('tcp_established', '-'), live.get('conn_trimmed_total', 0)))


def render_quickstart(value):
    row('状态', '仅预览（未写入）' if value.get('dry_run') else '一键配置已生效')
    if value.get('scheduler'):
        row('调度状态', value['scheduler'])
    if value.get('traffic'):
        section('微信补流设置')
        traffic_settings(value['traffic'])
    if isinstance(value.get('qos'), dict) and not value['qos'].get('skipped'):
        render_qos(value['qos'])
    if value.get('backup'):
        row('配置备份', value['backup'].get('archive'))


def _render_mptcp_backend_block(b):
    section('MPTCP 落地端（signal 广播 & 防死锁）')
    row('运行状态', '已启用' if b.get('active') else '未启用')
    row('开机服务', '{} · 内核 MPTCP {}'.format(
        b.get('service'), '开启' if b.get('mptcp_enabled') else ('关闭' if b.get('mptcp_enabled') is False else '未检测')))
    row('防死锁调优', '已配置 (99-mptcp-backend.conf)' if b.get('stability_configured') else '未配置')
    if b.get('limits'):
        row('内核限制', b['limits'])
    for ep in b.get('endpoints') or []:
        row('广播端点', ep)
    saved = b.get('settings') or {}
    if not b.get('endpoints') and saved.get('relay_ips'):
        row('已保存前置', ', '.join(saved['relay_ips']))


def render_mptcp(value):
    action = value.get('action')
    if action == 'guide':
        section('MPTCP 三端配套接入指引')
        for step in value.get('steps') or []:
            row(step['role'], step['cmd'])
            if step.get('note'):
                row('  说明', step['note'])
        return
    if action in ('backend_status', 'backend_apply', 'backend_disable'):
        if action == 'backend_disable':
            section('MPTCP 落地端')
            row('状态', value.get('note') or '已停用本机 MPTCP 落地端')
            return
        if value.get('dry_run'):
            section('MPTCP 落地端（预览模式）')
            st = value.get('settings') or {}
            row('前置 IP 列表', ', '.join(st.get('relay_ips') or []))
            row('子流上限', st.get('subflows'))
            row('防死锁调优', '开启' if st.get('enable_stability') else '跳过')
            return
        _render_mptcp_backend_block(value)
        return
    section('内核 L4 MPTCP / UDP 转发')
    if action == 'disable':
        row('状态', value.get('note') or '已停用本机 MPTCP 转发')
        return
    if value.get('dry_run'):
        row('状态', '仅预览（未写入）')
        row('下游目标', value.get('settings', {}).get('target_ip'))
        for m in value.get('settings', {}).get('port_maps', []):
            row('端口映射', '{} → {} ({})'.format(m['listen'], m['remote'], m.get('label', '')))
    elif action != 'check':
        row('运行状态', '已启用' if value.get('active') else '未启用')
        row('开机服务', '{} · IP 转发 {}'.format(value.get('service'), '开启' if value.get('ip_forward') else '关闭'))
        cve = value.get('cve_shield')
        row('IP-Options 防护', '已启用（已拦截 {} 包）'.format(cve['packets']) if isinstance(cve, dict) else '未加载')
        for r in value.get('rules') or []:
            row('{} :{}'.format(r['proto'].upper(), r['listen']),
                '→ {}  ({} 包 / {})'.format(r['remote'], r['packets'], size(r['bytes'])))
    for c in value.get('conflicts') or []:
        row('⚠️ 端口冲突', '{} :{} 已被本机进程 {} 监听（L4 DNAT 会优先接管流量）'.format(
            c['proto'].upper(), c['port'], c['process']))
    if action == 'check' and not value.get('conflicts'):
        row('端口冲突检查', '未发现本机监听冲突')
    for p in value.get('probes') or []:
        detail = '可达 ({} ms)'.format(p['rtt_ms']) if p.get('reachable') else '不可达 ({})'.format(p.get('error', 'timeout'))
        row('连通性 :{}'.format(p['listen']), '→ {} · {}'.format(p['remote'], detail))
    if isinstance(value.get('backend'), dict) and (value['backend'].get('active') or value['backend'].get('settings')):
        _render_mptcp_backend_block(value['backend'])


def render(value, args=None):
    if value is None:
        return
    if not isinstance(value, dict):
        tree(value)
        return
    module = getattr(args, 'module', None)
    if value.get('progress_view'):
        render_progress(value)
    elif value.get('mptcp_view'):
        render_mptcp(value)
    elif value.get('quickstart_view'):
        render_quickstart(value)
    elif value.get('qos_view') or value.get('qos_action'):
        render_qos(value)
    elif value.get('batch_plan') or value.get('batch_result'):
        render_batch(value)
    elif 'platform' in value and 'cloud' in value:
        health(value, module)
    elif 'provider' in value:
        cloud(value)
    elif 'components' in value:
        agents(value)
    elif 'settings' in value and 'today_bytes' in value:
        traffic_status(value)
    elif 'traffic' in value:
        row('配置', '已保存，已有流量记录保留')
        row('文件', value.get('saved'))
        section('当前下载设置')
        traffic_settings(value['traffic'])
        if value.get('machine_initialization'):
            initialization = value['machine_initialization']
            section('整机流量自动读取', initialization['note'])
            if initialization.get('machine_traffic'):
                tree(initialization['machine_traffic'])
            if initialization.get('help'):
                row('处理方式', initialization['help'])
    elif 'requested_bytes' in value and 'received_bytes' in value:
        row('下载结果', value.get('status'))
        row('任务编号', value.get('id'))
        row('实际接收', size(value['received_bytes']))
        row('本次请求', size(value['requested_bytes']))
        row('临时内容', '已自动清理')
        if value.get('actual_sha256'):
            row('SHA256', value['actual_sha256'])
    elif 'endpoints' in value:
        rules(value)
    elif 'binary' in value and 'rules' in value:
        tree({k: v for k, v in value.items() if k != 'rules'})
        section('转发规则')
        rules(value['rules'])
    elif 'events' in value:
        if not value['events']:
            print('  暂无操作日志。')
        for event in value['events']:
            try:
                event = json.loads(event)
            except (ValueError, TypeError):
                pass
            tree(event)
            print()
    elif set(value) == {'returncode'}:
        # The low-privilege child already rendered its own result.
        if value['returncode']:
            row('执行结果', '未完成，请查看上方错误')
    else:
        tree(value)
