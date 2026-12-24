"""The extracted checkout owns paths/configuration and never installs old global commands."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from core import project
from core.agent import config,journal
import server_sync

ROOT=Path(__file__).resolve().parents[3]

class ProjectIsolationTests(unittest.TestCase):
    def test_runtime_uses_this_checkout_and_workspace(self):
        self.assertEqual(project.REPO_ROOT,ROOT)
        self.assertEqual(project.WORKSPACES_ROOT,ROOT/'workspaces')
        self.assertFalse((ROOT/'workspaces').is_symlink())

    def test_private_configuration_has_its_own_namespace(self):
        self.assertEqual(server_sync.USER_CONFIG_FILE,Path.home()/'.config/vasp-research-agent/server_config.json')
        self.assertEqual(config.PRIVATE_CONFIG,Path.home()/'.config/vasp-research-agent/agent.json')
        self.assertFalse((ROOT/'linux/server_config.json').exists())

    def test_task_records_are_outside_computation_workspace(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'XDG_STATE_HOME':tmp}):
            self.assertEqual(journal.state_root(),Path(tmp)/'vasp-research-agent/agent')
            self.assertFalse(journal.state_root().is_relative_to(project.WORKSPACES_ROOT))

    def test_local_command_links_stay_in_checkout(self):
        for p in (ROOT/'linux/bin').glob('s_*'):
            if p.is_symlink():self.assertTrue(p.resolve().is_relative_to(ROOT/'linux/bin'),p)

    def test_deployment_is_local_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'linux/bin').mkdir(parents=True)
            script=root/'linux/deploy-local.py';shutil.copy2(ROOT/'linux/deploy-local.py',script)
            for _ in range(2):subprocess.run([sys.executable,str(script),'install'],check=True,capture_output=True)
            links=list((root/'linux/bin').glob('s_*'))
            self.assertEqual(len(links),16)
            self.assertTrue(all(p.is_symlink() and os.readlink(p)=='school-tools' for p in links))

    def test_deployment_conflict_stops_before_other_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'linux/bin';folder.mkdir(parents=True)
            script=root/'linux/deploy-local.py';shutil.copy2(ROOT/'linux/deploy-local.py',script)
            sentinel=folder/'s_vasp_dos';sentinel.write_text('keep existing command')
            r=subprocess.run([sys.executable,str(script),'install'],capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0)
            self.assertEqual(sentinel.read_text(),'keep existing command')
            self.assertEqual([p.name for p in folder.iterdir()],['s_vasp_dos'])
