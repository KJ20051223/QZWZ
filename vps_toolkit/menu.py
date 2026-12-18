"""Streamlined numbered terminal UI for VPS Toolkit."""
import sys
from . import __version__, agent
from .core import Error, configuration
from .presentation import AGENTS, clean


class Back(Exception):
    pass


class EndMenu(Exception):
    pass


def clear_screen():
    if sys.stdout.isatty():
        print('\033[2J\033[H', end='', flush=True)


def screen(title):
    clear_screen()
    print('═' * 50)
    print('  流量伪装 {}  /  {}'.format(__version__, title))
    print('═' * 50)
    print()


def ask(label, default=None):
    suffix = ' [{}]'.format(default) if default is not None else ''
    try:
        value = input(label + suffix + '：').strip()
    except EOFError:
        raise EndMenu()
    return value or (str(default) if default is not None else '')


def choose(title, choices, exit_label='返回上一级', aliases=None):
    message = ''
    while True:
        screen(title)
        for key, label in choices:
            print('  {:>2}. {}'.format(key, label))
        print('\n   0. ' + exit_label)
        if message:
            print('\n  ' + message)
        choice = ask('请选择数字')
        if aliases:
            choice = aliases.get(choice, choice)
        if choice == '0':
            return None
        if choice in {key for key, _ in choices}:
            return choice
        message = '输入无效，请选择页面列出的数字。'


def wait_back():
    print('\n' + '─' * 50)
    while True:
        if ask('输入 0 返回上一级') == '0':
            return
        print('  结果仍保留在此页；请输入 0 返回。')


def run(ctx, command):
    from .cli import main
    return main(command, ctx, human=True)


def action_page(ctx, title, action):
    screen(title)
    try:
        if action() is False:
            return
    except Back:
        return
    except KeyboardInterrupt:
        print('\n操作已取消。')
    except (Error, OSError, ValueError) as exc:
        print('\n操作失败：' + clean(exc))
    wait_back()


def command_page(ctx, title, command):
    action_page(ctx, title, lambda: run(ctx, command))


def submenu(ctx, title, entries):
    while True:
        choice = choose(title, [(key, label) for key, label, _ in entries])
        if choice is None:
            return
        _, label, action = next(entry for entry in entries if entry[0] == choice)
        action_page(ctx, label, action)


def remove_all(ctx, scope='all'):
    from . import agent_batch
    from .presentation import render
    initial = agent_batch.plan(ctx, scope=scope)
    detected = {item['id'] for item in initial['entries'] if item['status'] not in ('not_detected', 'excluded')}
    if not detected:
        print('未检测到可卸载的云厂商监控或 Agent 组件。')
        return
    independent = False
    authorized = False
    if detected & {'cloud-init', 'aliyun-assist', 'tat'}:
        print('提示：卸载云助手会影响云控制台网页免密登录；cloud-init 含初始化配置。')
        independent = ask('已通过独立 SSH 登录且网络已持久化？y/N', 'N').lower() == 'y'
    if detected & {'aegis', 'yunjing'}:
        print('提示：安全客户端（安骑士/云镜）需先在云控制台关闭自保护或完成卸载授权。')
        authorized = ask('已完成控制台卸载授权？y/N', 'N').lower() == 'y'
    approved = agent_batch.plan(ctx, scope=scope, console_authorized=authorized, network_independent=independent)
    screen('批量卸载 · 执行清单')
    render(approved)
    if not any(item['status'] == 'ready' for item in approved['entries']):
        print('\n暂无可直接执行的项目，请按上方提示满足前置条件后重试。')
        return
    answer = ask('确认执行请输入 remove-all（其他输入取消）')
    if answer != 'remove-all':
        print('已取消，未执行卸载。')
        return
    print('\n正在执行官方卸载，请稍候……\n')
    render(agent_batch.execute(ctx, approved, confirmation=answer))


