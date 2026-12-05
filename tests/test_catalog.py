import json
import threading
import unittest
from unittest.mock import patch
from backend.catalog import ModelCatalog,parse_models
from backend.provider import review_payload,call_review
from backend.settings import validate_base_url
from tests.catalog_fixture import FixtureCatalog


class Response:
    status_code=200
    def json(self):return {'data':[{'id':'new-model','name':'Name From API','effort':{'supported_levels':['tiny','standard','intense','auto'],'default_level':'auto'}}]}


class CatalogTests(unittest.TestCase):
    def test_metadata_unknowns_and_no_static_levels(self):
        models=parse_models({'data':[{'id':'minimal'},{'id':'minimal'},{'id':'rich','name':'Full API Name','version':'123','effort':{'supported_levels':['auto','tiny','auto'],'default_level':'auto'}},{'id':'image','output_modalities':['image']}]})
        self.assertEqual(len(models),2)
        self.assertEqual(models[0]['name'],'minimal')
        self.assertFalse(models[0]['effort_known'])
        self.assertEqual(models[0]['effort_levels'],[])
        self.assertEqual(models[1]['effort_levels'],['auto','tiny'])
        self.assertEqual(models[1]['version'],'123')

    def test_fetch_cache_and_config_rotation(self):
        config=['https://one.invalid/v1','secret-one']
        requests=[];done=threading.Event()
        def get(url,**kwargs):
            requests.append((url,kwargs));done.set();return Response()
        catalog=ModelCatalog(config=lambda:tuple(config),request=get)
        catalog.schedule();self.assertTrue(done.wait(1))
        # Lock guarantees fetch has installed its response before assertions.
        for _ in range(1000):
            if catalog.snapshot()['status']=='ready':break
            done.wait(.001)
        state=catalog.snapshot();self.assertEqual(state['status'],'ready')
        self.assertEqual(state['models'][0]['name'],'Name From API')
        catalog.schedule();self.assertEqual(len(requests),1)
        self.assertFalse(requests[0][1]['allow_redirects'])
        self.assertNotIn('secret-one',json.dumps(state))
        config[:]=['https://two.invalid','secret-two']
        new=catalog.snapshot()
        self.assertEqual(new['models'],[])
        self.assertNotEqual(state['config_id'],new['config_id'])
        with self.assertRaises(ValueError):catalog.credentials(state['config_id'])

    def test_failed_or_missing_credentials_never_fabricate_models(self):
        response=Response();response.status_code=400
        catalog=ModelCatalog(config=lambda:('https://api.invalid','secret'),request=lambda *a,**k:response)
        base,key,identity=catalog._config();catalog._fetch(base,key,identity)
        self.assertEqual(catalog.snapshot()['models'],[])
        self.assertIn('400',catalog.snapshot()['message'])
        missing=ModelCatalog(config=lambda:('https://api.invalid',''),request=lambda *a,**k:self.fail('unexpected network'))
        missing.schedule();self.assertEqual(missing.snapshot()['status'],'needs_key')

    def test_effort_and_stale_selection_validation(self):
        c=FixtureCatalog()
        c.validate('deepseek-flash','deepseek-flash','adaptive','fixture-config')
        with self.assertRaises(ValueError):c.validate('deepseek-flash','deepseek-v4-pro','adaptive','fixture-config')
        with self.assertRaises(ValueError):c.validate('deepseek-flash','plain-text-model','low','fixture-config')
        with self.assertRaises(ValueError):c.validate('deepseek-flash','deepseek-flash',None,'old-config')
        c.validate('deepseek-flash','plain-text-model',None,'fixture-config')

    def test_payload_effort_default_limits_and_endpoint(self):
        raw={'model':'chosen-model','thinking':{'type':'enabled'},'reasoning_effort':'low','max_tokens':32768}
        adapted=review_payload(raw,'adaptive',{'max_output_tokens':8000},'https://custom.invalid/v1')
        self.assertEqual(adapted['reasoning_effort'],'adaptive')
        self.assertEqual(adapted['max_tokens'],8000)
        self.assertNotIn('thinking',adapted)
        self.assertNotIn('reasoning_effort',review_payload(raw,None,{},'https://api.deepseek.com'))
        self.assertEqual(raw['reasoning_effort'],'low')
        class Legacy:
            digest=staticmethod(lambda x:'hash')
        response=Response()
        response.json=lambda:{'choices':[{'message':{'content':'{"decision":"keep"}'},'finish_reason':'stop'}],'usage':{}}
        with patch('backend.provider.requests.post',return_value=response) as post:
            value,_,finish=call_review(adapted,'private-test-key','https://custom.invalid/v1',300,Legacy)
        self.assertEqual(post.call_args.args[0],'https://custom.invalid/v1/chat/completions')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertEqual(value['decision'],'keep');self.assertEqual(finish,'stop')

    def test_base_url_rejects_credentials_and_remote_http(self):
        for value in ['http://remote.invalid','https://user:pass@example.com','https://example.com?key=secret','invalid']:
            with self.assertRaises(ValueError):validate_base_url(value)
        self.assertEqual(validate_base_url('https://example.com/v1/'),'https://example.com/v1')

if __name__=='__main__':unittest.main()
