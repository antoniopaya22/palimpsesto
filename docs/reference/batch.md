# Many documents

`palimpsesto.batch` is what `palimpsesto scan` does with directories and
`--jobs`; `palimpsesto.evaluate` is what `palimpsesto evaluate` does with a
labelled collection.

```python
from pathlib import Path
from palimpsesto import load_config
from palimpsesto.batch import documents, scan_paths

config = load_config()
for outcome in scan_paths(documents([Path("dataset")], ["pdf"]), config, jobs=4):
    if outcome.verdict == "error":
        print("could not read", outcome.source, outcome.error)
    elif outcome.verdict == "flagged":
        print("flagged", outcome.source)
```

::: palimpsesto.batch

::: palimpsesto.evaluate
