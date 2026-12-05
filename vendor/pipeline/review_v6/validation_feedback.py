"""Collect independent field errors in one pass; the existing core remains authoritative."""
from review_format import canonical_id, citation_ids
from excerpt_format import restore_excerpt
from quote_policy import quote_errors, MAX_QUOTE_CHARS
from note_contract import note_errors

MAX_FEEDBACK_ERRORS = 128


def validation_feedback(value, record, exception):
    errors = []
    sources = {c['citation_id']:c['text'] for c in record['retrieved']}

    def add(code, path, message, **details):
        error = {'code':code, 'field_path':path, 'message':message, **details}
        if not any(e['code']==code and e['field_path']==path for e in errors):
            errors.append(error)

    def text_field(item, key, path, limit=None, allow_empty=False, source=None):
        text = item.get(key)
        if not isinstance(text,str) or (not allow_empty and not text.strip()):
            add('invalid_text',path,'Expected '+('a string.' if allow_empty else 'a nonempty string.'))
            return
        if limit is not None and len(text)>limit:
            add('text_too_long',path,f'Text has {len(text)} characters; maximum is {limit}.',
                actual_length=len(text),maximum_length=limit)
        if text and isinstance(source,str) and text not in source:
            if restore_excerpt(text,source,limit or max(len(text),len(source))) is None:
                add('nonverbatim_'+key,path,'Must be a continuous verbatim span; do not paraphrase, change punctuation or use ellipses.')

    if not isinstance(value,dict):
        add('invalid_review_type','$','Expected a JSON object.')
    else:
        for error in note_errors(value.get('checks'), set(sources)):
            details = {k:v for k,v in error.items() if k not in ('code','field_path','message')}
            add(error['code'], error['field_path'], error['message'], **details)
        answer=value.get('answer')
        text_field(value,'answer','answer')
        if isinstance(answer,str):
            for cid in citation_ids(answer):
                if cid not in sources:
                    add('unknown_answer_citation','answer','Citation is absent from this context.',source_id=cid)
        for group in ('issues','evidence_assessments'):
            entries=value.get(group)
            if not isinstance(entries,list):
                add('invalid_array',group,'Expected an array.');continue
            if group=='evidence_assessments' and not entries:
                add('empty_assessments',group,'At least one evidence assessment is required.')
            for i,item in enumerate(entries):
                prefix=f'{group}[{i}]'
                if not isinstance(item,dict):
                    add('invalid_object',prefix,'Expected an object.');continue
                allow_empty=(item.get('kind') in ('insufficient_evidence','missing_answer')) if group=='issues' else True
                text_field(item,'draft_excerpt',prefix+'.draft_excerpt',4000 if group=='evidence_assessments' else None,
                           allow_empty=allow_empty,source=record['answer'])
                checked=None
                if group=='issues':
                    text_field(item,'reason',prefix+'.reason')
                else:
                    for key,limit in (('claim',800),('basis',400),('missing_information',400)):
                        text_field(item,key,prefix+'.'+key,limit,allow_empty=key=='missing_information')
                    text_field(item,'answer_excerpt',prefix+'.answer_excerpt',6000,
                               allow_empty=item.get('action')=='defer',source=answer)
                    ids=item.get('checked_ids')
                    if not isinstance(ids,list):
                        add('checked_ids_not_array',prefix+'.checked_ids','checked_ids must be an array.')
                    else:
                        checked=set()
                        for j,cid in enumerate(ids):
                            canonical=canonical_id(cid)
                            if canonical is None:
                                add('invalid_id_format',prefix+f'.checked_ids[{j}]','Use an unambiguous S ID or positive integer.')
                            elif canonical not in sources:
                                add('unknown_source_id',prefix+f'.checked_ids[{j}]','ID is not in this context.',source_id=canonical)
                            else:checked.add(canonical)
                        if item.get('state')!='unconfirmed' and checked!=set(sources):
                            add('incomplete_checked_ids',prefix+'.checked_ids','Confirmed state requires full-context inspection.',
                                missing_ids=sorted(set(sources)-checked))
                refs=item.get('evidence')
                if not isinstance(refs,list):
                    add('invalid_evidence_array',prefix+'.evidence','Evidence must be an array.');continue
                for j,ref in enumerate(refs):
                    refpath=prefix+f'.evidence[{j}]'
                    if not isinstance(ref,dict):
                        add('invalid_evidence_object',refpath,'Expected an object.');continue
                    cid=canonical_id(ref.get('id'))
                    if cid is None:
                        add('invalid_id_format',refpath+'.id','Use an unambiguous S ID or positive integer.')
                    elif cid not in sources:
                        add('unknown_source_id',refpath+'.id','ID is not in this context.',source_id=cid)
                    elif checked is not None and cid not in checked:
                        add('unchecked_source',refpath+'.id','Evidence ID is absent from declared checked_ids.',source_id=cid)
                    quote=ref.get('quote')
                    for error in quote_errors(quote,sources.get(cid),refpath+'.quote'):
                        if error['code']=='nonverbatim_quote':
                            # A unique supported display normalization is not an error.
                            if restore_excerpt(quote,sources[cid],MAX_QUOTE_CHARS) is not None:continue
                            error['exact_matches']=[key for key,text in sources.items() if quote in text]
                            error['claimed_id']=cid
                        add(error.pop('code'),error.pop('field_path'),error.pop('message'),**error)
    primary={'code':getattr(exception,'code','invalid_review_contract'),
             'field_path':getattr(exception,'path',None), 'message':str(exception)[:1000]}
    if not any(e['field_path']==primary['field_path'] and e['code']==primary['code'] for e in errors):
        errors.insert(0,primary)
    return {'validation_errors':errors[:MAX_FEEDBACK_ERRORS], 'validation_error_count':len(errors),
            'validation_errors_truncated':len(errors)>MAX_FEEDBACK_ERRORS,
            'validation_error_scope':'Independent field/type/length/ID/source/excerpt checks plus the primary core error. Cross-field state/issue relations remain enforced by the full core validator.'}
