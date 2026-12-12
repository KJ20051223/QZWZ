import io
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from compat import traffic_scheduler as engine
from vps_toolkit import cli, qos, quickstart, traffic
from vps_toolkit.core import Context, defaults, read_json, save_config


class QosAndQuickstartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.commands = []

        def fake_runner(argv, **kwargs):
            self.commands.append(list(argv))
            if argv[:2] == ['ip', '-o']:
                return subprocess.CompletedProcess(argv, 0, 'default via 172.19.0.1 dev eth0\n', '')
            if argv[:2] == ['ss', '-tulpn']:
                return subprocess.CompletedProcess(argv, 0, 'tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n', '')
            return subprocess.CompletedProcess(argv, 0, '', '')

        self.ctx = Context(self.temp.name, fake_runner)
        self.ctx.require_root = lambda: None
        save_config(self.ctx, defaults())

    def test_builtin_cn_sources_are_official_wechat_installers(self):
        cn = engine.BUILTINS['download']['cn']
        self.assertGreaterEqual(len(cn), 3)
        for item in cn:
            self.assertIn('qq.com/weixin/', item['url'])
            self.assertEqual(item['kind'], 'range')
        self.assertEqual(traffic.preset_urls('wechat'), [x['url'] for x in cn])

    def test_authorize_wechat_preset_cli(self):
        out = io.StringIO()
        with patch('sys.stdout', out):
            rc = cli.main(['traffic', 'authorize', '--preset', 'wechat', '--replace'], self.ctx)
        self.assertEqual(rc, 0)
        urls = read_json(self.ctx.config_path)['traffic']['authorized_urls']
        self.assertEqual(urls, traffic.WECHAT_CN_URLS)

    def test_qos_validation_rejects_invalid_thresholds(self):
        with self.assertRaises(cli.Error):
            qos.validate({'normal_mbps': 100, 'step1_mbps': 120, 'step2_mbps': 80})
        with self.assertRaises(cli.Error):
            qos.validate({'peak_start': '25:00'})
        with self.assertRaises(cli.Error):
            qos.validate({'retrans_trigger_pct': 5.0, 'retrans_clear_pct': 6.0})
        with self.assertRaises(cli.Error):
            qos.validate({'conn_soft_max': 36, 'conn_target': 36})

    def test_qos_apply_writes_exact_server_rules_and_disable_cleans_up(self):
        res = qos.apply(self.ctx)
        self.assertTrue(res['applied'])
        guard_cfg = read_json(self.ctx.path('/etc/qos-guard.json'))
        self.assertEqual((guard_cfg['normal_mbps'], guard_cfg['step1_mbps'], guard_cfg['step2_mbps']), (150, 100, 80))
        self.assertEqual((guard_cfg['peak_normal_mbps'], guard_cfg['peak_step1_mbps'], guard_cfg['peak_step2_mbps']), (120, 85, 65))
        self.assertEqual((guard_cfg['peak_start'], guard_cfg['peak_end']), ('19:30', '23:30'))
        self.assertTrue(guard_cfg['retrans_enabled'])
        nft_text = self.ctx.path('/etc/nftables.d/qos-shield.nft').read_text(encoding='utf-8')
        self.assertIn('5625 kbytes/second burst 512 kbytes', nft_text)
        self.assertIn('ct count over 200', nft_text)
        self.assertIn('limit rate over 120/second burst 240 packets', nft_text)
        limit_text = self.ctx.path('/usr/local/bin/limit-200mbps.sh').read_text(encoding='utf-8')
        self.assertIn('rtt 50ms ethernet', limit_text)
        self.assertIn('rmmod ifb', limit_text)
        sysctl_text = self.ctx.path('/etc/sysctl.d/99-z-antithrottle.conf').read_text(encoding='utf-8')
        self.assertIn('net.ipv4.tcp_pacing_ss_ratio = 120', sysctl_text)
        self.assertIn('net.ipv4.tcp_ecn = 1', sysctl_text)
        tcpfit_text = self.ctx.path('/etc/sysctl.d/99-tcpfit.conf').read_text(encoding='utf-8')
        self.assertIn('net.ipv4.tcp_fin_timeout = 10', tcpfit_text)
        self.assertIn('net.ipv4.tcp_keepalive_time = 120', tcpfit_text)
        self.assertTrue(guard_cfg['conn_guard_enabled'])
        self.assertEqual((guard_cfg['conn_soft_max'], guard_cfg['conn_target'], guard_cfg['conn_idle_sec']), (46, 36, 30))
        dropin = self.ctx.path('/etc/systemd/system/realm.service.d/10-tuning.conf').read_text(encoding='utf-8')
        self.assertIn('LimitNOFILE=1048576', dropin)

        st = qos.status(self.ctx)
        self.assertTrue(st['web_tls_clean'])
        dis = qos.disable(self.ctx)
        self.assertTrue(dis['disabled'])


    def test_quickstart_dry_run_does_not_mutate_disk(self):
        before = self.ctx.config_path.read_bytes()
        out = io.StringIO()
        with patch('sys.stdout', out):
            rc = cli.main(['--human', 'quickstart', '--dry-run'], self.ctx)
        self.assertEqual(rc, 0)
        self.assertEqual(self.ctx.config_path.read_bytes(), before)
        self.assertIn('仅预览', out.getvalue())

    def test_quickstart_applies_wechat_rate_limited_ratio_and_qos_suite(self):
        out = io.StringIO()
        with patch('sys.stdout', out):
            rc = cli.main(['--human', 'quickstart', '--no-enable-traffic'], self.ctx)
        self.assertEqual(rc, 0)
        cfg = read_json(self.ctx.config_path)
        t = cfg['traffic']
        self.assertEqual(t['authorized_urls'], traffic.WECHAT_CN_URLS)
        self.assertEqual(t['strategy'], 'ratio')
        self.assertEqual(t['ratio'], '1:2.5')
        self.assertEqual(t['mbps'], 12.5)
        self.assertEqual(t['daily_bytes'], 90_000_000_000)
        self.assertTrue(t['rate_jitter'])
        self.assertTrue(t['congestion_backoff_enabled'])
        self.assertEqual(t['timezone'], 'Asia/Shanghai')
        self.assertEqual(t['hourly_weights'], list(engine.DEFAULT_HOURLY_WEIGHTS))
        self.assertTrue(self.ctx.path('/etc/qos-guard.json').exists())
        self.assertTrue(self.ctx.path('/etc/nftables.d/qos-shield.nft').exists())
        self.assertIn('一键配置已生效', out.getvalue())

    def test_menu_qos_and_wechat_preset_flow(self):
        out = io.StringIO()
        # 2 (流量伪装与防限速) -> 3 (启停与微信源) -> 1 (一键填入微信源) -> 0 -> 0 -> 5 -> 1 (防限速状态) -> 0 -> 0 -> 0 -> 0
        answers = iter(['2', '3', '1', '0', '0', '5', '1', '0', '0', '0', '0'])
        with patch('sys.stdout', out), patch('builtins.input', side_effect=lambda _: next(answers)):
            rc = cli.main([], self.ctx)
        self.assertEqual(rc, 0)
        self.assertEqual(read_json(self.ctx.config_path)['traffic']['authorized_urls'], traffic.WECHAT_CN_URLS)
        self.assertIn('防限速配置', out.getvalue())

    def test_wizard_three_step_default_and_custom_flows(self):
        from vps_toolkit import forwarder
        # Flow A: step1=y (+enter), step2=y -> default=y (+enter), step3=y (+enter)
        out = io.StringIO()
        answers = iter(['y', '', 'y', 'y', '', 'y', ''])
        with patch('sys.stdout', out), patch('builtins.input', side_effect=lambda _: next(answers)), \
                patch.object(forwarder, 'repair', return_value={'applied': True, 'note': 'pf ok'}) as pf_mock:
            rc = cli.main(['wizard'], self.ctx)
        self.assertEqual(rc, 0)
        pf_mock.assert_called_once()
        cfg = read_json(self.ctx.config_path)
        self.assertEqual(cfg['traffic']['authorized_urls'], traffic.WECHAT_CN_URLS)
        self.assertEqual(cfg['traffic']['ratio'], '1:2.5')
        self.assertEqual(cfg['traffic']['mbps'], 12.5)
        self.assertEqual(read_json(self.ctx.path('/etc/qos-guard.json'))['normal_mbps'], 150)

        # Flow B: step1=n (skip immediately), step2=y -> default=n -> custom inputs (+enter), step3=n (skip immediately)
        out2 = io.StringIO()
        custom_answers = iter(['n', 'y', 'n', '1:3', '10', '60', '140', '90', '70', '110', '80', '60', '40', '180', '44', '32', '', 'n'])
        with patch('sys.stdout', out2), patch('builtins.input', side_effect=lambda _: next(custom_answers)), \
                patch.object(forwarder, 'repair') as pf_mock2:
            rc2 = cli.main(['wizard'], self.ctx)
        self.assertEqual(rc2, 0)
        pf_mock2.assert_not_called()
        cfg2 = read_json(self.ctx.config_path)
        self.assertEqual(cfg2['traffic']['ratio'], '1:3')
        self.assertEqual(cfg2['traffic']['mbps'], 10.0)
        guard2 = read_json(self.ctx.path('/etc/qos-guard.json'))
        self.assertEqual((guard2['normal_mbps'], guard2['peak_normal_mbps'], guard2['udp_limit_mbps'], guard2['conn_limit']),
                         (140, 110, 40, 180))
        self.assertEqual((guard2['conn_soft_max'], guard2['conn_target']), (44, 32))

    def test_tick_cap_bytes_fits_within_48s_window_under_jitter(self):
        item = defaults()['traffic']
        item.update(mbps=12.5, task_bytes=100_000_000, rate_jitter=True)
        cap_jitter = traffic._tick_cap_bytes(item)
        self.assertEqual(cap_jitter, int(12.5 * 125000 * 26))
        self.assertLess(cap_jitter, 50_000_000)
        item['rate_jitter'] = False
        self.assertEqual(traffic._tick_cap_bytes(item), int(12.5 * 125000 * 38))

    def test_conn_guard_reaps_only_old_idle_non_ssh_tcp(self):
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            'qos_guard_asset',
            Path(__file__).resolve().parents[1] / 'vps_toolkit' / 'assets' / 'qos-guard.py',
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sample = (
            '0 0 127.0.0.1:9000 127.0.0.1:51000\n\t lastsnd:90000 lastrcv:90000\n'
            '0 0 10.0.0.2:22 1.2.3.4:51001\n\t lastsnd:90000 lastrcv:90000\n'
            '0 0 10.0.0.2:24785 1.2.3.4:51002\n\t lastsnd:5000 lastrcv:4000\n'
            '0 0 10.0.0.2:24785 1.2.3.4:51003\n\t lastsnd:45000 lastrcv:42000\n'
            '0 0 10.0.0.2:24785 1.2.3.4:51004\n\t lastsnd:80000 lastrcv:75000\n'
        )
        killed = []
        with patch.object(mod.subprocess, 'check_output', return_value=sample), \
                patch.object(mod.subprocess, 'run', side_effect=lambda cmd, **kw: (killed.append(cmd), subprocess.CompletedProcess(cmd, 0))[1]):
            remaining, reaped = mod.run_conn_guard({'conn_guard_enabled': True, 'conn_soft_max': 2, 'conn_target': 2, 'conn_idle_sec': 30})
        self.assertEqual((remaining, reaped), (2, 2))
        self.assertEqual(len(killed), 2)
        self.assertIn(':51004', killed[0])
        self.assertIn(':51003', killed[1])


if __name__ == '__main__':
    unittest.main()
