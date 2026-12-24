"""Existing Band data can be redrawn without submitting a calculation."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from cli import workflow_menu as menu


class BandReprocessTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.folder = root/'06_band/run-001'
        (self.folder/'output/vaspkit/211-band').mkdir(parents=True)
        self.stack.enter_context(patch.object(menu, 'select_run', return_value=self.folder))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.plot = self.stack.enter_context(patch('postprocess.service.plot_result', return_value={'status':'completed'}))
        self.extract = self.stack.enter_context(patch('postprocess.extractors.band.extract', return_value={'name':'211-band-2'}))
        self.start = self.stack.enter_context(patch.object(menu.runner, 'start'))

    def test_redraw_uses_default_batch_and_new_energy_range(self):
        with patch('builtins.input', side_effect=['1', '', '-5 5']):
            self.assertEqual(menu.reprocess('Pd', 'band')['status'], 'completed')
        self.plot.assert_called_once_with('Pd', 'band', 'run-001', '211-band', options={'energy_range':[-5.,5.]})
        self.extract.assert_not_called()
        self.start.assert_not_called()

    def test_extract_once_then_draw_with_selected_range(self):
        with patch('builtins.input', side_effect=['2', '-2 2']):
            menu.reprocess('Pd', 'band')
        self.extract.assert_called_once_with('Pd', 'run-001', auto_plot=False)
        self.plot.assert_called_once_with('Pd', 'band', 'run-001', '211-band-2', options={'energy_range':[-2.,2.]})
        self.start.assert_not_called()

    def test_return_does_not_extract_or_draw(self):
        with patch('builtins.input', return_value='0'):
            self.assertEqual(menu.reprocess('Pd', 'band')['status'], 'cancelled')
        self.extract.assert_not_called()
        self.plot.assert_not_called()

    def test_invalid_range_is_rejected_before_extraction(self):
        with patch('builtins.input', side_effect=['2', '5 -5']):
            with self.assertRaises(ValueError):
                menu.reprocess('Pd', 'band')
        self.extract.assert_not_called()
        self.plot.assert_not_called()

    def test_invalid_batch_does_not_draw(self):
        with patch('builtins.input', side_effect=['1', '../other']):
            with self.assertRaises(ValueError):
                menu.reprocess('Pd', 'band')
        self.extract.assert_not_called()
        self.plot.assert_not_called()
