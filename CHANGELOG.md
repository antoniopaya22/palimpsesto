# Changelog

Notable changes, newest first. Versions follow [semantic versioning](https://semver.org/);
before 1.0 a minor version may change defaults or the meaning of a setting, and
the changelog will say so.

## 0.1.0 (unreleased)

First version.

- PDF: visibility decided by rendering each page with and without its text,
  plus checks on render mode, size, colour and position. Annotations and
  document information are read. Text layers of scans and of outlined figures
  are recognised as such.
- DOCX, HTML, LaTeX, Markdown and plain text extractors.
- Unicode tag characters, zero-width runs and bidirectional overrides in any
  format.
- Rule files for English, Spanish, Portuguese, French, German, Italian,
  Chinese and Japanese; `palimpsesto languages --check` for your own.
- Optional stages: Hugging Face classifier, LLM judge over an
  OpenAI-compatible API, Tesseract OCR.
- Profiles `minimal`, `standard` and `thorough`; configuration in TOML.
- Text, JSON and SARIF reports; command-line tool; HTTP service.
