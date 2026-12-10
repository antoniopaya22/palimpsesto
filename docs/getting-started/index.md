# Getting started

palimpsesto reads a document the way a language model does, every character
of it, and then checks what a person opening the same file would actually
see. What the model would read and the person would not is reported: where it
is, how it is hidden, and whether it reads like an instruction.

It is a Python package with a command line. Nothing leaves your machine: there
is no service to call and, with the default settings, no model to download.

<div class="grid cards" markdown>

-   **[Installation](installation.md)**

    `pip install palimpsesto-scan`, and the optional extras for OCR and a
    classifier.

-   **[Quickstart](quickstart.md)**

    Scan a file, read the report, and do the same from Python.

-   **[Your own documents](collections.md)**

    Scan a directory of thousands of PDFs, and measure the scanner on
    documents whose answer you know.

-   **[How it works](../how-it-works.md)**

    Why it looks for hiding before it looks for prompts, and how it decides
    that text is hidden.

</div>

## Three ways in

| | For | Start with |
| --- | --- | --- |
| Command line | A reviewer, an editor, a CI job, a folder of submissions | [`palimpsesto scan`](../cli.md#scan) |
| Python | A platform that receives documents and wants a verdict | [`Scanner`](../reference/scanning.md) |
| HTTP service | Callers not written in Python, or that should not run a PDF renderer | [`palimpsesto serve`](../integration.md#http-service) |

All three produce the same [report](../reports.md).
