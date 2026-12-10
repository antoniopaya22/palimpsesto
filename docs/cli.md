# Command line

```console
$ palimpsesto COMMAND [options]
```

| Command | |
| --- | --- |
| [`scan`](#scan) | Scan documents, or every document in a directory. |
| [`evaluate`](#evaluate) | Measure the scanner on documents whose answer you know. |
| [`serve`](#serve) | Run the HTTP service. |
| [`config`](#config) | Print the settings that would be used. |
| [`languages`](#languages) | List the bundled rule files, or check rule files of your own. |

The help below is taken from the program itself when this site is built.

<!-- cli-help -->

## Settings

`scan`, `evaluate`, `serve` and `config` take the same settings. They are
read in this order, each overriding the one before:

1. the defaults of the profile (`--profile`, `standard` unless set);
2. the configuration file: `--config FILE`, else the file named by
   `$PALIMPSESTO_CONFIG`, else `palimpsesto.toml` in the working directory if
   there is one;
3. the options on the command line (`--lang`, `--detector`, `--fail-on`,
   `--ocr`, `--render`).

Every setting is described in [configuration](configuration.md).

## scan

Scans documents and prints one report per document. A directory is walked to
the bottom for the formats palimpsesto reads; a file named outright is always
scanned, whatever its extension.

```console
$ palimpsesto scan paper.pdf
$ palimpsesto scan -f json -o report.json uploads/*.pdf
$ palimpsesto scan --jobs 0 --ext pdf -f jsonl -o reports.jsonl dataset/
$ find . -name '*.docx' | palimpsesto scan -T - --lang es
```

<!-- cli-help: scan -->

| Format | Written | |
| --- | --- | --- |
| `text` | as each document is done | For people. |
| `jsonl` | as each document is done | One JSON report per line: the format for a collection. |
| `json` | at the end | One object for one document, an array for several. |
| `sarif` | at the end | SARIF 2.1.0, for code-scanning dashboards and CI. |

Documents that cannot be read are named on standard error and appear in the
report with the verdict `error`. On a terminal, a progress line and a closing
tally also go to standard error; `--quiet` leaves them out.

## evaluate

Scans `DIR/bad`, documents that conceal a prompt, and `DIR/good`, documents
that do not, and counts what was found, missed and wrongly reported. A
`DIR/MANIFEST.jsonl`, one object per file, breaks the counts down by each of
its keys. See [your own documents](getting-started/collections.md#measuring-the-scanner).

```console
$ palimpsesto evaluate --jobs 0 --jsonl results.jsonl my-corpus/
```

<!-- cli-help: evaluate -->

## serve

Runs the HTTP service: `POST /scan` with the document as the body returns its
JSON report. Set `$PALIMPSESTO_TOKEN` to require a bearer token. See
[integration](integration.md#http-service) for the requests and responses.

```console
$ PALIMPSESTO_TOKEN=change-me palimpsesto serve --host 127.0.0.1 --port 8765
```

<!-- cli-help: serve -->

## config

Prints the settings in effect, as a TOML file that `--config` can read back:
the way to start a `palimpsesto.toml` of your own.

```console
$ palimpsesto config --profile thorough > palimpsesto.toml
```

<!-- cli-help: config -->

## languages

Lists the bundled rule files. With `--check`, loads rule files of your own and
makes sure every example triggers its rule and no counterexample does. See
[languages and rule files](languages.md).

```console
$ palimpsesto languages
$ palimpsesto languages --check my-rules/ca.toml
```

<!-- cli-help: languages -->

## Exit status

| Status | `scan` | `evaluate`, `config`, `languages`, `serve` |
| --- | --- | --- |
| 0 | Nothing reached `report.fail_on`, and every document was scanned. | Done. `languages --check`: every rule behaves. |
| 1 | At least one document is `flagged`, whether or not others could be scanned. | `languages --check`: some rule does not match its examples. |
| 2 | Nothing is flagged, but something could not be scanned, there was nothing to scan, or the settings are wrong. | Nothing to do, or the settings are wrong. |

## Environment

| Variable | |
| --- | --- |
| `PALIMPSESTO_CONFIG` | Configuration file to use when `--config` is not given. |
| `PALIMPSESTO_TOKEN` | Bearer token that `serve` requires. Without it the service accepts any caller. |
| `TESSDATA_PREFIX` | Where Tesseract finds its language data, if not in the default place. |
| `OMP_THREAD_LIMIT` | Threads Tesseract may use per page. palimpsesto sets it to 1 unless it is set, since it reads pages side by side instead. |

The LLM judge reads its API key from the variable named by
`intent.llm.api_key_env`, `PALIMPSESTO_LLM_API_KEY` by default.
