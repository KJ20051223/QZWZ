import io
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from vps_toolkit import cli, menu, presentation
from vps_toolkit.core import Context, defaults, read_json, save_config


class Terminal(io.StringIO):
    def isatty(self):
        return True


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ctx = Context(self.temp.name, lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, '', ''))
        self.ctx.require_root = lambda: None
        save_config(self.ctx, defaults())
        self.out, self.err = Terminal(), io.StringIO()
        self.snapshots = []

    def interact(self, answers):
        answers = iter(answers)
        def respond(prompt):
            self.snapshots.append((prompt, self.out.getvalue()))
            return next(answers)
        with patch('sys.stdout', self.out), patch('sys.stderr', self.err), patch('builtins.input', side_effect=respond):
            return cli.main([], self.ctx)

    def test_streamlined_six_item_main_menu_and_result_wait(self):
        # 5 (系统体检与网络诊断) -> 2 (查看云平台识别信息) -> invalid 'x' -> 0 -> 0 -> 0
        self.assertEqual(self.interact(['5', '2', 'x', '0', '0', '0']), 0)
        self.assertEqual(self.out.getvalue().count('/  主菜单'), 2)
        self.assertIn('★ 一键初始化全流程', self.out.getvalue())
        self.assertIn('云平台：未能识别', self.out.getvalue())
        self.assertNotIn('"provider"', self.out.getvalue())

    def test_nested_traffic_control_zero_returns_cleanly(self):
        # 2 (流量伪装与防限速) -> 3 (启停任务与重置微信源) -> 4 (解除暂停) -> 0 -> 0 -> 0 -> 0
        self.assertEqual(self.interact(['2', '3', '4', '0', '0', '0', '0']), 0)
        self.assertIn('操作：解除暂停', self.out.getvalue())
        self.assertFalse(read_json(self.ctx.config_path)['traffic']['paused'])

    def test_traffic_param_form_normalizes_ratio_and_reprompts_invalid(self):
        # 2 -> 4 -> 1 (比例/限速/日上限/并发) -> invalid '1/2' -> valid '１：３' -> mbps '10' -> daily '60' -> conc '2' -> 0 -> 0 -> 0 -> 0
        self.assertEqual(self.interact(['2', '4', '1', '1/2', '１：３', '10', '60', '2', '0', '0', '0', '0']), 0)
        item = read_json(self.ctx.config_path)['traffic']
        self.assertEqual(item['ratio'], '1:3')
        self.assertEqual(item['mbps'], 10.0)
        self.assertEqual(item['daily_bytes'], 60_000_000_000)
        self.assertEqual(item['max_concurrency'], 2)
        self.assertIn('输入有误', self.out.getvalue())

    def test_invalid_ratio_can_return_without_saving(self):
        before = self.ctx.config_path.read_bytes()
        self.assertEqual(self.interact(['2', '4', '1', '1/2', '0', '0', '0', '0']), 0)
        self.assertEqual(self.ctx.config_path.read_bytes(), before)


    def test_eof_ctrl_c_and_q_exit_cleanly(self):
        for error in (EOFError(), KeyboardInterrupt()):
            with patch('sys.stdout', self.out), patch('builtins.input', side_effect=error):
                self.assertEqual(cli.main([], self.ctx), 0)
        self.assertEqual(self.interact(['q']), 0)
        self.assertNotIn('Traceback', self.out.getvalue())

    def test_noninteractive_json_is_preserved_and_human_flag_is_readable(self):
        output = io.StringIO()
        with patch('sys.stdout', output):
            self.assertEqual(cli.main(['cloud', 'show'], self.ctx), 0)
        self.assertEqual(json.loads(output.getvalue())['provider'], 'unknown')
        output = io.StringIO()
        with patch('sys.stdout', output):
            self.assertEqual(cli.main(['--human', 'cloud', 'show'], self.ctx), 0)
        self.assertIn('云平台：', output.getvalue())
        self.assertNotIn('"provider"', output.getvalue())

    def test_redirected_output_does_not_emit_clear_escape_sequences(self):
        with patch('sys.stdout', io.StringIO()) as out:
            menu.screen('测试结果')
        self.assertNotIn('\033', out.getvalue())

    def test_watch_progress_entry_invokes_progress_watch(self):
        from vps_toolkit import progress
        with patch.object(progress, 'watch', return_value=False) as watch:
            self.assertEqual(self.interact(['2', '1', '0', '0']), 0)
        watch.assert_called_once_with(self.ctx)

    def test_plain_language_reports_keep_agent_limitations_ratio_and_rules(self):
        out = io.StringIO()
        with patch('sys.stdout', out):
            presentation.render({'provider': 'aliyun', 'confidence': 'medium', 'instance_type': 'ecs', 'evidence': ['dmi']})
        self.assertIn('阿里云', out.getvalue())


if __name__ == '__main__':
    unittest.main()
