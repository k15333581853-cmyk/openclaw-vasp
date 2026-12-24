"""Band preparation: preserve static inputs, pin dependencies, never submit."""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core import run
from core.incar import parse
from stages import band

POSCAR='C Ru\n1\n5 0 0\n0 5 0\n0 0 15\nC Ru\n1 1\nDirect\n0 0 .5\n.5 .5 .5\n'
KPATH='Generated path\n20\nLine-Mode\nReciprocal\n0 0 0 GAMMA\n.5 0 0 M\n\n.5 0 0 M\n0 0 0 GAMMA\n'


class BandPrepareTests(unittest.TestCase):
    def test_prepared_run_uses_one_static_source_and_keeps_spin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=run.run_path(root,'static','run-001')
            source.mkdir(parents=True)
            remote='/remote/Ru/02_static/run-001'
            run.write_manifest(source,{'remote_directory':remote})
            fixtures={'POSCAR':POSCAR, 'INCAR':'ISPIN=2\nMAGMOM=0 2\nLMAXMIX=4\nENCUT=480\nLCHARG=.TRUE.\nICHARG=2\nISMEAR=-5\nSIGMA=.05\n',
                'POTCAR':'fixture', 'runvasp.pbs':'#!/bin/bash\n#PBS -N static\n',
                'KPATH.in':KPATH,'HIGH_SYMMETRY_POINTS':'GAMMA M', 'vaspkit.log':'KPATH generated'}
            digest=hashlib.sha256(POSCAR.encode()).hexdigest()
            class Session:
                def open(self):pass
                def close(self):pass
                def download(self, remote, local):local.write_text(fixtures[Path(remote).name])
            results=[{'chgcar_size':100,'poscar_sha256':digest},
                     {'logs':['KPATH.in','HIGH_SYMMETRY_POINTS','vaspkit.log'], 'optional_inputs':[],
                      'chgcar_size':100,'poscar_sha256':digest},True]
            with patch.object(band.project,'load',return_value={'remote_root':'/remote/Ru'}), patch.object(band.project,'local_project_root',return_value=root), patch('server_sync.JumpSession',return_value=Session()), patch('server_sync.load_config',return_value={}), patch.object(band,'scan',return_value={'completed_static_runs':['run-001'],'band_runs':[]}), patch.object(band,'_result',side_effect=results) as remote_calls:
                manifest=band.prepare('Ru','run-001')
            folder=run.run_path(root,'band','run-001')
            self.assertEqual(manifest['status'],'prepared')
            self.assertEqual(manifest['dependencies'],['02_static/run-001'])
            self.assertIsNone(manifest['job_id'])
            self.assertEqual((folder/'input/KPOINTS').read_text(),KPATH)
            self.assertEqual((folder/'input/POSCAR').read_text(),POSCAR)
            params=parse(folder/'input/INCAR')
            self.assertEqual({k:params[k] for k in ['ISPIN','MAGMOM','LMAXMIX','ENCUT','ICHARG','LORBIT','ISMEAR','NCORE']},
                             {'ISPIN':'2','MAGMOM':'0 2','LMAXMIX':'4','ENCUT':'480','ICHARG':'11','LORBIT':'11','ISMEAR':'0','NCORE':'8'})
            self.assertFalse((folder/'input/CHGCAR').exists())
            self.assertEqual(manifest['chgcar']['storage'],'remote')
            script=remote_calls.call_args_list[1].args[1]
            self.assertIn("logdir/'POSCAR'",script)
            self.assertIn("'CHGCAR'",script)
            self.assertNotIn('qsub',script)

    def test_band_ncore_is_fixed_and_inherited_npar_cannot_override_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'INCAR'
            p.write_text('NCORE=1\nENCUT=480; NPAR=120; ISPIN=2\nNPAR=60 # old setting\n# NPAR=2 example\n')
            band.patch_incar(p)
            params=parse(p)
            self.assertEqual(params['NCORE'],'8')
            self.assertNotIn('NPAR',params)
            self.assertEqual(params['ENCUT'],'480')
            self.assertEqual(params['ISPIN'],'2')
            self.assertIn('# NPAR=2 example',p.read_text())

    def test_bad_kpath_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'KPATH.in';p.write_text(KPATH)
            band.validate_kpath(p)
            p.write_text('bad output')
            with self.assertRaises((ValueError,IndexError)):
                band.validate_kpath(p)

    def test_invalid_source_run_is_rejected_before_connection(self):
        with self.assertRaises(ValueError):
            band.prepare('Ru','../run-001')


if __name__=='__main__':unittest.main()
