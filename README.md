# llms-txt-check

Lint local `llms.txt` files offline: structure, `Base URL:` rules, link resolution, and page coverage, driven by a small JSON manifest.

[![Checks](https://github.com/bde-labs/llms-txt-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/llms-txt-check/actions/workflows/checks.yml) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

An offline linter for local llms.txt files. Python 3.11 or later is required; no dependencies or network access are needed.

## Quickstart

```sh
# Run without installing
uvx --from git+https://github.com/bde-labs/llms-txt-check llms-txt-check manifest.json

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/llms-txt-check
llms-txt-check manifest.json
echo '[{"path":"llms.txt"}]' | llms-txt-check -

# Or clone the repository and run the module on bundled samples
git clone https://github.com/bde-labs/llms-txt-check.git && cd llms-txt-check
python3 -B -m llms_txt_check samples/manifest_clean.json
python3 -B -m llms_txt_check samples/manifest_errors.json
bash check
```

Example output for `python3 -B -m llms_txt_check samples/manifest_clean.json` (exit 0, excerpt):

```text
v21_example.txt 17 resolved-link info: page.html.md -> https://example.com/docs/page.html.md
v21_example.txt 21 resolved-link info: https://other.example/guide.md -> https://other.example/guide.md
v21_example.txt 0 summary info: sections=2 links=2
v21_example.txt lighthouse-13.6: pass
file_list_traps.txt 8 list-item-not-link warn: file-list item is not a markdown link
file_list_traps.txt 10 optional-section-legacy info: ## Optional has no special meaning since v2
tiny_49.txt 0 summary info: sections=1 links=1
tiny_49.txt lighthouse-13.6: fail (too-short)
```

`samples/manifest_errors.json` exits 1 and reports, for example:

```text
relative_fetched.txt 7 unresolvable-relative error: relative link "a.md" requires Base URL or fetched_from
```

## Usage

Run `python3 -B -m llms_txt_check manifest.json`, or pass `-` to read the manifest from standard input. A manifest is a non-empty JSON array, for example:

```json
[{"path":"llms.txt","fetched_from":"https://example.com/llms.txt","page_urls":["https://example.com/guide"]}]
```

`path` is required; `fetched_from` and `page_urls` are optional. Relative paths are resolved from the manifest directory, or the current directory when reading standard input. URLs must be absolute HTTP(S) URLs. The fetched URL must not contain a query or fragment.

For each entry, output lists diagnostics with file, line, check ID, severity and message; resolved links; section and link counts; coverage and possible Markdown-copy URLs for each page; and an offline Lighthouse 13.6 verdict. Diagnostics use line 1 for file-wide problems. Summary and coverage lines use line 0. The Lighthouse verdict does not affect the exit code.

Exit status is 0 when there are no error diagnostics, 1 when there are error diagnostics, and 2 for invalid usage, manifest or file input. Input failures produce no standard output.

Fenced code blocks are opaque in every section: their lines are never read as headings, links or `Base URL:` lines. Each link destination, absolute or resolved, must parse as a URL; an HTTP(S) link also needs a host and a valid port.

The tool checks format and link resolution only. It does not judge content quality. It does not decide whether a site should publish an llms.txt. It does not claim parity with any PyPI `llms-txt` parser version.

Run `bash check` to execute the tests and verify the samples.

## Contributing

Bug reports and feature requests: https://github.com/bde-labs/llms-txt-check/issues

Questions and ideas: https://github.com/bde-labs/llms-txt-check/discussions

Run `bash check` before you open a pull request. It runs the unit tests and verifies the sample outputs.
