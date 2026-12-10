# Using palimpsesto from other software

There are three ways in, from the least to the most decoupled: the Python API,
the command line, and a small HTTP service. They all produce the same report
(described in [reports](reports.md)).

## Python

```python
from palimpsesto import load_config, Scanner

scanner = Scanner(load_config(profile="standard"))

report = scanner.scan("submission.pdf")
if report.verdict == "flagged":
    for finding in report.findings:
        print(finding.kind, finding.location.describe(), finding.text)
```

Build one `Scanner` and reuse it. Creating it loads the lexicons and, if they
are configured, the classifier model and the OCR engine; scanning with it does
not.

`scanner.scan_bytes(data, name="submission.pdf")` does the same for a document
you already have in memory. The name is only used to help recognise the format
and to label the report.

`load_config()` with no arguments reads `palimpsesto.toml` the way the command
line does. To pin the configuration in code, pass a profile and overrides:

```python
config = load_config(
    profile="standard",
    overrides={"languages": ["en", "es"], "report": {"hidden_text": "high"}},
)
```

A file that cannot be read as what it claims to be raises `ExtractionError`.
A bad setting raises `ConfigError`. Both carry messages meant for people.

PDFium is not thread-safe. Scan from one thread at a time, or use one process
per worker.

For many documents, `palimpsesto.batch` does what `palimpsesto scan` does with
a directory and `--jobs`:

```python
from pathlib import Path
from palimpsesto.batch import documents, scan_paths

for outcome in scan_paths(documents([Path("dataset")]), config, jobs=4):
    print(outcome.source, outcome.verdict)  # "error" for a ScanFailure, with .error
```

Outcomes come back in the order of the paths, each as soon as it is done, and
a document that cannot be read is a `ScanFailure` rather than an exception.

## Command line

```console
$ palimpsesto scan submission.pdf
$ palimpsesto scan --format json --output report.json uploads/*.pdf
$ palimpsesto scan --profile minimal --lang es --lang en oferta.docx
$ palimpsesto scan --jobs 0 --format json --output report.json uploads/*.pdf
```

`--jobs N` scans N documents at once, each in a process of its own; `0` is one
per processor. The reports are the same as one at a time, in the order the
files were given. Each process loads the detectors, so with the classifier on
each holds a copy of the model.

### A collection of documents

A directory is walked to the bottom, in name order, for the files whose
extension palimpsesto reads; names that start with a dot are skipped. A file
named outright is always scanned, whatever its extension.

```console
$ palimpsesto scan --jobs 0 --format jsonl --output reports.jsonl dataset/
palimpsesto: dataset/broken.pdf: cannot open PDF: Failed to load document (PDFium: Data format error).
palimpsesto: 27 documents in 23 s: 18 clean, 2 review, 5 flagged, 2 could not be scanned
```

| Option | |
| --- | --- |
| `--ext pdf` | In directories, only files with this extension. Repeat for several. |
| `-T LIST`, `--files-from LIST` | Also scan the paths in this file, one per line; `-` reads them from standard input. Blank lines and lines starting with `#` are skipped. Relative paths are taken from the working directory. |
| `-f jsonl` | One report per line, written as each document is done. `text` is written the same way; `json` and `sarif` only at the end. |
| `-q`, `--quiet` | No progress line and no summary. |

