"""300 characters is a generation target; exact source quotes have a bounded allowance."""
PREFERRED_QUOTE_CHARS = 300
MAX_QUOTE_CHARS = 4000


def quote_errors(quote, source, path):
    errors = []
    if not isinstance(quote, str) or not quote.strip():
        return [{'code':'invalid_quote', 'field_path':path, 'message':'Quote must be a nonempty string.'}]
    if len(quote) > MAX_QUOTE_CHARS:
        errors.append({'code':'quote_too_long', 'field_path':path,
                       'message':f'Quote has {len(quote)} characters; hard limit is {MAX_QUOTE_CHARS}.',
                       'actual_length':len(quote), 'maximum_length':MAX_QUOTE_CHARS})
    if source is not None and quote not in source:
        errors.append({'code':'nonverbatim_quote', 'field_path':path,
                       'message':'Quote is not a continuous verbatim span of the specified source.'})
    return errors
