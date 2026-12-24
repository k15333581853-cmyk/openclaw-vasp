"""Transient API-login network failures retry; authentication errors do not."""
import socket,sys,unittest,urllib.error
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from server_sync import JumpSession

class ConnectionRetryTests(unittest.TestCase):
    def test_dns_failure_recovers_without_user_prompt(self):
        session=JumpSession({'auth_method':'api_token','host':'example.invalid'})
        with patch.dict('os.environ',{},clear=True),patch.object(session,'_open_api_token',side_effect=[socket.gaierror(-5,'dns'),None]) as connect,patch('server_sync.time.sleep') as sleep:
            session.open(max_retries=2,retry_delay=1)
        self.assertEqual(connect.call_count,2);sleep.assert_called_once_with(1)
    def test_exhaustion_has_actionable_error(self):
        session=JumpSession({'auth_method':'api_token','host':'example.invalid'})
        with patch.dict('os.environ',{},clear=True),patch.object(session,'_open_api_token',side_effect=urllib.error.URLError(socket.gaierror(-5,'dns'))),patch('server_sync.time.sleep'):
            with self.assertRaisesRegex(ConnectionError,'已尝试 2 次'):session.open(max_retries=2)
    def test_auth_failure_not_retried(self):
        session=JumpSession({'auth_method':'api_token','host':'example.invalid'})
        with patch.object(session,'_open_api_token',side_effect=RuntimeError('HTTP 401')) as connect:
            with self.assertRaisesRegex(RuntimeError,'401'):session.open()
        connect.assert_called_once()
