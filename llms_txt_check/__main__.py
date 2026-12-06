import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit


Entry = dict[str, Any]
Diagnostic = tuple[int, str, str, str]
ResolvedLink = tuple[int, str, str]
LintResult = tuple[list[Diagnostic], list[ResolvedLink], int, int, str]


def valid_url(value: object, allow_query: bool = True) -> bool:
    if not isinstance(value, str) or not value or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return False
    try:
        value.encode('utf-8', errors='strict')
        p = urlsplit(value)
        port = p.port
        return (p.scheme.lower() in ('http', 'https') and bool(p.hostname)
                and p.username is None and p.password is None
                and (port is None or 1 <= port <= 65535)
                and (allow_query or not (p.query or p.fragment)))
    except (UnicodeError, ValueError):
        return False


def parsable_link(value: str) -> bool:
    """True when a link destination parses as a URL.

    An http(s) URL also needs a host and a port in range. Other schemes
    (mailto:, for example) only need to parse.
    """
    try:
        p = urlsplit(value)
        port = p.port
    except ValueError:
        return False
    if p.scheme.lower() in ('http', 'https'):
        return bool(p.hostname) and (port is None or 1 <= port <= 65535)
    return True


def load_manifest(raw: bytes, base: Path) -> list[tuple[Entry, str, bool]]:
    entries = json.loads(raw.decode('utf-8'))
    if not isinstance(entries, list) or not entries:
        raise ValueError('manifest must be a non-empty list')
    result = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {'path', 'fetched_from', 'page_urls'}:
            raise ValueError('invalid manifest entry')
        path = entry.get('path')
        if not isinstance(path, str) or not path:
            raise ValueError('invalid path')
        try:
            path.encode('utf-8', errors='strict')
        except UnicodeError:
            raise ValueError('invalid path') from None
        if 'fetched_from' in entry and not valid_url(entry['fetched_from'], False):
            raise ValueError('invalid fetched_from')
        if 'page_urls' in entry and (not isinstance(entry['page_urls'], list) or
                                      not all(valid_url(url) for url in entry['page_urls'])):
            raise ValueError('invalid page_urls')
        file_path = base / path
        if not file_path.is_file():
            raise ValueError('target is not a regular file')
        data = file_path.read_bytes()
        text = data.decode('utf-8')
        result.append((entry, text, data.startswith(b'\xef\xbb\xbf')))
    return result


