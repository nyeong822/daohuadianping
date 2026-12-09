"""Local integration server. Credentials and review records never live in the upload bundle."""
import base64
import copy
import hashlib
import json
import os
import re
import secrets
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from 诊断流程 import Workflow, REVIEW_KEYS, now, review_complete, save_json
from 批量点评解析 import parse_enterprise_csv

ROOT = Path(__file__).resolve().parent
VERSION = '2026.12.09-crm-v3'
APP = 'zhumeng-integrated'


def fingerprint(final):
    return hashlib.sha256(json.dumps(final, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def catalog_from_html(path):
    text = path.read_text(encoding='utf-8')
    line = next(line for line in text.splitlines() if line.startswith('const DB = '))
    return json.loads(line[len('const DB = '):].rstrip(';'))


class Integration:
    def __init__(self, db, directory, workflow=None):
        self.db = db
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.workflow = workflow or Workflow(self.directory / '诊断记录')
        self.catalog = {w['id']: w for w in db['works']}
        self.students = {s['id']: s for s in db['students']}
        self.registry_path = self.directory / '登记作品.json'
        self.registry = json.loads(self.registry_path.read_text(encoding='utf-8')) if self.registry_path.exists() else {}

    def context(self, work_id, student_id):
        work = self.catalog.get(work_id) or self.registry.get(work_id)
        if not work or student_id not in self.students or work['studentId'] != student_id:
            raise ValueError('作品与学员不匹配，请回到工作台重新选择。')
        return {'work_id': work_id, 'student_id': student_id,
                'title': work.get('title') or work.get('task') or '课程作品',
                'student_name': self.students[student_id]['name'],
                'has_image': bool(work.get('image')),
                'image_note': '档案中的压缩图；细节看不清时请上传对应作品原图。'}

    def register(self, payload):
        wid, sid = payload.get('work_id'), payload.get('student_id')
        if wid not in self.catalog and wid not in self.registry:
            if not isinstance(wid, str) or not re.fullmatch(r'w-[a-z0-9]+', wid) or sid not in self.students:
                raise ValueError('新作品编号或学员无效')
            title = payload.get('title')
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
                raise ValueError('新作品标题无效')
            self.registry[wid] = {'id': wid, 'studentId': sid, 'title': title.strip(), 'image': None}
            save_json(self.registry_path, self.registry)
        return self.context(wid, sid)

    def image(self, wid, sid):
        self.context(wid, sid)
        value = (self.catalog.get(wid) or self.registry[wid]).get('image')
        if not isinstance(value, str) or not value.startswith('data:image/') or ';base64,' not in value:
            raise ValueError('此作品尚无图片，请上传对应原图。')
        return base64.b64decode(value.split(',', 1)[1], validate=True)

    def diagnose(self, payload):
        context = self.context(payload.get('work_id'), payload.get('student_id'))
        if payload.get('use_archive') is True:
            encoded = base64.b64encode(self.image(context['work_id'], context['student_id'])).decode()
            source = '档案压缩图'
        else:
            if payload.get('image_confirmed') is not True:
                raise ValueError('请先确认上传图片属于当前学员的这幅作品。')
            encoded = payload.get('image')
            source = '人工上传对应作品图'
        record = self.workflow.diagnose(encoded)
        record['context'] = {**context, 'image_source': source}
        self.workflow.event(record, 'bound_to_group_work', context=record['context'])
        return self.workflow.write(record)

    def bound_record(self, payload):
        self.context(payload.get('work_id'), payload.get('student_id'))
        record = self.workflow.read(payload.get('id'))
        context = record.get('context') or {}
        if context.get('work_id') != payload.get('work_id') or context.get('student_id') != payload.get('student_id'):
            raise ValueError('此诊断不属于当前作品，不能导入或操作。')
        return record

    def approval(self, payload):
        record = self.bound_record(payload)
        if (record['status'] != 'human_approved' or not record.get('final') or
                not review_complete(record.get('selection')) or (record.get('composition') or {}).get('blocked') is not False):
            raise ValueError('这份诊断尚无有效人工确认稿，或确认稿已作废。')
        return record

    def draft(self, payload):
        record = self.approval(payload)
        final = record['final']
        dimension = record['selection']['candidate']['dimension']
        draft = {'id': 'diag-' + record['id'], 'status': '待审', 'createdAt': now(),
                 'workId': payload['work_id'], 'studentId': payload['student_id'],
                 'text': final['student_review'], 'style': '证据诊断确认稿',
                 'praiseDims': [], 'improveDims': [dimension], 'progressMode': 'none', 'evidence': '',
                 'source': 'diagnosis-confirmed', 'diagnosisRecordId': record['id'],
                 'approvalFingerprint': fingerprint(final), 'reviewer': final['reviewer']}
        self.workflow.event(record, 'import_requested', work_id=payload['work_id'], final_fingerprint=fingerprint(final))
        self.workflow.write(record)
        return draft

    def validate_publish(self, payload):
        record = self.approval(payload)
        if payload.get('text') != record['final']['student_review'] or payload.get('fingerprint') != fingerprint(record['final']):
            raise ValueError('正文或审核版本已变化，请重新确认并导入。')
        return {'ok': True, 'reviewer': record['final']['reviewer'], 'time': now()}


def inject_page(path, token, mime=True):
    text = path.read_text(encoding='utf-8').replace('__TOKEN__', token)
    scripts = re.findall(r'<script>([\s\S]*?)</script>', text)
    hashes = ' '.join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in scripts)
    csp = ("default-src 'none'; script-src " + hashes + "; style-src 'unsafe-inline'; img-src data: blob: 'self'; "
           "connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'")
    text = re.sub(r'<meta http-equiv="Content-Security-Policy" content="[^"]*">',
                  '<meta http-equiv="Content-Security-Policy" content="' + csp + '">', text)
    return text.encode()


def handler_for(integration):
    token = secrets.token_urlsafe(32)
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def send(self, code, body, mime='application/json; charset=utf-8'):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'SAMEORIGIN')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            host = f'127.0.0.1:{self.server.server_port}'
            if self.headers.get('Host') != host:
                self.send(403, {'error': '只允许本机访问'})
                return
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            value = lambda name: query.get(name, [None])[0]
            try:
                pages = {'/': '逐梦刀画_客户中心_v2.html', '/crm': '逐梦刀画_客户中心_v2.html',
                         '/student': '逐梦刀画_学员端_v2.html', '/diagnostic': '诊断选点页面.html'}
                if url.path in pages:
                    self.send(200, inject_page(ROOT / pages[url.path], token), 'text/html; charset=utf-8')
                elif url.path == '/health':
                    self.send(200, {'ok': True, 'app': APP, 'version': VERSION})
                elif url.path == '/api/context':
                    self.send(200, integration.context(value('work'), value('student')))
                elif url.path == '/api/context/image':
                    self.send(200, integration.image(value('work'), value('student')), 'image/jpeg')
                elif url.path == '/api/history':
                    context = integration.context(value('work'), value('student'))
                    rows = [r for r in integration.workflow.history()
                            if (integration.workflow.read(r['id']).get('context') or {}).get('work_id') == context['work_id']
                            and integration.workflow.read(r['id'])['context']['student_id'] == context['student_id']]
                    self.send(200, rows)
                elif url.path == '/api/approval-status':
                    result = {}
                    ids = (value('ids') or '').split(',')
                    if len(ids) > 100:
                        raise ValueError('一次最多核对100条记录')
                    for rid in filter(None, ids):
                        try:
                            record = integration.workflow.read(rid)
                            valid = record['status'] == 'human_approved' and bool(record.get('final')) and review_complete(record.get('selection'))
                            result[rid] = {'valid': valid, 'fingerprint': fingerprint(record['final']) if valid else None,
                                           'context': {k: (record.get('context') or {}).get(k) for k in ('work_id', 'student_id')}}
                        except (ValueError, OSError):
                            result[rid] = {'valid': False}
                    self.send(200, result)
                else:
                    match = re.fullmatch(r'/api/record/([^/]+)(/image)?', url.path)
                    if not match:
                        self.send(404, {'error': '页面不存在'})
                        return
                    record = integration.bound_record({'id': match[1], 'work_id': value('work'), 'student_id': value('student')})
                    self.send(200, (integration.workflow.directory(record['id']) / '作品.png').read_bytes(), 'image/png') if match[2] else self.send(200, record)
            except (ValueError, OSError):
                self.send(400, {'error': '作品或记录不存在，或不属于当前学员。'})

        def do_POST(self):
            host = f'127.0.0.1:{self.server.server_port}'
            if self.headers.get('Host') != host or self.headers.get('Origin') not in (None, 'http://' + host) or self.headers.get('X-Diagnostic-Token') != token:
                self.send(403, {'error': '请求未授权，请从本机工作台打开。'})
                return
            if not lock.acquire(False):
                self.send(409, {'error': '正在处理操作，请稍候再试。'})
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 1 <= length <= 14 * 1024 * 1024:
                    raise ValueError('请求为空或过大')
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError('请求格式错误')
                if self.path == '/api/crm/parse-csv':
                    result = parse_enterprise_csv(payload.get('file'))
                elif self.path == '/api/context':
                    result = integration.register(payload)
                elif self.path == '/api/diagnose':
                    result = integration.diagnose(payload)
                else:
                    record = integration.bound_record(payload)
                    rid = record['id']
                    if self.path == '/api/feedback':
                        result = integration.workflow.feedback(rid, payload)
                    elif self.path == '/api/compose':
                        result = integration.workflow.compose(rid)
                    elif self.path == '/api/approve':
                        if record['status'] == 'human_approved':
                            record['status'] = 'awaiting_final_review'
                            integration.workflow.write(record)
                        result = integration.workflow.approve(rid, payload)
                    elif self.path == '/api/import':
                        result = integration.draft(payload)
                    elif self.path == '/api/validate-publish':
                        result = integration.validate_publish(payload)
                    else:
                        self.send(404, {'error': '接口不存在'})
                        return
                self.send(200, result)
            except (ValueError, KeyError) as error:
                self.send(400, {'error': str(error)[:220]})
            except Exception:
                self.send(502, {'error': '操作未完成，请查看本机调用记录或启动日志。'})
            finally:
                lock.release()

        def log_message(self, *args):
            pass
    return Handler


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8776)
    parser.add_argument('--data-dir', type=Path)
    args = parser.parse_args()
    directory = args.data_dir or Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'DaohuaIntegration/20261209'
    service = Integration(catalog_from_html(ROOT / '逐梦刀画_客户中心_v2.html'), directory)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(service))
    print(f'http://127.0.0.1:{args.port}/crm', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
