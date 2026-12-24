"""Only analysis parameters are asked once; stage transitions are automatic."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from cli import cohp

class CohpMenuTests(unittest.TestCase):
    def test_one_launch_without_run_or_stage_prompts(self):
        with patch.object(sys,'argv',['cohp','Ru','--advanced']),patch.object(cohp.project,'load',return_value={}),patch.object(cohp.project,'local_project_root',return_value=Path('/unused')),patch.object(cohp,'status'),patch.object(cohp.cohp,'list_runs',return_value=[]),patch('remote.cohp_start.start') as start,patch('builtins.input',side_effect=['1','73-1,73-2','','','0']) as prompt:
            self.assertEqual(cohp.main(),0)
            self.assertEqual(prompt.call_count,5)
            start.assert_called_once_with('Ru','73-1,73-2',-5.,5.,None)
