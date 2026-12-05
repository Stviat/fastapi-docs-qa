"""Check declared source identifiers in notes; never infer semantic coverage."""
import re
import unicodedata

from review_format import ContractError

# Notes use prose IDs (S1, S1/S2, S1×S2) as well as bracketed citations.
# ASCII token boundaries avoid treating AWS3 or variable_S1 as citations.
TOKEN = re.compile(r'(?<![A-Za-z0-9_])[sS]([+-]?[0-9]+(?:\.[0-9]+)?)(?![A-Za-z0-9_])')
POSITIVE_INTEGER = re.compile(r'[1-9][0-9]*\Z')
NO_RELATED = '无相关片段'


def note_errors(checks, source_ids):
    errors = []
    if not isinstance(checks, list):
        return errors  # Existing core owns the checks schema.
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            continue
        note = check.get('note')
        path = f'checks[{index}].note'
        if not isinstance(note, str) or not note.strip() or len(note) > 240:
            errors.append({'code':'invalid_check_note', 'field_path':path,
                           'message':'note must be nonempty text of at most 240 characters.'})
            continue
        normalized = unicodedata.normalize('NFKC', note)
        matches = list(TOKEN.finditer(normalized))
        if not matches and NO_RELATED not in normalized:
            errors.append({'code':'missing_note_source_ids', 'field_path':path,
                           'message':'List the actual compared source IDs (e.g. S1/S2). If genuinely no relevant source exists, explicitly state 无相关片段. Do not invent IDs.'})
        for match in matches:
            raw = match.group(1)
            if not POSITIVE_INTEGER.fullmatch(raw):
                errors.append({'code':'invalid_note_source_id', 'field_path':path,
                               'source_id':match.group(0),
                               'message':'Use S followed by a positive integer without leading zeros.'})
            elif 'S'+raw not in source_ids:
                errors.append({'code':'unknown_note_source_id', 'field_path':path,
                               'source_id':'S'+raw,
                               'message':'The source ID in note does not exist in this question context.'})
    return errors


def validate_notes(checks, source_ids):
    errors = note_errors(checks, source_ids)
    if errors:
        first = errors[0]
        raise ContractError(first['code'], first['field_path'], first['message'])
