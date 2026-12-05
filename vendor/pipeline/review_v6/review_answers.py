"""Same-context critical review replay. Default offline; --review makes one call per draft."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import urllib.error

import legacy_review as legacy
from evidence_contract import validate_assessments
from review_format import prepare_review, rejected_diagnostic, citation_summary
from validation_feedback import validation_feedback
from note_contract import validate_notes

HERE = Path(__file__).resolve().parent
REVIEW_PROMPT = (HERE / 'REVIEW_PROMPT.txt').read_text(encoding='utf-8')
EVIDENCE_POLICY = (HERE / 'EVIDENCE_POLICY.txt').read_text(encoding='utf-8')
CHECKS = ('support', 'conditions_exceptions', 'conflicts', 'coverage', 'attribution', 'citations_code')
MAX_TOKENS = 32768
TIMEOUT = 300


def verify_package():
    manifest = legacy.read_json(HERE / 'package_manifest.json')
    for name, sha in manifest['files'].items():
        if legacy.digest((HERE / name).read_bytes()) != sha:
            raise ValueError('Package hash mismatch: ' + name)
    return manifest


def validate_input(record, run):
    if legacy.digest(json.dumps(run['config'], ensure_ascii=False, sort_keys=True)) != run['fingerprint']:
        raise ValueError('Adapted run fingerprint mismatch.')
    legacy.validate_input(record, run['fingerprint'])
    context = record['generation_context']
    if not isinstance(context, str) or not context:
        raise ValueError('The exact original context is required.')
    if legacy.digest(context) != record['generation_context_sha256']:
        raise ValueError('Generation context hash mismatch.')
    prompt = record['generation_prompt']
    if legacy.digest(prompt) != record['generation_prompt_sha256']:
        raise ValueError('Generation prompt hash mismatch.')
    template = (HERE / 'GENERATION_PROMPT.txt').read_text(encoding='utf-8')
    if template.format(context=context, question=record['question']) != prompt:
        raise ValueError('Recorded context is not exactly the context used by the first answer.')
    # This replay freezes the plain-format baseline; never silently substitute another format.
    expected = '\n\n'.join(f"[{c['citation_id']}]\n{c['text']}" for c in record['retrieved'])
    if expected != context:
        raise ValueError('Frozen plain evidence body/order/IDs disagree with the original context.')


def effective_prompt(base_prompt):
    return base_prompt.rstrip() + '\n\n' + EVIDENCE_POLICY


def build_payload(record, model, base_prompt=None):
    # Forward the original string. Do not retrieve, summarize, reformat or append evidence.
    data = {'question': record['question'], 'context': record['generation_context'], 'draft': record['answer']}
    return {'model': model, 'temperature': 0, 'max_tokens': MAX_TOKENS,
            'thinking': {'type': 'enabled'}, 'reasoning_effort': 'max',
            'response_format': {'type': 'json_object'},
            'messages': [{'role': 'system', 'content': effective_prompt(REVIEW_PROMPT if base_prompt is None else base_prompt)},
                         {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}]}


def validate_review(value, record):
    prepared, _ = prepare_review(value, record)
    return validate_review_core(prepared, record)


def validate_review_core(value, record, allow_partial=False):
    result = legacy.validate_review(value, record, allow_partial=allow_partial)
    checks = value.get('checks')
    if not isinstance(checks, list) or len(checks) != len(CHECKS):
        raise ValueError('All six explicit checks are required.')
    if any(not isinstance(c, dict) for c in checks) or [c.get('key') for c in checks] != list(CHECKS):
        raise ValueError('Check keys missing, duplicated or out of order.')
    validate_notes(checks, {c['citation_id'] for c in record['retrieved']})
    covered = set()
    for check in checks:
        if check.get('status') not in {'clear', 'issue', 'unconfirmed'}:
            raise ValueError('Invalid check status.')
        note, indices = check.get('note'), check.get('issue_indices')
        if not isinstance(note, str) or not note.strip() or len(note) > 240:
            raise ValueError('Each check requires a bounded nonempty conclusion.')
        if not isinstance(indices, list) or any(type(i) is not int or not 1 <= i <= len(value['issues']) for i in indices):
            raise ValueError('Check references a nonexistent issue.')
        if len(indices) != len(set(indices)):
            raise ValueError('Duplicate issue reference.')
        if (check['status'] == 'clear' and indices) or (check['status'] == 'issue' and not indices):
            raise ValueError('Check status and issue references disagree.')
        covered.update(indices)
    if covered != set(range(1, len(value['issues']) + 1)):
        raise ValueError('An issue is not attached to any check.')
    for issue in value['issues']:
        if issue['kind'] in {'missing_answer', 'missing_condition', 'contradicted', 'unresolved_conflict'} and not issue['evidence']:
            raise ValueError('This type of error requires actual evidence quotes.')
    return {**result, 'checks': checks, 'all_six_checks_returned': True,
            **validate_assessments(value, record)}


def process(record, payload, provider):
    started = time.perf_counter()
    result = {'id': record['id'], 'question': record['question'],
              'original_answer': record['answer'], 'original_answer_sha256': record['answer_sha256'],
              'generation_context_sha256': record['generation_context_sha256'],
              'review_context_sha256': legacy.digest(json.loads(payload['messages'][1]['content'])['context']),
              'review_request_sha256': legacy.digest(json.dumps(payload, ensure_ascii=False, sort_keys=True)),
              'status': 'review_error', 'reviewed_answer': None, 'review': None,
              'usage': None, 'finish_reason': None, 'error_stage': None, 'error_code': None,
              'error': None, 'response_diagnostics': None, 'review_diagnostics': None,
              'validation_adjustments': [],
              'original_citation_check': citation_summary(record['answer'], {c['citation_id'] for c in record['retrieved']}),
              'human_semantic_review_complete': False}
    try:
        if result['review_context_sha256'] != result['generation_context_sha256']:
            raise ValueError('Context changed before review.')
        value, usage, finish = provider(payload)
        result.update(usage=usage, finish_reason=finish)
        if finish != 'stop':
            raise ValueError('Incomplete review response.')
    except legacy.ReviewResponseError as exc:
        result.update(error_stage='provider_response', error_code=exc.code, error=exc.code,
                      usage=exc.usage, finish_reason=exc.diagnostics['finish_reason'],
                      response_diagnostics=exc.diagnostics)
    except urllib.error.HTTPError as exc:
        result.update(error_stage='provider_transport', error_code='http_error', error=f'HTTP {exc.code}')
    except Exception as exc:
        result.update(error_stage='provider_transport_or_input', error_code=type(exc).__name__, error=type(exc).__name__)
    else:
        prepared = None
        try:
            prepared, adjustments = prepare_review(value, record)
            result['validation_adjustments'] = adjustments
            review = validate_review_core(prepared, record)
        except ValueError as exc:
            diagnostic = rejected_diagnostic(value, exc)
            diagnostic.update(validation_feedback(prepared if prepared is not None else value, record, exc))
            result.update(error_stage='review_validation', error_code='invalid_review_contract', error=str(exc),
                          review_diagnostics=diagnostic)
        except Exception as exc:
            wrapped = ValueError(type(exc).__name__)
            diagnostic = rejected_diagnostic(value, wrapped)
            diagnostic.update(validation_feedback(prepared if prepared is not None else value, record, wrapped))
            result.update(error_stage='review_validation', error_code='malformed_review', error=type(exc).__name__,
                          review_diagnostics=diagnostic)
        else:
            if review['has_unconfirmed']:
                result.update(status='review_unconfirmed', review=review)
            else:
                result.update(status='review_' + review['decision'], reviewed_answer=review['answer'], review=review)
    result['review_seconds'] = time.perf_counter() - started
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--review', action='store_true', help='One real review API request per frozen draft; normally four.')
    parser.add_argument('--base-prompt', type=Path,
                        help='Use a user-edited base prompt; snapshot it and append the v6 contract without changing the file.')
    args = parser.parse_args(argv)
    package = verify_package()
    base_prompt = args.base_prompt.read_text(encoding='utf-8-sig') if args.base_prompt else REVIEW_PROMPT
    if not base_prompt.strip():
        raise ValueError('Base prompt must not be blank.')
    system_prompt = effective_prompt(base_prompt)
    run = legacy.read_json(HERE / 'inputs/run.json')
    records = legacy.read_rows(HERE / 'inputs/results.jsonl')
    if not records or len({r['id'] for r in records}) != len(records):
        raise ValueError('Missing or duplicate frozen drafts.')
    for record in records:
        validate_input(record, run)
    api_key = os.getenv('DEEPSEEK_API_KEY') if args.review else None
    if args.review and not api_key:
        raise ValueError('DEEPSEEK_API_KEY is not set; no API calls made.')
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / 'code').mkdir()
    for name in package['files']:
        dest = args.out / 'code' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((HERE / name).read_bytes())
    (args.out / 'code/package_manifest.json').write_bytes((HERE / 'package_manifest.json').read_bytes())
    (args.out / 'effective_base_prompt.txt').write_text(base_prompt, encoding='utf-8')
    (args.out / 'effective_review_prompt.txt').write_text(system_prompt, encoding='utf-8')
    model = run['config']['model']
    meta = {'schema_version': 7, 'kit_version': 6, 'mode': 'review' if args.review else 'dry_run',
            'created_at': datetime.now(timezone.utc).isoformat(), 'model': model,
            'reviewer_prompt_sha256': legacy.digest(system_prompt),
            'base_prompt_sha256': legacy.digest(base_prompt),
            'evidence_policy_sha256': legacy.digest(EVIDENCE_POLICY),
            'base_prompt_override': args.base_prompt is not None, 'review_temperature_requested': 0,
            'review_max_tokens': MAX_TOKENS, 'timeout_seconds': TIMEOUT, 'automatic_retries': 0,
            'thinking_mode_explicitly_set': True, 'review_thinking': 'enabled', 'review_reasoning_effort': 'max',
            'settings_change_from_v5': 'API settings unchanged; evidence-state prompt and response validation added',
            'temperature_note': 'Requested 0 unchanged; thinking mode ignores temperature, non-thinking mode supports it.', 'endpoint': 'https://api.deepseek.com/chat/completions',
            'adapted_run_fingerprint': run['fingerprint'], 'source_arm': run['config']['source_arm'],
            'question_ids': [r['id'] for r in records], 'planned_api_calls': len(records) if args.review else 0,
            'comparison': 'frozen first answer versus one review-and-candidate-revision call',
            'human_semantic_review_complete': False}
    legacy.dump(args.out / 'review_run.json', meta)
    payloads = [build_payload(r, model, base_prompt) for r in records]
    audits = []
    for record, payload in zip(records, payloads):
        data = json.loads(payload['messages'][1]['content'])
        if data['context'] != record['generation_context'] or set(data) != {'question', 'context', 'draft'}:
            raise ValueError('Review payload context/allowlist mismatch.')
        legacy.append_row(args.out / 'requests.jsonl', {'id': record['id'], 'payload': payload})
        audits.append({'id': record['id'], 'generation_context_sha256': record['generation_context_sha256'],
                       'review_context_sha256': legacy.digest(data['context']), 'context_identical': True,
                       'original_answer_sha256': record['answer_sha256'], 'chunks': len(record['retrieved'])})
    legacy.dump(args.out / 'input_verification.json', {'all_contexts_identical': True, 'items': audits})
    outputs = []
    for record, payload in zip(records, payloads):
        if not args.review:
            print(f"{record['id']}: same-context verified; no API request", flush=True)
            continue
        result = process(record, payload, lambda p: legacy.call_provider(p, api_key, TIMEOUT))
        legacy.append_row(args.out / 'reviews.jsonl', result)
        outputs.append(result)
        print(f"{record['id']}: {result['status']} ({result['review_seconds']:.2f}s)", flush=True)
    summary = {'selected_drafts': len(records), 'api_requests_attempted': len(outputs),
               'kept_by_reviewer': sum(r['status'] == 'review_keep' for r in outputs),
               'revised_by_reviewer': sum(r['status'] == 'review_revise' for r in outputs),
               'review_errors': sum(r['status'] == 'review_error' for r in outputs),
               'review_unconfirmed': sum(r['status'] == 'review_unconfirmed' for r in outputs),
               'answer_accuracy': None, 'semantic_citation_accuracy': None,
               'note': 'Evidence states and inspection scope are model declarations, not semantic proof. Errors and unconfirmed reviews have no accepted candidate.'}
    legacy.dump(args.out / 'summary.json', summary)
    readable = ['# 审核前后对照\n\n检查结论是模型候选判断，仍需人工复核。']
    for r in outputs:
        readable.append(f"## {r['id']}\n\n状态：{r['status']}\n\n### 初稿\n\n{r['original_answer']}")
        if r['review']:
            readable.append('### 六项检查与问题\n\n```json\n' + json.dumps(
                {k: r['review'][k] for k in ('checks', 'issues', 'evidence_assessments')}, ensure_ascii=False, indent=2) + '\n```')
            if r['status'] == 'review_unconfirmed':
                readable.append('### 待核实提议（未接受为审核结果）\n\n' + r['review']['answer'])
            else:
                readable.append('### 候选答案\n\n' + r['reviewed_answer'])
        else:
            readable.append('审核失败，候选为空，原稿只作未审核通过的基线保留。\n\n' + str(r['error']))
    (args.out / 'readable_review.md').write_text('\n\n'.join(readable) + '\n', encoding='utf-8')
    print('Output: ' + str(args.out.resolve()))
    return 1 if summary['review_errors'] or summary['review_unconfirmed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
