"""Single-user local app. Bind loopback and run one Uvicorn worker only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from .updates import ReleaseCheck
from .catalog import ModelCatalog
from .library import LibraryStore, MAX_UPLOAD_BYTES

from .engine import PipelineEngine

HERE = Path(__file__).resolve().parents[1]
ACTIVE = {'queued', 'running'}


class Store:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.folder / 'history.sqlite3', check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        self.db.commit()
        # An interrupted request is never silently repeated (and charged again).
        for job in self.all():
            if job['status'] in ACTIVE:
                self.update(job['id'], status='interrupted', phase='finished', error='服务重启中断了任务；已保存的初答和审核记录仍可查看。')

    def all(self):
        with self.lock:
            return [json.loads(row[0]) for row in self.db.execute('SELECT payload FROM jobs ORDER BY rowid DESC')]

    def get(self, job_id):
        with self.lock:
            row = self.db.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def put(self, job):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?)', (job['id'], json.dumps(job, ensure_ascii=False)))
            self.db.commit()

    def update(self, job_id, **fields):
        with self.lock:
            job = self.get(job_id)
            job.update(fields, updated_at=time.time())
            self.put(job)
            return job


def markdown(job):
    blocks = [f"# {job['question']}", f"状态：{job['status']}",
        f"回答模型：{job.get('answer_model', '未记录')}；审核模型：{job.get('review_model', '未记录')}；审核推理强度：{job.get('review_effort') or '接口默认'}",
        f"API 地址：{job.get('provider_base_url', '未记录')}",
        f"审核方式：{job.get('review_mode', 'full')}；调用记录：{json.dumps(job.get('review_budget'), ensure_ascii=False)}",
        '## 实际上下文', job.get('context') or '尚未检索完成',
        '## 首次回答', job.get('draft') or '尚未返回']
    for stage in ('A', 'B', 'merge'):
        value = job.get('review', {}).get(stage, {})
        blocks += [f'## {stage} 审核', '```json\n' + json.dumps(value, ensure_ascii=False, indent=2) + '\n```']
    blocks += ['## 审核终稿', job.get('final') or '没有可交付的审核终稿；首次回答不代表审核通过。']
    if job.get('error'):
        blocks += ['## 运行提示', str(job['error'])]
    return '\n\n'.join(blocks) + '\n'


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=3000)
    request_id: uuid.UUID
    answer_model: str = Field(min_length=1, max_length=256)
    review_model: str = Field(min_length=1, max_length=256)
    review_effort: str | None = Field(default=None, max_length=32)
    review_mode: str = Field(default='full', pattern=r'^(bounded|full)$')
    provider_config_id: str = Field(min_length=1, max_length=64)


def create_app(engine=None, state_dir=None, autostart=True, catalog=None):
    folder = Path(state_dir or os.getenv('ATLAS_STATE_DIR', str(HERE / 'state')))
    store = Store(folder)
    library = LibraryStore(store,HERE)
    engine = engine or PipelineEngine(HERE, folder)
    engine.library = library
    catalog = catalog or ModelCatalog()
    engine.catalog = catalog
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='atlas-pipeline')
    releases = ReleaseCheck(HERE / "package.json")
    health = {'status': 'starting', 'message': '正在加载本地模型并建立索引，可能需要几分钟。'}
    submit_lock = threading.Lock()
    index_state = {'status':'ready','message':''}
    index_scheduled = False

    def initialize():
        try:
            engine.initialize()
            library.mark(getattr(engine,'upload_ids',[]),'ready')
            health.update(status='ready', message='服务已就绪')
        except Exception as exc:
            # No raw provider exceptions, credentials, or environment values enter browser logs.
            health.update(status='error', message='服务初始化失败：' + type(exc).__name__)
            print('Atlas initialization failed:', type(exc).__name__, str(exc)[:200] if isinstance(exc, (FileNotFoundError, ValueError)) else '', flush=True)

    def rebuild_index():
        nonlocal index_scheduled
        while True:
            with submit_lock:
                corpus,revision=library.snapshot()
                library.mark(corpus,'indexing')
                index_state.update(status='indexing',message='正在更新本地检索索引；完成后上传资料可用于问答。')
            try:
                engine.update_library(corpus,revision)
            except Exception:
                with submit_lock:
                    library.mark(corpus,'error','索引更新未完成，可点击重试。')
                    index_state.update(status='error',message='索引更新失败，资料已保存；请重试更新索引。')
                    index_scheduled=False
                return
            with submit_lock:
                library.mark(corpus,'ready')
                if library.snapshot()[1]==revision:
                    index_state.update(status='ready',message='资料已加入本地检索。')
                    index_scheduled=False
                    return

    def schedule_index():
        nonlocal index_scheduled
        with submit_lock:
            if index_scheduled:return
            index_scheduled=True
            index_state.update(status='queued',message='资料已保存，等待当前任务结束后更新索引。')
            executor.submit(rebuild_index)

    def execute(job):
        started = time.time()
        store.update(job['id'], status='running', phase='retrieval', started_at=started)
        try:
            catalog.validate(job['answer_model'], job['review_model'], job['review_effort'], job['provider_config_id'])
            engine.run(job, lambda **fields: store.update(job['id'], **fields))
            if store.get(job['id'])['status'] in ACTIVE:
                raise RuntimeError('engine_missing_terminal_status')
        except Exception as exc:
            store.update(job['id'], status='execution_error', phase='finished',
                error='执行未完成（' + type(exc).__name__ + '），已保存的内容可以继续查看。')
        finally:
            store.update(job['id'], elapsed_seconds=round(time.time()-started, 2))

    @asynccontextmanager
    async def lifespan(app):
        catalog.schedule()
        if autostart:
            executor.submit(initialize)
        yield
        executor.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title='FastAPI 文档问答', lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1','localhost','[::1]','testserver'])
    app.state.store, app.state.health, app.state.catalog = store, health, catalog
    app.state.library,app.state.index_state = library,index_state

    @app.middleware('http')
    async def private_api(request: Request, call_next):
        if request.url.path.startswith('/api/'):
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return JSONResponse({'detail':'cross_site_request'}, status_code=403)
            if request.method == 'POST' and request.headers.get('origin') not in (None, str(request.base_url).rstrip('/')):
                return JSONResponse({'detail':'unexpected_origin'}, status_code=403)
            if request.method == 'POST' and request.headers.get('x-atlas-request') != '1':
                return JSONResponse({'detail':'missing_request_header'}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.get('/api/health')
    def get_health():
        current = dict(health, update=releases.snapshot())
        catalog.schedule()
        provider = catalog.snapshot()
        if current['status']=='ready' and index_state['status']!='ready':
            current.update(status='indexing' if index_state['status'] in ('queued','indexing') else 'index_error',message=index_state['message'])
        if current['status']=='ready' and provider['status']!='ready':
            current.update(status='needs_key' if provider['status']=='needs_key' else 'provider_'+provider['status'],message=provider['message'])
        return {**current, 'mode':'local', 'provider':provider,
                'library_index':dict(index_state),'document_count':library.catalog()['total'],
                'corpus_version':'FastAPI 0.165.1', 'models':provider['models']}

    @app.get('/api/library')
    def get_library():
        return {**library.catalog(),'index':dict(index_state)}

    @app.get('/api/library/{number}')
    def get_document(number:str):
        try:return library.document(number)
        except KeyError:raise HTTPException(404,'资料不存在') from None

    @app.post('/api/library/upload',status_code=202)
    async def upload_document(request:Request, filename:str=Query(max_length=180), category:str=Query(max_length=40), title:str=Query(default='',max_length=160)):
        # Read bounded raw bytes. No multipart parser or executable file storage.
        raw=bytearray()
        async for piece in request.stream():
            if len(raw)+len(piece)>MAX_UPLOAD_BYTES:raise HTTPException(413,'单个文件上限为 2 MB。')
            raw.extend(piece)
        try:item,duplicate=library.add(filename,bytes(raw),category,title)
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        if not duplicate or item['index_status']=='error':schedule_index()
        return {'document':item,'duplicate':duplicate,'index':dict(index_state)}

    @app.post('/api/library/reindex',status_code=202)
    def retry_index():
        if health['status']!='ready':raise HTTPException(503,'请先等待本地模型初始化完成。')
        schedule_index()
        return dict(index_state)

    @app.post('/api/library/{number}/remove',status_code=202)
    def remove_document(number:str):
        try:library.remove(number)
        except KeyError:raise HTTPException(404,'资料不存在') from None
        except ValueError as exc:raise HTTPException(422,str(exc)) from None
        schedule_index()
        return {'removed':number,'index':dict(index_state)}

    @app.post('/api/models/refresh')
    def refresh_models():
        catalog.schedule(force=True)
        return catalog.snapshot()

    @app.get('/api/jobs')
    def jobs():
        return {'records': store.all()}

    @app.get('/api/jobs/{job_id}')
    def get_job(job_id: str):
        result = store.get(job_id)
        if result is None:
            raise HTTPException(404, '记录不存在')
        return result

    @app.post('/api/jobs', status_code=202)
    def new_job(body: Question):
        question = body.question.strip()
        if not question:
            raise HTTPException(422, '请输入问题')
        job_id = str(body.request_id)
        with submit_lock:
            old = store.get(job_id)
            if old:
                if old['question'] != question or any(old.get(k)!=getattr(body,k) for k in ('answer_model','review_model','review_effort','provider_config_id')) or old.get('review_mode','full')!=body.review_mode:
                    raise HTTPException(409, '重复请求编号与原问题不一致')
                return old
            live_health=get_health()
            if live_health['status'] != 'ready':
                raise HTTPException(503, live_health['message'])
            try:
                provider,answer_meta,review_meta = catalog.validate(body.answer_model,body.review_model,body.review_effort,body.provider_config_id)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            if sum(j['status'] in ACTIVE for j in store.all()) >= 8:
                raise HTTPException(429, '等待任务较多，请稍后再试')
            job = {'id':job_id, 'question':question, 'status':'queued', 'phase':'queued',
                'created_at':time.time(), 'draft':'', 'final':None, 'sources':[], 'context':'', 'review':{}, 'live':True,
                'answer_model':body.answer_model, 'review_model':body.review_model,
                'review_effort':body.review_effort, 'provider_config_id':provider['config_id'],
                'review_mode':body.review_mode,
                'provider_base_url':provider['base_url'], 'answer_model_info':answer_meta, 'review_model_info':review_meta}
            store.put(job)
            executor.submit(execute, job)
            return job

    @app.get('/api/jobs/{job_id}/export')
    def export(job_id: str):
        job = get_job(job_id)
        return Response(markdown(job), media_type='text/markdown; charset=utf-8',
            headers={'Content-Disposition':f'attachment; filename="answer-{job["id"]}.md"'})

    if (HERE / 'dist').exists():
        app.mount('/', StaticFiles(directory=HERE / 'dist', html=True), name='web')
    return app
