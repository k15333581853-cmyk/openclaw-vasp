"""Compact query views preserve safety evidence and paginate without mutation."""
from copy import deepcopy
import json
import unittest
from core.query_response import present


class QueryResponseTests(unittest.TestCase):
    def fixture(self):
        return dict(project='P',stage='opt',run='run-001',component=None,
            paths={'local':'/tmp/P/01_opt/run-001','remote':'/remote/P/01_opt/run-001'},
            refresh_status='failed',calculation=dict(status='unknown',verified=False,freshness='unavailable',normal_end=None,converged=None,checked_at='time'),
            workflow=dict(status='failed',error='failure'),upstream=[dict(stage='source',path='/tmp/a.cif')],
            remote_snapshot=dict(progress={'completed_ionic_steps':19},fatal=False,raw_outcar='X'*50000),
            warnings=[dict(code='identity_mismatch',message='invalid identity',path='/tmp/record')],
            results=[dict(kind='image',path=f'/tmp/plot-{n}.png',relative_path=f'output/plot-{n}.png',nonempty=True,size_bytes=10) for n in range(55)],
            exports=[str(n) for n in range(45)],available_actions=[dict(action='replot',ready_by_files=True,requires_validation=True,blocked_reason='identity invalid')])

    def test_summary_preserves_identity_convergence_and_warnings_not_raw_payload(self):
        data=self.fixture();before=deepcopy(data);result=present('run',data)
        for key in ('project','stage','run','component','paths','refresh_status','calculation','warnings','upstream'):
            self.assertEqual(result[key],data[key])
        self.assertNotIn('results',result)
        self.assertNotIn('raw_outcar',result['remote_snapshot'])
        self.assertEqual(result['remote_snapshot']['progress']['completed_ionic_steps'],19)
        self.assertEqual(result['available_actions'][0]['blocked_reason'],'identity invalid')
        self.assertEqual(data,before)
        self.assertLess(len(json.dumps(result)),len(json.dumps(data))/10)

    def test_lists_are_bounded_with_recoverable_pagination(self):
        data=self.fixture();paths=[]
        for offset in (0,20,40):
            result=present('results',data,offset=offset)
            self.assertLessEqual(len(result['results']),20)
            self.assertEqual(result['pagination']['results']['total'],55)
            paths.extend(p['path'] for p in result['results'])
        self.assertEqual(paths,[p['path'] for p in data['results']])
        self.assertIsNone(result['pagination']['results']['next_offset'])
        self.assertFalse(result['pagination']['results']['has_more'])

    def test_detail_restores_full_fields_but_remains_paged(self):
        data=self.fixture();result=present('run',data,detail=True,limit=5)
        self.assertEqual(result['remote_snapshot'],data['remote_snapshot'])
        self.assertEqual(result['results'],data['results'][:5])
        self.assertEqual(result['view'],'detail')
        self.assertTrue(result['pagination']['results']['has_more'])

    def test_queue_totals_are_not_page_totals_and_unknown_stays_unknown(self):
        data=dict(status='unknown',verified=False,freshness='unavailable',running_count=None,queued_count=None,active_count=None,
                  jobs=[],error={'code':'queue_unavailable','message':'offline'},warnings=['cannot infer empty'])
        result=present('queue',data)
        self.assertEqual(result['status'],'unknown');self.assertIsNone(result['active_count'])
        self.assertEqual(result['error'],data['error'])
        data.update(status='completed',verified=True,active_count=30,running_count=30,jobs=[dict(job_id=str(n),state='R',resources={'large':'x'*1000}) for n in range(30)])
        result=present('queue',data,limit=2)
        self.assertEqual(result['active_count'],30)
        self.assertEqual(len(result['jobs']),2)
        self.assertNotIn('resources',result['jobs'][0])

    def test_invalid_limits_fail(self):
        for values in (dict(limit=0),dict(limit=101),dict(limit=True),dict(offset=-1),dict(detail='yes')):
            with self.assertRaises(ValueError):present('run',self.fixture(),**values)

    def test_run_list_omits_large_embedded_inventories(self):
        data={'runs':[self.fixture() for _ in range(30)]}
        result=present('runs',data)
        self.assertEqual(len(result['runs']),20)
        self.assertEqual(result['pagination']['runs']['next_offset'],20)
        self.assertNotIn('results',result['runs'][0])
        item=self.fixture();item.pop('results')
        self.assertNotIn('result_summary',present('runs',{'runs':[item]})['runs'][0])


if __name__=='__main__':unittest.main()
