"""PBS queue snapshot semantics: current account, no run selection or job actions."""
import unittest
from unittest.mock import patch
from remote.queue_status import parse_jobs,observe


def table(*rows):
    """学校服务器实际返回的 qstat 表格输出（Torque 风格短表）。"""
    return '''sample01: 
                                                            Req'd  Req'd   Elap
Job ID          Username Queue    Jobname    SessID NDS TSK Memory Time  S Time
--------------- -------- -------- ---------- ------ --- --- ------ ----- - -----
'''+''.join(rows)


def row(jid='900750.sample01',state='R',owner='YOUR_ACCOUNT',sess='103862',elapsed='02:42'):
    return f'{jid}  {owner}      workq    ExampleJob {sess}   1 120    --    --  {state} {elapsed}\n'


def job(jid='42.master',state='R',owner='YOUR_ACCOUNT'):
    return f'''Job Id: {jid}
    Job_Name = Pd-band
    Job_Owner = {owner}@sample
    job_state = {state}
    queue = workq
    Variable_List = KEEP=1,PBS_O_WORKDIR=/remote/Pd/06_band/
        run-001,API_TOKEN=not-for-agent
    Resource_List.nodes = 1:ppn=24
'''


def tab_folded_job(jid='902718.sample01',state='R',owner='YOUR_ACCOUNT'):
    """学校服务器真实格式：Variable_List 超长时用 TAB 缩进折行。"""
    return f'''Job Id: {jid}
    Job_Name = vasp-test
    Job_Owner = {owner}@sample01
    job_state = {state}
    queue = workq
    Variable_List = PBS_O_HOME=/public/home/YOUR_ACCOUNT,PBS_O_LANG=en_US.UTF-8,
\tPBS_O_LOGNAME=YOUR_ACCOUNT,
\tPBS_O_WORKDIR=/public/home/YOUR_ACCOUNT/ExampleGroup/Cu-demo/01_opt/run-001,
\tPBS_O_SYSTEM=Linux,PBS_O_QUEUE=workq,PBS_O_HOST=sample01
    Resource_List.nodes = 1:ppn=120
'''