def lint(entry: Entry, text: str, bom: bool) -> LintResult:
    diagnostics: list[Diagnostic] = []
    links: list[tuple[int, str]] = []
    def emit(line: int, code: str, severity: str, message: str) -> None:
        diagnostics.append((line, code, severity, message))
    if bom:
        emit(1, 'bom-present', 'info', 'leading UTF-8 BOM stripped')
        text = text[1:]
    lh_text = text
    normalized = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = normalized.split('\n')
    if normalized.endswith('\n'):
        lines.pop()
    first = None
    first_h1 = False
    h1 = sections = 0
    in_section = has_item = seen_base = detail = False
    quote_open = False
    quote_finished = False
    base = None
    fence = None
    for number, line in enumerate(lines, 1):
        if first is None and line.strip():
            first = number
            m = re.match(r'^[ ]{0,3}(#{1,6})(?:[ \t]+(.*)|[ \t]*)$', line)
            first_h1 = bool(m and len(m.group(1)) == 1 and re.sub(r'(?:^|[ \t]+)#+[ \t]*$', '', m.group(2) or '').strip())
        if fence:
            if re.match(r'^[ ]{0,3}' + re.escape(fence[0]) + '{' + str(fence[1]) + r',}[ \t]*$', line):
                fence = None
            continue
        fm = re.match(r'^[ ]{0,3}(`{3,}|~{3,})', line)
        if fm:
            # A fenced block is opaque: its lines are never headings, links
            # or Base URL lines, in the top section and in file-list sections.
            fence = (fm.group(1)[0], len(fm.group(1)))
            if in_section:
                if has_item:
                    emit(number, 'unexpected-section-content', 'warn', 'unexpected non-list content after file-list items')
            else:
                if h1:
                    detail = True
                quote_finished = quote_finished or quote_open
                quote_open = False
            continue
        heading = re.match(r'^[ ]{0,3}(#{1,6})(?:[ \t]+(.*)|[ \t]*)$', line)
        if heading:
            level = len(heading.group(1))
            title = re.sub(r'(?:^|[ \t]+)#+[ \t]*$', '', heading.group(2) or '').strip()
            quote_finished = quote_finished or quote_open
            quote_open = False
            if level == 1:
                if not title:
                    emit(number, 'empty-heading', 'error', 'H1 heading title must not be empty')
                else:
                    h1 += 1
                    if h1 > 1:
                        emit(number, 'multiple-h1', 'error', 'file must contain only one H1 heading')
            elif level == 2:
                if not title:
                    emit(number, 'empty-heading', 'error', 'H2 heading title must not be empty')
                else:
                    in_section, has_item = True, False
                    sections += 1
                    if title.lower() == 'optional':
                        emit(number, 'optional-section-legacy', 'info', '## Optional has no special meaning since v2')
            elif in_section:
                emit(number, 'unexpected-section-content', 'warn', 'H3+ subheadings are only allowed in the top details section')
            elif h1:
                detail = True
            continue
        bm = re.match(r'^[ ]{0,3}Base URL:(.*)$', line)
        if bm:
            quote_finished = quote_finished or quote_open
            quote_open = False
            if in_section:
                emit(number, 'base-url-outside-top', 'error', 'Base URL: is only allowed in the top section')
            elif seen_base:
                emit(number, 'duplicate-base-url', 'error', 'duplicate Base URL: in top section')
            else:
                seen_base = True
                raw = bm.group(1).strip()
                if not valid_url(raw, False):
                    emit(number, 'base-url-invalid', 'error', 'Base URL: must be an absolute http(s) URL without query or fragment')
                else:
                    p = urlsplit(raw)
                    base = urlunsplit((p.scheme, p.netloc, p.path if p.path.endswith('/') else p.path + '/', '', ''))
                    if detail:
                        emit(number, 'base-url-order', 'warn', 'Base URL: should appear before top-section detail blocks')
            continue
        if not line.strip():
            if quote_open:
                quote_finished = True
            quote_open = False
            continue
        if not in_section:
            if h1:
                if re.match(r'^[ ]{0,3}>', line) and not seen_base and not quote_finished and (quote_open or not detail):
                    quote_open = True
                else:
                    if quote_open:
                        quote_finished = True
                    quote_open = False
                    detail = True
            continue
        if re.match(r'^[ ]{0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,})$', line):
            continue
        item = re.match(r'^[ ]{0,3}[-*+][ \t]+(.*)$', line)
        if not item:
            if has_item:
                emit(number, 'unexpected-section-content', 'warn', 'unexpected non-list content after file-list items')
            continue
        has_item = True
        body = item.group(1).lstrip(' \t')
        if not body.startswith('['):
            emit(number, 'list-item-not-link', 'warn', 'file-list item is not a markdown link')
            continue
        end = body.find(']', 1)
        if end < 0 or body[end + 1:end + 2] != '(':
            emit(number, 'malformed-link', 'error', 'malformed markdown link syntax')
            continue
        depth = 1
        pos = end + 2
        start = pos
        while pos < len(body) and depth:
            if body[pos] == '(':
                depth += 1
            elif body[pos] == ')':
                depth -= 1
            pos += 1
        if depth:
            emit(number, 'malformed-link', 'error', 'unbalanced parentheses in markdown link URL')
            continue
        name, raw = body[1:end].strip(), body[start:pos - 1].strip()
        bad = False
        if not name:
            emit(number, 'empty-link-name', 'error', 'markdown link name must not be empty')
            bad = True
        if not raw:
            emit(number, 'empty-link-url', 'error', 'markdown link URL must not be empty')
            bad = True
        elif any(ord(c) <= 32 or ord(c) == 127 for c in raw):
            emit(number, 'malformed-link', 'error', 'markdown link URL must not contain whitespace or control characters')
            bad = True
        if bad:
            continue
        rest = body[pos:].lstrip(' \t')
        if rest and not rest.startswith(':'):
            emit(number, 'invalid-link-notes', 'warn', "text after markdown link must start with ':'")
        links.append((number, raw))
    if not h1:
        emit(1, 'missing-h1', 'error', 'file is missing a required H1 heading')
    elif not first_h1:
        emit(first, 'h1-not-first', 'error', 'first non-blank line must be an H1 heading')
    resolved = []
    for number, raw in links:
        if re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:', raw):
            value = raw
        elif base or entry.get('fetched_from'):
            try:
                value = urljoin(base or entry['fetched_from'], raw)
            except ValueError:
                emit(number, 'malformed-link', 'error', 'markdown link URL could not be resolved')
                continue
        else:
            emit(number, 'unresolvable-relative', 'error', f'relative link "{raw}" requires Base URL or fetched_from')
            continue
        if not parsable_link(value):
            emit(number, 'malformed-link', 'error', 'markdown link URL is not a valid URL')
            continue
        resolved.append((number, raw, value))
    fetched = entry.get('fetched_from')
    if fetched and urlsplit(fetched).path != '/llms.txt':
        verdict = 'not-seen'
    else:
        failed = []
        if not re.search(r'^\s*#\s+.+', lh_text, re.MULTILINE):
            failed.append('missing-h1')
        if not re.search(r'\[.+\]\(.+\)', lh_text):
            failed.append('missing-links')
        if len(lh_text) < 50:
            failed.append('too-short')
        verdict = 'fail (' + ', '.join(failed) + ')' if failed else 'pass'
    return sorted(diagnostics, key=lambda d: d[0]), resolved, sections, len(links), verdict


