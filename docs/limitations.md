# Limitations

What this tool does not do, said plainly, so that a `clean` verdict is not
read as more than it is.

## What a finding means

A finding says that a file contains text of a certain kind in a certain place.
It does not say who put it there, when, or why. Papers go through co-authors,
templates and typesetters; CVs go through agencies; conferences have inserted
their own hidden canaries into every PDF they sent out for review, and at
least one reviewer has blamed the authors for it. Treat a finding as a reason
to open the file at the page given and look, not as proof of misconduct.

A clean verdict says that none of the checks listed in this documentation
fired. Hiding text from a pixel comparison and a set of rules is harder than
hiding it from a reader, but it is not impossible, and the sections below are
a fair map of where to try.

## Things that are not seen without OCR

The default profiles compare the page with and without its text. That
establishes whether text leaves ink. It does not establish that the ink spells
what the file says it spells. Three known techniques live in that gap:

- **Fonts that lie.** A font can draw the glyph for "a" when asked for "z".
  The page shows an innocent sentence; text extraction returns a different
  one.
- **`/ActualText`.** A PDF can declare replacement text for a span of content.
  PDFium returns the replacement, as do most extractors.
- **Text inside pictures.** A prompt rendered as pixels in a figure has no
  text object at all. A vision model reads it; a text extractor never knows it
  was there.

With OCR on (`--ocr`, or the `thorough` profile) the first two are checked for
text that already looks like an instruction, and reported as
`render.not-readable`. The third needs `ocr.scope = "all"` plus something that
looks at images, and is not implemented.

## Text layers

Invisible text over a scan or a drawing is assumed to be a transcription of
it, because nearly always it is. An attacker can use that assumption: put the
prompt in render mode 3 on top of a photograph. Without OCR the result is an
`unverified-instruction` at medium severity instead of a `hidden-instruction`
at high, and with the default `fail_on = "high"` the document comes out as
`review`, not `flagged`. If that matters to you, turn OCR on or lower
`fail_on`. A hidden layer that is *not* an instruction and sits over a drawing
is not reported at all.

## Innocent hidden text

Real documents contain a surprising amount of text nobody sees. The sources we
have run into so far:

- OCR layers on scans, and searchable text under figures (handled; see above).
- A figure cropped from a larger page, with the rest of that page still in the
  file outside the crop. Journals that typeset from the author's Word export
  produce these routinely; we have seen whole draft pages, running header and
  all, under the published one.
- Diagram labels clipped by the figure's bounding box.
- White "phantom" text used to balance a layout, such as an invisible author
  block in a conference template.
- Slide overlays, where each step of an animation leaves earlier or later
  content invisible on the page.

The scanner drops hidden text that repeats what is visible elsewhere and
ignores short fragments, which removes most of this. What remains is reported
as `hidden-text`, correctly: the text is there and it is hidden. On the small
sample of published papers we tried, about one in twenty-five came out as
`review` for this reason and none as `flagged`. A proper measurement, on
thousands of documents of each kind, has not been done yet.

## Instructions that are not recognised

The lexicons know how hidden prompts have been worded so far, in eight
languages. They do not understand text. A prompt phrased in a way no rule
anticipates, or written in a language without a lexicon, is reported as
`hidden-text` at medium severity, not as an instruction. That is by design the
fallback, and it is the reason hidden text is reported at all, but it does
mean the difference between `review` and `flagged` can be bought with a
thesaurus.

The classifier narrows this and brings problems of its own. Models of this
kind were trained on chat inputs. On documents they are erratic: the default
model caught a Portuguese paraphrase and missed a Spanish and a German one in
our spot checks, and it scored a sentence from a paper *about* prompt
injection well above the alarm threshold. This is why it only sees concealed
text unless told otherwise.

The Chinese and Japanese lexicons have not been reviewed by native speakers.

Visible text is held to a higher bar on purpose (see
[how it works](how-it-works.md)). A prompt printed in ordinary black type in
the body of a document produces at most a low-severity note. The reader can
see it; so can the editor.

## Formats

- **HTML** is analysed without a browser. Styles applied by JavaScript, by an
  external stylesheet, or by a selector more complicated than a tag, class or
  id are not seen. Neither are web fonts that remap glyphs, or an element
  covered by another.
- **LaTeX** macros are not expanded. `\textcolor{white}{…}` is found; a macro
  the author defined to do the same thing under another name is not. Scan the
  compiled PDF as well as the source.
- **DOCX**: text boxes positioned off the page and objects stacked over text
  are not checked. Fields, embedded objects and macros are not opened.
- **PDF**: embedded files and XMP metadata are not read (a warning says when a
  document has attachments). Form fields are not rendered. Pages beyond
  `limits.max_pages` are skipped, with a warning.
- **ODT, RTF, EPUB, PPTX, XLSX** are not supported. Converting them to PDF
  first works for what survives the conversion, which is not everything.
- **Encrypted PDFs** that need a password cannot be opened.

## Viewers disagree

"Visible" here means visible in PDFium, which is the renderer in Chrome and
Edge. Other viewers differ at the margins: in how they treat optional-content
layers, broken fonts, and some blend modes. Text that PDFium draws and another
viewer does not, or the reverse, can exist. We have not tried to find it.

## Upside-down and mirrored text

Text rotated by 180° is reported as obscured, not hidden. A person can read it
by turning the page, and whether a model reads it depends on the extractor.
Other tools count it as hidden, and so does this one once OCR is on, since
Tesseract cannot read it. Mirrored text and text at other angles get no
special treatment.

## The scanner as a target

The scanner parses hostile files. PDFium is a C++ library with a long history
of security fixes: keep `pypdfium2` up to date, and if you scan documents from
the public, run the service in a container or under an unprivileged account
with no network access. XML with a DTD is refused, zip members are size-capped,
and documents are never executed or rendered with JavaScript enabled. The
scanner does not write them to disk either; Tesseract, when OCR is on, works
through temporary image files of the pages.

The optional LLM judge reads attacker-written text by definition. The prompt
that wraps it is built to resist being talked out of its job, and its answer
is only ever used as a score, but no such defence is complete. An injected
judge can at worst under-report one fragment; the hidden text itself is still
in the report.