def agent_remove_single(ctx):
    components = list(agent.CATALOG)
    choice = choose('单项官方卸载', [(str(i + 1), AGENTS.get(name, name)) for i, name in enumerate(components)])
    if choice is None:
        raise Back()
    component = components[int(choice) - 1]
    screen(AGENTS.get(component, component) + ' · 官方卸载计划')
    if run(ctx, ['agent', 'remove', component, '--dry-run']):
        return
    if ask('核实后继续卸载？y/N', 'N').lower() != 'y':
        print('已取消。')
        return
    command = ['agent', 'remove', component]
    if component == 'cloud-init':
        if ask('确认网络与 SSH 已独立持久化，请输入 network-independent') != 'network-independent':
            print('已取消。')
            return
        command.append('--confirm-network-independent')
    else:
        script = ask('官方卸载脚本路径（留空使用已检测路径）')
        if script:
            command += ['--official-script', script]
        command += ['--sha256', ask('官方脚本 SHA256')]
        if agent.CATALOG[component].get('protected'):
            if ask('已在控制台完成卸载授权？y/N', 'N').lower() != 'y':
                print('已取消。')
                return
            command.append('--console-authorized')
    run(ctx, command)


def agent_menu(ctx):
    submenu(ctx, '云厂商监控清理', [
        ('1', '检测监控 / Agent', lambda: run(ctx, ['agent', 'audit'])),
        ('2', '一键卸载全部（含 cloud-init）', lambda: remove_all(ctx, 'all')),
        ('3', '仅卸载监控 Agent', lambda: remove_all(ctx, 'monitoring')),
        ('4', '查看上次卸载报告', lambda: run(ctx, ['agent', 'removal-report'])),
    ])


def edit_rule(ctx, operation):
    if run(ctx, ['pf', 'rule', 'list']):
        return
    command = ['pf', 'rule', operation]
    if operation in ('edit', 'delete'):
        command.append(ask('规则序号（从 0 开始）'))
    if operation in ('add', 'edit'):
        for flag, label in (('listen', '监听地址 IP:端口'), ('remote', '目标地址 IP:端口')):
            value = ask(label + ('（留空保留）' if operation == 'edit' else ''))
            if value or operation == 'add':
                command += ['--' + flag, value]
        proto = ask('协议：1 TCP / 2 UDP / 3 TCP+UDP', '3')
        if proto not in ('1', '2', '3'):
            raise Error('协议请选择 1、2 或 3')
        command += ['--protocol', {'1': 'tcp', '2': 'udp', '3': 'both'}[proto]]
    if ask('保存后立即重启 Realm 生效？y/N', 'N').lower() == 'y':
        command.append('--apply')
    run(ctx, command)


def pf_rule_action(ctx):
    op = ask('操作：1 添加 / 2 修改 / 3 删除（0 返回）', '0')
    if op == '0':
        raise Back()
    if op not in ('1', '2', '3'):
        raise Error('请输入 1、2 或 3')
    edit_rule(ctx, {'1': 'add', '2': 'edit', '3': 'delete'}[op])


def pf_status_logs(ctx):
    run(ctx, ['pf', 'service', 'status'])
    print()
    run(ctx, ['pf', 'service', 'logs'])


def pf_menu(ctx):
    submenu(ctx, 'Realm / MPTCP 端口转发', [
        ('1', '安装 / 修复 Realm 转发脚本（xwPF）', lambda: run(ctx, ['pf', 'repair'])),
        ('2', '查看转发规则', lambda: run(ctx, ['pf', 'rule', 'list'])),
        ('3', '添加 / 修改 / 删除规则', lambda: pf_rule_action(ctx)),
        ('4', '查看服务状态与日志', lambda: pf_status_logs(ctx)),
        ('5', '重启 Realm 服务', lambda: run(ctx, ['pf', 'service', 'restart'])),
        ('6', 'MPTCP 内核 L4 转发（部署 / 状态 / 退机清理）', lambda: mptcp_menu(ctx) or False),
    ])


def watch_progress(ctx):
    from .progress import watch
    return watch(ctx)


