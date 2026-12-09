import base64
import copy
import importlib.util
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from PIL import Image
from 接入后端 import Integration, handler_for, catalog_from_html
from 诊断流程 import Workflow,DIMENSIONS

def image():
    b=io.BytesIO();Image.new('RGB',(32,24),'green').save(b,'PNG')
    return base64.b64encode(b.getvalue()).decode()

def diagnosis():
    dims=[{'dimension':d,'status':'no_issue_observed','observation':'离线模拟观察，不是真实专业判断','candidates':[]} for d in DIMENSIONS]
    dims[0].update(status='candidate',candidates=[{'id':'I1','location':'左侧','object':'模拟树','fact':'离线模拟问题',
        'evidence':'模拟证据','counterevidence':'模拟反证','impact':'模拟影响',
        'action':{'instruction':'只将左侧一小段轮廓向右收窄，保留其余树形','effect':'模拟效果'}}])
    return {'elements':[{'name':'模拟树','location':'左侧'}],'dimensions':dims}

def transport(payload,key,**kwargs):
    data=diagnosis() if 'elements' in payload['messages'][0]['content'] else {'evidence_ok':True,'student_review':'离线模拟点评：请只将左侧一小段轮廓向右收窄，保留其余树形。','blocked_reason':''}
    return {'status':200,'request_id':'offline-simulated','body':json.dumps({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(data,ensure_ascii=False)}}],'usage':{'total_tokens':1}})}

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.calls=[]
        def mocked(*args,**kwargs):self.calls.append(args[0]);return transport(*args,**kwargs)
        self.wf=Workflow(Path(self.temp.name)/'records',mocked,lambda:'offline-only')
        self.db={'students':[{'id':'s1','name':'模拟学员一'},{'id':'s2','name':'模拟学员二'}],
          'works':[{'id':'w1','studentId':'s1','title':'模拟作品一','image':'data:image/png;base64,'+image()},
                   {'id':'w2','studentId':'s2','title':'模拟作品二','image':None}]}
        self.service=Integration(self.db,Path(self.temp.name)/'data',self.wf)
        self.binding={'work_id':'w1','student_id':'s1'}

    def tearDown(self):self.temp.cleanup()

    def start(self):return self.service.diagnose({**self.binding,'use_archive':True})

    def approve(self):
        r=self.start()
        self.wf.feedback(r['id'],{'candidate_id':'I1','decision':'accepted','reviewer':'离线模拟审核人','reason':'',
          'review_checks':{'fact_supported':True,'priority_confirmed':True,'action_executable':True}})
        self.wf.compose(r['id'])
        return self.wf.approve(r['id'],{'reviewer':'离线模拟审核人','student_review':'离线确认稿'})

    def test_eight_dimensions_and_source_binding(self):
        r=self.start();self.assertEqual(len(r['diagnosis']['dimensions']),8)
        self.assertEqual(r['context']['work_id'],'w1')
        sent=json.dumps(self.calls[0],ensure_ascii=False)
        self.assertNotIn('模拟学员一',sent)
        self.assertNotIn('student_id',sent)

    def test_wrong_student_rejected_before_model_call(self):
        with self.assertRaises(ValueError):self.service.diagnose({'work_id':'w1','student_id':'s2','use_archive':True})
        self.assertEqual(len(self.calls),0)

    def test_uploaded_image_requires_explicit_ownership_confirmation(self):
        with self.assertRaises(ValueError):self.service.diagnose({**self.binding,'image':image()})
        r=self.service.diagnose({**self.binding,'image':image(),'image_confirmed':True})
        self.assertEqual(r['context']['image_source'],'人工上传对应作品图')

    def test_unapproved_record_cannot_import(self):
        r=self.start()
        with self.assertRaises(ValueError):self.service.draft({**self.binding,'id':r['id']})

    def test_approved_import_is_pending_and_idempotent(self):
        r=self.approve();p={**self.binding,'id':r['id']}
        a=self.service.draft(p);b=self.service.draft(p)
        self.assertEqual(a['id'],b['id']);self.assertEqual(a['status'],'待审')
        self.assertEqual(a['praiseDims'],[]);self.assertEqual(a['improveDims'],['形态'])
        self.assertFalse(self.wf.read(r['id'])['auto_send_allowed'])

    def test_cross_work_import_rejected(self):
        r=self.approve()
        with self.assertRaises(ValueError):self.service.draft({'work_id':'w2','student_id':'s2','id':r['id']})

    def test_changed_text_or_stale_fingerprint_cannot_publish(self):
        r=self.approve();d=self.service.draft({**self.binding,'id':r['id']})
        p={**self.binding,'id':r['id'],'text':d['text'],'fingerprint':d['approvalFingerprint']}
        self.assertTrue(self.service.validate_publish(p)['ok'])
        with self.assertRaises(ValueError):self.service.validate_publish({**p,'text':'未经审核的改稿'})
        with self.assertRaises(ValueError):self.service.validate_publish({**p,'fingerprint':'old'})

    def test_rejected_selection_invalidates_previous_publication(self):
        r=self.approve();d=self.service.draft({**self.binding,'id':r['id']})
        self.wf.feedback(r['id'],{'decision':'reject_all','reason':'离线模拟撤销','reviewer':'离线模拟审核人'})
        with self.assertRaises(ValueError):self.service.validate_publish({**self.binding,'id':r['id'],'text':d['text'],'fingerprint':d['approvalFingerprint']})

    def test_new_work_registration_persists_and_cannot_change_owner(self):
        self.service.register({'work_id':'w-abc123','student_id':'s1','title':'离线新作品'})
        other=Integration(self.db,self.service.directory,self.wf)
        self.assertEqual(other.context('w-abc123','s1')['title'],'离线新作品')
        with self.assertRaises(ValueError):other.register({'work_id':'w-abc123','student_id':'s2','title':'换人'})

    def test_http_csrf_origin_context_and_pages(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(self.service))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        base='http://127.0.0.1:'+str(server.server_port)
        try:
            with urllib.request.urlopen(base+'/health') as r:self.assertTrue(json.load(r)['ok'])
            req=urllib.request.Request(base+'/api/diagnose',data=json.dumps({**self.binding,'use_archive':True}).encode(),headers={'Content-Type':'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
            self.assertEqual(e.exception.code,403)
            self.assertEqual(len(self.calls),0)
            with self.assertRaises(urllib.error.HTTPError):urllib.request.urlopen(base+'/api/context?work=w1&student=s2')
        finally:server.shutdown();server.server_close()

if __name__=='__main__':unittest.main(verbosity=2)
