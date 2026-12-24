"""Agent adapters preserve identity, originals and the existing business semantics."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from ase import Atoms
from ase.io import write
from core import project, run, query
from postprocess.operations import execute, capabilities


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        p=patch.object(project,'WORKSPACES_ROOT',self.root);p.start();self.addCleanup(p.stop)
        base=self.root/'P';base.mkdir()
        (base/'project.json').write_text(json.dumps(dict(project_id='P',remote_root='/remote/P')))

    def fixture(self, stage='bader', component=None):
        folder=self.root/'P'/query._relative(stage,'run-001',component)
        (folder/'input').mkdir(parents=True);(folder/'output').mkdir()
        atoms=Atoms('CCPd',positions=[[.2,0,0],[2,0,0],[9.8,0,0]],cell=[10,10,10],pbc=True)
        write(folder/'input/POSCAR',atoms,format='vasp',direct=True)
        run.write_manifest(folder,dict(project_id='P',stage=stage,run_id='run-001',component=component,status='completed',
                           remote_directory='/remote/P/'+str(query._relative(stage,'run-001',component)),
                           input_files={'POSCAR':{'sha256':run.sha256(folder/'input/POSCAR')}}))
        if stage=='bader':
            (folder/'output/ZVAL.txt').write_text('ZVAL = 4\nZVAL = 10\n')
            (folder/'output/ACF.dat').write_text('\n'.join(f'{i} {x} {y} {z} {q} 0 1' for i,((x,y,z),q) in enumerate(zip(atoms.positions,[4.2,3.8,10]),1)))
        return folder

    def snapshot(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_read_only_geometry_and_results_create_no_files(self):
        self.fixture();before=self.snapshot()
        result=execute('check_structure','P','03_bader','run-001')
        self.assertEqual(result['status'],'completed');self.assertTrue(result['data']['checks_passed'])
        self.assertEqual(result['data']['atoms'][2]['element'],'Pd')
        self.assertEqual(result['data']['atoms'][2]['atom'],3)
        self.assertEqual(execute('check_results','P','bader','run-001')['status'],'completed')
        self.assertEqual(before,self.snapshot())

    def test_hash_mismatch_is_explicit(self):
        folder=self.fixture();p=folder/'input/POSCAR';p.write_text(p.read_text()+'\n')
        result=execute('check_structure','P','bader','run-001')
        self.assertEqual(result['status'],'completed');self.assertFalse(result['data']['checks_passed'])
        self.assertEqual(result['data']['warnings'][0]['code'],'structure_hash_mismatch')

    def test_missing_relaxed_never_guesses_input(self):
        self.fixture();before=self.snapshot()
        r=execute('check_structure','P','bader','run-001',structure_role='relaxed')
        self.assertEqual(r['status'],'failed');self.assertEqual(before,self.snapshot())

    def test_invalid_identity_branch_and_symlinks(self):
        folder=self.fixture()
        for rid in ('../run-001','run-1','run-000'):
            self.assertEqual(execute('analyze_bader','P','bader',rid)['error']['code'],'invalid_request')
        self.assertEqual(execute('check_results','P','cohp','run-001')['status'],'failed')
        (folder/'output/escape').symlink_to(self.root)
        before=self.snapshot()
        self.assertEqual(execute('analyze_bader','P','bader','run-001')['status'],'failed')
        self.assertEqual(before,self.snapshot())

    def test_bader_keeps_base_stats_and_mic_supplement_new_number(self):
        folder=self.fixture();before=self.snapshot()
        group=dict(name='nearest',elements=['C'],center_elements=['Pd'],nearest_count=1)
        r=execute('analyze_bader','P','bader','run-001',groups=[group])
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual([g['name'] for g in r['data']['groups']],['C','Pd','nearest'])
        self.assertEqual(r['data']['groups'][-1]['atom_numbers'],[1])
        self.assertNotIn('atoms',r['data']['groups'][0])
        self.assertTrue(any(p.endswith('report.txt') for p in r['files']))
        self.assertTrue(any(p.endswith('result.json') for p in r['logs']))
        second=execute('analyze_bader','P','bader','run-001')
        self.assertEqual(second['data']['analysis_id'],'analysis-002')
        for p,content in before.items():self.assertEqual((self.root/p).read_bytes(),content)
        self.assertFalse((folder/'logs').exists());self.assertFalse((folder/'run.json').exists())

    def test_invalid_bader_does_not_generate_analysis(self):
        folder=self.fixture()
        r=execute('analyze_bader','P','bader','run-001',groups=[dict(name='bad',atoms='99')])
        self.assertEqual(r['status'],'failed');self.assertFalse((folder/'output/analysis').exists())
        self.assertTrue(r['logs'])

    def test_remote_extraction_requires_verified_completed(self):
        self.fixture('band')
        for status in ('running','unknown','failed','unconverged'):
            fresh=dict(refresh_status='completed',calculation=dict(status=status))
            original=query.get_run
            def get(*a,**kw):return fresh if kw.get('refresh_remote') else original(*a,**kw)
            with patch('core.query.get_run',side_effect=get),patch('postprocess.extractors.band.extract') as extract:
                r=execute('extract_band','P','band','run-001')
                self.assertEqual(r['status'],'failed');extract.assert_not_called()

    def test_band_extraction_calls_existing_211_without_auto_plot(self):
        self.fixture('band');original=query.get_run
        fresh=dict(refresh_status='completed',calculation=dict(status='completed'))
        with patch('core.query.get_run',side_effect=lambda *a,**kw:fresh if kw.get('refresh_remote') else original(*a,**kw)),patch('postprocess.extractors.band.extract',return_value={'name':'211-band-2'}) as extract:
            r=execute('extract_band','P','band','run-001')
            self.assertEqual(r['status'],'completed');extract.assert_called_once_with('P','run-001',auto_plot=False)

    def test_dos_case_normalizes_and_validates_actual_structure(self):
        self.fixture('dos');original=query.get_run
        fresh=dict(refresh_status='completed',calculation=dict(status='completed'))
        good=[dict(task='115',selections=[dict(atoms='PD',orbitals='D'),dict(atoms='c',orbitals='P')])]
        with patch('core.query.get_run',side_effect=lambda *a,**kw:fresh if kw.get('refresh_remote') else original(*a,**kw)),patch('postprocess.extractors.dos.extract',return_value=True) as extract:
            r=execute('extract_dos','P','dos','run-001',requests=good)
            self.assertEqual(r['status'],'completed',r)
            extract.assert_called_once_with('P','run-001',[('115',[('Pd','d'),('C','p')])])
        for token in ('Au','99','3-2'):
            with patch('postprocess.extractors.dos.extract') as extract:
                r=execute('extract_dos','P','dos','run-001',requests=[dict(task='114',selections=[dict(atoms=token)])])
                self.assertEqual(r['status'],'failed');extract.assert_not_called()

    def test_failure_retains_partial_output_and_console_is_captured(self):
        folder=self.fixture('band')
        (folder/'output/vaspkit/211-band').mkdir(parents=True)
        def fail(*a,**kw):
            print('renderer diagnostic')
            (folder/'output/partial.dat').write_text('preserved')
            raise RuntimeError('MCP offline')
        with patch('postprocess.service.plot_run',side_effect=fail):
            r=execute('plot_band','P','band','run-001',export_id='211-band')
        self.assertEqual(r['status'],'failed');self.assertIn(str(folder/'output/partial.dat'),r['files'])
        console=next(Path(p) for p in r['logs'] if p.endswith('console.txt'))
        self.assertIn('renderer diagnostic',console.read_text())

    def test_capabilities_have_no_job_or_delete_operations(self):
        tools=capabilities();self.assertFalse(tools['submits_calculations']);self.assertFalse(tools['deletes_results'])
        self.assertEqual(len(tools['operations']),10)

    def test_potcar_order_and_recorded_input_mismatch_are_visible(self):
        folder=self.fixture()
        (folder/'input/POTCAR').write_text('VRHFIN =Pd: d\nVRHFIN =C: s\n')
        result=execute('check_structure','P','bader','run-001')
        self.assertFalse(result['data']['checks_passed'])
        self.assertFalse(result['data']['input_consistency']['potcar']['matches_structure'])
        result=execute('analyze_bader','P','bader','run-001')
        self.assertEqual(result['status'],'failed')
        self.assertFalse((folder/'output/analysis').exists())

    def test_busy_run_never_dispatches_or_overwrites(self):
        self.fixture()
        with patch('core.workflow.lock',side_effect=RuntimeError('busy')),patch('postprocess.operations._dispatch') as action:
            before=self.snapshot()
            r=execute('analyze_bader','P','bader','run-001')
            self.assertEqual(r['status'],'failed');action.assert_not_called()
            self.assertEqual(before,self.snapshot())

    def test_chgdiff_refuses_original_renderer_cleanup_of_old_attempt(self):
        folder=self.fixture('chgdiff','combined')
        old=folder/'output/vesta/plot-001';old.mkdir(parents=True)
        (old/'notes.txt').write_text('keep')
        before=self.snapshot()
        r=execute('plot_chgdiff','P','chgdiff','run-001','combined')
        self.assertEqual(r['status'],'failed');self.assertEqual(before,self.snapshot())

    def test_plot_invalid_range_or_missing_batch_writes_nothing(self):
        folder=self.fixture('band');(folder/'output/vaspkit/211-band').mkdir(parents=True)
        before=self.snapshot()
        for export,bounds in [('missing',[-3,3]),('211-band',[3,-3]),('211-band',[0,float('nan')])]:
            r=execute('plot_band','P','band','run-001',export_id=export,plot_options={'energy_range':bounds})
            self.assertEqual(r['status'],'failed')
            self.assertEqual(before,self.snapshot())


if __name__=='__main__':unittest.main()
