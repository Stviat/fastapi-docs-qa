"""Fresh raw20/5 answers and independent A/B discovery plus accountable merge."""
import argparse
import ast
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import string
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'review_v6'))
import review_answers as review
from review_recovery import process_with_recovery, REPAIR_POLICY
import ab_review
import ab_prompt_loader

digest, dump, rows = review.legacy.digest, review.legacy.dump, review.legacy.read_rows
class PipelineValidationError(ValueError):
    pass


CORPUS_SHA = 'f55be76fb21043924096e58adbcf3380ad45959f21afb64bd1b1cabc56208647'
NOTE_POLICY = '''程序输出约定：checks 六项 note 均须写出实际比对的本题有效 S 编号（如 S1/S2 或 S1×S2）。确无相关片段时明确写“无相关片段”并说明原因。编号存在只代表记录格式有效，不代表结论正确；不得随意补号过关。clear、issue、unconfirmed 均适用。'''


def effective_review_prompt(base):
    return review.effective_prompt(base) + '\n\n' + NOTE_POLICY


def build_review_payload(record, model, base, effort='low'):
    if effort not in ('low','high','max'):
        raise PipelineValidationError('Unsupported review effort.')
    payload=review.build_payload(record,model,base)
    payload['reasoning_effort']=effort
    payload['messages'][0]['content']=effective_review_prompt(base)
    return payload


def append(path, value):
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(value, ensure_ascii=False) + '\n')
        f.flush()
        os.fsync(f.fileno())


def verify_package():
    manifest = review.legacy.read_json(HERE / 'package_manifest.json')
    for name, sha in manifest['files'].items():
        if digest((HERE / name).read_bytes()) != sha:
            raise PipelineValidationError('Package hash mismatch: ' + name)
    review.verify_package()
    return manifest


def inspect_runner(raw):
    """Only PROMPT may differ; do not silently accept retrieval/provider drift."""
    def split(source):
        tree = ast.parse(source)
        assignments = [n for n in tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'PROMPT' for t in n.targets)]
        if len(assignments) != 1 or len(assignments[0].targets) != 1:
            raise PipelineValidationError('Runner needs one literal PROMPT assignment.')
        prompt = ast.literal_eval(assignments[0].value)
        tree.body.remove(assignments[0])
        return tree, prompt
    actual_tree, prompt = split(raw.decode('utf-8-sig'))
    baseline_tree, _ = split((HERE / 'runner_reference.py').read_text(encoding='utf-8'))
    if ast.dump(actual_tree) != ast.dump(baseline_tree):
        raise PipelineValidationError('Runner changed outside PROMPT; stop before model calls and inspect the difference.')
    if not isinstance(prompt, str) or not prompt.strip():
        raise PipelineValidationError('PROMPT must be a nonempty string.')
    fields = [(name, spec, conv) for _, name, spec, conv in string.Formatter().parse(prompt) if name is not None]
    if {x[0] for x in fields} != {'question', 'context'} or any(spec or conv for _, spec, conv in fields):
        raise PipelineValidationError('PROMPT must use plain {question} and {context} placeholders only; escape other braces.')
    prompt.format(question='QUESTION', context='CONTEXT')
    return prompt


