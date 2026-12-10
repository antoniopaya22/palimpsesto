# Python API

```python
from palimpsesto import Scanner, load_config

scanner = Scanner(load_config(profile="standard", overrides={"languages": ["en", "es"]}))
report = scanner.scan("submission.pdf")
if report.verdict == "flagged":
    for finding in report.findings:
        print(finding.kind, finding.location.describe(), finding.text)
```

| Page | What is on it |
| --- | --- |
| [Scanning](scanning.md) | `Scanner`, `scan`, `scan_bytes`, `ExtractionError` |
| [Settings](config.md) | `load_config`, `Config`, `ConfigError`, the profiles |
| [Reports and findings](model.md) | `Report`, `Finding`, `Location`, `Severity`, `Visibility`, `ScanFailure` |
| [Many documents](batch.md) | `palimpsesto.batch` for directories and processes; `palimpsesto.evaluate` for labelled collections |
| [Report writers](writers.md) | Text, JSON, JSON lines and SARIF, as the command line writes them |

## What is public

The names above are the public API: everything `palimpsesto` exports at the
top level, and the modules `palimpsesto.batch`, `palimpsesto.evaluate` and
`palimpsesto.report`. Anything else, and any name that starts with an
underscore, can change in any release.

Before 1.0 a minor version may change the public API too, and the
[changelog](../about/changelog.md) says so when it does. The JSON report is
versioned on its own by its `schema` field, which changes only when a field is
removed or changes meaning.

## Threads and processes

PDFium, which palimpsesto uses to read and render PDF, is not thread-safe.
Scan from one thread at a time, or use one process per worker:
[`scan_paths`](batch.md) does that for you.
