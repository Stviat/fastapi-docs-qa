"""OpenAI-format transport; provider credentials never enter persisted payloads."""
import json
from urllib.parse import urlsplit
import requests


def review_payload(payload, effort, model_info, base_url):
    value = dict(payload)
    # Legacy builders have a fixed effort enum. Adapt before run_stage hashes the
    # request, so initial requests and recovery requests record the actual choice.
    value.pop('reasoning_effort', None)
    if effort is not None:
        value['reasoning_effort'] = effort
    if urlsplit(base_url).hostname != 'api.deepseek.com':
        value.pop('thinking', None)
    limit = model_info.get('max_output_tokens')
    if limit:
        value['max_tokens'] = min(value.get('max_tokens',limit), limit)
    return value


def call_review(payload, key, base_url, timeout, legacy):
    response = requests.post(base_url+'/chat/completions', json=payload,
        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},
        timeout=(10,timeout), allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError('provider_http_'+str(response.status_code))
    result = response.json()
    choice = result['choices'][0]
    text = choice['message'].get('content')
    diagnostics = {'finish_reason':choice.get('finish_reason'),
        'content_is_string':isinstance(text,str),
        'content_characters':len(text) if isinstance(text,str) else None,
        'content_blank':not text.strip() if isinstance(text,str) else None,
        'content_sha256':legacy.digest(text) if isinstance(text,str) else None}
    usage = result.get('usage')
    if choice.get('finish_reason') != 'stop':
        raise legacy.ReviewResponseError('review_output_not_complete',diagnostics,usage)
    if not isinstance(text,str) or not text.strip():
        raise legacy.ReviewResponseError('review_output_empty',diagnostics,usage)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        diagnostics.update(json_error_line=exc.lineno,json_error_column=exc.colno)
        raise legacy.ReviewResponseError('review_json_invalid',diagnostics,usage) from None
    return value,usage,choice.get('finish_reason')
