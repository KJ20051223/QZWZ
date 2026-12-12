"""One-click configuration: anti-throttling QoS suite + WeChat installer rate-limited ratio download."""
import json
from . import backup, qos, traffic
from .core import Error, configuration, read_json, save_config
from .platform import detect, service
from .qos_templates import DEFAULT_QOS

DEFAULT_QUICKSTART = {
    'ratio': '1:2.5',
    'ratio_schedule': 'random',
    'ratio_interface': 'auto',
    'ratio_tolerance_pct': 0.0,
    'mbps': 12.5,
    'daily_gb': 90.0,
    'monthly_gb': 2700.0,
    'max_concurrency': 2,
    'batch_seconds': 30.0,
    'cooldown_min_seconds': 5.0,
    'cooldown_max_seconds': 10.0,
    'rate_jitter': True,
    'rate_jitter_min_ratio': 0.6,
    'adaptive_concurrency': False,
    'congestion_backoff_enabled': True,
    'congestion_speed_ratio': 0.6,
    'congestion_slow_batches': 3,
    'congestion_retry_threshold': 3,
    'congestion_cooldown_min_seconds': 900.0,
    'congestion_cooldown_max_seconds': 1800.0,
    'timezone': 'Asia/Shanghai',
    'region': 'cn',
    'download_mode': 'file',
}


def _apply_traffic_profile(ctx, config, options, replace_legacy=False, enable_traffic=True, dry_run=False):
    item = json.loads(json.dumps(config['traffic']))
    urls = traffic.preset_urls('wechat')
    if options.get('keep_urls'):
        for u in urls:
            if u not in item['authorized_urls']:
                item['authorized_urls'].append(u)
    else:
        item['authorized_urls'] = list(urls)

    item.update({
        'strategy': 'ratio',
        'ratio': traffic.ratio.normalize(options.get('ratio') or DEFAULT_QUICKSTART['ratio']),
        'ratio_schedule': options.get('ratio_schedule') or DEFAULT_QUICKSTART['ratio_schedule'],
        'ratio_interface': options.get('ratio_interface') or DEFAULT_QUICKSTART['ratio_interface'],
        'ratio_tolerance_pct': DEFAULT_QUICKSTART['ratio_tolerance_pct'],
        'mbps': float(options.get('mbps') if options.get('mbps') is not None else DEFAULT_QUICKSTART['mbps']),
        'daily_bytes': int(float(options.get('daily_gb') if options.get('daily_gb') is not None else DEFAULT_QUICKSTART['daily_gb']) * 1e9),
        'monthly_bytes': int(float(options.get('monthly_gb') if options.get('monthly_gb') is not None else DEFAULT_QUICKSTART['monthly_gb']) * 1e9),
        'max_concurrency': int(options.get('max_concurrency') or DEFAULT_QUICKSTART['max_concurrency']),
        'batch_seconds': DEFAULT_QUICKSTART['batch_seconds'],
        'cooldown_min_seconds': DEFAULT_QUICKSTART['cooldown_min_seconds'],
        'cooldown_max_seconds': DEFAULT_QUICKSTART['cooldown_max_seconds'],
        'rate_jitter': DEFAULT_QUICKSTART['rate_jitter'],
        'rate_jitter_min_ratio': DEFAULT_QUICKSTART['rate_jitter_min_ratio'],
        'adaptive_concurrency': DEFAULT_QUICKSTART['adaptive_concurrency'],
        'congestion_backoff_enabled': DEFAULT_QUICKSTART['congestion_backoff_enabled'],
        'congestion_speed_ratio': DEFAULT_QUICKSTART['congestion_speed_ratio'],
        'congestion_slow_batches': DEFAULT_QUICKSTART['congestion_slow_batches'],
        'congestion_retry_threshold': DEFAULT_QUICKSTART['congestion_retry_threshold'],
        'congestion_cooldown_min_seconds': DEFAULT_QUICKSTART['congestion_cooldown_min_seconds'],
        'congestion_cooldown_max_seconds': DEFAULT_QUICKSTART['congestion_cooldown_max_seconds'],
        'hourly_weights': list(traffic.engine.DEFAULT_HOURLY_WEIGHTS),
        'region': DEFAULT_QUICKSTART['region'],
        'download_mode': DEFAULT_QUICKSTART['download_mode'],
        'window': ['00:00', '23:59'],
        'times': [],
    })
    folder = ctx.path(item['state_dir'])
    has_history = folder.exists() and any((read_json(p) or {}).get('download', {}).get('bytes', 0) for p in folder.glob('quota-*.json'))
    if not has_history or item.get('timezone') in ('system', 'Asia/Shanghai'):
        item['timezone'] = DEFAULT_QUICKSTART['timezone']
    traffic.validate(item)
    return item


