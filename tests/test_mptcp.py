from pathlib import Path
import io
import socket
import tempfile
import unittest
from unittest.mock import patch
from vps_toolkit import cli, mptcp, presentation
from vps_toolkit.core import Context, Error, write_json


class MptcpRelayTests(unittest.TestCase):
    def test_render_nft_requires_maps_and_generates_dnat_with_shield(self):
        with self.assertRaises(Error):
            mptcp.parse_port_maps([])
        text = mptcp.render_nft('203.0.113.10', ['20001:30001:app1', '20002:30002:app2'])
        self.assertIn('ip protocol tcp ip hdrlength > 5 counter drop', text)
        self.assertIn('tcp dport 20001 counter dnat to 203.0.113.10:30001', text)
        self.assertIn('udp dport 20002 counter dnat to 203.0.113.10:30002', text)
        self.assertIn('ip daddr 203.0.113.10 tcp dport { 30001, 30002 } counter masquerade', text)

    def test_render_nft_without_shield_and_invalid_inputs(self):
        text = mptcp.render_nft('203.0.113.10', ['20001:30001'], enable_cve_shield=False)
        self.assertNotIn('hdrlength', text)
        with self.assertRaises(Error):
            mptcp.render_nft('not-an-ip', ['20001:30001'])
        with self.assertRaises(Error):
            mptcp.parse_port_maps(['20001:30001', '20001:30002'])

    def test_cli_dry_run_add_remove_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = Context(Path(td))
            args = cli.parser().parse_args([
                'mptcp', 'apply', '--target', '203.0.113.10', '--map', '20001:30001', '--dry-run',
            ])
            out = cli.dispatch(ctx, args)
            self.assertTrue(out['dry_run'])
            self.assertEqual(out['settings']['target_ip'], '203.0.113.10')

            # Seed saved relay state to test incremental add/remove in dry-run
            write_json(ctx.path(mptcp.STATE_PATH), {
                'target_ip': '203.0.113.10',
                'port_maps': [{'listen': 20001, 'remote': 30001, 'label': 'a'}],
                'enable_cve_shield': True,
            })
            added = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'add', '--map', '20002:30002:b', '--dry-run']))
            self.assertEqual([m['listen'] for m in added['settings']['port_maps']], [20001, 20002])
            write_json(ctx.path(mptcp.STATE_PATH), added['settings'])

            removed = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'remove', '--port', '20001', '--dry-run']))
            self.assertEqual([m['listen'] for m in removed['settings']['port_maps']], [20002])
            with self.assertRaises(Error):
                cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'remove', '--port', '20001', '--port', '20002', '--dry-run']))

            st = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'status']))
            self.assertTrue(st['mptcp_view'])
            self.assertIn('backend', st)
            dis = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'disable', '--dry-run']))
            self.assertEqual(dis['action'], 'disable')

    def test_backend_render_cli_and_guide(self):
        sysctl = mptcp.render_backend_sysctl(enable_stability=True)
        self.assertIn('net.mptcp.enabled = 1', sysctl)
        self.assertIn('net.ipv4.tcp_mtu_probing = 0', sysctl)
        self.assertIn('net.ipv4.tcp_min_snd_mss = 536', sysctl)
        self.assertIn('net.mptcp.stale_loss_cnt = 2', sysctl)

        svc = mptcp.render_backend_service(['198.51.100.11,198.51.100.12'])
        self.assertIn('ip mptcp limits set add_addr_accepted 0 subflows 3', svc)
        self.assertIn('ip mptcp endpoint add 198.51.100.11 signal', svc)
        self.assertIn('ip mptcp endpoint add 198.51.100.12 signal', svc)

        with tempfile.TemporaryDirectory() as td:
            ctx = Context(Path(td))
            res = cli.dispatch(ctx, cli.parser().parse_args([
                'mptcp', 'backend', 'apply', '--relay', '198.51.100.11', '--relay', '198.51.100.12', '--dry-run',
            ]))
            self.assertEqual(res['action'], 'backend_apply')
            self.assertEqual(res['settings']['subflows'], 3)
            bst = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'backend', 'status']))
            self.assertEqual(bst['action'], 'backend_status')
            bdis = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'backend', 'disable', '--dry-run']))
            self.assertEqual(bdis['action'], 'backend_disable')
            g = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'guide']))
            self.assertEqual(len(g['steps']), 3)
            buf = io.StringIO()
            with patch('sys.stdout', buf):
                presentation.render(g)
                presentation.render(res)
            self.assertIn('MPTCP 三端配套接入指引', buf.getvalue())
            self.assertIn('198.51.100.11', buf.getvalue())

    def test_check_probes_reachable_loopback(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        try:
            with tempfile.TemporaryDirectory() as td:
                ctx = Context(Path(td))
                out = cli.dispatch(ctx, cli.parser().parse_args([
                    'mptcp', 'check', '--target', '127.0.0.1', '--map', '20001:{}'.format(port),
                ]))
                self.assertTrue(out['probes'][0]['reachable'])
        finally:
            srv.close()


if __name__ == '__main__':
    unittest.main()