def configure_traffic_params(ctx):
    from . import ratio, traffic
    item = configuration(ctx)['traffic']
    print('修改流量伪装参数（直接回车保留当前值；输入 0 取消）。\n')
    while True:
        supplied = ask('目标比例 上行:下行（0 返回）', item.get('ratio', '1:2.5'))
        if supplied == '0':
            raise Back()
        try:
            normalized = ratio.normalize(supplied)
            break
        except Error as exc:
            print('输入有误：' + clean(exc))
    cmd = [
        'traffic', 'configure',
        '--strategy', 'ratio',
        '--ratio', normalized,
        '--mbps', ask('补流限速 Mbps', item.get('mbps', 12.5)),
        '--daily-gb', ask('每日兜底上限 GB', int(item.get('daily_bytes', 90_000_000_000) / 1e9)),
        '--max-concurrency', ask('最大连接数（推荐 2）', item.get('max_concurrency', 2)),
    ]
    if run(ctx, cmd):
        return
    traffic.initialize_meter(ctx)


def configure_qos_custom(ctx):
    from .qos import load_settings
    cfg = load_settings(ctx)
    print('修改防限速阶梯与防护参数（直接回车采用现网推荐默认值）。\n')
    run(ctx, [
        'qos', 'apply',
        '--normal-mbps', ask('非高峰常态突发上限 Mbps', cfg['normal_mbps']),
        '--step1-mbps', ask('非高峰一档回落 Mbps', cfg['step1_mbps']),
        '--step2-mbps', ask('非高峰二档保护 Mbps', cfg['step2_mbps']),
        '--peak-normal-mbps', ask('晚高峰(19:30-23:30) 常态上限 Mbps', cfg['peak_normal_mbps']),
        '--peak-step1-mbps', ask('晚高峰一档回落 Mbps', cfg['peak_step1_mbps']),
        '--peak-step2-mbps', ask('晚高峰二档保护 Mbps', cfg['peak_step2_mbps']),
        '--udp-limit-mbps', ask('UDP 独立防突发上限 Mbps', cfg['udp_limit_mbps']),
        '--conn-limit', ask('单源 IP 并发 TCP 硬上限', cfg['conn_limit']),
        '--conn-soft-max', ask('整机空闲回收触发 TCP 上限（推荐 46）', cfg['conn_soft_max']),
        '--conn-target', ask('空闲连接回收目标 TCP 数（推荐 36）', cfg['conn_target']),
    ])


def traffic_control_menu(ctx):
    submenu(ctx, '补流任务启停与源站管理', [
        ('1', '一键填入微信官方安装包源（6 源）', lambda: run(ctx, ['traffic', 'authorize', '--preset', 'wechat', '--replace'])),
        ('2', '启用自动补流定时任务', lambda: run(ctx, ['traffic', 'enable', '--replace-legacy'])),
        ('3', '暂停下载', lambda: run(ctx, ['traffic', 'pause'])),
        ('4', '解除暂停', lambda: run(ctx, ['traffic', 'resume'])),
        ('5', '停止当前下载', lambda: run(ctx, ['traffic', 'stop'])),
        ('6', '关闭自动补流定时任务', lambda: run(ctx, ['traffic', 'disable'])),
    ])


def manual_download(ctx):
    item = configuration(ctx)['traffic']
    urls = item['authorized_urls']
    if not urls:
        print('当前未授权下载源，自动填入微信官方安装包源……')
        if run(ctx, ['traffic', 'authorize', '--preset', 'wechat', '--replace']):
            return
    cmd = ['traffic', 'download', '--mb', ask('本次手动测速下载 MB（流式丢弃不占硬盘）', '10')]
    if item.get('strategy') == 'ratio' and ask('即使比例已满足也强制实测？y/N', 'N').lower() == 'y':
        cmd.append('--ignore-ratio')
    run(ctx, cmd)


def ratio_seed(ctx):
    print('输入当前整机累计总流量（用于重启后补录历史，不会清零当日预算）。\n')
    run(ctx, ['traffic', 'ratio-seed', '--upload-gb', ask('累计上行 GB'), '--download-gb', ask('累计下行 GB')])


