import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from postprocess.extractors.cohp import result_check_script


class CohpResultScriptTests(unittest.TestCase):
    def test_generated_script_runs_and_can_be_retried_after_log_move(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('COHPCAR.lobster','ICOHPLIST.lobster'):(root/name).write_text('generated data')
            (root/'lobsterout').write_text('finished in 0 h 30 min')
            script=compile(result_check_script(str(root)),'cohp-result-script','exec')
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()) as output:exec(script,{})
                self.assertIn('__COHP_RESULTS__true',output.getvalue())
            self.assertTrue((root/'.run/logs/lobster/lobsterout').is_file())

    def test_missing_generated_data_stops_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'lobsterout').write_text('finished')
            with self.assertRaisesRegex(RuntimeError,'缺少生成文件'):
                exec(result_check_script(tmp),{})
