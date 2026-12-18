import argparse
import json
import math
import os
from pathlib import Path
import subprocess
import sys
from . import __version__, agent, backup, forwarder, health, traffic
from .core import Context, Error, atomic, configuration, confirm, read_json, save_config, write_json
from .platform import detect, service


def output(value, human=False, args=None):
    if value is None:
        return
    if human:
        from .presentation import render
        render(value, args)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


class HumanParser(argparse.ArgumentParser):
    def error(self, message):
        raise Error('输入有误：' + message)


def parser(human=False):
    p = (HumanParser if human else argparse.ArgumentParser)(description='VPS Toolkit：Linux 环境、Agent 官方管理、PF/Realm、授权下行测试')
    p.add_argument('--human', action='store_true', help='显示中文可读结果；默认命令行输出 JSON')
    p.add_argument('--version', action='version', version='vps-toolkit ' + __version__)
    p.add_argument('--root', default='/', help='离线检查根目录；不允许执行宿主机服务操作')
    sub = p.add_subparsers(dest='module')
    for name in ('info', 'health', 'network', 'wizard'):
        sub.add_parser(name)
    cloud = sub.add_parser('cloud').add_subparsers(dest='action', required=True)
    cloud.add_parser('show')
    select = cloud.add_parser('select')
    select.add_argument('provider', choices=['aliyun', 'tencent', 'huawei', 'baidu', 'ucloud', 'jdcloud', 'generic'])
    agents = sub.add_parser('agent').add_subparsers(dest='action', required=True)
    for name in ('audit', 'verify', 'report'):
        q = agents.add_parser(name)
        if name == 'report':
            q.add_argument('--output')
    q = agents.add_parser('remove')
    q.add_argument('component', choices=sorted(agent.CATALOG))
    q.add_argument('--dry-run', action='store_true')
    q.add_argument('--confirm')
    q.add_argument('--console-authorized', action='store_true')
    q.add_argument('--confirm-network-independent', action='store_true')
    q.add_argument('--official-script')
    q.add_argument('--sha256')
    q = agents.add_parser('remove-all', help='按清单一次确认，尽力卸载全部已检测 Agent')
    q.add_argument('--scope', choices=['all', 'monitoring'], default='all')
    q.add_argument('--keep-cloud-init', action='store_true')
    q.add_argument('--dry-run', action='store_true')
    q.add_argument('--confirm')
    q.add_argument('--console-authorized', action='store_true')
    q.add_argument('--confirm-network-independent', action='store_true')
    agents.add_parser('removal-report')
    pf = sub.add_parser('pf').add_subparsers(dest='action', required=True)
    for name in ('install', 'repair'):
        q = pf.add_parser(name)
        q.add_argument('--archive')
        q.add_argument('--restart', action='store_true')
    for name in ('status', 'diagnose', 'legacy'):
        pf.add_parser(name)
    q = pf.add_parser('service')
    q.add_argument('operation', choices=['start', 'stop', 'restart', 'enable', 'disable', 'status', 'logs'])
    rules = pf.add_parser('rule').add_subparsers(dest='rule_action', required=True)
    rules.add_parser('list')
    for name in ('add', 'edit', 'delete'):
        q = rules.add_parser(name)
        if name != 'add':
            q.add_argument('index', type=int)
        if name != 'delete':
            q.add_argument('--listen', required=name == 'add')
            q.add_argument('--remote', required=name == 'add')
            q.add_argument('--protocol', choices=['tcp', 'udp', 'both'], default='both')
        q.add_argument('--apply', action='store_true', help='显式重启 Realm 应用规则，失败回滚')
    for name in ('import', 'export'):
        q = pf.add_parser(name)
        q.add_argument('file')
        if name == 'import':
            q.add_argument('--apply', action='store_true')
    t = sub.add_parser('traffic').add_subparsers(dest='action', required=True)
    for name in ('status', 'progress', 'watch', 'tick', 'pause', 'stop', 'disable'):
        t.add_parser(name)
    q = t.add_parser('resume')
    q.add_argument('--job')
    for name in ('download', 'test'):
        q = t.add_parser(name)
        size = q.add_mutually_exclusive_group()
        size.add_argument('--mb', type=float)
        size.add_argument('--gb', type=float)
        q.add_argument('--url')
        q.add_argument('--mbps', type=float)
        q.add_argument('--max-runtime', type=int)
        q.add_argument('--sha256')
        q.add_argument('--ignore-ratio', action='store_true', help='显式手动实测忽略比例缺口，仍遵守日/月预算')
    q = t.add_parser('authorize')
    q.add_argument('url', nargs='?')
    q.add_argument('--remove', action='store_true')
    q.add_argument('--preset', choices=['wechat'], help='一键填入官方预设下载源（如 wechat 微信安装包）')
    q.add_argument('--replace', action='store_true', help='使用 --preset 时替换已有下载源列表')
    q = t.add_parser('configure')
    for flag in ('daily-gb', 'monthly-gb', 'task-gb', 'mbps', 'link-mbps', 'reserve-mbps',
                 'batch-seconds', 'cooldown-min-seconds', 'cooldown-max-seconds',
                 'rate-jitter-min-ratio', 'congestion-speed-ratio',
                 'congestion-cooldown-min-seconds', 'congestion-cooldown-max-seconds'):
        q.add_argument('--' + flag, type=float)
    for flag in ('max-runtime', 'max-concurrency', 'congestion-slow-batches', 'congestion-retry-threshold'):
        q.add_argument('--' + flag, type=int)
    for flag, dest in (('rate-jitter', 'rate_jitter'),
                       ('adaptive-concurrency', 'adaptive_concurrency'),
                       ('congestion-backoff', 'congestion_backoff_enabled')):
        group = q.add_mutually_exclusive_group()
        group.add_argument('--' + flag, dest=dest, action='store_true', default=None)
        group.add_argument('--no-' + flag, dest=dest, action='store_false', default=None)
    for flag in ('timezone', 'times', 'window', 'hourly-weights'):
        q.add_argument('--' + flag)
    q.add_argument('--region', choices=['cn', 'mainland', 'overseas'])
    q.add_argument('--download-mode', choices=['file', 'speedtest'], help='分段文件下载或仅下行测速')
    q.add_argument('--strategy', choices=['quota', 'ratio'])
    q.add_argument('--ratio', help='上行:下行，例如 1:2')
    q.add_argument('--ratio-interface', help='auto 或出口网卡名称，多个用逗号分隔')
    q.add_argument('--ratio-schedule', choices=['follow', 'random'])
    q.add_argument('--ratio-tolerance-pct', type=float)
    q = t.add_parser('ratio-seed', help='补录当前累计上下行流量；不清零下载预算')
    q.add_argument('--upload-gb', type=float, required=True)
    q.add_argument('--download-gb', type=float, required=True)
    q = t.add_parser('enable')
    q.add_argument('--replace-legacy', action='store_true')
    backups = sub.add_parser('backup').add_subparsers(dest='action', required=True)
    q = backups.add_parser('create')
    q.add_argument('--output')
    q = backups.add_parser('restore')
    q.add_argument('file')
    q.add_argument('--apply', action='store_true')
    q.add_argument('--confirm')
    sub.add_parser('logs')
    q = sub.add_parser('update')
    q.add_argument('--check', action='store_true')
    q.add_argument('--installer')
    q.add_argument('--sha256')
    q = sub.add_parser('uninstall')
    q.add_argument('--confirm')
    qos_sub = sub.add_parser('qos', help='阿里云/轻量防限速套件（CAKE 动态阶梯 / 晚高峰 / UDP 限流 / 单 IP 并发 / 重传自保）').add_subparsers(dest='action', required=True)
    qos_sub.add_parser('status')
    qos_sub.add_parser('disable')
    qa = qos_sub.add_parser('apply')
    for flag in ('normal-mbps', 'step1-mbps', 'step2-mbps', 'step3-mbps',
                 'peak-normal-mbps', 'peak-step1-mbps', 'peak-step2-mbps', 'peak-step3-mbps',
                 'cake-rtt-ms', 'udp-limit-mbps', 'conn-limit', 'syn-rate',
                 'conn-soft-max', 'conn-target', 'conn-idle-sec'):
        qa.add_argument('--' + flag, type=int)
    qa.add_argument('--peak-start')
    qa.add_argument('--peak-end')
    qa.add_argument('--no-peak', action='store_true')
    qa.add_argument('--no-retrans', action='store_true')
    qa.add_argument('--no-conn-guard', action='store_true')
    qa.add_argument('--reset-defaults', action='store_true')
    qa.add_argument('--no-shield', action='store_true')
    qa.add_argument('--no-sysctl', action='store_true')
    qa.add_argument('--no-realm-tuning', action='store_true')
    qa.add_argument('--dry-run', action='store_true')
    qs = sub.add_parser('quickstart', help='一键配置：防限速套件 + 微信官方安装包限速补流')
    for flag in ('mbps', 'daily-gb', 'monthly-gb'):
        qs.add_argument('--' + flag, type=float)
    for flag in ('max-concurrency', 'normal-mbps', 'step1-mbps', 'step2-mbps', 'step3-mbps',
                 'peak-normal-mbps', 'peak-step1-mbps', 'peak-step2-mbps', 'peak-step3-mbps',
                 'udp-limit-mbps', 'conn-limit',
                 'conn-soft-max', 'conn-target', 'conn-idle-sec'):
        qs.add_argument('--' + flag, type=int)
    qs.add_argument('--no-conn-guard', action='store_true')
    qs.add_argument('--ratio')
    qs.add_argument('--ratio-schedule', choices=['follow', 'random'])
    qs.add_argument('--ratio-interface')
    qs.add_argument('--keep-urls', action='store_true')
    qs.add_argument('--replace-legacy', action='store_true')
    qs.add_argument('--no-enable-traffic', action='store_true')
    qs.add_argument('--no-qos', action='store_true')
    qs.add_argument('--no-shield', action='store_true')
    qs.add_argument('--no-sysctl', action='store_true')
    qs.add_argument('--no-realm-tuning', action='store_true')
    qs.add_argument('--dry-run', action='store_true')
    mp = sub.add_parser('mptcp', help='内核 L4 MPTCP/UDP 透传转发、落地端广播与自检').add_subparsers(dest='action', required=True)
    mp.add_parser('status')
    mp.add_parser('guide')
    mpd = mp.add_parser('disable')
    mpd.add_argument('--dry-run', action='store_true')
    mpa = mp.add_parser('apply')
    mpa.add_argument('--target', required=True, help='下游目标 IPv4 地址')
    mpa.add_argument('--map', dest='port_maps', action='append', required=True, help='端口映射 本地:远端[:标签]，可重复')
    mpa.add_argument('--no-cve-shield', action='store_true')
    mpa.add_argument('--check', action='store_true', help='部署后自动检测下游端口连通性')
    mpa.add_argument('--dry-run', action='store_true')
    mpadd = mp.add_parser('add')
    mpadd.add_argument('--map', dest='port_maps', action='append', required=True, help='新增或更新映射 本地:远端[:标签]')
    mpadd.add_argument('--target', help='可选：同时修改或首次指定下游目标 IPv4')
    mpadd.add_argument('--no-cve-shield', action='store_true')
    mpadd.add_argument('--check', action='store_true')
    mpadd.add_argument('--dry-run', action='store_true')
    mprm = mp.add_parser('remove')
    mprm.add_argument('--port', dest='ports', action='append', required=True, help='要删除的本地监听端口，可重复')
    mprm.add_argument('--dry-run', action='store_true')
    mpchk = mp.add_parser('check')
    mpchk.add_argument('--target', help='可选：指定测试目标 IPv4')
    mpchk.add_argument('--map', dest='port_maps', action='append', help='可选：指定测试映射')
    mpchk.add_argument('--timeout', type=float, default=2.0)
    mpb = mp.add_parser('backend', help='MPTCP 落地端（signal 广播与防死锁调优）').add_subparsers(dest='backend_action', required=True)
    mpb.add_parser('status')
    mpbd = mpb.add_parser('disable')
    mpbd.add_argument('--dry-run', action='store_true')
    mpba = mpb.add_parser('apply')
    mpba.add_argument('--relay', dest='relays', action='append', required=True, help='前置公网 IPv4（可重复或逗号分隔）')
    mpba.add_argument('--subflows', type=int, help='允许的子流上限（1-8，默认自动按前置数计算）')
    mpba.add_argument('--no-stability', action='store_true', help='跳过防单子流死锁 sysctl 调优')
    mpba.add_argument('--dry-run', action='store_true')
    return p


