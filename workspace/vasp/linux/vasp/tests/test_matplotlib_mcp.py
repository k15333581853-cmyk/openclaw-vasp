"""Transport routing and fixed-run safety; live stdio tests live in mcp_stdio_check.py."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import project,run,workflow
from postprocess.backends.matplotlib import matplotlib_mcp as dispatch
from postprocess.service import plot_run


class MatplotlibMcpTests(unittest.TestCase):
    def fixture(self,root,stage='dos'):
        folder=root/'Pd'/run.STAGE_DIRS[stage]/'run-001'
        run.write_manifest(folder,dict(project_id='Pd',stage=stage,run_id='run-001'))
        (folder/'output/vaspkit/111-total-DOS').mkdir(parents=True)
        return folder

    def test_explicit_run_rejects_traversal_and_wrong_metadata(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(project,'WORKSPACES_ROOT',Path(tmp)):
            folder=self.fixture(Path(tmp))
            self.assertEqual(dispatch.resolve_run('Pd','dos','run-001'),folder.resolve())
            for args in [('../Pd','dos','run-001'),('Pd','dos','../run-001'),('Pd','opt','run-001')]:
                with self.assertRaises(ValueError):dispatch.resolve_run(*args)
            run.update_manifest(folder,project_id='Ru')
            with self.assertRaises(ValueError):dispatch.resolve_run('Pd','dos','run-001')

    def test_workflow_calls_mcp_not_the_direct_renderer(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp))
            def handoff(folder,stage,logs,export_id=None,target=None,options=None):
                image=target/'test.png';image.write_bytes(b'fixture')
                return [dict(kind='image',path=str(image.relative_to(folder)))],dict(transport='MCP stdio')
            with patch.object(dispatch,'_handoff',side_effect=handoff) as call,patch('postprocess.backends.matplotlib.matplotlib_backend.render_batch') as direct:
                result=plot_run(folder,'dos','111-total-DOS')
            self.assertEqual(result['status'],'completed');call.assert_called_once();direct.assert_not_called()
            self.assertEqual(result['renderer']['transport'],'MCP stdio')

    def test_mcp_failure_never_silently_falls_back_to_direct_plot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));data=folder/'output/vaspkit/111-total-DOS/TDOS.dat';data.write_text('original')
            with patch.object(dispatch,'_handoff',side_effect=RuntimeError('MCP unavailable')),patch('postprocess.backends.matplotlib.matplotlib_backend.render_batch') as direct:
                result=plot_run(folder,'dos','111-total-DOS')
            self.assertEqual(result['status'],'failed');self.assertTrue(result['data_preserved'])
            self.assertEqual(data.read_text(),'original');direct.assert_not_called()
