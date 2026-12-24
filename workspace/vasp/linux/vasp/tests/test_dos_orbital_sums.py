import unittest
import numpy as np
from postprocess.plotters.plot_dos import sum_spd,export_path,energy_suffix


class DosOrbitalSumTests(unittest.TestCase):
    def test_energy_range_names_use_actual_numeric_limits(self):
        self.assertEqual(energy_suffix([-3,3]),'_-3~3eV')
        self.assertEqual(energy_suffix([-1.5,2.25]),'_-1.5~2.25eV')
        self.assertEqual(energy_suffix([-0.,1]),'_0~1eV')

    def test_pdos_paths_are_readable_and_distinct(self):
        self.assertEqual(str(export_path('PDOS_SUM_SPIN')),'01-orbitals/orbitals.png')
        self.assertEqual(str(export_path('PDOS_SUM_SPD_SPIN')),'02-spd/spd.png')
        self.assertEqual(str(export_path('PDOS_SUM_UP_SPD')),'03-spin-separated/up-spd.png')
        self.assertEqual(str(export_path('PDOS_SUM_SPD_SPIN',data=True)),'04-data/spd.dat')
        self.assertNotEqual(export_path('PDOS_C_SPIN'),export_path('PDOS_Pd_SPIN'))

    def test_complete_shells_sum_per_spin_and_exclude_total(self):
        names=['s','py','pz','px','dxy','dyz','dz2','dxz','dx2','tot']
        curves=[(name+spin,np.array([value,value*2.])*sign)
                for spin,sign in [(' ↑',1),(' ↓',-1)] for value,name in enumerate(names,1)]
        sums,mapping=sum_spd(curves);values=dict(sums)
        np.testing.assert_equal(values['s ↑'],[1,2])
        np.testing.assert_equal(values['p ↑'],[9,18])
        np.testing.assert_equal(values['d ↑'],[35,70])
        np.testing.assert_equal(values['d ↓'],[-35,-70])
        self.assertEqual(mapping['p ↑'],['py ↑','pz ↑','px ↑'])
        self.assertFalse(any('tot' in name for columns in mapping.values() for name in columns))

    def test_pre_summed_columns_are_not_double_counted(self):
        data=[(name,np.array([value])) for name,value in [('s',1),('p',5),('py',99),('pz',99),('px',99),('d',8),('tot',100)]]
        values=dict(sum_spd(data)[0]);self.assertEqual(values['p'][0],5)
        self.assertEqual(values['d'][0],8)

    def test_incomplete_components_cannot_be_claimed_as_complete_shells(self):
        self.assertIsNone(sum_spd([(x,np.ones(2)) for x in ('s','py','pz','d')]))
