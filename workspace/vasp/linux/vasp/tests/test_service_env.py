"""The service environments must be the default for every production entry point."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import service_env as env


class ServiceEnvironmentTests(unittest.TestCase):
    def test_default_interpreters_are_the_service_environments(self):
        for service, relative in (('vesta', 'linux/mcp/vesta/.venv/bin/python'),
                                  ('matplotlib', 'linux/mcp/matplotlib/.venv/bin/python')):
            expected = env.project_root()/relative
            self.assertEqual(env.service_python(service), expected)
            self.assertTrue(expected.is_file(), f'{service} 服务环境缺失：{expected}')

    def test_legacy_installation_is_not_used_by_default(self):
        for service in ('vesta', 'matplotlib'):
            resolved = str(env.service_python(service))
            self.assertNotIn('.local/opt/vesta-mcp', resolved)
            self.assertNotIn('.local/opt/matplotlib-mcp', resolved)

    def test_missing_environment_fails_instead_of_falling_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {'VESTA_MCP_ENV': tmp, 'VESTA_MCP_PYTHON': ''}):
                os.environ.pop('VESTA_MCP_PYTHON')
                with self.assertRaises(FileNotFoundError) as caught:
                    env.service_python('vesta')
            self.assertIn('VESTA_MCP_ENV', str(caught.exception))

    def test_explicit_override_keeps_the_virtual_environment(self):
        """A venv interpreter is a symlink; resolving it would lose site-packages."""
        for service in ('vesta', 'matplotlib'):
            real = env.service_python(service)
            self.assertTrue(real.is_symlink() or real.parent.parent.name == '.venv',
                            f'{service} 解释器应位于虚拟环境内：{real}')
            with patch.dict(os.environ, {env.PYTHON_VAR[service]: str(real)}):
                chosen = env.service_python(service)
            self.assertEqual(chosen, real)
            self.assertNotEqual(chosen, Path(os.path.realpath(real)),
                                '解释器路径不得跟随软链解析到基础解释器')
            probe = subprocess.run([str(chosen), '-c', 'import sys;print(sys.prefix)'],
                                   capture_output=True, text=True, check=True)
            self.assertNotEqual(probe.stdout.strip(), sys.prefix,
                                '显式指定后仍须运行在虚拟环境内')

    def test_explicit_override_of_a_missing_interpreter_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {'VESTA_MCP_PYTHON': str(Path(tmp)/'python')}):
                with self.assertRaises(FileNotFoundError):
                    env.service_python('vesta')

    def test_production_entries_use_the_shared_resolver(self):
        entries = {
            'linux/vasp/postprocess/plotters/elf.py': "service_python('vesta')",
            'linux/vasp/postprocess/backends/vesta/vesta_chgdiff.py': "service_python('vesta')",
            'linux/vasp/postprocess/backends/vesta/vesta_mcp_bridge.py': "service_python('vesta')",
            'linux/vasp/postprocess/backends/vesta/vesta_chgdiff_bridge.py': "service_python('vesta')",
            'linux/vasp/postprocess/backends/matplotlib/matplotlib_mcp.py': "_service_python('matplotlib')",
        }
        root = env.project_root()
        for relative, marker in entries.items():
            text = (root/relative).read_text(encoding='utf-8')
            self.assertIn(marker, text, f'{relative} 未使用共享解释器解析')
            self.assertNotIn('.local/opt/vesta-mcp', text,
                             f'{relative} 仍写死旧 VESTA 环境')

    def test_bridge_starts_the_server_with_the_service_interpreter(self):
        """Source level check: the project environment has no MCP SDK, so the
        bridge must not be imported here.  The real stdio handshake lives in
        tests/mcp_vesta_check.py and runs in the service environment."""
        root = env.project_root()
        for relative in ('linux/vasp/postprocess/backends/vesta/vesta_mcp_bridge.py',
                         'linux/vasp/postprocess/backends/vesta/vesta_chgdiff_bridge.py'):
            source = (root/relative).read_text(encoding='utf-8')
            self.assertIn("command=str(service_python('vesta'))", source)
            self.assertNotIn('command=sys.executable', source)


if __name__ == '__main__':
    unittest.main()