def configure_lightweight(ctx):
    item = configuration(ctx)['traffic']
    print('轻量服务器补流防抖与拥塞长退避设置（不影响已有流量统计）。\n')
    jitter = ask('开启每批速率随机抖动（0.6x–1.0x）？y/N', 'y' if item.get('rate_jitter', True) else 'n').lower()
    adaptive = ask('≤10 Mbps 自动收紧并发（1–2 连接）？y/N', 'y' if item.get('adaptive_concurrency', True) else 'n').lower()
    backoff = ask('开启疑似限速/拥塞自动长退避？y/N', 'y' if item.get('congestion_backoff_enabled', True) else 'n').lower()
    run(ctx, [
        'traffic', 'configure',
        '--rate-jitter' if jitter == 'y' else '--no-rate-jitter',
        '--adaptive-concurrency' if adaptive == 'y' else '--no-adaptive-concurrency',
        '--congestion-backoff' if backoff == 'y' else '--no-congestion-backoff',
        '--congestion-cooldown-min-seconds', ask('拥塞长退避最少秒数', item.get('congestion_cooldown_min_seconds', 900)),
        '--congestion-cooldown-max-seconds', ask('拥塞长退避最多秒数', item.get('congestion_cooldown_max_seconds', 1800)),
    ])


def qos_rules_menu(ctx):
    submenu(ctx, '防限速规则管理', [
        ('1', '查看防限速实时状态与重传率', lambda: run(ctx, ['qos', 'status'])),
        ('2', '一键部署/更新默认防限速规则（现网参数）', lambda: run(ctx, ['qos', 'apply'])),
        ('3', '自定义防限速档位参数', lambda: configure_qos_custom(ctx)),
        ('4', '停用防限速规则（保留 SSH 与 Realm）', lambda: run(ctx, ['qos', 'disable'])),
    ])


def traffic_tools_menu(ctx):
    submenu(ctx, '手动实测与历史流量校准', [
        ('1', '手动下载实测（微信安装包，流式丢弃）', lambda: manual_download(ctx)),
        ('2', '补录 / 校准整机历史累计流量', lambda: ratio_seed(ctx)),
    ])


def traffic_qos_overview(ctx):
    run(ctx, ['traffic', 'status'])
    run(ctx, ['qos', 'status'])


def traffic_params_menu(ctx):
    submenu(ctx, '修改补流参数', [
        ('1', '比例 / 限速 / 日上限 / 并发', lambda: configure_traffic_params(ctx)),
        ('2', '速率抖动与拥塞退避', lambda: configure_lightweight(ctx)),
    ])


def traffic_qos_menu(ctx):
    submenu(ctx, '流量伪装与防限速', [
        ('1', '实时下载进度（每秒刷新）', lambda: watch_progress(ctx)),
        ('2', '补流与防限速状态总览', lambda: traffic_qos_overview(ctx)),
        ('3', '启停任务与重置微信源', lambda: traffic_control_menu(ctx) or False),
        ('4', '修改补流参数（比例 / 限速 / 抖动）', lambda: traffic_params_menu(ctx) or False),
        ('5', '防限速规则（部署 / 自定义 / 停用）', lambda: qos_rules_menu(ctx) or False),
        ('6', '手动实测与校准历史流量', lambda: traffic_tools_menu(ctx) or False),
    ])


def health_menu(ctx):
    submenu(ctx, '系统体检与网络诊断', [
        ('1', '系统与网络体检（网卡 / 路由 / SSH / 端口）', lambda: run(ctx, ['health'])),
        ('2', '查看云平台识别', lambda: run(ctx, ['cloud', 'show'])),
    ])


def update_tool(ctx):
    if run(ctx, ['update', '--check']):
        return
    if ask('确认下载、校验并更新 流量伪装？y/N', 'N').lower() == 'y':
        run(ctx, ['update'])
    else:
        print('未执行更新。')


