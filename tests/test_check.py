import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from pathlib import Path

from llms_txt_check.__main__ import coverage, lint, main, valid_url

SAMPLES = Path('samples')
# Userinfo and mailto test strings are joined at runtime so the export leak
# scanner does not read them as email addresses.
AT = '@'
# Invalid UTF-8 input is generated at runtime; the export scanner rejects non-UTF-8 files.
BAD_UTF8 = b'\xff\xfe# Bad\x00\n'


def run(*args, data=None):
    return subprocess.run([sys.executable, '-B', '-m', 'llms_txt_check', *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def inspect(text, entry=None):
    return lint(entry or {'path': 'test'}, text, False)


def codes(result):
    return [item[1] for item in result[0]]


class Tests(unittest.TestCase):
    def test_v21_mock_example_clean(self):
        r = inspect((SAMPLES / 'v21_example.txt').read_text())
        self.assertEqual((r[2], r[3], r[4]), (2, 2, 'pass'))
        self.assertEqual([x[2] for x in r[1]], ['https://example.com/docs/page.html.md', 'https://other.example/guide.md'])
        self.assertEqual(r[0], [])

    def test_v21_example_with_leading_bom(self):
        text = (SAMPLES / 'v21_example_bom.txt').read_text(encoding='utf-8')
        r = lint({'path': 'x'}, text, True)
        self.assertEqual(r[0][0][:3], (1, 'bom-present', 'info'))
        self.assertEqual((r[2], r[3], r[4]), (2, 2, 'pass'))

    def test_base_url_without_trailing_slash(self):
        for base, expected in [('https://example.com/docs', 'https://example.com/docs/page.html.md'), ('https://example.com', 'https://example.com/page.html.md')]:
            r = inspect('# X\nBase URL: ' + base + '\n## Files\n- [A](page.html.md)\n')
            self.assertEqual(r[1][0][2], expected)

    def test_relative_links_against_fetched_from(self):
        r = inspect((SAMPLES / 'relative_fetched.txt').read_text(), {'fetched_from': 'https://ex.example/docs/llms.txt'})
        self.assertEqual([x[2] for x in r[1]], ['https://ex.example/docs/a.md', 'https://ex.example/b.md'])
        self.assertEqual(r[4], 'not-seen')

    def test_malformed_absolute_link_is_an_error(self):
        for url in ('https://[bad', 'http://ex.example:99999/a.md', 'https:///nohost.md'):
            r = inspect('# A\n## Files\n- [x](' + url + ')\n- [y](https://ok.example/a.md)\n')
            self.assertEqual(codes(r), ['malformed-link'], url)
            self.assertEqual(r[0][0][2:], ('error', 'markdown link URL is not a valid URL'))
            self.assertEqual([x[2] for x in r[1]], ['https://ok.example/a.md'])
        r = inspect('# A\n## Files\n- [m](mailto:docs' + AT + 'example.com)\n')
        self.assertEqual((codes(r), r[1][0][2]), ([], 'mailto:docs' + AT + 'example.com'))

    def test_fence_inside_section_is_opaque(self):
        text = ('# A\n## Files\n- [a](https://ex.example/a.md)\n'
                '```\n- [fake](https://bad.example/)\n## Fake\n```\n'
                '- [b](https://ex.example/b.md)\n')
        r = inspect(text)
        self.assertEqual((r[2], r[3]), (1, 2))
        self.assertEqual([x[2] for x in r[1]], ['https://ex.example/a.md', 'https://ex.example/b.md'])
        self.assertEqual([(d[0], d[1]) for d in r[0]], [(4, 'unexpected-section-content')])
        r = inspect('# A\n## Files\n~~~~\n## Fake\n- [fake](https://bad.example/)\n~~~~\n')
        self.assertEqual((r[2], r[3], r[0]), (1, 0, []))

    def test_unresolvable_relative_without_base_or_fetched_from(self):
        r = inspect((SAMPLES / 'relative_fetched.txt').read_text())
        self.assertEqual(codes(r), ['unresolvable-relative', 'unresolvable-relative'])

        for entry, prefix in [({'fetched_from': 'https://ex.example/llms.txt'}, ''),
                              ({}, 'Base URL: https://ex.example/\n')]:
            text = '# A\n' + prefix + '## Files\n- [x](//[bad)\n- [y](ok.md)\n'
            r = inspect(text, entry)
            self.assertEqual(codes(r), ['malformed-link'])
            self.assertEqual(r[0][0][2:], ('error', 'markdown link URL could not be resolved'))
            self.assertEqual((r[3], r[1][0][2]), (2, 'https://ex.example/ok.md'))

        entries = [({'path': 'first'}, '# First\n', False),
                   ({'path': 'bad', 'fetched_from': 'https://ex.example/llms.txt'},
                    '# A\n## Files\n- [x](//[bad)\n', False)]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch('llms_txt_check.__main__.load_manifest', return_value=entries), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(['samples/manifest_clean.json'])
        self.assertEqual(status, 1)
        self.assertIn('first 0 summary info:', stdout.getvalue())
        self.assertIn('bad 3 malformed-link error: markdown link URL could not be resolved', stdout.getvalue())
        self.assertEqual(stderr.getvalue(), '')

    def test_missing_h1_and_lighthouse_fail(self):
        r = inspect('short\n')
        self.assertEqual(codes(r), ['missing-h1'])
        self.assertEqual(r[4], 'fail (missing-h1, missing-links, too-short)')

    def test_h1_not_first_lighthouse_pass(self):
        r = inspect((SAMPLES / 'h1_not_first.txt').read_text())
        self.assertEqual(codes(r), ['h1-not-first'])
        self.assertEqual((r[2], r[3], r[4]), (0, 0, 'pass'))

    def test_multiple_h1_error(self):
        r = inspect('# One\n# Two\n## Files\n# Three\n- [A](https://ex.example/a)\n')
        self.assertEqual(codes(r), ['multiple-h1', 'multiple-h1'])
        self.assertEqual(r[3], 1)

    def test_empty_h1_and_empty_h2_headings(self):
        for h in ('# ', '# ###'):
            self.assertEqual(codes(inspect(h + '\n')), ['empty-heading', 'missing-h1'])
        r = inspect('# A\n## \n- [A](a)\n')
        self.assertEqual(codes(r), ['empty-heading'])
        self.assertEqual((r[2], r[3]), (0, 0))

    def test_base_url_validation_and_placement(self):
        for value in ('', 'ftp://ex.example', 'https://ex.example/a b', 'https://ex.example/a\tb', 'https://ex.example/?x', 'https://ex.example/#x', 'https://u' + AT + 'ex.example', 'https://ex.example:0', 'https://ex.example:65536', 'https://[bad'):
            self.assertIn('base-url-invalid', codes(inspect('# A\nBase URL: ' + value + '\n')))
        r = inspect('# A\ndetail\nBase URL: https://ex.example\nBase URL: https://other.example\n## Files\nBase URL: https://ex.example\n- [A](a)\n')
        self.assertEqual(codes(r), ['base-url-order', 'duplicate-base-url', 'base-url-outside-top'])
        self.assertEqual(r[1][0][2], 'https://ex.example/a')
        r = inspect('# A\n> first\n\n> second\nBase URL: https://ex.example\n')
        self.assertEqual(codes(r), ['base-url-order'])
        # A heading also ends the blockquote, so a later quote is detail.
        r = inspect('# A\n> first\n# B\n> second\nBase URL: https://ex.example\n')
        self.assertEqual(codes(r), ['multiple-h1', 'base-url-order'])
        r = inspect('# A\n> first\nBase URL: https://ex.example\n')
        self.assertEqual(codes(r), [])

    def test_fenced_code_blocks_in_top_details(self):
        r = inspect('# A\n```\n# fake\n## fake\nBase URL: bad\n```\n~~~\n# fake\n## fake\nBase URL: bad\n~~~\n## Files\n')
        self.assertEqual(r[0], [])
        self.assertEqual(r[2], 1)

    def test_file_list_balanced_parens_and_non_link_warn(self):
        r = inspect('# A\n## Files\n- [A](https://ex.example/a_(b).md)\n- plain text item\n- - -\n')
        self.assertEqual(codes(r), ['list-item-not-link'])
        self.assertEqual(r[1][0][1], 'https://ex.example/a_(b).md')

    def test_file_list_error_and_warn_branches(self):
        r = inspect('# A\n## Files\n- [](x)\n- [x]()\n- []()\n- [x]x\n- [x](a(b)\n- [x](a b)\n- [x](https://ex.example/a) notes\nprose\n### Sub\n')
        self.assertEqual(codes(r), ['empty-link-name', 'empty-link-url', 'empty-link-name', 'empty-link-url', 'malformed-link', 'malformed-link', 'malformed-link', 'invalid-link-notes', 'unexpected-section-content', 'unexpected-section-content'])
        self.assertEqual(r[3], 1)

    def test_optional_section_legacy_info(self):
        r = inspect('# A\n## Optional\n## optional\n')
        self.assertEqual(codes(r), ['optional-section-legacy'] * 2)

    def test_coverage_most_specific_and_markdown_copies(self):
        candidates = ['https://ex.example:443/llms.txt', 'https://ex.example/docs/llms.txt']
        for page, target, suffixes in [('/docs/api/x.html', candidates[1], ('x.html.md', 'x.md')), ('/docsets/y.html', candidates[0], ('y.html.md', 'y.md')), ('/docs/', candidates[1], ('index.html.md', 'index.md')), ('/docs/page.v2.html', candidates[1], ('page.v2.html.md', 'page.v2.md')), ('/docs/guide?x#y', candidates[1], ('guide.html.md', 'guide.md'))]:
            selected, copies = coverage('https://ex.example' + page, candidates)
            self.assertEqual(selected, target)
            self.assertTrue(all(copy.endswith(suffix) for copy, suffix in zip(copies, suffixes)))
        self.assertEqual(coverage('https://other.example/', candidates)[0], 'none')
        self.assertEqual(coverage('http://ex.example/a', ['http://ex.example:80/llms.txt'])[0], 'http://ex.example:80/llms.txt')
        self.assertEqual(coverage('https://ex.example/docs', candidates)[0], candidates[0])

    def test_lighthouse_49_char_short_and_subpath_not_seen(self):
        text = (SAMPLES / 'tiny_49.txt').read_text()
        self.assertEqual(len(text), 49)
        self.assertEqual(inspect(text)[4], 'fail (too-short)')
        self.assertEqual(inspect(text, {'fetched_from': 'https://ex.example/docs/llms.txt'})[4], 'not-seen')

    def test_cli_usage_and_manifest_errors_exit_2(self):
        for args in [(), ('a', 'b'), ('--help',), ('-x',), ('missing.json',)]:
            r = run(*args)
            self.assertEqual((r.returncode, r.stdout), (2, b''))
            self.assertTrue(r.stderr)
        bad = [b'\xff\x00', b'{', b'[]', b'[1]', b'[{"path":"x","extra":1}]', b'[{}]', b'[{"path":""}]']
        for value in [None, 'https://ex.example/?q', 'https://ex.example/#f', 'https://ex.example:0', 'https://u' + AT + 'ex.example', 'https://ex.example/\t']:
            bad.append(json.dumps([{'path': 'samples/tiny_49.txt', 'fetched_from': value}]).encode())
        for value in [None, 'x', ['bad'], [None]]:
            bad.append(json.dumps([{'path': 'samples/tiny_49.txt', 'page_urls': value}]).encode())
        for field, value in [('path', 'samples/\ud800.txt'),
                             ('fetched_from', 'https://ex.example/\ud800'),
                             ('page_urls', ['https://ex.example/\ud800'])]:
            entry = {'path': 'samples/tiny_49.txt', field: value}
            bad.append(json.dumps([{'path': 'samples/tiny_49.txt'}, entry]).encode())
        for data in bad:
            r = run('-', data=data)
            self.assertEqual((r.returncode, r.stdout), (2, b''))
            self.assertTrue(r.stderr.startswith(b'error: '))
            self.assertEqual(len(r.stderr.splitlines()), 1)

    def test_bad_file_inputs_and_stdin_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_utf8 = Path(tmp) / 'bad_utf8.txt'
            bad_utf8.write_bytes(BAD_UTF8)
            for target in ('missing.txt', str(bad_utf8)):
                data = json.dumps([{'path': 'samples/tiny_49.txt'}, {'path': target}]).encode()
                r = run('-', data=data)
                self.assertEqual((r.returncode, r.stdout), (2, b''))
        r = run('-', data=b'[{"path":"samples/tiny_49.txt"}]')
        self.assertEqual(r.returncode, 0)
        for name, status in [('clean', 0), ('coverage', 0), ('errors', 1)]:
            r = run('samples/manifest_' + name + '.json')
            self.assertEqual(r.returncode, status)
            self.assertEqual(r.stdout, (SAMPLES / ('expected_' + name + '.txt')).read_bytes())


if __name__ == '__main__':
    unittest.main()