On a terminal a progress line on standard error says how many documents are
done, how long is left and how many are flagged; a summary follows at the end.
Documents that cannot be read are named on standard error as they come and
appear in the report with the verdict `error` (see
[reports](reports.md#json)), so that the report accounts for every document.
A document that trips a bug in palimpsesto is reported the same way, with an
error that starts "internal error", and the scan goes on.

Exit status:

| Status | Meaning |
| --- | --- |
| 0 | Nothing reached `report.fail_on`, and every document was scanned. |
| 1 | At least one document is `flagged`, whether or not others could be scanned. |
| 2 | Nothing is flagged, but something could not be scanned, there was nothing to scan, or the configuration is wrong. |

So `palimpsesto scan --fail-on medium "$FILE" || reject` is a usable upload
hook as it stands.

### Measuring it on documents you know

`palimpsesto evaluate DIR` scans `DIR/bad`, documents that conceal a prompt,
and `DIR/good`, documents that do not, and counts what came out:

```console
$ palimpsesto evaluate --jobs 0 --jsonl results.jsonl my-corpus/
profile: standard
documents: 25   could not be scanned: 2
bad:  5/5 detected (something concealed reported), 5/5 flagged as instruction
good: 2/20 false alarms (something concealed reported), 0/20 flagged as instruction
time: median 2.49 s per document, 621 pages
```

A document counts as detected when anything concealed is reported in it,
whatever its kind; an instruction in plain sight does not count, on either
side, or every paper about prompt injection would. The documents missed,
detected but not flagged, and wrongly reported are then listed by name, and
`--jsonl` writes one line per document with its verdict, kinds of finding and
techniques. A `DIR/MANIFEST.jsonl` with one object per document, such as
`{"file": "a.pdf", "technique": "white", "language": "de"}`, breaks the counts
down by each key. It takes the same settings as `scan`, so the effect of a
setting is one run with `--config` away.

### In a repository

SARIF output is understood by GitHub code scanning and most CI systems, which
is handy for a repository of LaTeX sources or documentation:

```yaml
- run: pip install "palimpsesto-scan @ git+https://github.com/antoniopaya22/palimpsesto"
- run: palimpsesto scan --format sarif --output palimpsesto.sarif paper/*.tex paper/*.pdf
  continue-on-error: true
- uses: github/codeql-action/upload-sarif@v4
  with:
    sarif_file: palimpsesto.sarif
```

## HTTP service

For callers that are not written in Python, or that should not be running a
PDF renderer in their own process:

```console
$ PALIMPSESTO_TOKEN=change-me palimpsesto serve --host 127.0.0.1 --port 8765
palimpsesto 0.1.0 listening on http://127.0.0.1:8765
```

```console
$ curl -s -H "Authorization: Bearer change-me" \
       --data-binary @submission.pdf \
       "http://127.0.0.1:8765/scan?filename=submission.pdf"
```

| Request | Response |
| --- | --- |
| `GET /health` | `200` with `{"status": "ok", "version": "…"}` |
| `POST /scan?filename=NAME`, the document as the body | `200` with the JSON report |
| | `401` wrong or missing token |
| | `411` no `Content-Length` |
| | `413` empty body, or larger than `limits.max_file_mb` |
| | `422` the document could not be read; `{"error": "…"}` says why |

A `200` means the scan ran, not that the document is clean: look at `verdict`.

The service takes the same settings as `scan` (`--config`, `--profile`, and so
on), fixed at start-up. It is written with the standard library and is meant to
sit on localhost or behind a reverse proxy that terminates TLS. Without
`PALIMPSESTO_TOKEN` it accepts requests from anyone who can reach the port.
Scans run one at a time; for throughput, run several instances.

File names are not logged, and the service does not write documents to disk
(Tesseract, when OCR is on, works through temporary image files of its own).

## Editorial platforms

### Open Journal Systems

There is no OJS plugin, and writing one is not a goal of this project, which
is the detector. OJS is used here as the example of a platform one might
connect it to: this section describes how such a plugin would be built, so
that whoever builds one starts from the right place.

OJS already has two plugins that do the same kind of job, and both are good
models:

- The [ClamAV plugin](https://github.com/ulsdevteam/pkp-clamav) scans each
  file as it is uploaded. It hooks `SubmissionFile::validate` and rejects the
  upload by adding to `$errors`.
- The [iThenticate plugin](https://github.com/pkp/plagiarism) sends files to
  an external service over HTTP once the submission is complete (the
  `SubmissionSubmitted` event from 3.4 on) and shows the result to editors in
  the files grid.

For hidden prompts the second shape is the better fit. Rejecting an upload
outright punishes the three papers in a hundred that carry harmless hidden
text, and tells an author who did hide a prompt exactly what was detected. A finding
belongs in front of the editor, next to the file, with the page number and the
quoted text.

Calling the service is a few lines with the HTTP client OJS ships, the same
one the iThenticate plugin uses. As a sketch:

```php
// $path: where OJS keeps the file; $bytes: its contents, read through the
// file service the way the plagiarism plugin does ($fileService->fs->read($path)).
$response = Application::get()->getHttpClient()->request('POST', $serviceUrl . '/scan', [
    'query' => ['filename' => basename($path)],
    'headers' => ['Authorization' => 'Bearer ' . $token],
    'body' => $bytes,
    'timeout' => 60,
]);
$report = json_decode((string) $response->getBody(), true);
// $report['verdict'] is "clean", "review" or "flagged"; $report['findings'] has the detail.
```

Three things to know before starting:

- Hook names and arguments differ between OJS 3.3, 3.4 and 3.5. Check them
  against the `pkp-lib` branch you target rather than against this page.
- Use HTTP, not `exec()`. Many shared hosts disable `exec`, and OJS
  installations on such hosts cannot run a Python process anyway. The service
  can live on any machine the OJS server can reach.
- Do not assume a job queue. On small installations background jobs run off
  the back of user requests. A scan with the `standard` profile takes a second
  or two for a typical paper, which is short enough to do inline when the
  submission is completed.

Which profile to run depends on where the service lives, not on OJS. On the
same small server as the journal, `standard` is fine and `minimal` is there if
it is not. A publisher with a machine to spare can run `thorough`, or add an
LLM judge, without the plugin knowing the difference.

### Anything else

Manuscript and tender platforms, applicant tracking systems and document
pipelines all have some version of "a file has arrived" hook. The pattern is
the same: POST the file, store the verdict next to it, show the findings to a
person. If the platform can only run a command, use the CLI and its exit
status.

One piece of advice applies everywhere. Show findings to the people who decide
(editors, panel secretaries, recruiters), not to the people who submit, and do
not turn `flagged` into an automatic rejection. The report says what is in the
file and where. It cannot say who put it there or why, and documents pass
through co-authors, templates, agencies and conversion tools before they
arrive.