def backup_restore_action(ctx):
    op = ask('操作：1 创建备份 / 2 恢复备份（0 返回）', '1')
    if op == '0':
        raise Back()
    if op == '1':
        run(ctx, ['backup', 'create'])
    elif op == '2':
        run(ctx, ['backup', 'restore', ask('备份文件路径'), '--apply'])
    else:
        raise Error('请输入 1 或 2')


def maintenance_menu(ctx):
    submenu(ctx, '工具维护', [
        ('1', '备份 / 恢复配置', lambda: backup_restore_action(ctx)),
        ('2', '检查并更新工具', lambda: update_tool(ctx)),
        ('3', '查看最近日志', lambda: run(ctx, ['logs'])),
        ('4', '卸载本工具', lambda: run(ctx, ['uninstall'])),
    ])


def run_init_wizard(ctx):
    from . import agent_batch, forwarder
    from .presentation import render

    done = []

    # ── 步骤 1/3：监控检测与清理 ──
    screen('一键初始化 · 步骤 1/3（监控检测与清理）')
    if ask('是否检测并清理云厂商监控 / Agent？Y/n', 'Y').lower() != 'n':
        render(agent.audit(ctx))
        plan = agent_batch.plan(ctx, scope='all')
        detected = [e['id'] for e in plan['entries'] if e['status'] not in ('not_detected', 'excluded')]
        if detected:
            if ask('\n检测到云监控/Agent，是否一键卸载全部（含 cloud-init）？Y/n', 'Y').lower() != 'n':
                remove_all(ctx, 'all')
            elif ask('改为仅卸载监控类 Agent？y/N', 'N').lower() == 'y':
                remove_all(ctx, 'monitoring')
        else:
            print('\n未检测到云厂商监控组件。')
        done.append('✓ 监控检测清理')
        ask('\n步骤 1 完成，按回车清屏进入下一步', '')
    else:
        done.append('× 监控检测清理（已跳过）')

    # ── 步骤 2/3：流量伪装 + 防限速规则 ──
    screen('一键初始化 · 步骤 2/3（流量伪装与防限速）')
    if ask('是否配置流量伪装（微信官方安装包）+ 防限速规则？Y/n', 'Y').lower() != 'n':
        print('\n当前前置机推荐默认参数：')
        print('  • 微信官方安装包 6 源（腾讯大陆 CDN，流式丢弃不占硬盘）')
        print('  • 比例 1:2.5 · 限速 12.5 Mbps · 日兜底 90 GB · 北京时间 24h 作息曲线')
        print('  • CAKE 四档 150/85/50/32 + 晚高峰(19:30-23:30) 110/65/40/25 + 5m/10m 信用桶保命 + 重传自保 8%')
        print('  • 无感连接管控：空闲 ≥30s 自动回收，整机 TCP 控在 46 以下（不碰 SSH/活跃流/UDP）')
        print('  • UDP 45 Mbps 防突发 + 单源 IP 200 硬上限 + 快速连接回收 + BBR/ECN\n')
        if ask('直接使用以上默认参数？（输 n 逐项自定义）Y/n', 'Y').lower() != 'n':
            run(ctx, ['quickstart', '--replace-legacy'])
            done.append('✓ 流量伪装+防限速+连接管控（默认参数）')
        else:
            run(ctx, [
                'quickstart', '--replace-legacy',
                '--ratio', ask('目标比例 上行:下行', '1:2.5'),
                '--mbps', ask('微信安装包补流限速 Mbps', '12.5'),
                '--daily-gb', ask('每日补流兜底上限 GB', '90'),
                '--normal-mbps', ask('非高峰常态突发上限 Mbps', '150'),
                '--step1-mbps', ask('非高峰一档回落 Mbps', '85'),
                '--step2-mbps', ask('非高峰二档保护 Mbps', '50'),
                '--peak-normal-mbps', ask('晚高峰(19:30-23:30) 常态上限 Mbps', '110'),
                '--peak-step1-mbps', ask('晚高峰一档回落 Mbps', '65'),
                '--peak-step2-mbps', ask('晚高峰二档保护 Mbps', '40'),
                '--udp-limit-mbps', ask('UDP 独立防突发上限 Mbps', '45'),
                '--conn-limit', ask('单源 IP 并发 TCP 硬上限', '200'),
                '--conn-soft-max', ask('整机空闲回收触发 TCP 上限', '46'),
                '--conn-target', ask('空闲连接回收目标 TCP 数', '36'),
            ])
            done.append('✓ 流量伪装+防限速+连接管控（自定义参数）')
        ask('\n步骤 2 完成，按回车清屏进入下一步', '')
    else:
        done.append('× 流量伪装+防限速（已跳过）')

    # ── 步骤 3/4：安装 Realm 转发脚本 ──
    screen('一键初始化 · 步骤 3/4（安装 Realm 转发脚本）')
    if ask('是否运行安装 Realm 转发脚本（xwPF）？Y/n', 'Y').lower() != 'n':
        ctx.require_root()
        render(forwarder.repair(ctx, interactive=sys.stdin.isatty() and sys.stdout.isatty()))
        done.append('✓ 安装 Realm 转发脚本')
        ask('\n步骤 3 完成，按回车清屏进入下一步', '')
    else:
        done.append('× 安装 Realm 转发脚本（已跳过）')

    # ── 步骤 4/4：内核 L4 MPTCP/UDP 转发 ──
    screen('一键初始化 · 步骤 4/4（内核 L4 MPTCP/UDP 转发）')
    if ask('是否配置本机内核 L4 MPTCP/UDP 转发？y/N', 'N').lower() == 'y':
        target_ip = ask('下游目标 IPv4 地址', '')
        raw_maps = ask('端口映射（逗号分隔，例如 20001:30001,20002:30002）', '')
        maps = [x.strip() for x in raw_maps.split(',') if x.strip()]
        if target_ip and maps:
            cmd = ['mptcp', 'apply', '--target', target_ip]
            for item in maps:
                cmd += ['--map', item]
            run(ctx, cmd)
            done.append('✓ 内核 L4 MPTCP/UDP 转发')
        else:
            done.append('× 内核 MPTCP 转发（未填目标或映射已跳过）')
        ask('\n步骤 4 完成，按回车查看总结', '')
    else:
        done.append('× 内核 MPTCP 转发（已跳过）')

    screen('一键初始化 · 全部完成')
    for line in done:
        print('  ' + line)
    print('\n日常输入 sudo wz 可打开精简菜单，输入 pf 可打开 Realm 转发面板。')


