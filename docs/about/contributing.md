# Contributing

Bug reports, documents that fool the scanner, and corrections to the rule
files are all welcome; the last two are the most useful things you can send.
How to set up, what to include in a report and how rule files are written are
in [`CONTRIBUTING.md`](https://github.com/antoniopaya22/palimpsesto/blob/main/CONTRIBUTING.md).

- **A document that gets past the scanner**: open an
  [issue](https://github.com/antoniopaya22/palimpsesto/issues) with the
  smallest file that shows it, what the scanner said
  (`palimpsesto scan -f json`) and what you expected. Do not attach other
  people's personal data.
- **A false alarm**: equally welcome. A link to a public document is enough.
- **A rule file for a new language**: one TOML file in
  `src/palimpsesto/lexicons/`; see [languages and rule files](../languages.md).
- **A way to attack whoever runs the scanner**, rather than a way to hide text
  from it: report it privately, as
  [`SECURITY.md`](https://github.com/antoniopaya22/palimpsesto/blob/main/SECURITY.md)
  says.