def download_child(ctx, args):
    if os.name == 'posix' and os.geteuid() == 0 and ctx.root == Path('/'):
        import pwd
        try:
            account = pwd.getpwnam('traffic-scheduler')
        except KeyError:
            raise Error('请先运行安装器建立独立下载账户')
        command = ['runuser', '-u', account.pw_name, '--', sys.executable,
                   str(Path(__file__).resolve().parents[1] / 'run.py')]
        if getattr(args, 'human', False):
            command.append('--human')
        command += ['traffic', args.action]
        for key in ('job', 'mb', 'gb', 'url', 'mbps', 'max_runtime', 'sha256'):
            value = getattr(args, key, None)
            if value is not None:
                command += ['--' + key.replace('_', '-'), str(value)]
        if getattr(args, 'ignore_ratio', False):
            command.append('--ignore-ratio')
        return {'returncode': subprocess.call(command)}
    return None


def enable_traffic(ctx, config, replace_legacy=False):
    init = detect(ctx)['init']
    if init not in ('systemd', 'openrc'):
        raise Error('没有可用的 systemd/OpenRC，配置与原任务状态保持不变')
    old = 'traffic-scheduler.timer' if init == 'systemd' else 'traffic-scheduler'
    new = 'vps-toolkit-traffic.timer' if init == 'systemd' else 'vps-toolkit-traffic'
    snapshots = {name: {state: service(ctx, name, state).returncode == 0
                        for state in ('is-enabled', 'is-active')} for name in (old, new)}
    if any(snapshots[old].values()) and not replace_legacy:
        raise Error('原定时任务仍启用或运行，已保留其状态；确认替换时使用 --replace-legacy')
    previous = json.loads(json.dumps(config))
    config['traffic']['enabled'] = True
    activated = False
    try:
        save_config(ctx, config)
        # Keep the old scheduler alive until the new timer is successfully activated.
        service(ctx, new, 'enable', check=True)
        service(ctx, new, 'start', check=True)
        activated = True
        if any(snapshots[old].values()):
            service(ctx, old, 'stop', check=True)
            service(ctx, old, 'disable', check=True)
    except Exception:
        save_config(ctx, previous)
        for name in (new, old) if activated else (new,):
            for state, yes, no in [('is-enabled', 'enable', 'disable'), ('is-active', 'start', 'stop')]:
                try:
                    service(ctx, name, yes if snapshots[name][state] else no)
                except Error:
                    pass
        raise


