# Your own documents

## A directory

Point `palimpsesto scan` at a directory. It walks it to the bottom, in name
order, for the files whose extension it reads, and skips names that start
with a dot.

```console
$ palimpsesto scan --jobs 0 --ext pdf --format jsonl --output reports.jsonl papers/
palimpsesto: papers/broken.pdf: cannot open PDF: Failed to load document (PDFium: Data format error).
palimpsesto: 27 documents in 23 s: 18 clean, 2 review, 5 flagged, 2 could not be scanned
```

- `--jobs 0` scans one document per processor. The reports come out in the
  same order as one at a time.
- `--ext pdf` leaves out every other format found in the directory.
- `--format jsonl` writes one report per line, as each document is done, so
  the file can be read while the scan runs and keeps what was finished if it
  is stopped.
- A file that cannot be read is named on standard error and appears in the
  report with the verdict `error`, so the report accounts for every document.
- On a terminal, a progress line says how many are done, how long is left and
  how many are flagged.

With the default settings expect a second or two per paper and processor.

To keep a list of files instead of a directory, give it with `-T`:

```console
$ find /data -name '*.pdf' -newer last-run > todo.txt
$ palimpsesto scan -T todo.txt -f jsonl -o reports.jsonl
```

## Reading the results

```console
$ jq -r 'select(.verdict == "flagged") | .source' reports.jsonl
$ jq -r 'select(.verdict == "error") | [.source, .error] | @tsv' reports.jsonl
$ jq -r '.verdict' reports.jsonl | sort | uniq -c
```

`flagged` documents have hidden text that reads as an instruction; open them
first. `review` documents have hidden text that does not, which in a set of
ordinary papers is a few percent of them, nearly all figure labels and
running heads. The [limitations](../limitations.md) say what a `clean`
verdict does not rule out.

## Measuring the scanner

If you know which documents carry a hidden prompt, put those in `bad/` and
the rest in `good/`, and let `palimpsesto evaluate` count:

```console
$ palimpsesto evaluate --jobs 0 --jsonl results.jsonl my-corpus/
profile: standard
documents: 25   could not be scanned: 2
bad:  5/5 detected (something concealed reported), 5/5 flagged as instruction
good: 2/20 false alarms (something concealed reported), 0/20 flagged as instruction
time: median 2.49 s per document, 621 pages
```

The documents missed, detected but not flagged, and wrongly reported are then
listed by name. A `MANIFEST.jsonl` next to `bad/` and `good/`, one
`{"file": ..., "technique": ..., "language": ...}` per document, breaks the
counts down by each key. Settings work as for `scan`, so the effect of a
setting is one run with `--config` away.

The numbers in the [paper](../about/paper.md) were measured this way.
