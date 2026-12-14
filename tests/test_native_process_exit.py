"""进程退出检查使用内核信号，不将可查询路径当作存活证据。"""
import os
import unittest
from unittest.mock import patch

from tests import native_input_mcp


@unittest.skipUnless(os.name == 'nt', 'Windows process handles required')
class NativeProcessExitTests(unittest.TestCase):
    def test_signalled_process_is_exited_and_handle_is_closed(self):
        from gameqakit.win32 import kernel32
        with patch.object(kernel32, 'OpenProcess', return_value=123), \
                patch.object(kernel32, 'WaitForSingleObject', return_value=0), \
                patch.object(kernel32, 'CloseHandle') as close:
            self.assertTrue(native_input_mcp.process_exited(456))
            close.assert_called_once_with(123)

    def test_unsignalled_process_is_not_exited(self):
        from gameqakit.win32 import kernel32
        with patch.object(kernel32, 'OpenProcess', return_value=123), \
                patch.object(kernel32, 'WaitForSingleObject', return_value=258), \
                patch.object(kernel32, 'CloseHandle'):
            self.assertFalse(native_input_mcp.process_exited(456))

    def test_absent_pid_is_exited_but_access_denied_is_an_error(self):
        from gameqakit.win32 import kernel32
        with patch.object(kernel32, 'OpenProcess', return_value=0), \
                patch('ctypes.get_last_error', return_value=87):
            self.assertTrue(native_input_mcp.process_exited(456))
        with patch.object(kernel32, 'OpenProcess', return_value=0), \
                patch('ctypes.get_last_error', return_value=5):
            with self.assertRaises(OSError):
                native_input_mcp.process_exited(456)

    def test_wait_failure_is_not_exit_evidence(self):
        from gameqakit.win32 import kernel32
        with patch.object(kernel32, 'OpenProcess', return_value=123), \
                patch.object(kernel32, 'WaitForSingleObject', return_value=0xFFFFFFFF), \
                patch.object(kernel32, 'CloseHandle') as close, \
                patch('ctypes.get_last_error', return_value=6):
            with self.assertRaises(OSError):
                native_input_mcp.process_exited(456)
            close.assert_called_once_with(123)
