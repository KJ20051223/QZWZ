import contextlib
import datetime as dt
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from compat import traffic_scheduler as engine
from vps_toolkit import cli, downloader, presentation, progress, ratio, traffic
from vps_toolkit.core import Context, Error, atomic, defaults, read_json, save_config, write_json


class FastHandler(BaseHTTPRequestHandler):
    total_size = 50_000_000
    ranges = []
    lock = threading.Lock()
    delay = 0.0

    def log_message(self, *args):
        pass

    def do_GET(self):
        start, end = map(int, self.headers['Range'][6:].split('-'))
        with self.lock:
            self.ranges.append((self.path, start, end))
        length = min(end + 1, self.total_size) - start
        self.send_response(206)
        self.send_header('Content-Length', str(length))
        self.send_header('Content-Range', 'bytes {}-{}/{}'.format(start, start + length - 1, self.total_size))
        self.end_headers()
        for pos in range(0, length, 8192):
            self.wfile.write(b'a' * min(8192, length - pos))
            self.wfile.flush()
            if self.delay:
                time.sleep(self.delay)


class PreflightNetwork:
    def __init__(self, server, mapping):
        self.server = server
        self.mapping = mapping
        self.cache = {}
        self.preflight_calls = []
        self.connect_calls = []

    def preflight(self, url, region, timeout=5):
        self.preflight_calls.append((url, region))
        host = urlsplit(url).hostname
        address, country = self.mapping[host]
        if (country == 'CN') != (region in ('cn', 'mainland')):
            raise engine.RegionMismatchError(
                '{} 归属 {}，与选择区域不符'.format(address, country),
                host=host, address=address, country=country)
        return {'url': url, 'host': host, 'address': address, 'country': country}

    def connect(self, url, region, rcvbuf=None):
        self.connect_calls.append((url, region, rcvbuf))
        parsed = urlsplit(url)
        address, country = self.mapping[parsed.hostname]
        if (country == 'CN') != (region in ('cn', 'mainland')):
            raise engine.RegionMismatchError(
                '{} 归属 {}，与选择区域不符'.format(address, country),
                host=parsed.hostname, address=address, country=country)
        return HTTPConnection(*self.server.server_address, timeout=2), parsed, address, country


class LightweightOptimizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), FastHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ctx = Context(self.temp.name)
        self.ctx.require_root = lambda: None
        self.cfg = defaults()
        self.cfg['traffic'].update(
            authorized_urls=['http://cn-good.example/file'],
            mbps=5.0,
            max_runtime=30,
            cooldown_min_seconds=0,
            cooldown_max_seconds=0,
        )
        save_config(self.ctx, self.cfg)
        self.at = dt.datetime(2026, 11, 30, 12, tzinfo=dt.timezone(dt.timedelta(hours=8)))
        if os.name != 'posix':
            lock = patch.object(traffic.engine, 'locked', side_effect=lambda _: contextlib.nullcontext())
            lock.start()
            self.addCleanup(lock.stop)
        with FastHandler.lock:
            FastHandler.ranges = []
            FastHandler.delay = 0.0

    def _setup_nic(self, rx, tx):
        atomic(self.ctx.path('/proc/net/route'),
               'Iface Destination Gateway Flags RefCnt Use Metric Mask\n'
               'eth0 00000000 0100000A 0003 0 0 100 00000000\n')
        atomic(self.ctx.path('/proc/net/dev'),
               'Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes\n'
               'eth0: {} 0 0 0 0 0 0 0 {} 0 0 0 0 0 0 0\n'.format(rx, tx))

    def test_defaults_enable_lightweight_protections_and_mainland_region_alias(self):
        item = defaults()['traffic']
        self.assertEqual(item['region'], 'cn')
        self.assertTrue(item['rate_jitter'])
        self.assertEqual(item['rate_jitter_min_ratio'], 0.6)
        self.assertTrue(item['adaptive_concurrency'])
        self.assertTrue(item['congestion_backoff_enabled'])
        self.assertEqual(item['congestion_speed_ratio'], 0.4)
        self.assertEqual(item['congestion_slow_batches'], 3)
        self.assertEqual(item['congestion_retry_threshold'], 3)
        self.assertEqual(item['congestion_cooldown_min_seconds'], 900.0)
        self.assertEqual(item['congestion_cooldown_max_seconds'], 1800.0)
        with patch('sys.stdout', io.StringIO()):
            self.assertEqual(cli.main(['traffic', 'configure', '--region', 'mainland'], self.ctx), 0)
        self.assertEqual(read_json(self.ctx.config_path)['traffic']['region'], 'cn')

    def test_mainland_resolve_uses_alidns_when_system_dns_returns_overseas_cdn(self):
        net = engine.Network()
        queried_urls = []

        def fake_json_get(url, limit=256000):
            queried_urls.append(url)
            if 'dns.alidns.com' in url:
                return {'Answer': [{'type': 1, 'data': '180.208.59.230'}]}
            raise AssertionError('cn mode must not query foreign DoH: ' + url)

        def fake_country(ip):
            return 'CN' if ip == '180.208.59.230' else 'US'

        with patch.object(engine.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('8.8.8.8', 443))]), \
                patch.object(engine, 'json_get', side_effect=fake_json_get), \
                patch.object(net, 'country', side_effect=fake_country):
            addresses = net.resolve('mirrors.example.cn', 443, region='cn')
        self.assertEqual(addresses[0], '180.208.59.230')
        self.assertTrue(all('dns.alidns.com' in u for u in queried_urls))

    def test_mainland_polluted_non_global_dns_fails_closed_as_non_transient(self):
        net = engine.Network()
        with patch.object(engine.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('198.18.0.1', 443))]), \
                patch.object(engine, 'json_get', return_value={'Answer': [{'type': 1, 'data': '127.0.0.1'}]}):
            with self.assertRaises(engine.RegionMismatchError) as raised:
                net.resolve('polluted.example', 443, region='cn')
        self.assertFalse(engine.transient(raised.exception))
        self.assertFalse(engine.transient(downloader.TransferError(raised.exception)))

    def test_preflight_skips_overseas_source_switches_to_mainland_and_records_status(self):
        self.cfg['traffic']['authorized_urls'] = [
            'http://overseas-cdn.example/iso',
            'http://cn-good.example/iso',
        ]
        save_config(self.ctx, self.cfg)
        net = PreflightNetwork(self.server, {
            'overseas-cdn.example': ('104.16.1.1', 'US'),
            'cn-good.example': ('180.208.59.230', 'CN'),
        })
        with patch('vps_toolkit.downloader.RateGate.acquire', side_effect=lambda n: min(n, 32768)):
            job = traffic.download(self.ctx, size=100_000, network=net, at=self.at)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['url'], 'http://cn-good.example/iso')
        self.assertEqual(job['resolved_ip'], '180.208.59.230')
        self.assertEqual(job['resolved_country'], 'CN')
        self.assertEqual(net.preflight_calls, [
            ('http://overseas-cdn.example/iso', 'cn'),
            ('http://cn-good.example/iso', 'cn'),
        ])
        self.assertTrue(all('cn-good.example' in u for u, _, _ in net.connect_calls))
        state = traffic.status(self.ctx, self.at)
        self.assertIn('http://overseas-cdn.example/iso', state['source_health'])
        skipped = state['source_health']['http://overseas-cdn.example/iso']
        self.assertEqual(skipped['reason'], 'region_mismatch')
        self.assertEqual(skipped['country'], 'US')
        out = io.StringIO()
        with patch('sys.stdout', out):
            presentation.render(state)
        self.assertIn('已跳过/冷却中的下载源', out.getvalue())
        self.assertIn('overseas-cdn.example', out.getvalue())

    def test_pinned_overseas_url_is_rejected_without_switching(self):
        self.cfg['traffic']['authorized_urls'] = [
            'http://overseas-cdn.example/iso',
            'http://cn-good.example/iso',
        ]
        save_config(self.ctx, self.cfg)
        net = PreflightNetwork(self.server, {
            'overseas-cdn.example': ('104.16.1.1', 'HK'),
            'cn-good.example': ('180.208.59.230', 'CN'),
        })
        with self.assertRaises(engine.RegionMismatchError):
            traffic.download(self.ctx, size=100_000, url='http://overseas-cdn.example/iso', network=net, at=self.at)
        self.assertEqual(net.connect_calls, [])

    def test_bidirectional_bandwidth_monitor_deducts_external_tx_rx_and_excludes_self_rx(self):
        clock = [100.0]
        item = dict(self.cfg['traffic'], link_mbps=20.0, reserve_mbps=4.0, mbps=10.0)
        self._setup_nic(rx=10_000_000, tx=5_000_000)
        monitor = downloader.BandwidthMonitor(self.ctx, clock=lambda: clock[0], sample_interval=1.0)
        # First sample only establishes baseline; machine-meter.json must never be written.
        self.assertIsNone(monitor.sample(item, self_bytes=0))
        self.assertFalse(ratio.state_path(self.ctx).exists())
        # Over 2s: NIC TX grows by 1.5 MB (6 Mbps), NIC RX grows by 1.5 MB (6 Mbps),
        # of which our tool received 500 KB payload (~2.1 Mbps w/ overhead) -> external RX ~3.9 Mbps,
        # external total ~9.9 Mbps -> available = 20 - 4 - 9.9 = 6.1 Mbps.
        clock[0] += 2.0
        self._setup_nic(rx=11_500_000, tx=6_500_000)
        available = monitor.sample(item, self_bytes=500_000)
        self.assertIsNotNone(available)
        self.assertAlmostEqual(monitor.nic_tx_mbps, 6.0, places=2)
        self.assertAlmostEqual(monitor.nic_rx_mbps, 6.0, places=2)
        self.assertAlmostEqual(monitor.external_mbps, 9.9, places=2)
        self.assertAlmostEqual(available, 6.1, places=2)
        # Saturated link: external TX jumps to 18 Mbps -> available clamps to 0.05 Mbps floor (never 0).
        clock[0] += 1.0
        self._setup_nic(rx=11_500_000, tx=8_750_000)
        saturated = monitor.sample(item, self_bytes=500_000)
        self.assertAlmostEqual(saturated, 0.05, places=3)
        self.assertFalse(ratio.state_path(self.ctx).exists())

    def test_session_settings_dynamically_lowers_rate_when_external_bandwidth_rises(self):
        self.cfg['traffic'].update(link_mbps=15.0, reserve_mbps=3.0, mbps=10.0, rate_jitter=False)
        save_config(self.ctx, self.cfg)
        clock = [10.0]
        self._setup_nic(rx=1_000_000, tx=1_000_000)
        session = downloader.Session(self.ctx)
        session.bandwidth = downloader.BandwidthMonitor(self.ctx, clock=lambda: clock[0], sample_interval=1.0)
        self.assertAlmostEqual(session.settings()['rate'], 10.0, places=2)
        # External business transmits 8 Mbps (1 MB/s) over 1s -> remaining shared budget is 15 - 3 - 8 = 4 Mbps.
        clock[0] += 1.0
        self._setup_nic(rx=1_000_000, tx=2_000_000)
        session.checked = -float('inf')
        self.assertAlmostEqual(session.settings()['rate'], 4.0, places=2)

    def test_rate_jitter_bounds_and_rcvbuf_tiering_and_low_speed_concurrency(self):
        self.cfg['traffic'].update(mbps=8.0, max_concurrency=4, rate_jitter=True, adaptive_concurrency=True)
        save_config(self.ctx, self.cfg)
        session = downloader.Session(self.ctx)
        factors = []
        for _ in range(15):
            factor = session.prepare_batch(force=True)
            factors.append(factor)
            rate = session.settings()['rate']
            self.assertGreaterEqual(rate, 8.0 * 0.6 - 1e-6)
            self.assertLessEqual(rate, 8.0 + 1e-6)
        self.assertGreater(len(set(round(f, 4) for f in factors)), 1)
        # Tiered SO_RCVBUF checks
        self.assertEqual(downloader.recommended_rcvbuf(1.5), 8192)
        self.assertEqual(downloader.recommended_rcvbuf(5.0), 16384)
        self.assertEqual(downloader.recommended_rcvbuf(10.0), 24576)
        self.assertEqual(downloader.recommended_rcvbuf(50.0), 32768)
        # Adaptive concurrency checks
        self.assertEqual(downloader.recommended_concurrency(5.0, 4, True), 1)
        self.assertEqual(downloader.recommended_concurrency(8.0, 4, True), 2)
        self.assertEqual(downloader.recommended_concurrency(20.0, 4, True), 4)
        self.assertEqual(downloader.recommended_concurrency(5.0, 4, False), 4)
        # Verify real transfer at 8 Mbps with defaults uses 2 connections and passes rcvbuf=24576 (or 16384 if jittered <= 5)
        net = PreflightNetwork(self.server, {'cn-good.example': ('180.208.59.230', 'CN')})
        with patch('vps_toolkit.downloader.RateGate.acquire', side_effect=lambda n: min(n, 32768)):
            job = traffic.download(self.ctx, size=120_000, network=net, at=self.at)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(len(net.connect_calls), 2)
        self.assertTrue(all(rcvbuf in (16384, 24576) for _, _, rcvbuf in net.connect_calls))

    def test_network_connect_applies_custom_rcvbuf_before_connect(self):
        net = engine.Network()
        fake_sock = MagicMock()
        call_order = []
        fake_sock.setsockopt.side_effect = lambda level, opt, val: call_order.append(('setsockopt', opt, val))
        fake_sock.connect.side_effect = lambda addr: call_order.append(('connect', addr))
        with patch.object(net, 'resolve', return_value=['180.208.59.230']), \
                patch.object(net, 'country', return_value='CN'), \
                patch.object(engine.socket, 'socket', return_value=fake_sock):
            conn, parsed, address, country = net.connect('http://cn-good.example/file', 'cn', rcvbuf=8192)
        self.assertEqual((address, country), ('180.208.59.230', 'CN'))
        rcv_idx = call_order.index(('setsockopt', socket.SO_RCVBUF, 8192))
        conn_idx = call_order.index(('connect', ('180.208.59.230', 80)))
        self.assertLess(rcv_idx, conn_idx)
        conn.close()

    def test_three_consecutive_slow_batches_trigger_long_congestion_backoff_and_tick_skips(self):
        self.cfg['traffic'].update(
            enabled=True,
            mbps=10.0,
            cooldown_min_seconds=0,
            cooldown_max_seconds=0,
            congestion_backoff_enabled=True,
            congestion_speed_ratio=0.4,
            congestion_slow_batches=3,
            congestion_cooldown_min_seconds=900,
            congestion_cooldown_max_seconds=1800,
        )
        save_config(self.ctx, self.cfg)
        directory = self.ctx.path('/var/lib/traffic-scheduler')
        session = downloader.Session(self.ctx)
        # Batch 1 & 2 slow (1.5 Mbps vs 10 Mbps target -> 15% < 40%)
        self.assertEqual(session.schedule_cooldown(directory, actual_bytes=1_500_000, elapsed=8.0, target_mbps=10.0), 'normal')
        self.assertEqual(session.schedule_cooldown(directory, actual_bytes=1_500_000, elapsed=8.0, target_mbps=10.0), 'normal')
        self.assertEqual(downloader.cooldown_state(directory)['consecutive_slow_batches'], 2)
        # Healthy batch (e.g. dynamic target was lowered to 2 Mbps by business yielding, actual 1.8 Mbps = 90%) resets streak!
        self.assertEqual(session.schedule_cooldown(directory, actual_bytes=1_800_000, elapsed=8.0, target_mbps=2.0), 'normal')
        self.assertEqual(downloader.cooldown_state(directory)['consecutive_slow_batches'], 0)
        # Now 3 consecutive slow batches trigger 900-1800s congestion backoff
        for _ in range(2):
            self.assertEqual(session.schedule_cooldown(directory, actual_bytes=1_000_000, elapsed=8.0, target_mbps=10.0), 'normal')
        with patch.object(downloader.random, 'SystemRandom') as rng:
            rng.return_value.uniform.return_value = 1200.0
            reason = session.schedule_cooldown(directory, actual_bytes=1_000_000, elapsed=8.0, target_mbps=10.0)
        self.assertEqual(reason, 'congestion')
        state = downloader.cooldown_state(directory)
        self.assertEqual(state['reason'], 'congestion')
        self.assertGreater(state['until'] - time.time(), 1100)
        self.assertIn('疑似云厂商 QoS', state['detail'])
        # tick() skips immediately during long congestion backoff without opening network
        with patch.object(traffic, 'download', side_effect=AssertionError('must skip during congestion backoff')):
            tick_result = traffic.tick(self.ctx, self.at)
        self.assertTrue(tick_result['skipped'])
        self.assertEqual(tick_result['reason'], 'congestion_cooldown')
        # progress.snapshot() & traffic.status() expose congestion backoff even when normal cooldown_max_seconds == 0
        snap = progress.snapshot(self.ctx, self.at)
        self.assertEqual(snap['status'], 'cooldown')
        self.assertEqual(snap['cooldown_reason'], 'congestion')
        self.assertGreater(snap['cooldown_remaining_seconds'], 1100)
        status = traffic.status(self.ctx, self.at)
        self.assertEqual(status['congestion_health']['cooldown_reason'], 'congestion')
        out = io.StringIO()
        with patch('sys.stdout', out):
            presentation.render_progress(snap)
        self.assertIn('疑似限速/拥塞长退避剩余', out.getvalue())

    def test_frequent_transient_retries_trigger_congestion_backoff(self):
        directory = self.ctx.path('/var/lib/traffic-scheduler')
        session = downloader.Session(self.ctx)
        self.assertEqual(session.schedule_cooldown(directory, transient_retries=2, failed=True), 'normal')
        self.assertEqual(downloader.cooldown_state(directory)['consecutive_transient_retries'], 2)
        with patch.object(downloader.random, 'SystemRandom') as rng:
            rng.return_value.uniform.return_value = 1500.0
            reason = session.schedule_cooldown(directory, transient_retries=1, failed=True)
        self.assertEqual(reason, 'congestion')
        state = downloader.cooldown_state(directory)
        self.assertEqual(state['reason'], 'congestion')
        self.assertGreater(state['until'] - time.time(), 1400)
        self.assertIn('临时网络超时/重试', state['detail'])

    def test_cli_configure_toggles_and_validation(self):
        before = self.ctx.config_path.read_bytes()
        for invalid in (['--rate-jitter-min-ratio', '0.1'], ['--congestion-speed-ratio', '0.95'],
                        ['--congestion-slow-batches', '0'],
                        ['--congestion-cooldown-min-seconds', '2000', '--congestion-cooldown-max-seconds', '1000']):
            with patch('sys.stderr', io.StringIO()):
                self.assertEqual(cli.main(['traffic', 'configure'] + invalid, self.ctx), 1)
            self.assertEqual(self.ctx.config_path.read_bytes(), before)
        with patch('sys.stdout', io.StringIO()):
            self.assertEqual(cli.main([
                'traffic', 'configure', '--no-rate-jitter', '--no-adaptive-concurrency',
                '--congestion-cooldown-min-seconds', '600', '--congestion-cooldown-max-seconds', '1200'
            ], self.ctx), 0)
        saved = read_json(self.ctx.config_path)['traffic']
        self.assertFalse(saved['rate_jitter'])
        self.assertFalse(saved['adaptive_concurrency'])
        self.assertEqual((saved['congestion_cooldown_min_seconds'], saved['congestion_cooldown_max_seconds']), (600, 1200))

    def test_lightweight_menu_page_toggles_and_preserves_state(self):
        self.cfg['traffic'].update(strategy='ratio', enabled=True, paused=True)
        save_config(self.ctx, self.cfg)
        answers = iter(['2', '4', '2', 'n', 'n', 'y', '600', '1200', '0', '0', '0', '0'])
        with patch('sys.stdout', io.StringIO()), patch('sys.stderr', io.StringIO()), \
                patch('builtins.input', side_effect=lambda _: next(answers)), \
                patch.object(traffic, 'initialize_meter', return_value={}):
            self.assertEqual(cli.main([], self.ctx), 0)
        saved = read_json(self.ctx.config_path)['traffic']
        self.assertEqual((saved['strategy'], saved['enabled'], saved['paused']), ('ratio', True, True))
        self.assertEqual((saved['rate_jitter'], saved['adaptive_concurrency'], saved['congestion_backoff_enabled']),
                         (False, False, True))
        self.assertEqual((saved['congestion_cooldown_min_seconds'], saved['congestion_cooldown_max_seconds']), (600, 1200))


if __name__ == '__main__':
    unittest.main()
