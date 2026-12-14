"""固定 Artemis 使用后台窗口 DC，仍由共用工作进程校验身份与帧内容。"""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

from gameqakit import application


class ArtemisCaptureTests(unittest.TestCase):
    def test_source_and_frozen_hosts_reuse_the_registered_window_dc_worker(self):
        from plugins.artemis.host import ArtemisSupervisor
        worker = Path(__file__).resolve().parents[1] / 'plugins/kirikiri/capture_worker.py'
        self.assertEqual(ArtemisSupervisor.capture_worker, worker)
        self.assertEqual(ArtemisSupervisor.capture_module, 'plugins.kirikiri.capture_worker')

    def test_frozen_entry_dispatches_the_selected_capture_worker(self):
        from plugins.artemis.host import ArtemisSupervisor
        with patch('runpy.run_module') as run:
            self.assertEqual(application.main(['-m', ArtemisSupervisor.capture_module,
                                              'owned-session', 'session-token']), 0)
            run.assert_called_once_with(ArtemisSupervisor.capture_module,
                                        run_name='__main__', alter_sys=True)

    def test_worker_delegates_identity_frame_validation_and_deadlines_to_shared_runner(self):
        worker = Path(__file__).resolve().parents[1] / 'plugins/kirikiri/capture_worker.py'
        self.assertTrue(worker.is_file(), '登记的窗口 DC 取图入口必须存在')
        argv = [str(worker), 'owned-session', 'session-token', '42', 'owned.png', 'owned-desktop']
        with patch('sys.argv', argv), patch('gameqakit.capture_worker.run', return_value=17) as run, \
                patch('gameqakit.win32.capture') as capture:
            with self.assertRaises(SystemExit) as ended:
                runpy.run_path(str(worker), run_name='__main__')
            self.assertEqual(ended.exception.code, 17)
            self.assertEqual(run.call_count, 1)
            args, kwargs = run.call_args
            self.assertEqual(args, (Path('owned-session'), 'session-token', 42,
                                    Path('owned.png'), 'owned-desktop'))
            self.assertEqual(set(kwargs), {'capture_fn'})
            kwargs['capture_fn'](1234)
            capture.assert_called_once_with(1234, window_dc=True)


if __name__ == '__main__':
    unittest.main()