def origin(url: str) -> tuple[str, str, int | None]:
    p = urlsplit(url)
    port = p.port
    if (p.scheme.lower(), port) in (('http', 80), ('https', 443)):
        port = None
    return p.scheme.lower(), p.hostname.lower(), port


def coverage(url: str, candidates: list[str]) -> tuple[str, tuple[str, str]]:
    p = urlsplit(url)
    path = p.path or '/'
    segments = tuple(s for s in path.split('/') if s)
    best = None
    best_len = -1
    for candidate in candidates:
        cp = urlsplit(candidate)
        directory = cp.path if cp.path.endswith('/') else cp.path.rpartition('/')[0]
        parts = tuple(s for s in directory.split('/') if s)
        if (origin(candidate) == origin(url) and len(segments) >= len(parts)
                and segments[:len(parts)] == parts
                and (not parts or len(segments) > len(parts) or path.endswith('/'))
                and len(parts) > best_len):
            best, best_len = candidate, len(parts)
    prefix = p.scheme + '://' + p.netloc
    if path.endswith('/'):
        copies = (prefix + path + 'index.html.md', prefix + path + 'index.md')
    else:
        directory, _, last = path.rpartition('/')
        if '.' in last[1:]:
            copies = (prefix + path + '.md', prefix + directory + '/' + last.rsplit('.', 1)[0] + '.md')
        else:
            copies = (prefix + path + '.html.md', prefix + path + '.md')
    return best or 'none', copies


def main(argv: list[str]) -> int:
    if len(argv) != 1 or (argv[0].startswith('-') and argv[0] != '-'):
        print('usage: python3 -B -m llms_txt_check <manifest.json | ->', file=sys.stderr)
        return 2
    try:
        if argv[0] == '-':
            raw, base = sys.stdin.buffer.read(), Path.cwd()
        else:
            path = Path(argv[0])
            if not path.is_file():
                raise ValueError('manifest is not a regular file')
            raw, base = path.read_bytes(), path.parent
        entries = load_manifest(raw, base)
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2
    candidates = [entry['fetched_from'] for entry, _, _ in entries if 'fetched_from' in entry]
    status = 0
    for entry, text, bom in entries:
        name = entry['path']
        diagnostics, resolved, sections, count, verdict = lint(entry, text, bom)
        for line, code, severity, message in diagnostics:
            print(f'{name} {line} {code} {severity}: {message}')
            if severity == 'error':
                status = 1
        for line, raw, value in resolved:
            print(f'{name} {line} resolved-link info: {raw} -> {value}')
        print(f'{name} 0 summary info: sections={sections} links={count}')
        for url in entry.get('page_urls', []):
            target, copies = coverage(url, candidates)
            print(f'{name} 0 coverage info: {url} -> {target} (md: {copies[0]}, {copies[1]})')
        print(f'{name} lighthouse-13.6: {verdict}')
    return status


def main_cli() -> int:
    """Console-script entry point: run main() on the process arguments."""
    return main(sys.argv[1:])


if __name__ == '__main__':
    sys.exit(main_cli())
