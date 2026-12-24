"""Main/advanced menu routing and pinned workflow selection without real jobs."""
import contextlib,io,sys,tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch,Mock
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from cli import workflow_menu as menu
from core import run,workflow
from remote import workflow_runner as runner

class WorkflowMenuTests(unittest.TestCase):
    def test_blank_input_keeps_menu_open(self):
        with patch('builtins.input',side_effect=['','5','0']),contextlib.redirect_stdout(io.StringIO()):
            advanced=Mock()
            self.assertEqual(menu.menu('Ru','cohp',advanced),0)
            advanced.assert_called_once()

    def test_all_eight_stages_preserve_advanced_and_exit(self):
        for stage in menu.TITLES:
            with self.subTest(stage=stage),patch('builtins.input',side_effect=['5','0']),patch.object(menu.project,'sanitize_project_id',return_value='Ru'),contextlib.redirect_stdout(io.StringIO()) as output:
                advanced=Mock();self.assertEqual(menu.menu('Ru',stage,advanced),0)
                advanced.assert_called_once();self.assertIn('高级分步',output.getvalue())

    def test_oneclick_stage_dispatch_does_not_change_options(self):
        for stage in menu.TITLES:
            with self.subTest(stage=stage),patch('builtins.input',side_effect=['1','0']),patch.object(menu,'options_for',return_value={'custom':'preserved'}),patch.object(runner,'start') as start,contextlib.redirect_stdout(io.StringIO()):
                menu.menu('Ru',stage,lambda:None)
                start.assert_called_once_with('Ru',stage,{'custom':'preserved'})

    def test_resume_uses_selected_folder_not_latest_again(self):
        with patch('builtins.input',side_effect=['3','0']),patch.object(menu,'select_run',return_value=Path('/tmp/run-003')),patch.object(runner,'launch') as launch,contextlib.redirect_stdout(io.StringIO()):
            menu.menu('Ru','dos',lambda:None)
            launch.assert_called_once_with(Path('/tmp/run-003'))

    def test_dos_reprocess_can_append_115_to_explicit_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-003'
            with patch.object(menu,'select_run',return_value=folder),patch('builtins.input',side_effect=['1','115','Pd','d','C','p','0']),patch('postprocess.extractors.dos.extract',return_value=True) as extract,contextlib.redirect_stdout(io.StringIO()):
                result=menu.reprocess('Pd','dos')
            extract.assert_called_once_with('Pd','run-003',[('115',[('Pd','d'),('C','p')])])
            self.assertEqual(result['mode'],'additional_extraction')

    def test_dos_reprocess_retains_existing_batch_replot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001';(folder/'output/vaspkit/111-total-DOS').mkdir(parents=True)
            with patch.object(menu,'select_run',return_value=folder),patch('builtins.input',side_effect=['2','111-total-DOS']),patch('postprocess.service.plot_result',return_value={'status':'completed'}) as plot,contextlib.redirect_stdout(io.StringIO()):
                menu.reprocess('Pd','dos')
            plot.assert_called_once_with('Pd','dos','run-001','111-total-DOS')

    def test_launch_records_detached_command_and_refuses_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001';workflow.create(folder,'Ru','band')
            run.write_manifest(folder,dict(project_id='Ru',stage='band',run_id='run-001',status='prepared'))
            with patch.object(runner.subprocess,'Popen',return_value=Mock(pid=12345)) as launch,patch.object(workflow,'process_token',return_value='identity'):
                runner.launch(folder);runner.launch(folder)
                self.assertEqual(launch.call_count,1)
                self.assertTrue(launch.call_args.kwargs['start_new_session'])
                self.assertIn(str(folder.resolve()),launch.call_args.args[0])
            state=workflow.read(folder);self.assertEqual(state['pid'],12345)
            self.assertTrue((folder/'.run/logs/workflow/worker.log').exists())
            self.assertFalse((folder/'logs').exists())

    def test_dos_selection_is_collected_before_prepare(self):
        with patch('builtins.input',side_effect=['111 115','Ru','d','0','']),contextlib.redirect_stdout(io.StringIO()):
            options=menu.options_for('dos')
        self.assertEqual(options['requests'],[('111',[]),('115',[('Ru','d')])])

    def test_legacy_bader_structure_uses_recorded_dependency_and_hash(self):
        from ase import Atoms
        from ase.io import write
        from postprocess.analysis.bader_analysis import analyze_run
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);folder=root/'03_bader/run-001';(folder/'output').mkdir(parents=True)
            source=root/'04_chgdiff/combined/run-009';source.mkdir(parents=True)
            write(source/'POSCAR',Atoms('C',positions=[[0,0,0]],cell=[5,5,5],pbc=True),format='vasp')
            run.write_manifest(source,dict(stage='chgdiff',run_id='run-009',input_files={'POSCAR':{'sha256':run.sha256(source/'POSCAR')}}))
            run.write_manifest(folder,dict(stage='bader',run_id='run-001',source_chgdiff_run='run-009'))
            (folder/'output/ACF.dat').write_text('1 0 0 0 4.1 0 1\n');(folder/'output/ZVAL.txt').write_text('ZVAL = 4\n')
            result=analyze_run(folder);self.assertAlmostEqual(result['groups'][0]['statistics']['electron_gain_sum'],.1)
            (source/'POSCAR').write_text('changed')
            with self.assertRaisesRegex(ValueError,'哈希'):analyze_run(folder)

    def test_standard_chgdiff_generation_paths_and_source_are_preserved(self):
        from stages import chgdiff
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);opt=root/'01_opt/run-007';(opt/'input').mkdir(parents=True);(opt/'output').mkdir()
            for path in (opt/'input/POTCAR',opt/'output/CONTCAR',opt/'output/OUTCAR'):path.write_text('source')
            templates=root/'templates';templates.mkdir();(templates/'INCAR').write_text('ENCUT=480')
            data=dict(remote_root='/remote/Ru',remote_base='/remote',system_title='Ru',elements=['C','Ru'],element_counts={'C':2,'Ru':1},substrate_elements=['C'],adsorbate_elements=['Ru'],shared_ngxf=2,shared_ngyf=2,shared_ngzf=2,encut=480,kpoints={'grid':[1,1,1]},vdw_settings={'IVDW':11},pbs_resources={'nodes':1,'ppn':8,'ncore':8,'kpar':1})
            structure=Mock();structure.element_counts.return_value=data['element_counts']
            structure.elements=list(data['elements'])
            def write(path,atoms):path.write_text('structure')
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(chgdiff.project_module,'load',return_value=data))
                stack.enter_context(patch.object(chgdiff.project_module,'validate'))
                stack.enter_context(patch.object(chgdiff.project_module,'local_project_root',return_value=root))
                stack.enter_context(patch.object(chgdiff.project_module,'local_opt_input_dir',return_value=opt/'input'))
                stack.enter_context(patch.object(chgdiff.project_module,'local_opt_output_dir',return_value=opt/'output'))
                stack.enter_context(patch.object(chgdiff.project_module,'pbs_name',return_value='Ru-calc'))
                stack.enter_context(patch.object(chgdiff,'_read_ngxf_from_outcar',return_value=(2,2,2)))
                stack.enter_context(patch.object(chgdiff,'_template',side_effect=lambda name:templates/name))
                stack.enter_context(patch.object(chgdiff,'_read_common_pbs',return_value='#PBS -N old'))
                stack.enter_context(patch.object(chgdiff.structure_module,'load',return_value=structure))
                stack.enter_context(patch.object(chgdiff.structure_module,'write',side_effect=write))
                stack.enter_context(patch.object(chgdiff.structure_module,'derive_combined',return_value=structure))
                stack.enter_context(patch.object(chgdiff.structure_module,'derive_subset',return_value=structure))
                stack.enter_context(patch.object(chgdiff.potcar_module,'extract_segments',return_value='potential'))
                stack.enter_context(patch.object(chgdiff.potcar_module,'verify_species_order',return_value=True))
                stack.enter_context(patch.object(chgdiff.incar_module,'render_file',return_value='ENCUT=480'))
                chgdiff.prepare('Ru','run-003')
                for component in ('combined','substrate','adsorbate'):
                    folder=root/'04_chgdiff'/component/'run-003'
                    self.assertEqual(sorted(p.name for p in folder.iterdir()),['.run','input','output'])
                    self.assertTrue((folder/'input/POSCAR').is_file())
                    self.assertEqual(run.read_manifest(folder)['dependencies'],['01_opt/run-007'])
                combined=run.read_manifest(root/'04_chgdiff/combined/run-003')
                self.assertEqual(combined['components']['substrate']['remote_directory'],'/remote/Ru/04_chgdiff/substrate/run-003')
                self.assertEqual((opt/'output/CONTCAR').read_text(),'source')
                with self.assertRaises(FileExistsError):chgdiff.prepare('Ru','run-003')
