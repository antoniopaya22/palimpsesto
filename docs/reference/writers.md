# Report writers

The formats of `palimpsesto scan --format`, for code that wants the same
output. Each takes a list of `Report` and `ScanFailure` objects and returns a
string; the functions in `STREAMS` yield it one document at a time.

```python
from palimpsesto.report import RENDERERS

print(RENDERERS["sarif"]([report]))
```

::: palimpsesto.report
    options:
      members:
        - RENDERERS
        - STREAMS
        - render_text
        - render_json
        - render_jsonl
        - render_sarif
        - stream_text
        - stream_jsonl
