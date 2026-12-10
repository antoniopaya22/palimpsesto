# Installation

palimpsesto needs Python 3.11 or later.
The package is called `palimpsesto-scan`; it installs the `palimpsesto`
command and the `palimpsesto` module.

=== "pip"

    ```console
    $ pip install palimpsesto-scan
    ```

=== "pipx (command line only)"

    ```console
    $ pipx install palimpsesto-scan
    ```

=== "uv"

    ```console
    $ uv tool install palimpsesto-scan     # the command
    $ uv add palimpsesto-scan              # a dependency of your project
    ```

=== "From the repository"

    ```console
    $ pip install "palimpsesto-scan @ git+https://github.com/antoniopaya22/palimpsesto"
    ```

Check it:

```console
$ palimpsesto --version
palimpsesto 0.1.0
```

The only dependencies are [pypdfium2](https://github.com/pypdfium2-team/pypdfium2)
and NumPy. Both ship wheels, so there is nothing to compile.

## Optional stages

Two extras switch on stages that the default profile does not need.

| Extra | Adds | Also needs |
| --- | --- | --- |
| `ocr` | Reading the rendered page with Tesseract, to catch fonts that show one text and encode another, and text drawn as an image. | Tesseract itself: `apt install tesseract-ocr`, `brew install tesseract`, or the [Windows installer](https://github.com/UB-Mannheim/tesseract/wiki). Language packs for the languages you scan. |
| `classifier` | A small multilingual model that judges whether hidden text is an instruction, for wording the rule files do not know. | `transformers` and `torch`, which the extra installs; the model is downloaded on first use. |

```console
$ pip install "palimpsesto-scan[ocr]"
$ pip install "palimpsesto-scan[classifier]"
$ pip install "palimpsesto-scan[ocr,classifier]"
```

Then switch them on with `--ocr`, `--detector classifier` or the `thorough`
profile; see [configuration](../configuration.md).

## For development

```console
$ git clone https://github.com/antoniopaya22/palimpsesto
$ cd palimpsesto
$ pip install -e ".[dev]"
$ pytest
```

The test suite needs nothing beyond the `dev` extra: test documents are built
in code, and the OCR and classifier stages are tested with stand-ins.
