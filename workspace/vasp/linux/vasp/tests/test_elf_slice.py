"""Choose the actual atomic plane; never default to the vacuum midplane."""
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from postprocess.plotters.elf import choose_slice


class ElfSliceTests(unittest.TestCase):
    def test_atomic_plane_offset_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'ELFCAR'
            p.write_text('C Au\n1\n4 0 0\n0 4 0\n0 0 15\nC Au\n1 1\nDirect\n.2 .2 .53336\n.6 .6 .53336\n\n2 2 2\n.1 .2 .3 .4 .5\n.6 .7 .8\n')
            selected=choose_slice(p)
            self.assertEqual(selected['hkl'],[0,0,1])
            self.assertAlmostEqual(selected['fractional_c'],.53336)
            self.assertAlmostEqual(selected['distance_angstrom'],8.0004)
            self.assertEqual(selected['elf_range'],[0,1])

    def test_nonplanar_structure_is_not_silently_sliced_at_half_cell(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'ELFCAR'
            p.write_text('C Au\n1\n4 0 0\n0 4 0\n0 0 15\nC Au\n1 1\nDirect\n.2 .2 .53\n.6 .6 .65\n')
            with self.assertRaises(ValueError):choose_slice(p)
