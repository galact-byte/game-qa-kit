"""发布构建必须拒绝不安全版本和已有输出，不清空用户目录。"""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location('release_build', Path(__file__).resolve().parents[1] / 'tools/build_windows.py')
BUILD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILD)


class ReleaseBuildTests(unittest.TestCase):
    def test_plugin_bundle_includes_resources_but_not_local_bytecode_caches(self):
        spec_path = BUILD.ROOT / 'tools/GameQA.spec'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plugin = root / 'plugins/emuera'
            (plugin / '__pycache__').mkdir(parents=True)
            for name in ('Launcher.cs', '说明.md', 'old.pyc', 'old.pyo', '__pycache__/host.cpython-312.pyc'):
                (plugin / name).write_text('fixture', encoding='utf-8')
            analysis = mock.Mock()
            namespace = {'SPECPATH': str(root / 'tools'), 'Analysis': analysis,
                         'PYZ': mock.Mock(), 'EXE': mock.Mock(), 'COLLECT': mock.Mock()}
            with mock.patch('PyInstaller.utils.hooks.collect_submodules', return_value=[]), \
                    mock.patch('PyInstaller.utils.hooks.copy_metadata', return_value=[]):
                exec(compile(spec_path.read_text('utf-8'), str(spec_path), 'exec'), namespace)
            bundled = set()
            for source, destination in analysis.call_args.kwargs['datas']:
                if not Path(destination).parts or Path(destination).parts[0] != 'plugins':
                    continue
                source = Path(source)
                for item in source.rglob('*') if source.is_dir() else [source]:
                    if item.is_file():
                        relative = item.relative_to(source) if source.is_dir() else Path(item.name)
                        bundled.add((Path(destination) / relative).as_posix())
            self.assertEqual(bundled, {'plugins/emuera/Launcher.cs', 'plugins/emuera/说明.md'})

    def test_windows_bundle_includes_unitypy_runtime_resources(self):
        spec_path = BUILD.ROOT / 'tools/GameQA.spec'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            analysis = mock.Mock()
            namespace = {'SPECPATH': str(root / 'tools'), 'Analysis': analysis,
                         'PYZ': mock.Mock(), 'EXE': mock.Mock(), 'COLLECT': mock.Mock()}
            import UnityPy
            resource = (str(Path(UnityPy.__file__).parent / 'resources/uncompressed.tpk'),
                        'UnityPy/resources')
            with mock.patch('PyInstaller.utils.hooks.collect_submodules', return_value=[]), \
                    mock.patch('PyInstaller.utils.hooks.copy_metadata', return_value=[]), \
                    mock.patch('PyInstaller.utils.hooks.collect_data_files', return_value=[resource]):
                exec(compile(spec_path.read_text('utf-8'), str(spec_path), 'exec'), namespace)
            self.assertIn(resource, analysis.call_args.kwargs['datas'])

    def test_windows_build_dependencies_cover_checkpoint_runtime_imports(self):
        import ast
        import importlib.metadata
        import re
        import sys

        requirements = (BUILD.ROOT / 'tools/requirements-windows.txt').read_text('utf-8')
        declared = {re.split(r'[<=>\[;]', line.strip())[0].lower()
                    for line in requirements.splitlines() if line.strip() and not line.startswith('#')}
        source = (BUILD.ROOT / 'gameqakit/authored_checkpoint.py').read_text('utf-8')
        imports = {alias.name.split('.')[0] for node in ast.walk(ast.parse(source))
                   if isinstance(node, ast.Import) for alias in node.names}
        owners = importlib.metadata.packages_distributions()
        missing = {name for name in imports - sys.stdlib_module_names
                   if not any(owner.lower() in declared for owner in owners.get(name, []))}
        self.assertEqual(missing, set(), f'检查点运行依赖未进入 Windows 构建清单：{missing}')

    def test_windows_bundle_retains_checkpoint_dependency_license(self):
        spec_path = BUILD.ROOT / 'tools/GameQA.spec'
        analysis = mock.Mock()
        namespace = {'SPECPATH': str(BUILD.ROOT / 'tools'), 'Analysis': analysis,
                     'PYZ': mock.Mock(), 'EXE': mock.Mock(), 'COLLECT': mock.Mock()}
        with mock.patch('PyInstaller.utils.hooks.collect_submodules', return_value=[]), \
                mock.patch('PyInstaller.utils.hooks.collect_data_files', return_value=[]):
            exec(compile(spec_path.read_text('utf-8'), str(spec_path), 'exec'), namespace)
        licenses = [Path(source) / 'LICENSE' for source, _ in analysis.call_args.kwargs['datas']
                    if Path(source).name.startswith('psutil-') and Path(source).suffix == '.dist-info']
        self.assertTrue(licenses, 'Windows 包须保留检查点依赖的上游许可')
        self.assertTrue(all(path.is_file() and 'BSD' in path.read_text('utf-8') for path in licenses))

    def test_windows_build_requirements_pin_unitypy_for_bundle_and_regressions(self):
        requirements = (BUILD.ROOT / 'tools/requirements-windows.txt').read_text(encoding='utf-8')
        self.assertIn('UnityPy==1.22.5', requirements)

    def test_remote_windows_candidate_regressions_include_route_tools(self):
        workflow = (BUILD.ROOT / '.github/workflows/universal-desktop.yml').read_text(encoding='utf-8')
        windows = workflow.split('      - name: Run portable Windows regression suite', 1)[1].split('      - name:', 1)[0]
        self.assertIn('tests.test_route_report', windows)
        self.assertIn('tests.test_route_mcp', windows)

    def test_both_windows_workflows_include_regression_suite_entrypoints(self):
        for filename, marker in (
                ('windows-release.yml', 'Run portable-entry and product lifecycle regressions'),
                ('universal-desktop.yml', 'Run portable Windows regression suite')):
            workflow = (BUILD.ROOT / '.github/workflows' / filename).read_text(encoding='utf-8')
            command = workflow.split('      - name: ' + marker, 1)[1].split('      - name:', 1)[0]
            for module in ('route_suite', 'suite_run', 'suite_gui', 'suite_mcp', 'suite_emuera'):
                with self.subTest(workflow=filename, module=module):
                    self.assertIn('tests.test_' + module, command)

    def test_remote_windows_candidate_retains_frozen_startup_evidence(self):
        workflow = (BUILD.ROOT / '.github/workflows/universal-desktop.yml').read_text(encoding='utf-8')
        upload = workflow.split('      - name: Upload Windows candidate without publishing', 1)[1].split('  build:', 1)[0]
        self.assertIn('/worker-self-test.json', upload)
        self.assertIn('/portable-gui.png', upload)

    def test_invalid_version_is_rejected_before_creating_files_or_spawning(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(BUILD.subprocess, 'run') as run:
            output = Path(root) / 'new-build'
            for version in ('v1', '../v1.0.0', 'v1.0.0;echo bad', ''):
                with self.assertRaises(ValueError):
                    BUILD.build(version, output)
            self.assertFalse(output.exists())
            run.assert_not_called()

    def test_existing_output_is_preserved_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(BUILD.subprocess, 'run') as run, \
                mock.patch.object(BUILD.sys, 'platform', 'win32'), \
                mock.patch.object(BUILD.struct, 'calcsize', return_value=8):
            marker = Path(root) / 'previous-data'
            marker.write_text('keep', encoding='utf-8')
            with self.assertRaises(FileExistsError):
                BUILD.build('v0.2.1', Path(root))
            self.assertEqual(marker.read_text(encoding='utf-8'), 'keep')
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
