# Configuration

Everything is optional. With no configuration at all you get the `standard`
profile and every bundled language.

Settings are resolved in this order, later ones winning:

1. built-in defaults
2. the profile
3. the config file
4. command-line flags (or the `overrides` argument of `load_config`)

The config file is the one given with `--config`, else the one named by
`$PALIMPSESTO_CONFIG`, else `palimpsesto.toml` in the working directory if
there is one. `palimpsesto config` prints the settings that would be in effect,
as TOML you can save and edit. A commented starting point is in
[`palimpsesto.example.toml`](https://github.com/antoniopaya22/palimpsesto/blob/main/palimpsesto.example.toml).

Unknown keys are an error, not a warning. A misspelt setting that is silently
ignored is the worst kind of bug in a tool whose job is to raise alarms.

## Profiles

A profile is a named set of overrides and nothing more; whatever a profile
does you can also write out in the file.

| | `minimal` | `standard` | `thorough` |
| --- | --- | --- | --- |
| Renders PDF pages | no | yes | yes, at higher resolution |
| Lexicons | yes | yes | yes |
| OCR | no | no | yes |
| Classifier | no | no | yes |
| Extra dependencies | none | none | `palimpsesto-scan[ocr,classifier]` and Tesseract |
| Finds text hidden by clipping, covering, layers | no | yes | yes |
| Finds text whose glyphs lie about what they are | no | no | yes |

`minimal` exists for places where rendering is not affordable: a small shared
server, a first pass over a large archive. It reads the text's own attributes
and assumes a white page, which makes it blind to anything that depends on
what else is drawn there, and occasionally wrong in the other direction (white
table headings on a dark row look hidden to it). It takes a little over half
the time of `standard`; reading the text out of a PDF character by character
is most of the cost of both.

`standard` is what most installations should run. It has no machine-learning
dependencies and takes well under a tenth of a second per page.

`thorough` adds the two things that need heavier software. The first run
downloads the classifier model.

The LLM judge is not part of any profile. It sends text to another service, so
turning it on is always an explicit decision.

## Reference

### Top level

| Key | Default | |
| --- | --- | --- |
| `profile` | `"standard"` | `minimal`, `standard` or `thorough` |
| `languages` | `["all"]` | Lexicons to load, by language code. See [languages](languages.md). |

### `[visibility]`

Where the lines between visible, hard to read and hidden are drawn. Applies to
every format that carries the information.

| Key | Default | |
| --- | --- | --- |
| `min_font_size` | `1.5` | Points. Below this, text is hidden. |
| `small_font_size` | `4.0` | Points. Below this, text is obscured. |
| `min_contrast` | `24` | Smallest difference in any colour channel (0–255) between text and background for the text to count as visible at all. On a white page this is a contrast ratio of 1.24:1. |
| `legible_contrast` | `107` | Smallest difference for it to count as legible. On a white page this is a contrast ratio of 3:1, the least that [WCAG 2.2](https://www.w3.org/TR/WCAG22/#contrast-minimum) accepts for large text. |

### `[pdf]`

| Key | Default | |
| --- | --- | --- |
| `render` | `true` | Render pages to see which text leaves ink. Off in `minimal`. |
| `render_scale` | `1.5` | Pixels per point (1.5 is about 108 dpi). Higher catches smaller text and costs time roughly with its square. |
| `annotations` | `true` | Read annotations. |
| `metadata` | `true` | Read the document information dictionary. |

### `[ocr]`

Needs the `ocr` extra and a Tesseract installation.

| Key | Default | |
| --- | --- | --- |
| `enabled` | `false` | |
| `languages` | `[]` | Tesseract language codes. Empty means: derive them from `languages`, using whichever of those are installed. Packs for other scripts than Latin are used on the pages that have that script. |
| `scope` | `"suspicious"` | `suspicious` checks only text that already looks like an instruction. `all` looks for every line of visible text on the rendered page and reports the ones that are not there; it reads every page, so it is much slower. Words in unaccented Latin letters are compared, and runs of Chinese or Japanese when the language pack is there. |
| `dpi` | `200` | Resolution of the page images given to Tesseract. |
| `library` | `true` | Read through the Tesseract library loaded in the process, which saves starting the `tesseract` command, writing an image file and loading the language data for every image. It is used only when it is of the same version as the command, with the same page segmentation, and reads the same text; otherwise, or with `false`, the command is run. Loading it sets `OMP_THREAD_LIMIT=1` in the process unless it is set already: Tesseract's own threads gain nothing measurable on a page and, with several pages read at once, would fill the machine many times over. |
| `workers` | `0` | With `scope = "all"`, how many pages are read at once, each in a thread of its own; `0` is one per processor, up to four. Each thread holds its own copy of the language data, some 200 MB with every bundled pack. Pages are rendered one at a time and the result is the same as reading them one by one. Only the library reads in parallel. |

### `[intent]`

| Key | Default | |
| --- | --- | --- |
| `detectors` | `["lexicon"]` | Any of `lexicon`, `classifier`, `llm`. The highest score wins. |
| `scan_visible` | `true` | Also look for instructions in text the reader can see. |
| `hidden_threshold` | `0.4` | Score from which concealed text counts as an instruction. |
| `visible_threshold` | `0.85` | The same for visible text. |
| `lexicon_paths` | `[]` | Extra lexicon files or directories. |

The two thresholds are different on purpose. Concealed text has already done
something suspicious, so a weak hint is enough. Visible text has not, and
ordinary prose contains plenty of sentences that trip one rule ("these studies
overlook the limitations of…"). At 0.85 a visible sentence needs either an
unambiguous override phrase or two independent hints.

### `[intent.classifier]`

Needs the `classifier` extra.

| Key | Default | |
| --- | --- | --- |
| `model` | `"Horizon-Labs/prompt-injection-guard-small"` | Any Hugging Face text-classification model, by name or local path. |
| `device` | `"cpu"` | Passed to the pipeline: `cpu`, `cuda`, `cuda:0`, `mps`. |
| `positive_labels` | `["INJECTION", "MALICIOUS", "JAILBREAK", "LABEL_1"]` | Which of the model's labels mean "this is an injection". Check this when you change the model. |
| `window_words` | `120` | Long texts are cut into overlapping windows of this many words. |
| `scope` | `"reported"` | `reported` asks the model only about hidden text that would be reported anyway as text without an instruction, and lets it raise that to an instruction. `hidden` shows it every concealed fragment, `all` the visible text too, which is slow and noisy. |
| `threshold` | `0.9` | Score from which the model's opinion counts at all. Below it the classifier says nothing. |

### `[intent.llm]`

| Key | Default | |
| --- | --- | --- |
| `base_url` | `"http://localhost:11434/v1"` | An OpenAI-compatible API. The default is a local Ollama. |
| `model` | `""` | Required when the detector is enabled. |
| `api_key_env` | `"PALIMPSESTO_LLM_API_KEY"` | Name of the environment variable that holds the key. The key itself never goes in the file. |
| `timeout` | `60.0` | Seconds. After one failure the detector is dropped for the rest of the document and the report carries a warning. |
| `scope` | `"hidden"` | As for the classifier, which has a different default. |
| `max_chars` | `4000` | Longer fragments are truncated before being sent. |

If the document is confidential and the endpoint is not yours, think about
what you are sending. With `scope = "hidden"` only the concealed fragments
leave the machine, which for a normal document is nothing.

### `[report]`

| Key | Default | |
| --- | --- | --- |
| `fail_on` | `"high"` | A document is `flagged` when it has a finding at or above this severity. |
| `review_on` | `"medium"` | Below this, findings are listed but the verdict stays `clean`. |
| `hidden_text` | `"medium"` | Severity of hidden text that does not look like an instruction. `"off"` stops reporting it. |
| `obscured_text` | `"off"` | Severity of text that is on the page but pale or minute and does not look like an instruction. Off by default, because watermarks and the small print of figures are of this kind; set it to `"medium"` to have such text marked for review. The length floor and the copy filter apply to it as to hidden text. |
| `drop_repeated` | `true` | Hidden text that is also printed in plain sight (slide overlays, a draft page left under the typeset one) is not reported unless it reads like an instruction. `false` reports it. |
| `min_hidden_letters` | `24` | Hidden text needs a line with at least this many letters to be reported by itself. In a PDF a line is a line on the page; elsewhere the whole text counts as one. A Chinese, Japanese or Korean character counts as three letters. |
| `excerpt_chars` | `400` | Findings quote at most this much of the text. |

For screening CVs, where hidden keyword lists are the usual abuse and contain
no instruction at all, `hidden_text = "high"` is a reasonable setting. For
journal submissions the default is better: papers carry more innocent hidden
text (see [limitations](limitations.md)).

### `[limits]`

| Key | Default | |
| --- | --- | --- |
| `max_file_mb` | `50` | Larger files are refused. |
| `max_pages` | `500` | Only this many pages are scanned; the report says so. |

## Environment variables

| Variable | |
| --- | --- |
| `PALIMPSESTO_CONFIG` | Path of the config file, when `--config` is not given. |
| `PALIMPSESTO_TOKEN` | If set, the HTTP service requires it as a bearer token. |
| `PALIMPSESTO_LLM_API_KEY` | API key for the LLM detector (the name can be changed with `api_key_env`). |

## Examples

A journal that wants a second opinion from a local model on anything hidden:

```toml
languages = ["en", "es", "pt"]

[intent]
detectors = ["lexicon", "llm"]

[intent.llm]
base_url = "http://localhost:11434/v1"
model = "qwen2.5:14b"
```

A recruitment platform on a small server:

```toml
profile = "standard"
languages = ["en", "de", "fr"]

[report]
hidden_text = "high"
```

A service on a very small machine:

```toml
profile = "minimal"

[pdf]
annotations = false
```
