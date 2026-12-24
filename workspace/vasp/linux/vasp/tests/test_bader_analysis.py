"""Grouping, periodic metal neighbors and reference-sign regression tests."""
import sys,tempfile,unittest
from pathlib import Path
import numpy as np
from ase import Atoms
from ase.io import write
sys.path[:0]=[str(Path(__file__).resolve().parents[1])]
from core import run
from postprocess.analysis.bader_analysis import analyze_run,atom_numbers

class BaderAnalysisTests(unittest.TestCase):
    def fixture(self,root):
        folder=root/'run-001';(folder/'input').mkdir(parents=True);(folder/'output').mkdir()
        atoms=Atoms('CCCRu',positions=[[.2,0,0],[2,0,0],[5,0,0],[9.8,0,0]],cell=[10,10,10],pbc=True)
        write(folder/'input/POSCAR',atoms,format='vasp',direct=True)
        (folder/'output/ZVAL.txt').write_text('ZVAL = 4\nZVAL = 8\n')
        (folder/'output/ACF.dat').write_text('\n'.join(f'{i} {x} {y} {z} {q} 0 1' for i,((x,y,z),q) in enumerate(zip(atoms.positions,[4.2,3.8,4.1,7.9]),1)))
        run.write_manifest(folder,dict(stage='bader',run_id='run-001',project_id='Ru'))
        return folder

    def test_element_groups_and_id_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));result=analyze_run(folder)
            carbon=result['groups'][0]
            self.assertEqual(carbon['count'],3)
            self.assertAlmostEqual(carbon['statistics']['electron_gain_sum'],.1)
            self.assertAlmostEqual(carbon['statistics']['electron_gain_mean'],.1/3)
            self.assertAlmostEqual(carbon['statistics']['net_charge_sum'],-.1)
            selected=analyze_run(folder,[{'name':'carbon_subset','atoms':'1,1,2-4','elements':['C']}])
            self.assertEqual(selected['groups'][0]['atom_numbers'],[1,2,3])
            self.assertEqual(result['analysis_id'],'analysis-001')
            self.assertEqual(selected['analysis_id'],'analysis-002')
            self.assertEqual([g['name'] for g in selected['groups']],['C','Ru','carbon_subset'])
            self.assertTrue((folder/result['output']/'report.txt').is_file())
            self.assertTrue((folder/result['output']/'groups.tsv').is_file())

    def test_mic_neighbors_excludes_center_and_records_distance(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp));result=analyze_run(folder,[dict(name='Ru_C',elements=['C'],center_elements=['Ru'],cutoff_angstrom=.5)])
            group=result['groups'][-1]
            self.assertEqual([g['name'] for g in result['groups']],['C','Ru','Ru_C'])
            self.assertEqual(group['atom_numbers'],[1])
            self.assertAlmostEqual(group['atoms'][0]['neighbors'][0]['distance_angstrom'],.4)
            self.assertEqual(group['atoms'][0]['neighbors'][0]['center_atom'],4)
            self.assertAlmostEqual(group['statistics']['electron_gain_sum'],.2)

    def test_reject_invalid_ids_empty_neighbors_and_wrong_structure(self):
        with self.assertRaises(ValueError):atom_numbers('0-2',4)
        with self.assertRaises(ValueError):atom_numbers('2-1',4)
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp))
            with self.assertRaises(ValueError):analyze_run(folder,[dict(name='empty',elements=['C'],center_elements=['Ru'],cutoff_angstrom=.1)])
            with self.assertRaises(ValueError):analyze_run(folder,[dict(name='missing_cutoff',center_atoms='4')])
            path=folder/'output/ACF.dat';path.write_text(path.read_text().replace('1 0.2','1 1.2'))
            with self.assertRaisesRegex(ValueError,'坐标'):analyze_run(folder,[dict(name='bad',elements=['C'],center_atoms='4',cutoff_angstrom=2.5)])


    def test_nearest_carbon_uses_structure_and_not_fixed_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=self.fixture(Path(tmp))
            result=analyze_run(folder,[dict(name='nearest_C',elements=['C'],center_elements=['Ru'],nearest_count=2)])
            self.assertEqual(result['groups'][-1]['atom_numbers'],[1,2])
            with self.assertRaises(ValueError):
                analyze_run(folder,[dict(name='ambiguous_mode',elements=['C'],center_atoms='4',nearest_count=2,cutoff_angstrom=3)])
