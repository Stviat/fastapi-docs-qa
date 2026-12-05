"""Conservative display-form lookup with offsets back to unchanged source text."""
import re
from quote_policy import MAX_QUOTE_CHARS

# Deliberately excludes images, nested brackets/URLs and multiline links.
LINK = re.compile(r'(?<!!)\[([^\[\]\n]+)\]\((https?://[^\s()]+)\)')


def display_form(text):
    chars, spans = [], []
    offset, fence, inline = 0, None, None
    for line in text.splitlines(keepends=True):
        opening = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        protected = fence is not None or opening is not None or line.startswith(('    ', '\t'))
        if opening:
            marker = opening.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
        if protected:
            for j, char in enumerate(line):
                chars.append(char); spans.append((offset+j, offset+j+1))
            offset += len(line)
            continue
        # Preserve code and inline-code syntax exactly, including code whitespace.
        end = len(line)
        newline = ''
        if not protected:
            if line.endswith('\r\n'):
                end -= 2; newline = '\n'
            elif line.endswith('\n'):
                end -= 1; newline = '\n'
            if newline and inline is None and '`' not in line:
                while end and line[end-1] in ' \t':
                    end -= 1
        links = {} if protected else {m.start(): m for m in LINK.finditer(line[:end])}
        pos = 0
        while pos < end:
            if line[pos] == '`':
                run = len(re.match(r'`+', line[pos:]).group())
                inline = None if inline == run else run if inline is None else inline
                for j in range(pos, pos+run):
                    chars.append(line[j]); spans.append((offset+j, offset+j+1))
                pos += run
                continue
            match = links.get(pos) if inline is None else None
            if match:
                label = match.group(1)
                for j, char in enumerate(label):
                    start = match.start() if j == 0 else match.start(1)+j
                    stop = match.end() if j == len(label)-1 else match.start(1)+j+1
                    chars.append(char); spans.append((offset+start, offset+stop))
                pos = match.end()
            else:
                chars.append(line[pos]); spans.append((offset+pos, offset+pos+1)); pos += 1
        if newline:
            chars.append('\n'); spans.append((offset+end, offset+len(line)))
        offset += len(line)
    return ''.join(chars), spans


def restore_excerpt(excerpt, source, limit):
    """Restore only a unique display-equivalent span, never search another source."""
    if not isinstance(excerpt, str) or not excerpt or not isinstance(source, str):
        return None
    if excerpt in source:
        return None
    needle, _ = display_form(excerpt)
    haystack, mapping = display_form(source)
    if not needle:
        return None
    start = haystack.find(needle)
    if start < 0 or haystack.find(needle, start+1) >= 0:
        return None
    a, b = mapping[start][0], mapping[start+len(needle)-1][1]
    restored = source[a:b]
    if len(restored) > limit or display_form(restored)[0] != needle:
        return None
    return restored, [a, b]


def restore_review_excerpts(value, record, changes):
    sources = {c['citation_id']: c['text'] for c in record['retrieved']}
    def restore(item, key, source, path, limit):
        found = restore_excerpt(item.get(key), source, limit)
        if found:
            restored, span = found
            changes.append({'path': path, 'operation': 'restore_unique_original_span',
                            'before': item[key], 'after': restored, 'source_span': span})
            item[key] = restored
    for group in ('issues', 'evidence_assessments'):
        items = value.get(group)
        if not isinstance(items, list):
            continue
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            prefix = f'{group}[{i}]'
            restore(item, 'draft_excerpt', record['answer'], prefix+'.draft_excerpt', 4000)
            if group == 'evidence_assessments' and isinstance(value.get('answer'), str):
                restore(item, 'answer_excerpt', value['answer'], prefix+'.answer_excerpt', 6000)
            refs = item.get('evidence')
            if isinstance(refs, list):
                for j, ref in enumerate(refs):
                    if isinstance(ref, dict) and isinstance(ref.get('id'), str) and ref['id'] in sources:
                        restore(ref, 'quote', sources[ref['id']], prefix+f'.evidence[{j}].quote', MAX_QUOTE_CHARS)
