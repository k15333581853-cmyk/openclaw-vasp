"""Chinese/English punctuation must produce identical validated atom pairs."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.cohp import validate_pairs

class CohpPairInputTests(unittest.TestCase):
    def test_chinese_and_english_input(self):
        for text in ['73-51,73-41','73-51，73-41','73－51；73－41','７３：５１、７３：４１','73—51，73–41','73 − 51 ; 73 : 41','73-51\n73-41']:
            with self.subTest(text=text):self.assertEqual(validate_pairs(text,73),[[73,51],[73,41]])
    def test_reject_invalid_or_out_of_range(self):
        for text in ['73-74，73-41','73-73','73，51','73-51-41','']:
            with self.subTest(text=text),self.assertRaises(ValueError):validate_pairs(text,73)
    def test_duplicates_still_removed(self):
        self.assertEqual(validate_pairs('73－51，51—73；73-41',73),[[73,51],[73,41]])
