"""Citation compatibility and bounded diagnostics, never semantic repair."""
import copy
import hashlib
import json
import re
from excerpt_format import restore_review_excerpts
from quote_policy import PREFERRED_QUOTE_CHARS, MAX_QUOTE_CHARS

MARKER = re.compile(r'\[S[0-9]+\]|［S[0-9]+］')
TRAILING = re.compile(r'[ \t]*[。.!！？?；;，,：:]?[ \t]*(?:(?:\[S[0-9]+\]|［S[0-9]+］)[ \t]*)+')
MAX_DIAGNOSTIC_CHARS = 262144
TOP_FIELDS = {'decision', 'checks', 'issues', 'answer', 'evidence_assessments'}


class ContractError(ValueError):
    def __init__(self, code, path, message):
        super().__init__(message)
        self.code, self.path = code, path


def citation_ids(text):
    """Return canonical bare IDs, preserving first occurrence; never rewrite text."""
    return list(dict.fromkeys(x[1:-1] for x in MARKER.findall(text)))


def canonical_id(value):
    if type(value) is int and value > 0:
        return 'S'+str(value)
    if not isinstance(value, str):
        return None
    if re.fullmatch(r'[1-9][0-9]*', value):
        return 'S'+value
    if re.fullmatch(r'S[0-9]+', value):
        return value
    if MARKER.fullmatch(value):
        return value[1:-1]
    return None


def citation_summary(text, sources):
    ids = citation_ids(text)
    return {'citation_ids_used': ['['+cid+']' for cid in ids],
            'fullwidth_occurrences': sum(x.startswith('［') for x in MARKER.findall(text)),
            'unknown_ids': [cid for cid in ids if cid not in sources]}


def prepare_review(value, record):
    """Normalize only ID fields and unambiguous adjacent citation locations."""
    value = copy.deepcopy(value)
    changes = []
    if not isinstance(value, dict):
        return value, changes
    sources = {c['citation_id'] for c in record['retrieved']}
    assessments = value.get('evidence_assessments')
    groups = [('issues', value.get('issues')), ('evidence_assessments', assessments)]
    for group, entries in groups:
        if not isinstance(entries, list):
            continue
        for i, item in enumerate(entries):
            if not isinstance(item, dict):
                continue
            if group == 'evidence_assessments':
                path = f'{group}[{i}].checked_ids'
                checked = item.get('checked_ids')
                if not isinstance(checked, list):
                    raise ContractError('checked_ids_not_array', path, 'checked_ids must be an array.')
                normalized = []
                for j, cid in enumerate(checked):
                    canonical = canonical_id(cid)
                    if canonical is None:
                        raise ContractError('invalid_id_format', f'{path}[{j}]', 'Expected S1, [S1], ［S1］, a positive integer or its decimal string.')
                    if canonical not in sources:
                        raise ContractError('unknown_source_id', f'{path}[{j}]', 'ID is not present in this context.')
                    if canonical not in normalized:
                        normalized.append(canonical)
                if normalized != checked:
                    changes.append({'path':path,'operation':'canonicalize_and_deduplicate_ids',
                                    'before':checked,'after':normalized})
                    item['checked_ids'] = normalized
            refs = item.get('evidence')
            if isinstance(refs, list):
                for j, ref in enumerate(refs):
                    if not isinstance(ref, dict):
                        continue
                    cid = ref.get('id')
                    canonical = canonical_id(cid)
                    if canonical in sources and canonical != cid:
                        changes.append({'path':f'{group}[{i}].evidence[{j}].id',
                                        'operation':'canonicalize_id','before':cid,'after':canonical})
                        ref['id'] = canonical
    restore_review_excerpts(value, record, changes)
    source_texts = {c['citation_id']:c['text'] for c in record['retrieved']}
    for group, entries in groups:
        if not isinstance(entries, list):
            continue
        for i, item in enumerate(entries):
            if not isinstance(item, dict) or not isinstance(item.get('evidence'), list):
                continue
            for j, ref in enumerate(item['evidence']):
                if not isinstance(ref, dict):
                    continue
                quote, cid = ref.get('quote'), ref.get('id')
                if (isinstance(quote, str) and isinstance(cid, str) and cid in source_texts
                        and PREFERRED_QUOTE_CHARS < len(quote) <= MAX_QUOTE_CHARS
                        and quote in source_texts[cid]):
                    changes.append({'path':f'{group}[{i}].evidence[{j}].quote',
                                    'operation':'accept_bounded_verbatim_quote',
                                    'source_id':cid,'characters':len(quote),
                                    'preferred_limit':PREFERRED_QUOTE_CHARS,'hard_limit':MAX_QUOTE_CHARS,
                                    'text_changed':False, 'reference_count_changed':False})
    answer = value.get('answer')
    if isinstance(answer, str) and isinstance(assessments, list):
        for i, item in enumerate(assessments):
            if not isinstance(item, dict) or item.get('action') not in {'repair','report_conflict'}:
                continue
            excerpt, refs = item.get('answer_excerpt'), item.get('evidence')
            if not isinstance(excerpt, str) or not excerpt or not isinstance(refs, list):
                continue
            wanted = {r['id'] for r in refs if isinstance(r,dict) and isinstance(r.get('id'),str)}
            def enough(part):
                found=set(citation_ids(part))
                return bool(wanted & found) if item['action']=='repair' else bool(wanted) and wanted <= found
            if enough(excerpt):
                continue
            # Repeated text is ambiguous. Never search elsewhere for a convenient citation.
            start=answer.find(excerpt)
            if start < 0 or answer.find(excerpt, start+1) >= 0:
                continue
            end=start+len(excerpt)
            match=TRAILING.match(answer,end)
            if not match:
                continue
            extended=answer[start:match.end()]
            if len(extended)<=6000 and enough(extended):
                item['answer_excerpt']=extended
                changes.append({'path':f'evidence_assessments[{i}].answer_excerpt',
                    'operation':'include_immediately_adjacent_citations',
                    'before':excerpt,'after':extended})
    return value, changes


def rejected_diagnostic(value, exc):
    """Keep visible review fields only, explicitly quarantined and size bounded."""
    def clean(x):
        if isinstance(x,dict):
            return {k:clean(v) for k,v in x.items()
                    if k.lower() not in {'reasoning_content','reasoning','analysis','api_key','authorization'}}
        if isinstance(x,list):
            return [clean(v) for v in x]
        return x
    visible = clean({k:v for k,v in value.items() if k in TOP_FIELDS}) if isinstance(value,dict) else None
    serialized=json.dumps(visible,ensure_ascii=False)
    bounded=len(serialized)<=MAX_DIAGNOSTIC_CHARS
    return {'accepted':False, 'error_code':getattr(exc,'code','invalid_review_contract'),
            'field_path':getattr(exc,'path',None), 'message':str(exc)[:1000],
            'visible_review':visible if bounded else None,
            'visible_review_prefix':None if bounded else serialized[:MAX_DIAGNOSTIC_CHARS],
            'characters':len(serialized),'truncated':not bounded,
            'sha256':hashlib.sha256(serialized.encode('utf-8')).hexdigest(),
            'note':'Diagnostic only. Never used as an accepted answer.'}