def traffic_dispatch(ctx, args):
    action = args.action
    if action in ('progress', 'watch'):
        from . import progress
        if action == 'progress':
            return progress.snapshot(ctx)
        progress.watch(ctx)
        return None
    if action == 'status':
        return traffic.status(ctx)
    if action == 'resume' and args.job and os.name == 'posix' and os.geteuid() == 0:
        ctx.require_root()
        traffic.set_control(ctx, 'resume')
    if action in ('download', 'test', 'tick') or action == 'resume' and args.job:
        child = download_child(ctx, args)
        if child is not None:
            return child
        if action == 'tick':
            return traffic.tick(ctx)
        if action == 'resume':
            return traffic.download(ctx, job_id=args.job)
        value = args.gb * 1e9 if args.gb is not None else args.mb * 1e6 if args.mb is not None else None
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise Error('任务下载量必须是有限正数')
        return traffic.download(ctx, size=int(value) if value is not None else None, mbps=args.mbps,
                                url=args.url, max_runtime=args.max_runtime, expected_sha256=args.sha256,
                                ignore_ratio=args.ignore_ratio)
    ctx.require_root()
    if action in ('pause', 'stop', 'resume'):
        traffic.set_control(ctx, action)
        if action == 'stop':
            try:
                service(ctx, 'traffic-scheduler', 'stop')
            except Error:
                pass
        return {'action': action, 'note': '不操作 Realm；停止/暂停在当前有限大小请求结束后生效'}
    config = configuration(ctx)
    item = config['traffic']
    if action == 'ratio-seed':
        values = (args.upload_gb, args.download_gb)
        if any(not math.isfinite(v) or v < 0 for v in values):
            raise Error('累计 GB 须为有限非负数')
        with traffic.engine.locked(ctx.path(item['state_dir'])):
            return traffic.ratio.seed(ctx, item, int(values[0] * 1e9), int(values[1] * 1e9))
    if action == 'authorize':
        if getattr(args, 'preset', None):
            urls = traffic.preset_urls(args.preset)
            if getattr(args, 'replace', False):
                item['authorized_urls'] = list(urls)
            else:
                for preset_url in urls:
                    if preset_url not in item['authorized_urls']:
                        item['authorized_urls'].append(preset_url)
        elif not args.url:
            raise Error('请提供下载 URL，或使用 --preset wechat 填入微信官方安装包源')
        elif args.remove:
            item['authorized_urls'] = [u for u in item['authorized_urls'] if u != args.url]
        elif args.url not in item['authorized_urls']:
            item['authorized_urls'].append(args.url)
    elif action == 'configure':
        for name in ('daily', 'monthly', 'task'):
            value = getattr(args, name + '_gb')
            if value is not None:
                if not math.isfinite(value) or value <= 0:
                    raise Error('流量预算须为有限正数')
                item[name + '_bytes'] = int(value * 1e9)
        for name in ('mbps', 'link_mbps', 'reserve_mbps', 'max_runtime', 'max_concurrency', 'region',
                     'strategy', 'ratio', 'ratio_interface', 'ratio_schedule', 'ratio_tolerance_pct', 'download_mode',
                     'batch_seconds', 'cooldown_min_seconds', 'cooldown_max_seconds',
                     'rate_jitter', 'rate_jitter_min_ratio', 'adaptive_concurrency',
                     'congestion_backoff_enabled', 'congestion_speed_ratio',
                     'congestion_slow_batches', 'congestion_retry_threshold',
                     'congestion_cooldown_min_seconds', 'congestion_cooldown_max_seconds'):
            value = getattr(args, name)
            if value is not None:
                item[name] = value
        if args.timezone is not None and args.timezone != item['timezone']:
            folder = ctx.path(item['state_dir'])
            if any((read_json(p) or {}).get('download', {}).get('bytes', 0) for p in folder.glob('quota-*.json')):
                raise Error('已有流量统计时不自动更换日期时区，请保留原时区以避免重复预算')
            item['timezone'] = args.timezone
        if args.times is not None:
            item['times'] = [v.strip() for v in args.times.split(',') if v.strip()]
        if args.window is not None:
            item['window'] = args.window.split('-')
        if args.hourly_weights is not None:
            item['hourly_weights'] = (list(traffic.engine.DEFAULT_HOURLY_WEIGHTS) if args.hourly_weights == 'estimated'
                                      else [1] * 24 if args.hourly_weights == 'uniform'
                                      else [float(v) for v in args.hourly_weights.split(',')])
    elif action in ('enable', 'disable'):
        if action == 'enable':
            if not item['authorized_urls']:
                raise Error('自动下载默认关闭，启用前必须先授权测试 URL')
            enable_traffic(ctx, config, args.replace_legacy)
            return {'saved': str(ctx.config_path), 'traffic': item, 'existing_daily_counts_preserved': True}
        else:
            item['enabled'] = False
            names = ('vps-toolkit-traffic.timer', 'traffic-scheduler.timer') if detect(ctx)['init'] == 'systemd' else ('vps-toolkit-traffic', 'traffic-scheduler')
            for name in names:
                try:
                    service(ctx, name, 'disable')
                    service(ctx, name, 'stop')
                except Error:
                    pass
    save_config(ctx, config)
    result = {'saved': str(ctx.config_path), 'traffic': item, 'existing_daily_counts_preserved': True}
    if action == 'configure' and item['strategy'] == 'ratio':
        result['machine_initialization'] = traffic.initialize_meter(ctx, item)
    return result


