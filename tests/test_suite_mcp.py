"""通过真实 MCP 分派器复测整套定义、逐步关卡与独立创建者。"""
import json
import unittest
from unittest import mock

from gameqakit import mcp_server as server
from tests import test_suite_run as fixtures


class SuiteMcpTests(unittest.TestCase):
    peer = fixtures.SuiteRunTests.peer
    advance = fixtures.SuiteRunTests.advance

    def setUp(self):
        fixtures.SuiteRunTests.setUp(self)
        self.patch = mock.patch.object(server, '_SUITE', self.run, create=True)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def tool(self, tool_name, **arguments):
        result = server.handle('tools/call', dict(name=tool_name, arguments=arguments))
        return json.loads(result['content'][0]['text']), result['content'][1:]

    def test_all_suite_tools_are_registered_without_foreground_fallback(self):
        tools = {row['name'] for row in server.handle('tools/list', {})['tools']}
        self.assertTrue({'suite_case_save', 'suite_save', 'suite_inspect', 'suite_start', 'suite_advance',
                         'suite_status', 'suite_review', 'suite_cancel'} <= tools)

    def test_protocol_confirmation_new_images_review_and_readonly_history(self):
        plan, _ = self.tool('suite_inspect', suite=str(self.root / 'suite'), source=str(self.source),
                            artifacts=str(self.artifacts), directory=str(self.root / 'run'))
        with self.assertRaises(ValueError):
            self.tool('suite_start', plan=plan)
        self.assertEqual(self.peers, [])
        self.tool('suite_start', plan=plan, confirm=True)
        for i in range(15):
            state, images = self.tool('suite_advance', request_id='mcp-' + str(i), confirm=True)
            if state['state'] == 'awaiting_review':
                break
        self.assertEqual(state['state'], 'awaiting_review')
        self.assertEqual(len(images), 2)
        self.assertTrue(all(row['type'] == 'image' and row['mimeType'] == 'image/png' for row in images))
        gate = state['pending_review']
        self.tool('suite_review', token=gate['token'], outcome='failed', note='本轮目标不符',
                  screenshot_sha256=gate['current']['sha256'], confirm=True)
        self.tool('suite_cancel')
        self.advance()
        stored, _ = self.tool('suite_status', directory=str(self.root / 'run'))
        self.assertFalse(stored['live'])
        self.assertFalse(stored['can_control'])
        self.assertEqual(stored['cases'][0]['outcome'], 'failed')
        self.assertEqual(len(self.peers), 1)

    def test_save_uses_real_definition_library_and_preserves_existing_output(self):
        case = self.root / 'case-0'
        source = json.loads((case / 'case.json').read_text(encoding='utf-8'))
        data, _ = self.tool('suite_save', cases=[str(case)], directory=str(self.root / 'mcp-suite'),
                            name='单例套件', confirm=True)
        self.assertEqual(data['cases'][0]['case_id'], source['case_id'])
        before = (self.root / 'mcp-suite' / 'suite.json').read_bytes()
        with self.assertRaises(FileExistsError):
            self.tool('suite_save', cases=[str(case)], directory=str(self.root / 'mcp-suite'),
                      name='改名', confirm=True)
        self.assertEqual(before, (self.root / 'mcp-suite' / 'suite.json').read_bytes())

    def test_connection_exit_closes_suite_creator(self):
        with mock.patch.object(server, '_serve'), mock.patch.object(self.run, 'close') as close:
            with mock.patch.object(server._BATCH, 'close'), mock.patch.object(server._MANAGER, 'close'), \
                    mock.patch.object(server._BINDING, 'close'), mock.patch.object(server._BACKGROUND, 'close'):
                server.main()
        close.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
