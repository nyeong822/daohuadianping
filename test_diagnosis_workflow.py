"""Offline behavior tests: no credentials are read and no paid API is called."""
import base64
import copy
import io
import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from PIL import Image
from 诊断流程 import Workflow, DIMENSIONS, make_handler, validate_diagnosis, action_needs_detail


def fixture():
    dimensions = [{'dimension': name, 'status': 'no_issue_observed', 'observation': '模拟观察，非专业标签', 'candidates': []}
                  for name in DIMENSIONS]
    for index, action in [(0, '仅调整左侧比例'), (1, '仅调整右侧深浅')]:
        dimensions[index]['status'] = 'candidate'
        dimensions[index]['candidates'] = [{'id': 'I' + str(index + 1), 'location': '模拟位置', 'object': '模拟对象',
            'fact': '模拟问题', 'evidence': '模拟证据', 'counterevidence': '已检查模拟反证', 'impact': '模拟影响',
            'action': {'instruction': action, 'effect': '模拟效果'}}]
    return {'elements': [{'name': '模拟山', 'location': '模拟右侧'}], 'dimensions': dimensions}


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.calls = []
        self.compose_output = {'evidence_ok': True, 'student_review': '这是模拟接口生成的草稿。', 'blocked_reason': ''}
        self.finish = 'stop'
        self.diagnosis = fixture()
        def transport(payload, key, **kwargs):
            self.calls.append(copy.deepcopy(payload))
            data = self.diagnosis if len(self.calls) == 1 else self.compose_output
            body = {'choices': [{'finish_reason': self.finish, 'message': {'content': json.dumps(data)}}],
                    'usage': {'total_tokens': 42}}
            return {'status': 200, 'request_id': 'offline-request', 'body': json.dumps(body)}
        self.workflow = Workflow(Path(self.temp.name) / 'records', transport, lambda: 'offline-placeholder')
        image = Image.new('RGB', (12, 12), 'green')
        data = io.BytesIO()
        image.save(data, 'PNG')
        self.encoded = base64.b64encode(data.getvalue()).decode()

    def tearDown(self):
        self.temp.cleanup()

    def start(self):
        return self.workflow.diagnose(self.encoded)

    def accept(self, record, **overrides):
        payload = {'decision': 'accepted', 'candidate_id': 'I2', 'reviewer': '离线测试', 'reason': '',
                   'review_checks': {'fact_supported': True, 'priority_confirmed': True, 'action_executable': True}}
        payload.update(overrides)
        return self.workflow.feedback(record['id'], payload)

    def test_selected_candidate_keeps_own_action_and_is_persisted(self):
        record = self.accept(self.start())
        result = self.workflow.compose(record['id'])
        self.assertEqual(result['status'], 'awaiting_final_review')
        content = json.loads(self.calls[1]['messages'][1]['content'][0]['text'])
        self.assertEqual(content['action']['instruction'], '仅调整右侧深浅')
        self.assertNotIn('仅调整左侧比例', json.dumps(content, ensure_ascii=False))
        self.assertEqual(self.workflow.read(record['id'])['composition']['call']['usage']['total_tokens'], 42)

    def test_reject_all_survives_reload_without_paid_call(self):
        record = self.start()
        result = self.workflow.feedback(record['id'], {'decision': 'reject_all', 'reason': '候选不符', 'reviewer': '测试'})
        with self.assertRaises(ValueError):
            self.workflow.compose(record['id'])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.workflow.read(record['id'])['selection']['decision'], 'reject_all')
        self.assertEqual(result['status'], 'rejected')

    def test_edit_is_preserved_with_original_candidate(self):
        record = self.start()
        edited = copy.deepcopy(self.diagnosis['dimensions'][1]['candidates'][0])
        edited['action']['instruction'] = '老师修改后的唯一动作'
        result = self.accept(record, decision='edited', edited=edited)
        self.assertEqual(result['selection']['candidate']['action']['instruction'], '仅调整右侧深浅')
        self.assertEqual(result['selection']['confirmed']['action']['instruction'], '老师修改后的唯一动作')
        self.assertEqual(len(self.calls), 1)

    def test_foreign_candidate_and_record_traversal_are_rejected(self):
        record = self.start()
        with self.assertRaises(ValueError):
            self.accept(record, candidate_id='I99')
        with self.assertRaises(ValueError):
            self.workflow.read('../outside')
        self.assertEqual(len(self.calls), 1)

    def test_missing_evidence_ok_is_blocked_even_with_fluent_text(self):
        record = self.accept(self.start())
        self.compose_output = {'student_review': '这是流畅但缺少证据检查的文本。'}
        result = self.workflow.compose(record['id'])
        self.assertEqual(result['status'], 'composition_blocked')
        self.assertEqual(result['composition']['student_review'], '')
        with self.assertRaises(ValueError):
            self.workflow.approve(record['id'], {'reviewer': '测试', 'student_review': '不能放行'})

    def test_explicit_evidence_conflict_is_blocked(self):
        record = self.accept(self.start())
        self.compose_output = {'evidence_ok': False, 'blocked_reason': '已有过渡', 'student_review': '不得显示'}
        result = self.workflow.compose(record['id'])
        self.assertEqual(result['status'], 'composition_blocked')
        self.assertEqual(result['composition']['student_review'], '')

    def test_truncated_response_is_not_accepted(self):
        self.finish = 'length'
        result = self.start()
        self.assertEqual(result['status'], 'diagnosis_failed')
        self.assertIsNone(result['diagnosis'])
        self.assertTrue((self.workflow.directory(result['id']) / '诊断调用/调用记录.json').is_file())

    def test_final_human_text_is_saved_and_never_auto_sent(self):
        record = self.accept(self.start())
        self.workflow.compose(record['id'])
        result = self.workflow.approve(record['id'], {'reviewer': '测试记录人', 'student_review': '人工修改后的确认稿。'})
        self.assertEqual(result['status'], 'human_approved')
        self.assertFalse(result['auto_send_allowed'])
        self.assertFalse(result['professional_verified'])
        text = (self.workflow.directory(record['id']) / '人工确认点评.txt').read_text(encoding='utf-8-sig')
        self.assertEqual(text, '人工修改后的确认稿。')

    def test_changing_selection_invalidates_old_composition_and_final(self):
        record = self.accept(self.start())
        self.workflow.compose(record['id'])
        self.workflow.approve(record['id'], {'reviewer': '测试', 'student_review': '旧确认稿'})
        result = self.accept(record, candidate_id='I1')
        self.assertEqual(result['status'], 'selected')
        self.assertIsNone(result['final'])
        self.assertIsNone(result['composition'])
        self.assertEqual(len(result['events']), 6)

    def test_incomplete_dimensions_and_duplicate_candidates_fail(self):
        data = fixture()
        data['dimensions'].pop()
        with self.assertRaises(ValueError):
            validate_diagnosis(data)
        data = fixture()
        data['dimensions'][1]['candidates'][0]['id'] = 'I1'
        with self.assertRaises(ValueError):
            validate_diagnosis(data)

    def test_no_issue_diagnosis_does_not_invent_candidate(self):
        for d in self.diagnosis['dimensions']:
            d.update(status='no_issue_observed', candidates=[])
        record = self.start()
        self.assertEqual(record['status'], 'awaiting_selection')
        self.assertFalse(any(d['candidates'] for d in record['diagnosis']['dimensions']))
        with self.assertRaises(ValueError):
            self.accept(record)

    def test_http_flow_and_access_checks(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.workflow))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        root = f'http://127.0.0.1:{server.server_port}'
        try:
            page = urllib.request.urlopen(root).read().decode()
            token = re.search(r"TOKEN='([^']+)'", page).group(1)
            def post(path, data, auth=True, origin=None):
                headers = {'Content-Type': 'application/json'}
                if auth: headers['X-Diagnostic-Token'] = token
                if origin: headers['Origin'] = origin
                req = urllib.request.Request(root + path, json.dumps(data).encode(), headers)
                with urllib.request.urlopen(req) as response:
                    return json.loads(response.read())
            for auth, origin in [(False, None), (True, 'https://example.org')]:
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    post('/api/diagnose', {'image': self.encoded}, auth, origin)
                self.assertEqual(cm.exception.code, 403)
            record = post('/api/diagnose', {'image': self.encoded})
            post('/api/feedback', {'id': record['id'], 'candidate_id': 'I2', 'decision': 'accepted', 'reviewer': 'HTTP测试',
                                   'review_checks': {'fact_supported': True, 'priority_confirmed': True, 'action_executable': True}})
            result = post('/api/compose', {'id': record['id']})
            self.assertEqual(result['status'], 'awaiting_final_review')
            self.assertEqual(len(self.calls), 2)
            history = json.loads(urllib.request.urlopen(root + '/api/history').read())
            self.assertEqual(history[0]['id'], record['id'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_unchecked_or_uncertain_reviews_cannot_save_acceptance(self):
        record = self.start()
        for checks in [None, {}, {'fact_supported': True},
                       {'fact_supported': 'true', 'priority_confirmed': True, 'action_executable': True},
                       {'fact_supported': False, 'priority_confirmed': True, 'action_executable': True}]:
            with self.subTest(checks=checks), self.assertRaises(ValueError):
                self.accept(record, review_checks=checks)
        self.assertEqual(self.workflow.read(record['id'])['status'], 'awaiting_selection')
        self.assertEqual(len(self.calls), 1)

    def test_generic_real_regression_action_is_flagged_and_cannot_pass_just_by_checking(self):
        self.diagnosis['dimensions'][1]['candidates'][0]['action']['instruction'] = '调整该倒影的纹理形态'
        record = self.start()
        self.assertTrue(record['candidate_checks']['I2']['wording_warnings'])
        self.assertFalse(record['candidate_checks']['I2']['professional_verified'])
        with self.assertRaises(ValueError):
            self.accept(record)
        self.assertEqual(len(self.calls), 1)

    def test_specific_correction_can_be_saved_without_paid_recall(self):
        self.diagnosis['dimensions'][1]['candidates'][0]['action']['instruction'] = '调整该倒影的纹理形态'
        record = self.start()
        edited = copy.deepcopy(self.diagnosis['dimensions'][1]['candidates'][0])
        edited['action']['instruction'] = '将模拟区域的深色线缩短，保留原有轮廓'
        result = self.accept(record, decision='edited', edited=edited)
        self.assertEqual(result['status'], 'selected')
        self.assertTrue(result['selection']['review_checks']['fact_supported'])
        self.assertIn('调整该倒影', result['selection']['candidate']['action']['instruction'])
        self.assertIn('缩短', result['selection']['confirmed']['action']['instruction'])
        self.assertEqual(len(self.calls), 1)

    def test_old_selected_record_requires_reconfirmation_before_paid_call(self):
        record = self.accept(self.start())
        del record['selection']['review_checks']
        self.workflow.write(record)
        with self.assertRaises(ValueError):
            self.workflow.compose(record['id'])
        self.assertEqual(len(self.calls), 1)

    def test_reject_does_not_require_acceptance_checks_or_specific_action(self):
        record = self.start()
        result = self.workflow.feedback(record['id'], {'decision': 'rejected', 'candidate_id': 'I2',
                                                      'reason': '可能属于合理画法，拿不准', 'reviewer': '测试'})
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual(len(self.calls), 1)

    def test_wording_check_does_not_claim_artistic_correctness(self):
        self.assertTrue(action_needs_detail('调整该倒影的纹理形态'))
        self.assertTrue(action_needs_detail('优化整体效果'))
        self.assertFalse(action_needs_detail('降低该处明暗反差，保留现有水纹'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