def run_quickstart(ctx, options=None):
    opts = dict(options or {})
    dry_run = bool(opts.get('dry_run', False))
    enable_qos = not bool(opts.get('no_qos', False))
    enable_traffic = not bool(opts.get('no_enable_traffic', False))
    replace_legacy = bool(opts.get('replace_legacy', False))

    config = configuration(ctx)
    item = _apply_traffic_profile(ctx, config, opts, replace_legacy=replace_legacy,
                                  enable_traffic=enable_traffic, dry_run=dry_run)
    qos_overrides = {
        k: opts[k] for k in DEFAULT_QOS if k in opts and opts[k] is not None
    }
    if opts.get('no_conn_guard'):
        qos_overrides['conn_guard_enabled'] = False
    qos_plan = qos.apply(
        ctx,
        overrides=qos_overrides or None,
        enable_shield=not bool(opts.get('no_shield', False)),
        enable_sysctl=not bool(opts.get('no_sysctl', False)),
        enable_realm_tuning=not bool(opts.get('no_realm_tuning', False)),
        dry_run=True,
    ) if enable_qos else {'skipped': True}

    if dry_run:
        return {
            'quickstart_view': True,
            'dry_run': True,
            'traffic': item,
            'qos': qos_plan,
            'enable_traffic': enable_traffic,
            'replace_legacy': replace_legacy,
            'note': '仅预览一键配置计划（防限速套件 + 微信官方安装包限速补流），未修改磁盘或系统服务。',
        }

    ctx.require_root()
    config['traffic'] = item
    save_config(ctx, config)

    # Keep legacy /etc/traffic-scheduler/config.json synchronized if present.
    legacy_cfg_path = ctx.path('/etc/traffic-scheduler/config.json')
    if legacy_cfg_path.exists() and not legacy_cfg_path.is_symlink():
        try:
            old = read_json(legacy_cfg_path, {})
            if isinstance(old, dict) and isinstance(old.get('directions'), dict):
                dl = old['directions'].setdefault('download', {})
                dl['daily_bytes'] = item['daily_bytes']
                dl['monthly_bytes'] = item['monthly_bytes']
                dl['mbps'] = item['mbps']
                dl['region'] = item['region']
                dl['authorized_urls'] = list(item['authorized_urls'])
                old['timezone'] = item['timezone']
                old['hourly_weights'] = list(item['hourly_weights'])
                old['max_concurrency'] = item['max_concurrency']
                import hashlib
                from .core import write_json
                write_json(legacy_cfg_path, old)
                last_test = ctx.path(item['state_dir']) / 'last-test.json'
                if last_test.exists() and not last_test.is_symlink():
                    lt = read_json(last_test, {})
                    if isinstance(lt, dict):
                        lt['config_hash'] = hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()
                        write_json(last_test, lt)
        except Error:
            pass

    meter = traffic.initialize_meter(ctx, item)
    scheduler_note = '未启用自动定时任务（--no-enable-traffic）'
    if enable_traffic:
        from .cli import enable_traffic as activate_traffic
        init = detect(ctx)['init']
        if init in ('systemd', 'openrc'):
            old_name = 'traffic-scheduler.timer' if init == 'systemd' else 'traffic-scheduler'
            legacy_active = service(ctx, old_name, 'is-active').returncode == 0
            if legacy_active and not replace_legacy:
                scheduler_note = '检测到旧版 traffic-scheduler 正在运行，已同步微信源与限速配置并保留其运行（如需切换请加 --replace-legacy）'
            else:
                activate_traffic(ctx, configuration(ctx), replace_legacy=replace_legacy)
                scheduler_note = '已启用 vps-toolkit-traffic 自动补流定时任务'
        else:
            scheduler_note = '未检测到 systemd/OpenRC，配置已保存，可手动执行 traffic tick'

    qos_result = qos.apply(
        ctx,
        overrides=qos_overrides or None,
        enable_shield=not bool(opts.get('no_shield', False)),
        enable_sysctl=not bool(opts.get('no_sysctl', False)),
        enable_realm_tuning=not bool(opts.get('no_realm_tuning', False)),
        dry_run=False,
    ) if enable_qos else {'skipped': True}

    snap = backup.create(ctx)
    ctx.event('quickstart.apply', ratio=item['ratio'], mbps=item['mbps'],
              qos=enable_qos, urls=len(item['authorized_urls']))
    return {
        'quickstart_view': True,
        'applied': True,
        'traffic': item,
        'machine_initialization': meter,
        'scheduler': scheduler_note,
        'qos': qos_result,
        'backup': snap,
        'note': '一键配置完成：已切换为微信官方安装包限速补流，并启用与现网一致的全套防限速规则（无 HTTP/HTTPS/TLS 监听）。',
    }
