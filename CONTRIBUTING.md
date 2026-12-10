# Contributing

Bug reports, documents that fool the scanner, and corrections to the rule
files are all welcome. The last two are the most useful things you can send.

## Setting up

```console
$ git clone https://github.com/antoniopaya22/palimpsesto
$ cd palimpsesto
$ python -m venv .venv && . .venv/bin/activate
$ pip install -e ".[dev]"
$ pytest
```

The test suite needs nothing beyond the `dev` extra. Tests for the classifier
and OCR stages use stand-ins, so there is no model to download and no
Tesseract to install.

Before sending a change:

```console
$ ruff check . && ruff format --check .
$ mypy
$ pytest
```

CI runs the same four commands on Python 3.11, 3.12, 3.13 and 3.14.

## A document that gets past the scanner

Please open an issue even if you have no idea how to fix it. What helps most:

- the smallest file that shows the problem, or the steps to make one;
- what the scanner said (`palimpsesto scan -f json`), and what you expected;
- which viewer you used to decide what is and is not visible.

Do not attach documents that contain other people's personal data. A CV with
the name and contact details replaced shows the same technique.

If the file is a way to attack whoever runs the scanner, rather than a way to
hide text from it, see [SECURITY.md](SECURITY.md) instead.

## A false alarm

Equally welcome, and usually easier to fix. If the document is public, a link
is enough. The interesting part is what produced the hidden text: which tool,
which template, which journal's production process.

## Rule files

Each language has one file in `src/palimpsesto/lexicons/`. The format and the
reasoning behind it are in [docs/languages.md](docs/languages.md). In short:

- every rule needs at least one example, and the test suite checks that each
  example triggers its rule;
- patterns are written against the normalised text: lower case, no accents,
  no punctuation;
- prefer one rule that describes a kind of sentence over ten that list
  sentences;
- run your rule over some ordinary documents in that language before deciding
  on its weight.

Native speakers are particularly needed for the Chinese and Japanese files,
which were written without one.

To add a language, add a file, add its Tesseract code to `_TESSERACT` in
`ocr.py` if it has one, and that is all: the tests pick the file up by
themselves.

## Tests

Test documents are built in code, in `tests/builders.py`, rather than checked
in as binaries. A reader of a test can then see exactly which trick the
document uses, and the repository contains no file that has to be trusted as
"a PDF someone made once". If a new technique needs a construct the builders
cannot produce, extend the builders.

A fix for a missed technique should come with a test that fails without it.

## Style

The code is formatted by `ruff format` and typed strictly. Beyond that:
comments say why, not what; a module starts with a docstring that explains
what it is for and what it deliberately does not do; names are spelled out.
Documentation is written for someone who has ten minutes and wants to know
whether to trust the tool, so it says what does not work as clearly as what
does.

## Licence

Contributions are accepted under the Apache-2.0 licence of the project.
