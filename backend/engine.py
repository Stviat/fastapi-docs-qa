"""Adapt the existing verified runner and review kit without changing their prompts."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from .settings import api_key
from .provider import call_review, review_payload
from .review_budget import ReviewBudget


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def public_stage(stage):
    return {k: stage.get(k) for k in ('status', 'review', 'visible_response', 'error',
        'error_code', 'error_stage', 'usage', 'review_seconds', 'api_calls_attempted')}


class PipelineEngine:
    def __init__(self, root, state_dir):
        self.root, self.state_dir = Path(root), Path(state_dir)
        self.ready = False

    def credentials_ready(self):
        return bool(api_key())

    def initialize(self):
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['TRANSFORMERS_OFFLINE'] = '1'
        kit = self.root / 'vendor/pipeline'
        sys.path.insert(0, str(kit))
        self.full = load_module('atlas_full_pipeline', kit / 'run_full.py')
        package = self.full.verify_package()
        runner_path = self.root / 'vendor/runner.py'
        raw = runner_path.read_bytes()
        template = self.full.inspect_runner(raw)
        ab_path = self.root / 'prompts/ab_source.py'
        ab_raw, constants = self.full.ab_prompt_loader.load_source(ab_path)
        self.full.ab_prompt_loader.install(self.full.ab_review, constants)
        self.base = (self.root / 'prompts/REVIEW_PROMPT.txt').read_text(encoding='utf-8-sig')
        if not self.base.strip():
            raise ValueError('empty_review_prompt')
        # Freeze the exact active sources once per server start. Never overwrite originals.
        snap = self.state_dir / 'snapshots' / (time.strftime('%Y%m%dT%H%M%S') + '-' + os.urandom(3).hex())
        snap.mkdir(parents=True)
        for name in package['files']:
            dest = snap / 'code' / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((kit / name).read_bytes())
        (snap / 'runner.py').write_bytes(raw)
        (snap / 'ab_prompt_source.py').write_bytes(ab_raw)
        (snap / 'REVIEW_PROMPT.txt').write_text(self.base, encoding='utf-8')
        adapter_hashes = {}
        for name in ('engine.py','provider.py','catalog.py','settings.py','library.py','review_budget.py'):
            content=(Path(__file__).parent/name).read_bytes()
            (snap/('adapter_'+name)).write_bytes(content)
            adapter_hashes[name]=self.full.review.legacy.digest(content)
        self.runner = load_module('atlas_runner', snap / 'runner.py')
        self.config = json.loads((Path(__file__).parent / 'pipeline_config.json').read_text(encoding='utf-8'))
        model_manifest = json.loads((self.root/'models/manifest.json').read_text(encoding='utf-8'))
        self.config['embedding_model'] = str(self.root/'models/embedding')
        self.config['rerank_settings']['model'] = str(self.root/'models/reranker')
        self.config['local_model_revisions'] = model_manifest
        self.config.update(prompt_template_sha256=self.runner.digest(template), runner_sha256=self.runner.digest(raw))
        self.fingerprint = self.runner.digest(json.dumps(self.config, sort_keys=True, ensure_ascii=False))
        self.provenance = {'config': self.config, 'fingerprint': self.fingerprint,
            'adapter_hashes':adapter_hashes,
            'answer_prompt_sha256': self.runner.digest(template),
            'review_prompt_sha256': self.runner.digest(self.base),
            'ab_prompt_source_sha256': self.runner.digest(ab_raw),
            'review_code_sha256': self.runner.digest((kit/'ab_review.py').read_bytes()),
            'snapshot': str(snap)}
        self.runner.dump(snap / 'provenance.json', self.provenance)
        corpus, sha = self.runner.read_corpus(self.root / 'corpus')
        if sha != self.full.CORPUS_SHA:
            raise ValueError('corpus_mismatch')
        self.base_corpus = corpus
        uploads,revision = self.library.snapshot() if hasattr(self,'library') else ({},'fixed-only')
        corpus = {**corpus,**uploads}
        # Indexing is local and must work before the user configures a provider key.
        self.retrieve, _, setup = self.runner.native_pipeline(corpus, {**self.config, 'retrieval_only':True}, snap)
        self.runner.dump(snap / 'setup.json', setup)
        self.upload_ids = list(uploads)
        self.upload_metadata = {ident:r['metadata'] for ident,r in uploads.items()}
        self.index_revision = revision
        self.index_info = {'upload_revision':revision,'upload_documents':len(uploads),'document_count':len(corpus),
                           'chunk_count':setup['chunk_count']}
        self.ready = True

    def update_library(self, uploads, revision):
        if not self.ready:raise RuntimeError('engine_not_initialized')
        if revision==self.index_revision:return
        corpus={**self.base_corpus,**uploads}
        out=self.state_dir/'indexes'/(time.strftime('%Y%m%dT%H%M%S')+'-'+os.urandom(3).hex())
        out.mkdir(parents=True)
        # Build in isolation. A failed build leaves the previous complete index intact.
        retrieve,_,setup=self.runner.native_pipeline(corpus,{**self.config,'retrieval_only':True},out)
        self.runner.dump(out/'setup.json',setup)
        self.retrieve=retrieve
        self.upload_ids=list(uploads)
        self.upload_metadata={ident:r['metadata'] for ident,r in uploads.items()}
        self.index_revision=revision
        self.index_info={'upload_revision':revision,'upload_documents':len(uploads),'document_count':len(corpus),
                         'chunk_count':setup['chunk_count']}

    def describe_chunks(self, chunks):
        result=[]
        for chunk in chunks:
            meta=getattr(self,'upload_metadata',{}).get(chunk['doc_id'])
            result.append({**chunk,**({'source_type':'user_upload','title':meta['title'],
                'category_label':meta['category_label'],'library_number':meta['number']} if meta else {})})
        return result

    def run(self, job, emit):
        runner = self.runner
        answer_model,review_model = job['answer_model'],job['review_model']
        base,key = self.catalog.credentials(job['provider_config_id'])
        effort = job.get('review_effort')
        mode = job.get('review_mode', 'full')
        config = {**self.config, 'model':answer_model, 'review_model':review_model,
                  'base_url':base, 'review_effort':effort, 'review_mode':mode, 'provider_config_id':job['provider_config_id'],
                  'library_index':getattr(self,'index_info',{})}
        limit = job['answer_model_info'].get('max_output_tokens')
        if limit:
            config['max_tokens'] = min(config['max_tokens'],limit)
        fingerprint = runner.digest(json.dumps(config, sort_keys=True, ensure_ascii=False))
        previous_key = os.environ.get('DEEPSEEK_API_KEY')
        os.environ['DEEPSEEK_API_KEY'] = key
        try:
            generate_answer = runner.make_answer_generator(config)
        finally:
            if previous_key is None:
                os.environ.pop('DEEPSEEK_API_KEY',None)
            else:
                os.environ['DEEPSEEK_API_KEY'] = previous_key
        provenance = {**self.provenance, 'config':config, 'fingerprint':fingerprint}
        def retrieve(question):
            emit(phase='retrieval', status='running')
            chunks = self.describe_chunks(self.retrieve(question))
            numbered = runner.number_evidence(chunks)
            emit(sources=numbered, context=runner.format_evidence_context(numbered))
            return chunks

        def generate(prompt):
            emit(phase='generation')
            return generate_answer(prompt)

        result = runner.run_one({'id': job['id'], 'question': job['question'], 'evidence_groups': []}, retrieve, generate)
        result.update(run_fingerprint=fingerprint)
        if result['status'] != 'ok' or result['finish_reason'] != 'stop' or not (result.get('answer') or '').strip():
            emit(status='generation_error', phase='finished', draft=result.get('answer') or '',
                error='首次回答未完整返回，请稍后重新提交。', generation_finish_reason=result.get('finish_reason'))
            return
        context = runner.format_evidence_context(result['retrieved'])
        result.update(generation_context=context, generation_context_sha256=runner.digest(context))
        self.full.review.legacy.validate_input(result, fingerprint)
        emit(draft=result['answer'], context=context, sources=result['retrieved'], phase='review_A',
             generation_usage=result['usage'], generation_seconds=result['generation_seconds'],
             context_sha256=result['generation_context_sha256'], provenance=provenance)
        review = self.full.review
        original_stage = self.full.ab_review.run_stage
        stage_results = {}
        budget = ReviewBudget(mode)

        def tracked_stage(record, payload, provider, stage, *args, **kwargs):
            emit(phase='review_' + stage)
            payload = review_payload(payload,effort,job['review_model_info'],base)
            payload = budget.payload(payload,base)
            value = original_stage(record, payload, provider, stage, *args, **kwargs)
            stage_results[stage] = public_stage(value)
            emit(review=dict(stage_results))
            return value

        # The service runs exactly one pipeline job at a time; this wrapper cannot cross jobs.
        self.full.ab_review.run_stage = tracked_stage
        try:
            final = self.full.ab_review.process_ab(result, review_model, self.base,
                self.full.effective_review_prompt(self.base),
                lambda payload: budget.invoke(lambda p,t: call_review(p,key,base,t,review.legacy), payload, review.TIMEOUT),
                # Internal builder compatibility only; tracked_stage replaces it
                # with the selected API-advertised effort before any request.
                effort='low', repair_attempts=1)
        finally:
            self.full.ab_review.run_stage = original_stage
        emit(status=final['status'], phase='finished', final=final.get('reviewed_answer'),
            review={k:public_stage(v) for k,v in final.get('stages', {}).items()},
            error=final.get('error'), review_usage=final.get('usage'),
            review_budget=budget.summary(),
            review_seconds=final.get('review_seconds'), review_api_calls=final.get('api_calls_attempted'),
            uncertainties=final.get('uncertainties', []), delivery_status=final.get('delivery_status'))
