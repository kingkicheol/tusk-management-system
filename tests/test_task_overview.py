import io
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from app import create_app
from task_overview import TaskOverview, timestamp


def task(ident, status, **values):
    return dict(taskId=ident, status=status, oriText='a1', destText='b1', legoName='DEF_Box',
                agvExc='R1', priority=10, createTime=1000, startTime=2000,
                endTime=3000 if status == 'COMPLETED' else None) | values


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(host='server-a', port=7777, scheme='http')
        self.data = {'COMPLETED': [task('C1', 'COMPLETED')], 'EXECUTING': [], 'CREATED': []}
        self.rpc = Mock(side_effect=self.query)
        self.feed = TaskOverview(lambda: self.cfg, self.rpc)

    def query(self, path, body, cfg):
        self.assertEqual(path, '/rpc/task/info')
        self.assertNotIn('createTime', body, 'The real server rejects the documented sorting option')
        start = (body['pageNum'] - 1) * body['pageSize']
        rows = self.data[body['status']] if 'status' in body else sum(self.data.values(), [])
        return rows[start:start + body['pageSize']]

    def test_latest_completion_all_running_and_one_queue_candidate(self):
        self.data['COMPLETED'] += [task('C2', 'COMPLETED', createTime=5000, endTime=5500),
                                   task('C3', 'COMPLETED', createTime=500, endTime=8000)]
        self.data['EXECUTING'] = [task('R2', 'EXECUTING', startTime=4000), task('R1', 'EXECUTING', startTime=2000)]
        self.data['CREATED'] = [task('Q-low', 'CREATED', priority=1, createTime=1),
                                task('Q-later', 'CREATED', priority=20, createTime=500),
                                task('Q-first', 'CREATED', priority=20, createTime=200)]
        packet = self.feed.read()
        self.assertEqual(packet['completed']['taskId'], 'C3', 'Choose endTime, not creation order')
        self.assertEqual([row['taskId'] for row in packet['running']], ['R1', 'R2'])
        self.assertEqual(packet['next']['taskId'], 'Q-first')
        self.assertEqual([row['taskId'] for row in packet['queued']], ['Q-first','Q-later','Q-low'])
        self.assertEqual(packet['errors'], {})

    def test_shared_cache_and_task_transition(self):
        self.data['EXECUTING'] = [task('ACTIVE', 'EXECUTING')]
        self.feed.read()
        count = self.rpc.call_count
        self.feed.read()
        self.assertEqual(self.rpc.call_count, count)
        self.data['EXECUTING'] = []
        self.data['COMPLETED'] += [task('ACTIVE', 'COMPLETED', endTime=9000)]
        self.feed.next_read = 0
        packet = self.feed.read()
        self.assertEqual(packet['running'], [])
        self.assertEqual(packet['completed']['taskId'], 'ACTIVE')

    def test_pagination_checks_all_candidates(self):
        self.feed.PAGE_SIZE = 2
        self.data['CREATED'] = [task('Q1', 'CREATED', priority=1), task('Q2', 'CREATED', priority=2),
                                task('Q3', 'CREATED', priority=30)]
        self.assertEqual(self.feed.read()['next']['taskId'], 'Q3')
        self.assertTrue(any(call.args[1].get('pageNum') == 2 for call in self.rpc.call_args_list))

    def test_queue_failure_retains_previous_cards_and_marks_them_stale(self):
        self.data['CREATED']=[task('Q1','CREATED')]
        self.feed.read();self.feed.next_read=0
        def fail_queue(path,body,cfg):
            if body.get('status')=='CREATED':raise TimeoutError('queue offline')
            return self.query(path,body,cfg)
        self.rpc.side_effect=fail_queue
        packet=self.feed.read()
        self.assertEqual([row['taskId'] for row in packet['queued']],['Q1'])
        self.assertIn('next',packet['errors'])

    def test_old_history_expands_window_without_scanning_forever(self):
        self.rpc.side_effect = lambda path, body, cfg: [] if body.get('endTime4Begin') else self.query(path, body, cfg)
        self.assertEqual(self.feed.read()['completed']['taskId'], 'C1')
        self.assertEqual(sum(call.args[1]['status'] == 'COMPLETED' for call in self.rpc.call_args_list), 4)
        self.assertIsNotNone(self.rpc.call_args_list[0].args[1].get('endTime4Begin'))

    def test_empty_server_reports_empty_then_uses_one_completed_window(self):
        self.data = {'COMPLETED': [], 'EXECUTING': [], 'CREATED': []}
        one = self.feed.read()
        self.assertEqual((one['completed'], one['running'], one['next']), (None, [], None))
        self.assertEqual(one['errors'], {})
        self.rpc.reset_mock()
        self.feed.next_read = 0
        self.feed.read()
        self.assertEqual(self.rpc.call_count, 3)

    def test_partial_failure_keeps_previous_completion_and_updates_other_sections(self):
        self.feed.read()
        self.feed.next_read = 0
        self.data['EXECUTING'] = [task('RUNNING', 'EXECUTING')]
        def fail_completed(path, body, cfg):
            if body['status'] == 'COMPLETED':
                raise TimeoutError('server delayed')
            return self.query(path, body, cfg)
        self.rpc.side_effect = fail_completed
        packet = self.feed.read()
        self.assertEqual(packet['completed']['taskId'], 'C1')
        self.assertEqual(packet['running'][0]['taskId'], 'RUNNING')
        self.assertEqual(packet['errors'], {'completed': 'server delayed'})

    def test_switching_server_clears_previous_server_data(self):
        self.feed.read()
        self.cfg['host'] = 'server-b'
        self.rpc.side_effect = TimeoutError('not connected')
        packet = self.feed.read()
        self.assertIsNone(packet['completed'])
        self.assertEqual(packet['running'], [])
        self.assertEqual(packet['queued'], [])
        self.assertEqual(set(packet['errors']), {'completed', 'running', 'next'})
        self.assertEqual(packet['updatedAt'], dict(completed=0, running=0, next=0))

    def test_malformed_completed_time_is_not_claimed_to_be_latest(self):
        self.data['COMPLETED'] = [task('BAD', 'COMPLETED', endTime=None)]
        packet = self.feed.read()
        self.assertIsNone(packet['completed'])
        self.assertIn('완료 시간', packet['errors']['completed'])

    def test_page_limit_reports_error_instead_of_guessing(self):
        self.feed.PAGE_SIZE = self.feed.MAX_PAGES = 1
        packet = self.feed.read()
        self.assertIsNone(packet['completed'])
        self.assertIn('조회 상한', packet['errors']['completed'])

    def test_duplicate_rows_are_deduplicated_and_unknown_priority_is_not_first(self):
        self.data['EXECUTING'] = [task('R1', 'EXECUTING')] * 2
        self.data['CREATED'] = [task('UNKNOWN', 'CREATED', priority=None), task('KNOWN', 'CREATED', priority=0)]
        packet = self.feed.read()
        self.assertEqual(len(packet['running']), 1)
        self.assertEqual(packet['next']['taskId'], 'KNOWN')

    def test_http_endpoint_is_read_only_and_shared_between_clients(self):
        owner = self
        class Opener:
            def open(self, req, timeout):
                assert req.full_url.endswith('/rpc/task/info')
                body = json.loads(req.data)
                data = owner.query('/rpc/task/info', body, owner.cfg)
                owner.rpc(req.full_url, body, owner.cfg)
                return io.BytesIO(json.dumps({'code': 200, 'data': data}).encode())
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(directory)
            client = app.test_client()
            client.post('/api/settings', json={'host': 'example.local'})
            # Count upstream calls without introducing the fixture's query handler twice.
            self.rpc.side_effect = None
            with patch('urllib.request.build_opener', return_value=Opener()):
                one = client.get('/api/task-overview')
                self.assertEqual(one.status_code, 200)
                self.assertEqual(one.json['completed']['taskId'], 'C1')
                count = self.rpc.call_count
                self.assertEqual(app.test_client().get('/api/task-overview').json, one.json)
                self.assertEqual(self.rpc.call_count, count)

    def test_timestamp_formats(self):
        self.assertEqual(timestamp(1000), 1000)
        self.assertEqual(timestamp('1000'), 1000)
        self.assertEqual(timestamp('1970-01-01T00:00:01Z'), 1000)
        for value in [True, None, 'invalid', float('nan')]:
            self.assertIsNone(timestamp(value))

    def test_task_list_pagination_cache_and_validation(self):
        self.data['COMPLETED'] = [task(str(i), 'COMPLETED') for i in range(23)]
        first = self.feed.list_page('COMPLETED', 1)
        self.assertEqual(len(first['tasks']), 20)
        self.assertTrue(first['hasMore'])
        self.assertEqual(self.feed.list_page('COMPLETED', 1), first)
        self.assertEqual(self.rpc.call_count, 1)
        second = self.feed.list_page('COMPLETED', 2)
        self.assertEqual([item['taskId'] for item in second['tasks']], ['20', '21', '22'])
        self.assertFalse(second['hasMore'])
        self.cfg['host'] = 'server-b'
        self.feed.list_page('COMPLETED', 1)
        self.assertEqual(self.rpc.call_count, 3)
        for status, page in [('BAD', 1), ('EXECUTING', 0), ('CREATED', 10001)]:
            with self.assertRaises(ValueError):
                self.feed.list_page(status, page)

    def test_task_list_http_validation_and_query(self):
        with tempfile.TemporaryDirectory() as directory:
            client = create_app(directory).test_client()
            for query in ['page=0', 'page=bad']:
                self.assertEqual(client.get('/api/task-list?' + query).status_code, 400)
            with patch.object(TaskOverview, 'list_page', return_value={'tasks': [], 'page': 2, 'hasMore': False}) as read:
                self.assertEqual(client.get('/api/task-list?status=COMPLETED&page=2').status_code, 200)
                read.assert_called_once_with(None, 2)

    def test_unfiltered_task_list_keeps_mixed_statuses(self):
        self.data['EXECUTING'] = [task('R1', 'EXECUTING')]
        self.data['CREATED'] = [task('Q1', 'CREATED')]
        self.data['COMPLETED'].append(task('C2', 'CANCELED'))
        rows = self.feed.list_page(None, 1)['tasks']
        self.assertEqual({r['status'] for r in rows}, {'COMPLETED', 'EXECUTING', 'CREATED', 'CANCELED'})
        self.assertNotIn('status', self.rpc.call_args.args[1])
