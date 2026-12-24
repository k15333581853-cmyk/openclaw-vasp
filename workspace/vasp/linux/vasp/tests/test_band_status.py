"""Remote Band state never treats leaving PBS as proof of successful calculation."""
import sys,unittest,tempfile,contextlib,io,json
from pathlib import Path
from unittest.mock import patch,Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from remote import band_status
from core import run

class BandStatusTests(unittest.TestCase):
    def snapshot(self,**updates):
        s={'queue_state':'NOT_IN_QUEUE','files':{'EIGENVAL':True,'DOSCAR':True,'OUTCAR':True,'PROCAR':True},'normal_end':False,'fatal_error':False}
        s.update(updates);return s
    def test_exit_without_end_marker_is_incomplete(self):
        self.assertEqual(band_status.classify(self.snapshot(),{'job_id':'123.sample01'})[0],'incomplete')
        self.assertEqual(band_status.classify(self.snapshot(normal_end=True),{})[0],'completed')
        self.assertEqual(band_status.classify(self.snapshot(queue_state='R'),{})[0],'running')
        self.assertEqual(band_status.classify(self.snapshot(fatal_error=True,normal_end=True),{})[0],'failed')

    def test_query_matches_exact_remote_workdir_and_updates_hidden_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,folder=run.create_run(root,'band','run-002');remote=root/'remote';remote.mkdir()
            run.write_manifest(folder,{'remote_directory':str(remote),'job_id':'01','pbs_name':'Ru-band-run-002','status':'submitted'})
            (remote/'OSZICAR').write_text('DAV:  1  energy\nDAV:  2 energy\n')
            (remote/'OUTCAR').write_text('calculation started')
            queue=f'Job Id: 999.sample01\n    Job_Name = other\n    job_state = R\n    Variable_List = PBS_O_WORKDIR=/another/run\nJob Id: 123.sample01\n    Job_Name = Ru-band-run-002\n    job_state = R\n    Variable_List = PBS_O_WORKDIR={remote}\n'
            def execute(session,script,marker,timeout):
                output=io.StringIO()
                with patch('subprocess.run',return_value=Mock(returncode=0,stdout=queue,stderr='')),contextlib.redirect_stdout(output):exec(script,{})
                return json.loads(output.getvalue().split(marker)[1])
            with patch.object(band_status.project,'load',return_value={'remote_root':'unused'}),patch.object(band_status.project,'local_project_root',return_value=root),patch.object(band_status.run,'remote_run_path',return_value=str(remote)),patch('server_sync.JumpSession',return_value=Mock()),patch('server_sync.load_config',return_value={}),patch.object(band_status,'run_python',side_effect=execute),contextlib.redirect_stdout(io.StringIO()):
                result=band_status.status('Ru','run-002')
            self.assertEqual(result['electronic_iterations'],2)
            self.assertEqual(result['job_id'],'123.sample01')
            self.assertEqual(run.read_manifest(folder)['status'],'running')
            self.assertEqual(run.read_manifest(folder)['job_id'],'123.sample01')
            self.assertFalse((folder/'run.json').exists())

    def test_first_iteration_is_visible_before_oszicar_has_completed_lines(self):
        script_capture={}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,folder=run.create_run(root,'band','run-002');remote=root/'remote';remote.mkdir()
            run.write_manifest(folder,{'remote_directory':str(remote),'job_id':'123.sample01','status':'submitted'})
            (remote/'OSZICAR').write_text('N E dE d eps ncg rms rms(c)\n')
            (remote/'OUTCAR').write_text('----- Iteration      1(   1) -----\nPOTLOK: cpu time 0.1')
            (remote/'vasp.out').write_text('entering main loop\n')
            queue=f'Job Id: 123.sample01\n    job_state = R\n    Variable_List = PBS_O_WORKDIR={remote}\n'
            def execute(session,script,marker,timeout):
                output=io.StringIO()
                with patch('subprocess.run',return_value=Mock(returncode=0,stdout=queue,stderr='')),contextlib.redirect_stdout(output):exec(script,{})
                return json.loads(output.getvalue().split(marker)[1])
            output=io.StringIO()
            with patch.object(band_status.project,'load',return_value={'remote_root':'unused'}),patch.object(band_status.project,'local_project_root',return_value=root),patch.object(band_status.run,'remote_run_path',return_value=str(remote)),patch('server_sync.JumpSession',return_value=Mock()),patch('server_sync.load_config',return_value={}),patch.object(band_status,'run_python',side_effect=execute),contextlib.redirect_stdout(output):
                result=band_status.status('Ru','run-002')
            self.assertEqual(result['current_iteration'],1)
            self.assertEqual(result['electronic_iterations'],0)
            self.assertIn('正在第 1 次电子迭代；已完成 0 次',output.getvalue())