class QueueTests(unittest.TestCase):
    def test_parse_running_with_folded_workdir_without_exporting_env(self):
        data=parse_jobs(job(),'YOUR_ACCOUNT')
        self.assertEqual(data[0]['workdir'],'/remote/Pd/06_band/run-001')
        self.assertEqual(data[0]['category'],'running')
        self.assertNotIn('API_TOKEN',str(data));self.assertNotIn('not-for-agent',str(data))

    def test_tab_folded_variable_list_keeps_the_work_directory(self):
        data=parse_jobs(tab_folded_job(),'YOUR_ACCOUNT')
        self.assertEqual(data[0]['workdir'],
                         '/public/home/YOUR_ACCOUNT/ExampleGroup/Cu-demo/01_opt/run-001')
        self.assertEqual(data[0]['category'],'running')
        self.assertNotIn('PBS_O_PATH',str(data))

    def test_tab_folded_queue_is_reported_as_verified_with_workdir(self):
        with patch('remote.workflow_jobs.remote_call',
                   return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout=tab_folded_job(),stderr='')):
            r=observe()
        self.assertEqual(r['status'],'completed');self.assertTrue(r['verified'])
        self.assertEqual(r['running_count'],1)
        self.assertEqual(r['jobs'][0]['workdir'],
                         '/public/home/YOUR_ACCOUNT/ExampleGroup/Cu-demo/01_opt/run-001')

    def test_short_table_jobs_get_workdir_from_the_long_format(self):
        """服务器的 qstat 带 -u 时只给短表格,工作目录要靠逐任务长格式补齐。"""
        with patch('remote.workflow_jobs.remote_call',
                   return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout=table(row(jid='902718.sample01')),
                                     stderr='',workdirs={'902718.sample01':
                                        '/public/home/YOUR_ACCOUNT/ExampleGroup/Cu-demo/01_opt/run-001'})):
            r=observe()
        self.assertEqual(r['status'],'completed');self.assertTrue(r['verified'])
        self.assertEqual(r['running_count'],1)
        self.assertEqual(r['jobs'][0]['workdir'],
                         '/public/home/YOUR_ACCOUNT/ExampleGroup/Cu-demo/01_opt/run-001')

    def test_missing_workdir_never_becomes_a_wrong_directory(self):
        with patch('remote.workflow_jobs.remote_call',
                   return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout=table(row(jid='902718.sample01')),
                                     stderr='',workdirs={})):
            r=observe()
        self.assertEqual(r['status'],'completed')
        self.assertIsNone(r['jobs'][0]['workdir'])

    def test_empty_success_is_verified_not_unknown(self):
        with patch('remote.workflow_jobs.remote_call',return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout='',stderr='')) as remote:
            r=observe()
        self.assertEqual(r['status'],'completed');self.assertTrue(r['verified'])
        self.assertEqual(r['active_count'],0);self.assertEqual(r['running_count'],0)
        self.assertIn("['qstat','-f','-u',user]",remote.call_args.args[0])

    def test_counts_running_queued_and_held_separately(self):
        text=job('1','R')+job('2','Q')+job('3','H')+job('4','C')
        with patch('remote.workflow_jobs.remote_call',return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout=text,stderr='')):
            r=observe()
        self.assertEqual((r['running_count'],r['queued_count'],r['active_count']),(1,1,3))
        self.assertEqual(len(r['jobs']),4)

    def test_failures_never_become_empty_queue(self):
        cases=[dict(returncode=1,user='YOUR_ACCOUNT',stdout='',stderr='qstat failed'),
               dict(returncode=0,user='YOUR_ACCOUNT',stdout='unrecognized table',stderr=''),
               dict(returncode=0,user='YOUR_ACCOUNT',stdout=job(owner='other'),stderr=''),
               dict(returncode=0,user='YOUR_ACCOUNT',stdout=job(state='?'),stderr='')]
        for case in cases:
            with self.subTest(case=case),patch('remote.workflow_jobs.remote_call',return_value=case):r=observe()
            self.assertEqual(r['status'],'unknown');self.assertFalse(r['verified'])
            self.assertIsNone(r['active_count']);self.assertIsNotNone(r['error'])
        with patch('remote.workflow_jobs.remote_call',side_effect=ConnectionError('offline')):r=observe()
        self.assertIsNone(r['running_count']);self.assertEqual(r['status'],'unknown')

    def test_duplicate_job_ids_rejected(self):
        with self.assertRaises(ValueError):parse_jobs(job()+job(),'YOUR_ACCOUNT')

    def test_parse_table_output_from_server(self):
        text=table(row('900750.sample01','R'),row('900751.sample01','Q',sess='--',elapsed='--'))
        data=parse_jobs(text,'YOUR_ACCOUNT')
        self.assertEqual([j['job_id'] for j in data],['900750.sample01','900751.sample01'])
        self.assertEqual([j['category'] for j in data],['running','queued'])
        self.assertEqual(data[0]['queue'],'workq');self.assertEqual(data[0]['name'],'ExampleJob')
        self.assertEqual(data[0]['resources']['Resource_List.ncpus'],'120')
        self.assertIsNone(data[0]['workdir'])

    def test_table_output_counts_and_rejects_foreign_owner(self):
        text=table(row('1','R'),row('2','Q',sess='--',elapsed='--'))
        with patch('remote.workflow_jobs.remote_call',return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout=text,stderr='')):
            r=observe()
        self.assertEqual(r['status'],'completed');self.assertTrue(r['verified'])
        self.assertEqual((r['running_count'],r['queued_count'],r['active_count']),(1,1,2))
        with self.assertRaises(ValueError):parse_jobs(table(row(owner='other')),'YOUR_ACCOUNT')

    def test_table_header_without_rows_is_unknown_not_empty(self):
        with patch('remote.workflow_jobs.remote_call',return_value=dict(returncode=0,user='YOUR_ACCOUNT',stdout=table(),stderr='')):
            r=observe()
        self.assertEqual(r['status'],'unknown');self.assertFalse(r['verified'])
        self.assertIsNone(r['active_count'])


if __name__=='__main__':unittest.main()
