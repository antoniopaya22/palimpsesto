# Settings

Every setting, with its default and what it does, is described in
[configuration](../configuration.md). In code they are built with
`load_config`, from a profile, a file and overrides with the same layout as
`palimpsesto.toml`:

```python
from palimpsesto import load_config

config = load_config(
    profile="standard",
    overrides={"languages": ["en", "es"], "report": {"fail_on": "medium"}},
)
```

::: palimpsesto.load_config

::: palimpsesto.Config
    options:
      members: false

::: palimpsesto.ConfigError

::: palimpsesto.config.PROFILES