def mptcp_menu(ctx):
    from . import mptcp as mp_mod

    def _fmt_maps(cfg):
        return ','.join('{}:{}'.format(m['listen'], m['remote']) for m in (cfg or {}).get('port_maps', []))

    def do_apply():
        cur = mp_mod.load_relay_settings(ctx) or {}
        target_ip = ask('下游目标 IPv4 地址（留空取消）', cur.get('target_ip', ''))
        if not target_ip:
            raise Back()
        raw_maps = ask('端口映射（逗号分隔，如 20001:30001,20002:30002）', _fmt_maps(cur))
        maps = [x.strip() for x in raw_maps.split(',') if x.strip()]
        if not maps:
            raise Back()
        cmd = ['mptcp', 'apply', '--target', target_ip, '--check']
        for item in maps:
            cmd += ['--map', item]
        run(ctx, cmd)

    def do_add():
        cur = mp_mod.load_relay_settings(ctx) or {}
        if cur.get('port_maps'):
            print('当前已配置：{} → {}\n'.format(cur.get('target_ip'), _fmt_maps(cur)))
        target_ip = cur.get('target_ip') or ask('首次配置请填下游目标 IPv4（留空取消）', '')
        if not target_ip:
            raise Back()
        raw_maps = ask('要新增或修改的映射（如 20003:30003，可逗号分隔）', '')
        maps = [x.strip() for x in raw_maps.split(',') if x.strip()]
        if not maps:
            raise Back()
        cmd = ['mptcp', 'add', '--target', target_ip, '--check']
        for item in maps:
            cmd += ['--map', item]
        run(ctx, cmd)

    def do_remove():
        cur = mp_mod.load_relay_settings(ctx) or {}
        if not cur.get('port_maps'):
            print('当前没有已保存的端口映射。')
            return
        print('当前映射：{}\n'.format(_fmt_maps(cur)))
        raw_ports = ask('输入要删除的本地监听端口（可逗号分隔，留空取消）', '')
        ports = [x.strip() for x in raw_ports.split(',') if x.strip()]
        if not ports:
            raise Back()
        cmd = ['mptcp', 'remove']
        for p in ports:
            cmd += ['--port', p]
        run(ctx, cmd)

    def do_backend():
        cur = mp_mod.load_backend_settings(ctx) or {}
        default_relays = ','.join(cur.get('relay_ips') or [])
        raw = ask('输入所有前置机的公网 IPv4（逗号分隔，留空取消）', default_relays)
        if not raw.strip():
            raise Back()
        run(ctx, ['mptcp', 'backend', 'apply', '--relay', raw.strip()])

    def do_disable():
        which = ask('停用范围：1=前置转发  2=落地端广播  3=全部（留空取消）', '')
        if which not in ('1', '2', '3'):
            raise Back()
        if ask('确认执行停用并清理对应规则与开机服务？y/N', 'N').lower() != 'y':
            print('已取消。')
            return
        if which in ('1', '3'):
            run(ctx, ['mptcp', 'disable'])
        if which in ('2', '3'):
            run(ctx, ['mptcp', 'backend', 'disable'])

    submenu(ctx, 'MPTCP 多路聚合管理', [
        ('1', '查看本机 MPTCP 状态与流量计数（前置 + 落地）', lambda: run(ctx, ['mptcp', 'status'])),
        ('2', '前置模式 · 全量配置/更新转发（自动带入当前配置）', do_apply),
        ('3', '前置模式 · 增量添加/修改单条端口映射', do_add),
        ('4', '前置模式 · 删除单条端口映射', do_remove),
        ('5', '前置模式 · 端口冲突检测与下游连通性自检', lambda: run(ctx, ['mptcp', 'check'])),
        ('6', '落地模式 · 一键配置本机为落地端（signal + 防死锁调优）', do_backend),
        ('7', '查看三端配套接入指引（前置 / 落地 / 客户端）', lambda: run(ctx, ['mptcp', 'guide'])),
        ('8', '停用并清理本机 MPTCP（前置转发 / 落地端）', do_disable),
    ])