def load_snapshot(path):
    spec = importlib.util.spec_from_file_location('verified_full_pipeline_runner', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def runner_args(corpus, out, dry):
    return ['--corpus', str(corpus), '--questions', str(HERE / 'dev12_v2.jsonl'), '--out', str(out),
        '--retriever', 'rrf_rerank', '--candidate-k', '20', '--k', '5', '--neighbor-radius', '1',
        '--retrieval-text', 'raw', '--chunk-size', '1000', '--chunk-overlap', '50',
        '--rerank-window-mode', 'sliding', '--rerank-window-overlap', '64',
        '--rerank-model', 'cross-encoder/mmarco-mMiniLMv2-L12-H384-v1',
        '--rerank-revision', '1427fd652930e4ba29e8149678df786c240d8825',
        '--rerank-max-length', '512', '--rerank-batch-size', '1', '--rrf-constant', '60',
        '--embedding-model', 'BAAI/bge-small-zh-v1.5', '--device', 'cpu',
        '--model', 'deepseek-flash', '--base-url', 'https://api.deepseek.com',
        '--temperature', '0.7', '--max-tokens', '4096', '--timeout', '90', '--max-retries', '0',
        '--dry-run' if dry else '--generate']


def capture_generation(runner, generation_dir):
    original = runner.run_one

    def run_one(question, retrieve, generate, retrieval_only=False):
        captured = []
        def call(prompt):
            captured.append(prompt)
            append(generation_dir / 'requests.jsonl', {'id': question['id'], 'prompt': prompt,
                'prompt_sha256': digest(prompt), 'api_parameters_source': 'run.json/config',
                'note': 'Exact string passed to the unchanged ChatOpenAI generator; no gold attached.'})
            return generate(prompt)
        result = original(question, retrieve, call, retrieval_only)
        if captured:
            context = runner.format_evidence_context(result['retrieved'])
            if len(captured) != 1 or runner.PROMPT.format(context=context, question=question['question']) != captured[0]:
                raise PipelineValidationError('Captured generation input differs from retrieved context.')
            result.update(generation_context=context, generation_context_sha256=digest(context),
                generation_prompt=captured[0], generation_prompt_sha256=digest(captured[0]))
        if result['status'] == 'ok' and (result['finish_reason'] != 'stop'
                or not isinstance(result['answer'], str) or not result['answer'].strip()):
            result.update(status='error', error={'stage': 'generation_completion',
                'type': 'IncompleteAnswer', 'message': 'No complete nonempty first answer; skip review.'})
        return result
    runner.run_one = run_one


def validate_generated_record(record, run, template):
    if digest(json.dumps(run['config'], ensure_ascii=False, sort_keys=True)) != run['fingerprint']:
        raise PipelineValidationError('Generation run fingerprint mismatch.')
    review.legacy.validate_input(record, run['fingerprint'])
    if record['finish_reason'] != 'stop':
        raise PipelineValidationError('Only complete first answers may be reviewed.')
    context = '\n\n'.join(f"[{c['citation_id']}]\n{c['text']}" for c in record['retrieved'])
    if context != record['generation_context'] or digest(context) != record['generation_context_sha256']:
        raise PipelineValidationError('Generation context body/order/IDs mismatch.')
    prompt = template.format(context=context, question=record['question'])
    if prompt != record['generation_prompt'] or digest(prompt) != record['generation_prompt_sha256']:
        raise PipelineValidationError('New generation template/context differs from actual first-answer input.')
    if run['config']['prompt_template_sha256'] != digest(template):
        raise PipelineValidationError('Generation prompt template hash mismatch.')


def review_generated(generation_dir, review_dir, template, base_prompt, provider, effort='low', repair_attempts=1, mode='single'):
    if effort not in ('low','high','max') or repair_attempts not in (0,1) or mode not in ('single','ab'):
        raise PipelineValidationError('Invalid review effort or recovery count.')
    run = review.legacy.read_json(generation_dir / 'run.json')
    records = rows(generation_dir / 'results.jsonl')
    if [r['id'] for r in records] != run['config']['question_ids']:
        raise PipelineValidationError('Generation records missing, duplicated or reordered; no review calls made.')
    # Validate the entire batch before spending any review calls.
    for record in records:
        if record['status'] == 'ok':
            validate_generated_record(record, run, template)
    review_dir.mkdir(exist_ok=False)
    dump(review_dir / 'run.json', {'kit_version': 4, 'review_mode':mode,'validator_version':6, 'source': 'fresh_generation',
        'source_generation_fingerprint': run['fingerprint'], 'model': run['config']['model'],
        'base_prompt_sha256': digest(base_prompt), 'reviewer_prompt_sha256': digest(effective_review_prompt(base_prompt)),
        'thinking': 'enabled', 'reasoning_effort': effort, 'max_tokens': review.MAX_TOKENS,
        'timeout': review.TIMEOUT, 'max_retries': repair_attempts,
        'retry_scope':'contract/output failures only; no transport retry',
        'repair_policy_sha256':digest(ab_review.recovery_system() if mode=='ab' else REPAIR_POLICY)})
    results, audits = [], []
    readable = ['# 新初稿与审核\n\n机械通过不等于语义正确；无有效候选的题目不会采用原稿冒充审核通过。']
    for record in records:
        if record['status'] != 'ok':
            result = {'id': record['id'], 'status': 'skipped_generation_error',
                'review': None, 'reviewed_answer': None, 'original_answer': record.get('answer'),
                'usage': None, 'review_seconds': 0, 'reason': 'First answer incomplete or failed.'}
        else:
            payload = build_review_payload(record, run['config']['model'], base_prompt, effort)
            data = json.loads(payload['messages'][1]['content'])
            if data != {'question': record['question'], 'context': record['generation_context'], 'draft': record['answer']}:
                raise PipelineValidationError('Reviewer input changed or contains extra data.')
            audits.append({'id': record['id'], 'context_identical': True,
                'context_sha256': record['generation_context_sha256'], 'draft_sha256': record['answer_sha256']})
            if mode=='ab':
                result=ab_review.process_ab(record,run['config']['model'],base_prompt,
                    effective_review_prompt(base_prompt),provider,effort,repair_attempts,
                    sink=lambda req:append(review_dir/'requests.jsonl',req))
                append(review_dir/'attempts.jsonl',{'id':record['id'],'stages':result['stages']})
            else:
                append(review_dir / 'requests.jsonl', {'id': record['id'], 'payload': payload})
                result = process_with_recovery(review, record, payload, provider, repair_attempts=repair_attempts,
                    request_sink=lambda req:append(review_dir/'repair_requests.jsonl',req))
                append(review_dir/'attempts.jsonl',{'id':record['id'],'attempts':result['attempts']})
            if result.get('review_diagnostics'):
                d=review_dir/'diagnostics';d.mkdir(exist_ok=True)
                diagnostic_name=f'diagnostics/{len(results)+1:04d}.json'
                dump(review_dir/diagnostic_name,{'id':record['id'],**result['review_diagnostics']})
                result['diagnostic_file']=diagnostic_name
        append(review_dir / 'reviews.jsonl', result)
        results.append(result)
        print(f"{record['id']}: {result['status']}", flush=True)
        readable.append(f"## {record['id']}\n\n状态：{result['status']}\n\n### 初稿\n\n{record.get('answer') or '无完整回答'}")
        if mode=='ab' and result.get('stages'):
            for stage,s in result['stages'].items():
                readable.append('### 阶段 '+stage+'\n\n'+s['status']+'\n\n```json\n'+json.dumps(s.get('review') or s.get('review_diagnostics'),ensure_ascii=False,indent=2)+'\n```')
        if result['review']:
            readable.append('### 审核报告\n\n```json\n' + json.dumps(result['review'], ensure_ascii=False, indent=2) + '\n```')
            if result.get('reviewed_answer') is not None:
                readable.append('### 最终答案（'+('含待确认事项，部分交付' if result['status']=='review_partial' else '程序完整接受，非人工正确性保证')+'）\n\n'+result['reviewed_answer'])
        else:
            readable.append('没有可接受的审核候选。')
    dump(review_dir / 'input_verification.json', {'items': audits, 'all_reviewed_contexts_identical': True})
    summary = {'questions': len(records), 'generation_ok': sum(r['status'] == 'ok' for r in records),
        'review_calls_attempted': sum(r.get('api_calls_attempted',0) for r in results),
        'review_mode':mode,
        'initial_review_calls':sum(len(r.get('stages',{})) if mode=='ab' else int(r['status']!='skipped_generation_error') for r in results),
        'merge_skipped_questions':sum(r.get('error_stage')=='ab_discovery' for r in results),
        'repair_calls_attempted':sum(r.get('repair_calls_attempted',0) for r in results),
        'review_seconds':sum(r['review_seconds'] for r in results),
        'reported_review_tokens':sum((r.get('usage') or {}).get('total_tokens',0) for r in results),
        'review_status_counts': {s: sum(r['status'] == s for r in results) for s in
            ('review_keep', 'review_revise', 'review_partial', 'review_error', 'review_unconfirmed', 'skipped_generation_error')},
        'delivered_answers':sum(r.get('reviewed_answer') is not None for r in results),
        'complete_deliveries':sum(r['status'] in {'review_keep','review_revise'} for r in results),
        'partial_deliveries':sum(r['status']=='review_partial' for r in results),
        'answer_accuracy': None, 'reviewed_answer_accuracy': None, 'semantic_correctness_verified': False}
    dump(review_dir / 'summary.json', summary)
    (review_dir / 'readable_review.md').write_text('\n\n'.join(readable) + '\n', encoding='utf-8')
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runner', type=Path, required=True)
    parser.add_argument('--corpus', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--review-prompt', type=Path, required=True, help='Your current review prompt text file; copied into this run.')
    parser.add_argument('--ab-prompt-source',type=Path,help='User-edited v3 ab_review.py; only four literal prompt constants may differ. Read via AST, never executed.')
    parser.add_argument('--review-effort', choices=('low','high','max'), default='low')
    parser.add_argument('--review-mode',choices=('ab','single'),default='ab')
    parser.add_argument('--repair-attempts', type=int, choices=(0,1), default=1)
    parser.add_argument('--run', action='store_true', help='AB: 12 answers + 36 review calls normally; up to 84 total with one repair per stage. Single: normally 24, max 36.')
    args = parser.parse_args(argv)
    package = verify_package()
    ab_source_raw=None;ab_source_values=None
    if args.ab_prompt_source:
        try:ab_source_raw,ab_source_values=ab_prompt_loader.load_source(args.ab_prompt_source)
        except (ValueError,SyntaxError) as exc:raise PipelineValidationError(str(exc)) from None
        ab_prompt_loader.install(ab_review,ab_source_values)
    raw_runner = args.runner.read_bytes()
    template = inspect_runner(raw_runner)
    if digest((args.corpus / 'data/fastapi/manifest.jsonl').read_bytes()) != CORPUS_SHA:
        raise PipelineValidationError('Unexpected corpus; use the pinned fastapi-rag-corpus-v2.')
    questions = rows(HERE / 'dev12_v2.jsonl')
    if len(questions) != 12 or len({q['id'] for q in questions}) != 12:
        raise PipelineValidationError('Expected 12 distinct evaluation questions.')
    base_raw = args.review_prompt.read_bytes()
    base = base_raw.decode('utf-8-sig')
    if not base.strip():
        raise PipelineValidationError('Review prompt file is empty.')
    if args.run and not os.getenv('DEEPSEEK_API_KEY'):
        raise PipelineValidationError('DEEPSEEK_API_KEY not set; no calls made.')
    out = args.out.resolve()
    if out.is_relative_to(args.corpus.resolve()):
        raise PipelineValidationError('Output must be outside the corpus.')
    out.mkdir(parents=True, exist_ok=False)
    for name in package['files']:
        dest = out / 'code' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((HERE / name).read_bytes())
    (out / 'code/package_manifest.json').write_bytes((HERE / 'package_manifest.json').read_bytes())
    snapshot = out / 'code/runner_snapshot.py'
    snapshot.write_bytes(raw_runner)
    (out / 'GENERATION_PROMPT.txt').write_bytes(template.encode('utf-8'))
    (out / 'review_prompt_source.txt').write_bytes(base_raw)
    (out / 'REVIEW_BASE_PROMPT.txt').write_bytes(base.encode('utf-8'))
    if ab_source_raw is not None:
        (out/'ab_prompt_source.py').write_bytes(ab_source_raw)
        dump(out/'ab_prompt_constants.json',ab_source_values)
    (out / 'effective_review_prompt.txt').write_bytes(effective_review_prompt(base).encode('utf-8'))
    stage_prompt_hashes={}
    if args.review_mode=='ab':
        for stage in ('A','B'):
            text=ab_review.branch_system(base,stage)
            (out / f'effective_review_{stage}.txt').write_bytes(text.encode('utf-8'))
            stage_prompt_hashes[stage]=digest(text)
        text=ab_review.merge_system(effective_review_prompt(base))
        (out / 'effective_review_merge.txt').write_bytes(text.encode('utf-8'))
        stage_prompt_hashes['merge']=digest(text)
    (out / 'repair_policy.txt').write_bytes((ab_review.recovery_system() if args.review_mode=='ab' else REPAIR_POLICY).encode('utf-8'))
    review_stages=3 if args.review_mode=='ab' else 1
    meta = {'version': 4, 'created_at': datetime.now(timezone.utc).isoformat(),
        'mode': 'full_run' if args.run else 'offline', 'status': 'preflight',
        'runner_source_sha256': digest(raw_runner), 'generation_prompt_sha256': digest(template),
        'review_base_prompt_sha256': digest(base), 'review_effective_prompt_sha256': digest(effective_review_prompt(base)),
        'review_prompt_source_path':str(args.review_prompt.resolve()), 'review_prompt_source_sha256':digest(base_raw),
        'review_effort':args.review_effort, 'review_mode':args.review_mode,'review_validator_version':6,
        'ab_prompt_source_path':str(args.ab_prompt_source.resolve()) if args.ab_prompt_source else None,
        'ab_prompt_source_sha256':digest(ab_source_raw) if ab_source_raw is not None else None,
        'ab_prompt_constants_sha256':digest(json.dumps(ab_source_values,ensure_ascii=False,sort_keys=True)) if ab_source_values is not None else None,
        'stage_prompt_sha256':stage_prompt_hashes,
        'question_ids': [q['id'] for q in questions], 'planned_answer_calls': 12 if args.run else 0,
        'maximum_review_calls': 12*review_stages*(1+args.repair_attempts) if args.run else 0,
        'maximum_total_calls':12+12*review_stages*(1+args.repair_attempts) if args.run else 0,
        'automatic_retries':args.repair_attempts, 'generation_retries':0,
        'retrieval': 'fresh raw20/5 + sliding MiniLM + radius1; no auxiliary queries',
        'comparison_note': 'Both user prompts may change; compare each fresh draft to its review. AB roles are not randomized experiment groups; no isolated prompt causality or matched-budget control is included.'}
    dump(out / 'full_run.json', meta)
    runner = load_snapshot(snapshot)
    # Dry validation reads corpus/question evidence only; no dependency/model setup.
    runner.main(runner_args(args.corpus.resolve(), out / 'preflight', True))
    if not args.run:
        meta['status'] = 'offline_pass'
        dump(out / 'full_run.json', meta)
        print('OFFLINE PASS: 12 questions validated; no model loads or API calls.')
        return 0
    # Use cached existing models only. Never download a new model as part of this run.
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    capture_generation(runner, out / 'generation')
    meta['status'] = 'generating'
    dump(out / 'full_run.json', meta)
    try:
        runner.main(runner_args(args.corpus.resolve(), out / 'generation', False))
        meta['status'] = 'reviewing'
        dump(out / 'full_run.json', meta)
        summary = review_generated(out / 'generation', out / 'review', template, base,
            lambda payload: review.legacy.call_provider(payload, os.environ['DEEPSEEK_API_KEY'], review.TIMEOUT),
            effort=args.review_effort,repair_attempts=args.repair_attempts,mode=args.review_mode)
        failed = any(summary['review_status_counts'][s] for s in
            ('review_error', 'review_unconfirmed', 'skipped_generation_error'))
        meta.update(status='finished_with_issues' if failed else ('finished_with_uncertainty' if summary['partial_deliveries'] else 'finished'), summary=summary)
        dump(out / 'full_run.json', meta)
        return 1 if failed else 0
    except Exception as exc:
        meta.update(status='stopped', error_type=type(exc).__name__)
        dump(out / 'full_run.json', meta)
        raise


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Do not print arbitrary provider exception strings containing request data.
        message = str(exc) if isinstance(exc, PipelineValidationError) else 'pipeline stopped; inspect archived stage/status.'
        print(type(exc).__name__ + ': ' + message, file=sys.stderr)
        raise SystemExit(1)
