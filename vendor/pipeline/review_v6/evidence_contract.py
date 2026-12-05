"""Structural evidence-state contract; deliberately not a semantic judge."""
from review_format import citation_ids, ContractError
from quote_policy import quote_errors

STATES = {'supported', 'conflicting', 'absent', 'unconfirmed'}
ACTIONS = {
    'supported': {'retain', 'repair'},
    'conflicting': {'retain', 'report_conflict'},
    'absent': {'retain', 'state_gap'},
    'unconfirmed': {'defer'},
}
KIND_STATES = {
    'missing_answer': {'supported'},
    'missing_condition': {'supported'},
    'contradicted': {'supported'},
    'unresolved_conflict': {'conflicting'},
    'insufficient_evidence': {'absent'},
    'unsupported': {'supported', 'absent'},
    'irrelevant': {'supported', 'absent'},
}


def bounded_text(value, name, limit, allow_empty=False):
    if not isinstance(value, str) or len(value) > limit or (not allow_empty and not value.strip()):
        raise ValueError('Invalid assessment field: ' + name)


def validate_assessments(value, record):
    assessments = value.get('evidence_assessments')
    if not isinstance(assessments, list) or not assessments:
        raise ValueError('Nonempty claim-level evidence_assessments required, including for keep.')
    sources = {c['citation_id']: c['text'] for c in record['retrieved']}
    covered = set()
    states = []
    for assessment_index, item in enumerate(assessments):
        path = f'evidence_assessments[{assessment_index}]'
        if not isinstance(item, dict):
            raise ValueError('Assessment must be an object.')
        state, action = item.get('state'), item.get('action')
        if not isinstance(state, str) or state not in STATES or action not in ACTIONS[state]:
            raise ValueError('Evidence state/action mismatch.')
        states.append(state)
        bounded_text(item.get('claim'), 'claim', 800)
        bounded_text(item.get('basis'), 'basis', 400)
        bounded_text(item.get('draft_excerpt'), 'draft_excerpt', 4000, allow_empty=True)
        if item['draft_excerpt'] and item['draft_excerpt'] not in record['answer']:
            raise ContractError('nonverbatim_draft_excerpt', path+'.draft_excerpt', 'Assessment draft excerpt is not verbatim.')
        checked = item.get('checked_ids')
        if (not isinstance(checked, list) or any(not isinstance(cid, str) or cid not in sources for cid in checked)
                or len(checked) != len(set(checked))):
            raise ContractError('invalid_checked_ids', path+'.checked_ids', 'Invalid checked_ids.')
        # Records the model's declared inspection scope, NOT proof that it read correctly.
        if state != 'unconfirmed' and set(checked) != set(sources):
            raise ContractError('incomplete_checked_ids', path+'.checked_ids', 'A confirmed evidence state requires declared full-context inspection.')
        refs = item.get('evidence')
        if not isinstance(refs, list):
            raise ValueError('Assessment evidence must be an array.')
        pairs = set()
        for ref_index, ref in enumerate(refs):
            if not isinstance(ref, dict) or not isinstance(ref.get('id'), str) or ref['id'] not in sources:
                raise ContractError('unknown_source_id', path+f'.evidence[{ref_index}].id', 'Unknown assessment evidence ID.')
            errors = quote_errors(ref.get('quote'), None, path+f'.evidence[{ref_index}].quote')
            if errors:
                error = errors[0]
                raise ContractError(error['code'], error['field_path'], error['message'])
            if ref['quote'] not in sources[ref['id']] or ref['id'] not in checked:
                raise ContractError('nonverbatim_or_unchecked_quote', path+f'.evidence[{ref_index}].quote', 'Assessment quote must be verbatim and from a checked source.')
            pair = (ref['id'], ref['quote'])
            if pair in pairs:
                raise ValueError('Duplicate assessment quote.')
            pairs.add(pair)
        if state == 'supported' and not pairs:
            raise ValueError('Supported claims require evidence.')
        # Both sides can legitimately occur in the same chunk.
        if state == 'conflicting' and len(pairs) < 2:
            raise ValueError('A conflict requires two distinct source excerpts.')
        bounded_text(item.get('missing_information'), 'missing_information', 400, allow_empty=True)
        if state in {'absent', 'unconfirmed'} and not item['missing_information'].strip():
            raise ValueError('Specify the missing or unconfirmed proposition.')
        if state in {'supported', 'conflicting'} and item['missing_information']:
            raise ValueError('Split missing propositions into their own assessment.')
        indices = item.get('issue_indices')
        if (not isinstance(indices, list) or any(type(i) is not int or not 1 <= i <= len(value['issues']) for i in indices)
                or len(indices) != len(set(indices))):
            raise ValueError('Invalid assessment issue links.')
        if action in {'retain', 'defer'} and indices:
            raise ValueError('Retained or unconfirmed assessments cannot claim confirmed repairs.')
        if action not in {'retain', 'defer'} and not indices:
            raise ValueError('A repair must identify a confirmed issue.')
        for idx in indices:
            if idx in covered:
                raise ValueError('Each issue must have exactly one evidence-state assessment.')
            issue = value['issues'][idx - 1]
            if state not in KIND_STATES[issue['kind']]:
                raise ValueError('Issue kind and evidence state disagree.')
            if not {(r['id'], r['quote']) for r in issue['evidence']} <= pairs:
                raise ValueError('Issue evidence must be included in its assessment.')
            covered.add(idx)
        excerpt = item.get('answer_excerpt')
        bounded_text(excerpt, 'answer_excerpt', 6000, allow_empty=(action == 'defer'))
        if excerpt and excerpt not in value['answer']:
            raise ContractError('nonverbatim_answer_excerpt', path+'.answer_excerpt', 'Assessment answer excerpt is not in the proposed answer.')
        found = set(citation_ids(excerpt))
        if action == 'repair' and not any(cid in found for cid, quote in pairs):
            raise ContractError('missing_local_repair_citation', path+'.answer_excerpt', 'Evidence-based repair must locate a cited answer passage.')
        if action == 'report_conflict' and any(cid not in found for cid, quote in pairs):
            raise ContractError('missing_local_conflict_citation', path+'.answer_excerpt', 'Conflict answer passage must cite both sides.')
    if covered != set(range(1, len(value['issues']) + 1)):
        raise ValueError('Every issue needs an evidence-state assessment.')
    has_unconfirmed = 'unconfirmed' in states
    if has_unconfirmed != any(c['status'] == 'unconfirmed' for c in value['checks']):
        raise ValueError('Unconfirmed assessments must be explicit in checks.')
    return {'evidence_assessments': assessments,
            'evidence_state_counts': {s: states.count(s) for s in sorted(STATES)},
            'has_unconfirmed': has_unconfirmed,
            'semantic_coverage_verified': False}