def menu(ctx):
    choices = [
        ('1', '★ 一键初始化全流程（清监控 → 流量伪装+防限速 → 装 Realm 转发脚本）'),
        ('2', '流量伪装与防限速（微信补流 / CAKE / 晚高峰 / UDP / 进度）'),
        ('3', 'Realm / MPTCP 端口转发（Realm 规则 / MPTCP 多路聚合）'),
        ('4', '云厂商监控清理（检测 / 一键卸载 Agent）'),
        ('5', '系统体检与网络诊断（网卡 / 路由 / SSH / 云平台）'),
        ('6', '工具维护（备份恢复 / 日志 / 更新 / 卸载）'),
    ]
    try:
        while True:
            choice = choose('主菜单', choices, '退出工具', {'q': '0', 'Q': '0'})
            if choice is None:
                print('\n已退出 流量伪装。')
                return
            if choice == '1':
                action_page(ctx, '一键初始化全流程', lambda: run_init_wizard(ctx))
            elif choice == '2':
                traffic_qos_menu(ctx)
            elif choice == '3':
                pf_menu(ctx)
            elif choice == '4':
                agent_menu(ctx)
            elif choice == '5':
                health_menu(ctx)
            elif choice == '6':
                maintenance_menu(ctx)
    except (EndMenu, KeyboardInterrupt):
        print('\n已退出 流量伪装。')
