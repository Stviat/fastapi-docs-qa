import tempfile
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock
from fastapi.testclient import TestClient
from backend.server import Store,create_app,HERE
from backend.library import LibraryStore,decode_upload,MAX_UPLOAD_BYTES
from backend.engine import PipelineEngine
from tests.catalog_fixture import FixtureCatalog


class UploadEngine:
    def __init__(self):self.fail=False;self.calls=[]
    def initialize(self):pass
    def update_library(self,corpus,revision):
        self.calls.append((corpus,revision))
        if self.fail:raise RuntimeError('private-error-value')


class LibraryTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory()
    def tearDown(self):self.temp.cleanup()
    def test_encodings_and_rejected_inputs(self):
        for codec in ('utf-8-sig','utf-16','gb18030'):
            self.assertEqual(decode_upload('资料.txt','中文\r\n正文'.encode(codec)),'中文\n正文')
        for name,raw in [('../escape.md',b'text'),('a\\b.py',b'text'),('a.exe',b'text'),('empty.txt',b'  '),
                         ('binary.txt',b'a\0b'),('big.md',b'x'*(MAX_UPLOAD_BYTES+1))]:
            with self.assertRaises(ValueError):decode_upload(name,raw)
        self.assertEqual(decode_upload('example.py',b'print("never executed")'),'print("never executed")')

    def test_persistent_classification_duplicate_and_soft_remove(self):
        store=Store(self.temp.name);lib=LibraryStore(store,HERE)
        item,duplicate=lib.add('example.py',b'print("data only")','user_source','Example source')
        self.assertFalse(duplicate);self.assertEqual(item['number'],'UPL-001')
        self.assertEqual(item['source_type'],'user_upload')
        again,duplicate=lib.add('renamed.txt',b'print("data only")','user_note')
        self.assertTrue(duplicate);self.assertEqual(again['number'],item['number'])
        self.assertEqual(lib.catalog()['total'],107)
        self.assertEqual(lib.document('UPL-001')['category_id'],'user_source')
        store.db.close()
        store=Store(self.temp.name);lib=LibraryStore(store,HERE)
        corpus,revision=lib.snapshot();self.assertEqual(len(corpus),1)
        self.assertEqual(next(iter(corpus.values()))['content'],'print("data only")')
        with self.assertRaises(ValueError):lib.remove('DOC-001')
        with self.assertRaises(KeyError):lib.document('../../.env')
        lib.remove('UPL-001');self.assertEqual(lib.catalog()['total'],106)
        self.assertNotEqual(lib.snapshot()[1],revision)
        self.assertEqual(lib.snapshot()[0],{})
        store.db.close()

    def test_upload_api_without_model_key_retry_and_limits(self):
        engine=UploadEngine();engine.fail=True
        catalog=FixtureCatalog();catalog.value.update(status='needs_key',models=[])
        app=create_app(engine,self.temp.name,autostart=False,catalog=catalog)
        app.state.health['status']='ready'
        headers={'X-Atlas-Request':'1','Content-Type':'application/octet-stream'}
        def wait_index(c,status):
            for _ in range(100):
                value=c.get('/api/library').json()
                if value['index']['status']==status:return value
                time.sleep(.01)
            self.fail('index status did not settle')
        with TestClient(app) as c:
            url='/api/library/upload?filename=example.md&category=user_note'
            self.assertEqual(c.post(url,content=b'# hello').status_code,403)
            self.assertEqual(c.post(url,content=b'# hello',headers={**headers,'Origin':'http://evil.example'}).status_code,403)
            self.assertEqual(c.post(url,content=b'x'*(MAX_UPLOAD_BYTES+1),headers=headers).status_code,413)
            self.assertEqual(c.post(url.replace('user_note','official_doc'),content=b'# hello',headers=headers).status_code,422)
            response=c.post(url,content=b'# hello',headers=headers)
            self.assertEqual(response.status_code,202)
            failed=wait_index(c,'error');self.assertEqual(failed['records'][-1]['index_status'],'error')
            self.assertNotIn('private-error-value',str(failed))
            self.assertEqual(c.get('/api/health').json()['status'],'index_error')
            engine.fail=False
            self.assertEqual(c.post('/api/library/reindex',headers=headers).status_code,202)
            ready=wait_index(c,'ready');self.assertEqual(ready['records'][-1]['index_status'],'ready')
            self.assertEqual(c.get('/api/health').json()['status'],'needs_key')
            self.assertEqual(c.get('/api/library/UPL-001').json()['text'],'# hello')
            self.assertTrue(c.post(url,content=b'# hello',headers=headers).json()['duplicate'])
            self.assertEqual(c.post('/api/library/UPL-001/remove',headers=headers).status_code,202)
            self.assertEqual(wait_index(c,'ready')['total'],106)
            self.assertEqual(engine.calls[-1][0],{})
        app.state.store.db.close()

    def test_failed_rebuild_keeps_last_index(self):
        engine=PipelineEngine.__new__(PipelineEngine)
        engine.ready=True;engine.index_revision='before';engine.retrieve=lambda q:['old']
        old=engine.retrieve;engine.base_corpus={};engine.config={};engine.state_dir=Path(self.temp.name)
        engine.runner=Mock();engine.runner.native_pipeline.side_effect=RuntimeError('failed')
        with self.assertRaises(RuntimeError):engine.update_library({'new':{}},'after')
        self.assertIs(engine.retrieve,old);self.assertEqual(engine.index_revision,'before')

    def test_upload_during_indexing_is_not_lost(self):
        entered,release=threading.Event(),threading.Event()
        class SlowEngine(UploadEngine):
            def update_library(self,corpus,revision):
                super().update_library(corpus,revision)
                entered.set();release.wait(2)
        engine=SlowEngine()
        app=create_app(engine,self.temp.name,autostart=False,catalog=FixtureCatalog())
        app.state.health['status']='ready'
        headers={'X-Atlas-Request':'1'}
        try:
            with TestClient(app) as c:
                c.post('/api/library/upload?filename=one.md&category=user_note',content=b'first document',headers=headers)
                self.assertTrue(entered.wait(1))
                self.assertEqual(c.get('/api/health').json()['status'],'indexing')
                c.post('/api/library/upload?filename=two.py&category=user_source',content=b'print(2)',headers=headers)
                release.set()
                for _ in range(100):
                    catalog=c.get('/api/library').json()
                    if catalog['index']['status']=='ready':break
                    time.sleep(.01)
                self.assertEqual(catalog['index']['status'],'ready')
                self.assertEqual(len(engine.calls[-1][0]),2)
                self.assertEqual(catalog['total'],108)
                self.assertTrue(all(r['index_status']=='ready' for r in catalog['records'] if r['source_type']=='user_upload'))
        finally:
            release.set();app.state.store.db.close()

if __name__=='__main__':unittest.main()
