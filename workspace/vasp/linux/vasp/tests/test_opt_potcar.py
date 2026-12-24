"""OPT cannot report readiness without a complete ordered POTCAR."""
import contextlib,importlib.util,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parents[2])]
from stages import opt
from core import run,potcar
spec=importlib.util.spec_from_file_location('potcar_generator',Path(__file__).resolve().parents[1]/'core/potcar/gen_potcar.py')
gen=importlib.util.module_from_spec(spec);spec.loader.exec_module(gen)

def segment(element):
    return f'  PAW_PBE {element}\n TITEL = PAW_PBE {element} 01Jan2000\nEnd of Dataset\n'

class PotcarPreparationTests(unittest.TestCase):
    def test_connector_location_survives_nested_generator(self):
        self.assertTrue((gen.TOOLS_ROOT.parent/'server_sync.py').is_file())

    def test_order_and_validation_before_atomic_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for e in ['Au','C']:
                (root/e).mkdir();(root/e/'POTCAR').write_text(segment(e))
            out=root/'assembled'
            with contextlib.redirect_stdout(io.StringIO()):gen.assemble_potcar(['Au','C'],{'potcar_dir':str(root)},out,use_ssh=False)
            self.assertEqual(potcar.segment_species(out),['Au','C'])
            before=out.read_bytes();(root/'C/POTCAR').write_text('cat: missing or connection failed\n')
            with self.assertRaises(SystemExit):gen.assemble_potcar(['Au','C'],{'potcar_dir':str(root)},out,use_ssh=False)
            self.assertEqual(out.read_bytes(),before)

    def test_remote_read_uses_file_transfer_not_shell_echo(self):
        from unittest.mock import Mock
        session=Mock();session.download.side_effect=lambda remote,local:local.write_text(segment('Au'))
        with patch('server_sync.JumpSession',return_value=session),patch('server_sync.load_config',return_value={}):
            self.assertEqual(gen.ssh_cat('/library/Au/POTCAR'),segment('Au'))
        session.close.assert_called_once()

    def test_failure_records_failed_status_and_no_submission_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'run-001';(folder/'input').mkdir(parents=True)
            cif=Path(tmp)/'Au.cif';cif.write_text('fixture')
            ctx={'project_id':'Au','run_id':'run-001','run_dir':folder,'project_data':{'remote_base':'/remote'},'remote_dir':'/remote/Au/01_opt/run-001'}
            stream=io.StringIO()
            with patch.object(sys,'argv',['opt.py',str(cif),'--no-interactive']),patch.object(opt,'setup_workdir',return_value=(folder/'input',ctx)),patch.object(opt,'step_cif_to_poscar'),patch.object(opt,'step_copy_templates'),patch.object(opt,'step_gen_potcar',return_value=False),patch.object(opt,'step_analyze') as analyze,contextlib.chdir(folder/'input'),contextlib.redirect_stdout(stream):
                with self.assertRaises(SystemExit) as error:opt.main()
            self.assertEqual(error.exception.code,1)
            self.assertEqual(run.read_manifest(folder)['status'],'prepare_failed')
            analyze.assert_not_called();self.assertNotIn('准备完成',stream.getvalue());self.assertNotIn('qsub',stream.getvalue())
