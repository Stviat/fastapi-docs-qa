"""Deterministic finding-ID normalization and visible local-uncertainty checks."""
import copy
from review_format import ContractError


def error(code, path, message):
    raise ContractError(code, path, message)


def normalize_branch(value, stage):
    """Relabel unique IDs and exact links only; never infer missing/ambiguous links."""
    result=copy.deepcopy(value)
    if not isinstance(result,dict) or not isinstance(result.get('findings'),list) or not isinstance(result.get('checks'),list):
        return result,[]  # Core schema validation owns these errors.
    ids=[]
    for i,f in enumerate(result['findings']):
        if not isinstance(f,dict):return result,[]
        old=f.get('id')
        if not isinstance(old,str) or not old.strip() or len(old)>128:
            error('invalid_finding_id',f'findings[{i}].id','Use a unique nonempty string ID, at most 128 characters.')
        if old in ids:error('duplicate_finding_id',f'findings[{i}].id','Duplicate IDs are ambiguous; cannot normalize.')
        ids.append(old)
    mapping={old:stage+str(i+1) for i,old in enumerate(ids)}
    for i,c in enumerate(result['checks']):
        if not isinstance(c,dict):return result,[]
        links=c.get('finding_ids')
        if not isinstance(links,list) or any(not isinstance(x,str) or x not in mapping for x in links):
            error('invalid_finding_links',f'checks[{i}].finding_ids','Links must exactly match a unique original finding ID; no positional guessing.')
        if len(set(links))!=len(links):
            error('invalid_finding_links',f'checks[{i}].finding_ids','Duplicate links are not normalized away.')
    changes=[]
    if any(k!=v for k,v in mapping.items()):
        changes=[{'operation':'normalize_finding_ids','stage':stage,'mapping':mapping,
                  'text_and_evidence_changed':False}]
        for f in result['findings']:f['id']=mapping[f['id']]
        for c in result['checks']:c['finding_ids']=[mapping[x] for x in c['finding_ids']]
    return result,changes


def validate_partial(result, resolutions, original_findings):
    """Validate explicit uncertainty links, not whether the interpretation is true."""
    assessments=result['evidence_assessments']
    pending={i:a for i,a in enumerate(assessments,1) if a['state']=='unconfirmed'}
    if bool(pending)!=(result['decision']=='partial'):
        error('partial_decision_required','decision','Use partial iff final evidence_assessments contain unconfirmed; never report it as keep/revise.')
    for i,a in pending.items():
        excerpt=a['answer_excerpt']
        if not excerpt or not excerpt.startswith('【待确认】') or a['missing_information'] not in excerpt:
            error('missing_visible_uncertainty',f'evidence_assessments[{i-1}].answer_excerpt',
                  'Provide a verbatim answer passage beginning 【待确认】 and containing this item\'s exact missing_information; do not hide uncertainty only in JSON.')
    for i,r in enumerate(resolutions):
        if r['disposition']=='unresolved':
            index=r.get('assessment_index')
            if type(index) is not int or index not in pending:
                error('unresolved_assessment_link',f'finding_resolutions[{i}].assessment_index','Link unresolved finding to a 1-based unconfirmed assessment.')
        elif original_findings[r['finding_id']]['state']=='unconfirmed' and not r['evidence']:
            error('unconfirmed_resolution_needs_evidence',f'finding_resolutions[{i}].evidence',
                  'Resolving an unconfirmed finding requires checked original source quotes; do not silently clear it.')
    return [{'assessment_index':i,'claim':a['claim'],'missing_information':a['missing_information'],
             'answer_excerpt':a['answer_excerpt'],
             'finding_ids':[r['finding_id'] for r in resolutions if r.get('assessment_index')==i and r['disposition']=='unresolved']}
            for i,a in pending.items()]
