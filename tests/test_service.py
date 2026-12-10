import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from fastapi.testclient import TestClient as BaseClient
from backend.server import create_app as create_service, Store
from tests.catalog_fixture import FixtureCatalog

def create_app(*args,**kwargs):
    return create_service(*args,**kwargs,catalog=FixtureCatalog())

class TestClient(BaseClient):
    def post(self,url,**kwargs):
        if url=='/api/jobs' and 'json' in kwargs:
            kwargs['json']={'answer_model':'deepseek-flash','review_model':'deepseek-flash','provider_config_id':'fixture-config',**kwargs['json']}
        return super().post(url,**kwargs)



class FakeEngine:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail
        self.release = threading.Event()
    def initialize(self):
        pass
    def run(self, job, emit):
        self.calls += 1
        self.last_job = dict(job)
        emit(phase='generation', sources=[{'citation_id':'S1','doc_id':'doc','text':'完整原文'}], context='[S1]\n完整原文')
        emit(draft='首次回答。[S1]', phase='review_A')
        self.release.wait(2)
        if self.fail:
            raise RuntimeError('secret-must-not-leak')
        emit(status='review_partial', phase='finished', final='回答。【待确认】日期归属尚缺依据。[S1]', review={'A':{'visible_response':{'checks':[]}}})


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
    def tearDown(self):
        self.temp.cleanup()
    def wait_done(self, client, key):
        for _ in range(100):
            result=client.get('/api/jobs/'+key).json()
            if result['status'] not in ('queued','running'):return result
            time.sleep(.02)
        self.fail('job did not finish')
    def test_roundtrip_dedup_export_and_restart(self):
        engine=FakeEngine();app=create_app(engine,self.temp.name,autostart=False)
        app.state.health['status']='ready'
        key=str(uuid.uuid4());body={'question':'任意自然语言问题','request_id':key}
        with TestClient(app) as c:
            self.assertEqual(c.post('/api/jobs',json=body).status_code,403)
            headers={'X-Atlas-Request':'1'}
            self.assertEqual(c.post('/api/jobs',json=body,headers={**headers,'Sec-Fetch-Site':'cross-site'}).status_code,403)
            self.assertEqual(c.post('/api/jobs',json=body,headers=headers).status_code,202)
            self.assertEqual(c.post('/api/jobs',json=body,headers=headers).status_code,202)
            self.assertEqual(c.post('/api/jobs',json={**body,'question':'另一个问题'},headers=headers).status_code,409)
            engine.release.set();job=self.wait_done(c,key)
            self.assertEqual(engine.calls,1)
            self.assertEqual(job['status'],'review_partial')
            self.assertEqual(job['context'],'[S1]\n完整原文')
            text=c.get('/api/jobs/'+key+'/export').text
            for phrase in ['完整原文','首次回答。[S1]','待确认','## merge']:self.assertIn(phrase,text)
            self.assertEqual(c.get('/api/jobs/missing').status_code,404)
        app.state.store.db.close()
        restored=Store(self.temp.name)
        self.assertEqual(restored.get(key)['final'],job['final']);restored.db.close()
    def test_error_preserves_draft_without_exception_text(self):
        engine=FakeEngine(fail=True);engine.release.set()
        app=create_app(engine,self.temp.name,autostart=False);app.state.health['status']='ready'
        key=str(uuid.uuid4())
        with TestClient(app) as c:
            c.post('/api/jobs',json={'question':'测试','request_id':key},headers={'X-Atlas-Request':'1'})
            job=self.wait_done(c,key)
            self.assertEqual(job['status'],'execution_error');self.assertIn('首次回答',job['draft'])
            self.assertNotIn('secret-must-not-leak',json.dumps(job))
        app.state.store.db.close()
    def test_restart_marks_unfinished_without_replaying(self):
        store=Store(self.temp.name)
        store.put({'id':'old','status':'running','draft':'保留初答'})
        store.db.close();store=Store(self.temp.name)
        self.assertEqual(store.get('old')['status'],'interrupted')
        self.assertEqual(store.get('old')['draft'],'保留初答');store.db.close()
    def test_invalid_input_and_not_ready(self):
        app=create_app(FakeEngine(),self.temp.name,autostart=False)
        with TestClient(app) as c:
            for value in ['', '   ', 'x'*3001]:
                self.assertEqual(c.post('/api/jobs',json={'question':value,'request_id':str(uuid.uuid4())},headers={'X-Atlas-Request':'1'}).status_code,422)
            self.assertEqual(c.post('/api/jobs',json={'question':'测试','request_id':str(uuid.uuid4())},headers={'X-Atlas-Request':'1'}).status_code,503)
        app.state.store.db.close()

    def test_model_choice_is_frozen_and_validated(self):
        engine=FakeEngine();engine.release.set()
        app=create_app(engine,self.temp.name,autostart=False);app.state.health['status']='ready'
        key=str(uuid.uuid4());headers={'X-Atlas-Request':'1'}
        body={'question':'测试模型','request_id':key,'answer_model':'deepseek-v4-pro','review_model':'deepseek-flash'}
        with TestClient(app) as c:
            self.assertEqual(c.post('/api/jobs',json={**body,'answer_model':'invented-model'},headers=headers).status_code,422)
            self.assertEqual(c.post('/api/jobs',json=body,headers={**headers,'Origin':'http://evil.example'}).status_code,403)
            self.assertEqual(c.get('/api/health',headers={'Host':'evil.example'}).status_code,400)
            self.assertEqual(c.post('/api/jobs',json=body,headers=headers).status_code,202)
            job=self.wait_done(c,key)
            self.assertEqual(engine.last_job['answer_model'],'deepseek-v4-pro')
            self.assertEqual(job['review_model'],'deepseek-flash')
            self.assertEqual(job['review_mode'],'full')
            self.assertEqual(c.post('/api/jobs',json={**body,'review_mode':'bounded'},headers=headers).status_code,409)
            self.assertEqual(c.post('/api/jobs',json={**body,'review_mode':'invented'},headers=headers).status_code,422)
            self.assertEqual(c.post('/api/jobs',json={**body,'answer_model':'deepseek-flash'},headers=headers).status_code,409)
        app.state.store.db.close()

    def test_missing_key_is_not_network_failure(self):
        engine=FakeEngine()
        app=create_app(engine,self.temp.name,autostart=False);app.state.health['status']='ready'
        with TestClient(app) as c:
            app.state.catalog.value.update(status='needs_key',models=[],message='missing key')
            self.assertEqual(c.get('/api/health').json()['status'],'needs_key')
            self.assertEqual(c.post('/api/jobs',json={'question':'问题','request_id':str(uuid.uuid4())},headers={'X-Atlas-Request':'1'}).status_code,503)
            app.state.catalog.value=FixtureCatalog().snapshot()
            self.assertEqual(c.get('/api/health').json()['status'],'ready')
            self.assertEqual(engine.calls,0)
        app.state.store.db.close()

if __name__=='__main__':unittest.main()
