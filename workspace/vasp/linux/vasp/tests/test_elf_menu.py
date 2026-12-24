"""No run-number prompts, and failed preparation must not render old inputs."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1])]
from cli import elf

class ElfMenuTests(unittest.TestCase):
    def exercise(self,result):
        with patch.object(sys,'argv',['elf','Ru','--advanced']),patch.object(elf.project,'load',return_value={}),patch.object(elf.project,'local_project_root',return_value=Path('/unused')),patch.object(elf.run,'list_runs',return_value=['run-001']),patch.object(elf,'status'),patch.object(elf,'action',side_effect=[result,True]) as action,patch('builtins.input',side_effect=['1','2','0']) as prompt:
            self.assertEqual(elf.main(),0)
            self.assertEqual(prompt.call_count,3)
            return action.call_args_list
    def test_prepared_run_is_rendered_without_questions(self):
        calls=self.exercise({'run_id':'run-008'})
        self.assertEqual(calls[0].args,('prepare','Ru',None))
        self.assertEqual(calls[1].args,('render','Ru','run-008'))
    def test_failed_prepare_clears_previous_target(self):
        self.assertEqual(len(self.exercise(None)),1)