def dispatch(ctx, args):
    if args.module in ('info', 'health', 'network'):
        return health.report(ctx)
    if args.module == 'cloud':
        if args.action == 'select':
            ctx.require_root()
            config = configuration(ctx)
            config['cloud_override'] = args.provider
            save_config(ctx, config)
        return health.identify_cloud(ctx, configuration(ctx).get('cloud_override'))
    if args.module == 'agent':
        if args.action == 'remove-all':
            from . import agent_batch
            plan = agent_batch.plan(ctx, scope=args.scope, include_cloud_init=not args.keep_cloud_init,
                                    console_authorized=args.console_authorized,
                                    network_independent=args.confirm_network_independent)
            if args.dry_run:
                return plan
            if args.confirm is None:
                output(plan, human=args.human, args=args)
            return agent_batch.execute(ctx, plan, args.confirm)
        if args.action == 'removal-report':
            return read_json(ctx.state / 'agent-removal' / 'latest.json', {'note': '尚无批量卸载记录'})
        if args.action == 'remove':
            return agent.remove(ctx, args.component, dry_run=args.dry_run, confirmation=args.confirm,
                                console_authorized=args.console_authorized, script=args.official_script,
                                sha256=args.sha256, network_independent=args.confirm_network_independent)
        result = agent.audit(ctx)
        if args.action == 'report' and args.output:
            write_json(Path(args.output), result)
        return result
    if args.module == 'traffic':
        return traffic_dispatch(ctx, args)
    if args.module == 'pf':
        if args.action in ('status', 'diagnose'):
            return forwarder.diagnostics(ctx)
        if args.action == 'legacy':
            path = ctx.path('/usr/local/bin/pf')
            if not path.exists() or 'VPS_TOOLKIT_MANAGED' in path.read_text(errors='replace')[:300]:
                raise Error('未发现独立旧 PF 入口；直接使用 pf rule / pf service')
            ctx.require_root()
            return {'returncode': subprocess.call([str(path)])}
        if args.action == 'rule' and args.rule_action == 'list':
            return forwarder.rule(ctx, 'list')
        if args.action == 'export':
            settings = configuration(ctx)['forwarder']
            atomic(Path(args.file), ctx.path(settings['config']).read_bytes())
            return {'exported': args.file}
        ctx.require_root()
        if args.action in ('install', 'repair'):
            if args.action == 'repair' and not args.archive:
                return forwarder.repair(ctx, interactive=sys.stdin.isatty() and sys.stdout.isatty())
            return forwarder.install(ctx, archive=args.archive, restart=args.restart)
        if args.action == 'service':
            result = service(ctx, configuration(ctx)['forwarder']['service'], args.operation, check=True)
            return {'output': result.stdout}
        if args.action == 'import':
            return forwarder.save(ctx, json.loads(Path(args.file).read_text(encoding='utf-8')), args.apply)
        if args.action == 'rule':
            return forwarder.rule(ctx, args.rule_action, index=getattr(args, 'index', None),
                                  listen=getattr(args, 'listen', None), remote=getattr(args, 'remote', None),
                                  protocol=getattr(args, 'protocol', 'both'), apply=args.apply)
    if args.module == 'backup':
        ctx.require_root()
        return backup.create(ctx, args.output) if args.action == 'create' else backup.restore(ctx, args.file, not args.apply, args.confirm)
    if args.module == 'logs':
        path = ctx.path('/var/log/vps-toolkit/events.jsonl')
        return {'events': path.read_text(errors='replace').splitlines()[-80:] if path.exists() else []}
    if args.module in ('update', 'uninstall'):
        from .maintenance import update, uninstall
        return update(ctx, args) if args.module == 'update' else uninstall(ctx, args.confirm)
    if args.module == 'qos':
        from . import qos as qos_mod
        if args.action == 'status':
            return qos_mod.status(ctx)
        if args.action == 'disable':
            return qos_mod.disable(ctx)
        overrides = {
            key: getattr(args, key, None)
            for key in ('normal_mbps', 'step1_mbps', 'step2_mbps', 'step3_mbps',
                        'peak_normal_mbps', 'peak_step1_mbps', 'peak_step2_mbps', 'peak_step3_mbps',
                        'cake_rtt_ms', 'udp_limit_mbps', 'conn_limit', 'syn_rate',
                        'conn_soft_max', 'conn_target', 'conn_idle_sec',
                        'peak_start', 'peak_end')
            if getattr(args, key, None) is not None
        }
        if getattr(args, 'no_peak', False):
            overrides['peak_enabled'] = False
        if getattr(args, 'no_retrans', False):
            overrides['retrans_enabled'] = False
        if getattr(args, 'no_conn_guard', False):
            overrides['conn_guard_enabled'] = False
        return qos_mod.apply(ctx, overrides=overrides or None,
                             enable_shield=not getattr(args, 'no_shield', False),
                             enable_sysctl=not getattr(args, 'no_sysctl', False),
                             enable_realm_tuning=not getattr(args, 'no_realm_tuning', False),
                             dry_run=getattr(args, 'dry_run', False),
                             reset_defaults=getattr(args, 'reset_defaults', False))
    if args.module == 'quickstart':
        from . import quickstart as qs_mod
        opts = {k: getattr(args, k, None) for k in vars(args)
                if k not in ('module', 'human', 'root')}
        return qs_mod.run_quickstart(ctx, opts)
    if args.module == 'mptcp':
        from . import mptcp as mp_mod
        if args.action == 'status':
            return mp_mod.status(ctx)
        if args.action == 'guide':
            return mp_mod.guide(ctx)
        if args.action == 'disable':
            return mp_mod.disable(ctx, dry_run=getattr(args, 'dry_run', False))
        if args.action == 'add':
            shield = False if getattr(args, 'no_cve_shield', False) else None
            return mp_mod.add_maps(ctx, args.port_maps, target_ip=getattr(args, 'target', None),
                                   enable_cve_shield=shield, dry_run=getattr(args, 'dry_run', False),
                                   probe=getattr(args, 'check', False))
        if args.action == 'remove':
            return mp_mod.remove_ports(ctx, args.ports, dry_run=getattr(args, 'dry_run', False))
        if args.action == 'check':
            return mp_mod.check(ctx, target_ip=getattr(args, 'target', None),
                                port_maps=getattr(args, 'port_maps', None),
                                timeout=getattr(args, 'timeout', 2.0))
        if args.action == 'backend':
            if args.backend_action == 'status':
                return mp_mod.backend_status(ctx)
            if args.backend_action == 'disable':
                return mp_mod.backend_disable(ctx, dry_run=getattr(args, 'dry_run', False))
            return mp_mod.backend_apply(ctx, args.relays, enable_stability=not getattr(args, 'no_stability', False),
                                        subflows=getattr(args, 'subflows', None),
                                        dry_run=getattr(args, 'dry_run', False))
        return mp_mod.apply(ctx, args.target, port_maps=args.port_maps,
                            enable_cve_shield=not getattr(args, 'no_cve_shield', False),
                            dry_run=getattr(args, 'dry_run', False),
                            probe=getattr(args, 'check', False))
    if args.module == 'wizard':
        return wizard(ctx)
    return menu(ctx)


def wizard(ctx):
    from .menu import EndMenu, run_init_wizard
    try:
        run_init_wizard(ctx)
    except (EndMenu, KeyboardInterrupt):
        print('\n初始化向导已退出。')
    return None


def menu(ctx):
    from .menu import menu as interactive_menu
    return interactive_menu(ctx)


def main(argv=None, ctx=None, human=False):
    try:
        args = parser(human=human).parse_args(argv)
        args.human = human or args.human or args.module == 'wizard'
        context = ctx or Context(args.root)
        result = dispatch(context, args)
        output(result, human=args.human, args=args)
        if isinstance(result, dict) and (result.get('returncode', 0) != 0 or result.get('status') in ('failed', 'budget_exhausted', 'interrupted')):
            return 1
        return 0
    except (Error, OSError, ValueError, KeyboardInterrupt, traffic.engine.Stop) as exc:
        print('失败: ' + str(exc), file=sys.stderr)
        return 1
