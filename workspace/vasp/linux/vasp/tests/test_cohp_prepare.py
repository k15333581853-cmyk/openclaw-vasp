"""COHP stages retain independent runs and the user's exact preparation recipe."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from core import cohp,run
from core.incar import parse
from stages import cohp as stage


class CohpTests(unittest.TestCase):
    def test_components_number_independently_and_never_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            first,p=cohp.create_run(root,'singlepoint');second,q=cohp.create_run(root,'cohp')
            self.assertEqual((first,second),('run-001','run-001'))
            self.assertNotEqual(p,q)
            with self.assertRaises(FileExistsError):cohp.create_run(root,'singlepoint','run-001')
            self.assertEqual(cohp.create_run(root,'singlepoint')[0],'run-002')
            self.assertEqual(sorted(x.name for x in p.iterdir()),['.run','input','output'])
            with self.assertRaises(ValueError):cohp.run_path(root,'cohp','../run-001')

    def test_preparation_pins_opt_and_uses_separate_102_and_st_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);fixtures={'POSCAR':'C Au\nfixture\n','POTCAR':'original potential\n',
                'KPOINTS':'K-Spacing: 0.030\n0\nGamma\n2 2 1\n0 0 0\n',
                'INCAR':'ISPIN=1\nLWAVE=.TRUE.\nNSW=100\nISIF=2\nISYM=2\n',
                'runvasp.pbs':'#!/bin/bash\n#PBS -N old-opt\n',
                '102-kpoints.log':'KPOINTS written; incidental INCAR discarded', '101-st.log':'ST INCAR generated'}
            session=Mock();session.download.side_effect=lambda remote,local:local.write_text(fixtures[Path(remote).name])
            import hashlib
            hashes={n:hashlib.sha256(fixtures[target].encode()).hexdigest() for n,target in [('CONTCAR','POSCAR'),('POTCAR','POTCAR')]}
            with patch.object(stage.project,'load',return_value={'remote_root':'/remote/Au'}),patch.object(stage.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=session),patch.object(stage,'resolve',side_effect=lambda session,remote,root,component,source,rid,*args:(source,rid or 'run-001')),patch.object(stage,'run_python',side_effect=[hashes,True,True]) as execute:
                m=stage.prepare('Au','run-009')
            self.assertEqual(m['dependencies'],['01_opt/run-009'])
            self.assertEqual(m['remote_directory'],'/remote/Au/08_cohp/01_singlepoint/run-001')
            self.assertEqual(m['status'],'prepared');self.assertIsNone(m['job_id'])
            self.assertEqual(m['kpoints_grid'],[2,2,1])
            folder=cohp.run_path(root,'singlepoint','run-001');params=parse(folder/'input/INCAR')
            self.assertEqual({k:params[k] for k in ['NSW','ISIF','ISYM','ISPIN','LWAVE']},{'NSW':'0','ISIF':'0','ISYM':'-1','ISPIN':'1','LWAVE':'.TRUE.'})
            self.assertEqual((folder/'input/POSCAR').read_text(),fixtures['POSCAR'])
            self.assertEqual(set(m['input_files']),{'POSCAR','POTCAR','INCAR','KPOINTS','runvasp.pbs'})
            script=execute.call_args_list[1].args[1]
            self.assertIn('TemporaryDirectory',script)
            self.assertIn(repr(stage.KPOINTS_STDIN),script);self.assertIn(repr(stage.INCAR_STDIN),script)
            self.assertNotIn('qsub',str(execute.call_args_list))
            for call in execute.call_args_list:compile(call.args[1],'<remote>','exec')
            session.close.assert_called_once()

    def test_source_failure_does_not_allocate_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.object(stage.project,'load',return_value={'remote_root':'/remote/Ru'}),patch.object(stage.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=Mock()),patch.object(stage,'resolve',side_effect=lambda session,remote,root,component,source,rid,*args:(source,rid or 'run-001')),patch.object(stage,'run_python',side_effect=RuntimeError('opt not converged')):
                with self.assertRaises(RuntimeError):stage.prepare('Ru','run-001')
            self.assertFalse((root/'08_cohp').exists())

    def test_invalid_kpoints_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'KPOINTS';p.write_text('old path\n20\nLine-mode\nReciprocal\n0 0 0\n')
            with self.assertRaises(ValueError):stage.validate_kpoints(p)

    def test_second_step_prepares_every_input_before_any_submission(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            _,source=cohp.create_run(root,'singlepoint')
            run.write_manifest(source,{'remote_directory':'/remote/Au/08_cohp/01_singlepoint/run-001'})
            fixtures={'POSCAR':'C Au\n1\n3 0 0\n0 3 0\n0 0 3\nC Au\n1 1\nDirect\n0 0 0\n0.5 0.5 0.5\n',
                'POTCAR':'potential','INCAR':'NSW=0\nNBANDS=10\nLCHARG=.FALSE.\nLWAVE=.FALSE.\n',
                'KPOINTS':'mesh\n0\nGamma\n2 2 1\n','runvasp.pbs':'#!/bin/bash\n#PBS -N source\n'}
            info={'nbands_lines':['number of bands NBANDS= 12'],'poscar':fixtures['POSCAR'],
                  'hashes':{n:hashlib.sha256(t.encode()).hexdigest() for n,t in fixtures.items()}}
            session=Mock();session.download.side_effect=lambda remote,local:local.write_text(fixtures[Path(remote).name])
            with patch.object(stage.project,'load',return_value={'remote_root':'/remote/Au'}),patch.object(stage.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=session),patch.object(stage,'resolve',side_effect=lambda session,remote,root,component,source,rid,*args:(source,rid or 'run-001')),patch.object(stage,'run_python',side_effect=[info,True,True]) as execute:
                m=stage.prepare_cohp('Au','run-001','2-1',-5,5)
            folder=cohp.run_path(root,'second','run-001')
            params=parse(folder/'input/INCAR')
            self.assertEqual(params['NBANDS'],'24')
            self.assertEqual(params['LCHARG'],'.TRUE.');self.assertEqual(params['LWAVE'],'.TRUE.')
            self.assertEqual(set(m['input_files']),set(fixtures))
            self.assertNotIn('\x08',execute.call_args_list[0].args[1])
            for call in execute.call_args_list:compile(call.args[1],'<remote>','exec')
            self.assertNotIn('qsub',str(execute.call_args_list))
            for call in execute.call_args_list:compile(call.args[1],'<remote>','exec')
            self.assertEqual(m['status'],'prepared')
            self.assertFalse((folder/'README.md').exists())
            self.assertFalse(any((folder/'output').iterdir()))

    def test_lobster_submission_blocks_until_second_singlepoint_finishes(self):
        from remote import cohp_submit
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,folder=cohp.create_run(root,'cohp')
            remote=str(root/'remote');Path(remote).mkdir()
            manifest={'project_id':'Au','remote_directory':remote,'status':'prepared','vasp_job_id':'123.master',
                      'requested_nbands':24,'input_files':{},'source_second_remote':remote}
            run.write_manifest(folder,manifest)
            def execute(session,script,marker,timeout):
                compile(script,'<remote>','exec')
                exec(script,{})
            common=[patch.object(cohp_submit.project,'load',return_value={'remote_root':'unused'}),
                    patch.object(cohp_submit.project,'local_project_root',return_value=root),
                    patch.object(cohp_submit.cohp,'remote_path',return_value=remote),
                    patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=Mock()),
                    patch.object(cohp_submit,'run_python',side_effect=execute)]
            from contextlib import ExitStack
            with ExitStack() as stack:
                for item in common:stack.enter_context(item)
                (Path(remote)/'OUTCAR').write_text('number of bands NBANDS= 24\n')
                with self.assertRaisesRegex(RuntimeError,'尚未正常收敛'):cohp_submit.submit('Au','cohp','run-001',lobster=True)
                self.assertFalse((Path(remote)/'lobster-submission.lock').exists())
                (Path(remote)/'OUTCAR').write_text('number of bands NBANDS= 12\naborting loop because EDIFF is reached\nGeneral timing and accounting\n')
                with self.assertRaisesRegex(RuntimeError,'NBANDS'):cohp_submit.submit('Au','cohp','run-001',lobster=True)
                (Path(remote)/'OUTCAR').write_text('number of bands NBANDS= 24\naborting loop because EDIFF is reached\nGeneral timing and accounting\n')
                with self.assertRaisesRegex(RuntimeError,'WAVECAR'):cohp_submit.submit('Au','cohp','run-001',lobster=True)

    def test_third_step_links_completed_second_run_without_copying_large_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,second=cohp.create_run(root,'second')
            run.write_manifest(second,{'remote_directory':'/remote/Au/08_cohp/02_singlepoint/run-001','requested_nbands':24})
            info={'outcar':'number of bands NBANDS= 24',
                  'poscar':'C Au\n1\n3 0 0\n0 3 0\n0 0 3\nC Au\n1 1\nDirect\n0 0 0\n0.5 0.5 0.5\n'}
            session=Mock()
            with patch.object(stage.project,'load',return_value={'remote_root':'/remote/Au'}),patch.object(stage.project,'local_project_root',return_value=root),patch('server_sync.load_config',return_value={}),patch('server_sync.JumpSession',return_value=session),patch.object(stage,'resolve',side_effect=lambda session,remote,root,component,source,rid,*args:(source,rid or 'run-001')),patch.object(stage,'run_python',side_effect=[info,True]) as execute:
                m=stage.prepare_lobster('Au','run-001','2-1')
            self.assertEqual(m['dependencies'],['08_cohp/02_singlepoint/run-001'])
            self.assertEqual(m['component'],'03_cohp')
            self.assertEqual(set(m['input_files']),{'lobsterin','lobster.pbs'})
            session.download.assert_not_called()
            self.assertIn('symlink_to',execute.call_args_list[1].args[1])
            self.assertIn("'CONTCAR'",execute.call_args_list[0].args[1])
            self.assertIn("'CONTCAR'",execute.call_args_list[1].args[1])
            for call in execute.call_args_list:compile(call.args[1],'<remote>','exec')

    def test_icohp_parser_sums_spin_channels_for_same_bond(self):
        from postprocess.extractors.cohp import parse_icohplist
        text='''# spin 1
1 Au73 C51 2.14387 0 0 0 -1.20
2 Au73 C41 2.14602 0 0 0 -1.10
# spin 2
1 Au73 C51 2.14387 0 0 0 -1.30
2 Au73 C41 2.14602 0 0 0 -1.15
'''
        bonds=parse_icohplist(text)
        self.assertEqual(len(bonds),2)
        self.assertEqual(bonds[0]['atoms'],[73,51])
        self.assertAlmostEqual(bonds[0]['icohp_ev'],-2.50)
        self.assertAlmostEqual(bonds[1]['minus_icohp_ev'],2.25)
