# Security

palimpsesto reads files written by people who may be trying to attack whoever
opens them. Two different kinds of report belong in two different places.

## A way to hide text from the scanner

This is the normal business of the project, not a vulnerability in the usual
sense. Open a public issue, with a sample file if you can. Known gaps are
listed in [docs/limitations.md](docs/limitations.md).

## A way to attack the machine running the scanner

A crafted document that crashes the process, makes it read or write files it
should not, exhausts memory or CPU far beyond what the file's size would
suggest, makes the HTTP service answer requests it should refuse, or gets the
LLM judge to do something other than return a score.

Please report these privately, through GitHub's "Report a vulnerability"
button on the repository's Security tab. Include the file or request that
triggers the problem and the version you ran.

If the fault is in PDFium itself rather than in how this project uses it, it
should also go to the [PDFium project](https://pdfium.googlesource.com/pdfium/).

## Running it on untrusted input

- Keep `pypdfium2` current. PDFium receives security fixes regularly.
- Run the service as an unprivileged user or in a container, without network
  access unless the LLM judge needs it.
- Set `PALIMPSESTO_TOKEN` if anything other than localhost can reach the port,
  and put TLS in front.
- Leave `limits.max_file_mb` and `limits.max_pages` at values your machine can
  afford.

Only the latest release receives fixes.
