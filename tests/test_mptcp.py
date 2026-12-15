from pathlib import Path
import tempfile
import unittest
from vps_toolkit import cli, mptcp
from vps_toolkit.core import Context, Error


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

    def test_cli_dry_run_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = Context(Path(td))
            args = cli.parser().parse_args([
                'mptcp', 'apply', '--target', '203.0.113.10', '--map', '20001:30001', '--dry-run',
            ])
            out = cli.dispatch(ctx, args)
            self.assertTrue(out['dry_run'])
            self.assertEqual(out['settings']['target_ip'], '203.0.113.10')
            st = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'status']))
            self.assertTrue(st['mptcp_view'])
            dis = cli.dispatch(ctx, cli.parser().parse_args(['mptcp', 'disable', '--dry-run']))
            self.assertEqual(dis['action'], 'disable')


if __name__ == '__main__':
    unittest.main()
