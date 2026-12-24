"""Isolated ledger tests; no network or real project data."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
from remote import feishu_ledger as ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.config=Path(self.tmp.name)/'feishu.json'
        self.config.write_text(json.dumps({'recipient':'ou_test','ledger':{'status':'ready','app_token':'app_test','table_id':'tbl_test','url':'https://example.invalid','owner_access':True}}))
        self.enterContext(patch.object(ledger,'CONFIG',self.config))
        self.client=Mock();self.enterContext(patch.object(ledger,'Client',return_value=self.client))

    def test_updates_existing_row_instead_of_creating(self):
        self.client.request.side_effect=[{'data':{'items':[{'record_id':'rec_old'}]}},{'data':{'record':{'record_id':'rec_old'}}}]
        ledger.upsert({'任务标识':'key123','状态':'completed'})
        self.assertEqual(self.client.request.call_args.args[0],'PUT')
        self.assertTrue(self.client.request.call_args.args[1].endswith('/rec_old'))

    def test_create_uses_stable_valid_uuid4(self):
        from uuid import UUID
        def response(method,path,body=None):
            return {'data':{'items':[]}} if path.endswith('/search') else {'data':{'record':{'record_id':'new'}}}
        self.client.request.side_effect=response
        ledger.upsert({'任务标识':'key123'});first=self.client.request.call_args.args[1]
        ledger.upsert({'任务标识':'key123'});second=self.client.request.call_args.args[1]
        self.assertEqual(first,second);self.assertEqual(UUID(first.split('client_token=')[1]).version,4)

    def test_duplicate_keys_rejected(self):
        self.client.request.return_value={'data':{'items':[{'record_id':'a'},{'record_id':'b'}]}}
        with self.assertRaisesRegex(ValueError,'重复'):ledger.upsert({'任务标识':'key123'})
        self.assertEqual(self.client.request.call_count,1)

    def test_setup_never_recreates_when_app_identity_unknown(self):
        self.config.write_text('{"ledger":{"status":"creating"}}')
        with self.assertRaisesRegex(ValueError,'禁止自动重复创建'):ledger.setup()
        self.client.request.assert_not_called()

    def test_run_identity_key_distinguishes_project_stage_component(self):
        a={'project_id':'P','stage':'dos','run_id':'run-001'}
        self.assertEqual(ledger.row_key(a),ledger.row_key(dict(a)))
        self.assertNotEqual(ledger.row_key(a),ledger.row_key({**a,'project_id':'Q'}))
        self.assertNotEqual(ledger.row_key(a),ledger.row_key({**a,'stage':'static'}))
        self.assertNotEqual(ledger.row_key(a),ledger.row_key({**a,'component':'combined'}))


if __name__=='__main__':unittest.main()
