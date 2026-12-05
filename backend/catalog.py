"""Read model names and effort capabilities from the configured /models API."""
import copy
import hashlib
import re
import threading
import time
import uuid
import requests
from .settings import provider_config

def parse_models(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
        raise ValueError('invalid_model_catalog')
    models, seen = [], set()
    for raw in payload['data']:
        if not isinstance(raw, dict): continue
        ident = raw.get('id')
        if not isinstance(ident, str) or not ident.strip() or len(ident)>256 or ident in seen: continue
        if raw.get('output_modalities') and 'text' not in raw['output_modalities']: continue
        seen.add(ident)
        name = raw.get('name') or raw.get('display_name') or ident
        if not isinstance(name, str): name = ident
        effort = raw.get('effort') if isinstance(raw.get('effort'), dict) else {}
        levels = effort.get('supported_levels')
        known = isinstance(levels, list) and all(isinstance(v,str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,32}',v) for v in levels)
        levels = list(dict.fromkeys(levels)) if known else []
        default = effort.get('default_level')
        version = raw.get('version') or raw.get('model_version')
        models.append({'id':ident, 'name':name[:256], 'version':version[:80] if isinstance(version,str) else None,
            'effort_levels':levels, 'effort_known':known, 'default_effort':default if default in levels else None,
            'max_output_tokens':raw.get('max_output_tokens') if type(raw.get('max_output_tokens')) is int and raw['max_output_tokens']>0 else None})
    return models

class ModelCatalog:
    def __init__(self, config=provider_config, request=requests.get):
        self.config, self.request = config, request
        self.lock = threading.RLock()
        self.identity = None
        self.busy = False
        self.retry_at = 0
        self.value = {}

    def _config(self):
        base,key = self.config()
        identity = hashlib.sha256((base+'\0'+key).encode()).digest()
        if identity != self.identity:
            self.identity = identity
            self.value = {'config_id':str(uuid.uuid4()), 'base_url':base, 'status':'loading' if key else 'needs_key',
                          'models':[], 'message':'正在读取 API 模型目录…' if key else '请先运行 configure.cmd 配置 API 地址和密钥。', 'fetched_at':None}
            self.retry_at = 0
        return base,key,identity

    def snapshot(self):
        with self.lock:
            self._config()
            return copy.deepcopy(self.value)

    def schedule(self, force=False):
        with self.lock:
            base,key,identity = self._config()
            if not key or self.busy or (not force and time.time()<self.retry_at): return
            self.busy = True
            self.retry_at = time.time()+30
        threading.Thread(target=self._fetch,args=(base,key,identity),daemon=True).start()

    def _fetch(self, base,key,identity):
        try:
            if key.startswith(('http://','https://')) or any(c.isspace() for c in key) or not key.isascii():
                raise ValueError('invalid_key_format')
            response = self.request(base+'/models',headers={'Authorization':'Bearer '+key,'Accept':'application/json'},
                                    timeout=(5,15),allow_redirects=False)
            if response.status_code != 200:
                message = f'读取模型目录失败（HTTP {response.status_code}）。请核对 API 地址和 API Key，再点击刷新。'
                result = {'status':'error','models':[], 'message':message}
            else:
                models = parse_models(response.json())
                result = {'status':'ready' if models else 'error', 'models':models,
                          'message':'模型与推理选项来自当前 API。' if models else '接口没有返回可用的文本模型。', 'fetched_at':time.time()}
        except Exception:
            result = {'status':'error','models':[],'message':'暂时无法读取模型目录，请检查连接或 API 配置后刷新。'}
        with self.lock:
            self._config()
            if self.identity == identity:
                self.value.update(result)
                self.retry_at = time.time()+(300 if result['status']=='ready' else 30)
            self.busy = False

    def credentials(self, config_id):
        with self.lock:
            base,key,_ = self._config()
            if not key or self.value['config_id'] != config_id:
                raise ValueError('provider_config_changed')
            return base,key

    def validate(self, answer_model,review_model,effort,config_id):
        state = self.snapshot()
        if state['status']!='ready': raise ValueError(state['message'])
        if config_id and config_id!=state['config_id']: raise ValueError('API 配置已更换，请刷新模型列表后重新提交。')
        byid = {m['id']:m for m in state['models']}
        if answer_model not in byid or review_model not in byid: raise ValueError('所选模型不在当前 API 返回的目录中，请重新选择。')
        if effort is not None and effort not in byid[review_model]['effort_levels']:
            raise ValueError('所选推理强度不在该模型的接口能力信息中，请重新选择。')
        return state, byid[answer_model], byid[review_model]
