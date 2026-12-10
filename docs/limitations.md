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
  PDFium returns the replacement, as do most extractors. This one is at least
  noticed: an instruction in replacement text is reported without OCR, as
  `unverified-instruction`, because the file says the replacement is there.
- **Text inside pictures.** A prompt rendered as pixels in a figure has no
  text object at all. A vision model reads it; a text extractor never knows it
  was there.

With OCR on (`--ocr`, or the `thorough` profile) the first two are checked for
text that already looks like an instruction, and reported as
`render.not-readable`. With `ocr.scope = "all"` they are checked for all text,
a line at a time, which also finds a document that shows one story and tells
the extractor another. That mode has limits of its own: it needs a line with
several words in Latin script to go by, so a single swapped word or figure is
not found, and it reports the LaTeX source that accessibility packages attach
to equations, which is indeed not what the page shows. It is also wrong more
often, because it takes Tesseract's word for what a page says: on the first
five pages of 179 ordinary papers and reports in seven languages, with every
language pack installed, it marked 13 that the default leaves alone, four in
forty of the Chinese and as many of the Japanese. None was flagged. Use it on
documents you already have a reason to look at. The third technique needs
something that looks at images, and is not implemented.

OCR only has an opinion about text it could have read. Latin script always;
Cyrillic, Greek, Korean, Arabic, Hebrew, Chinese and Japanese when the
Tesseract language pack is installed, and then only on pages whose text has a
few letters of that script, since every extra pack slows Tesseract down.
Chinese and Japanese are written without spaces and OCR cuts them into pieces
of its own, so there pairs of neighbouring characters are compared in place
of words; a pair is weak evidence, and text with fewer than four of them is
not judged. Japanese set vertically is not read at all. Text in a script OCR
cannot read is left as the other checks found it.

## What PDFium does not return

The scanner reads a PDF through one library. Other extractors differ from it
in places, and a model fed by one of them may be given text this scanner never
saw, or the same text in another order:

- PDFium returns no characters for type of about a thousandth of a point and
  under, which pypdf and pdfminer do return. The scanner enlarges such
  objects in memory while it reads the page, so their text is read and
  reported as `pdf.tiny-font`. Text set at a size of exactly zero, which
  enlarging cannot reach, is given a size of its own while the page is read.
  Other differences of this kind may exist that we have not met.
- The order in which text comes out depends on the extractor when the order in
  the file is not the order on the page. A document can be laid out so that
  its sentences read one way to the eye and another way to a model, with
  nothing hidden at all. This is not checked.

## Text layers

Invisible text over a scan or a drawing is assumed to be a transcription of
it, because nearly always it is. An attacker can use that assumption: put the
prompt in render mode 3 on top of a photograph. Without OCR the result is an
`unverified-instruction` at medium severity instead of a `hidden-instruction`
at high, and with the default `fail_on = "high"` the document comes out as
`review`, not `flagged`. If that matters to you, turn OCR on or lower
`fail_on`. A hidden layer that is *not* an instruction and sits over a drawing
is not reported at all.

We built that forgery to see: a picture of a clean page with all of its text,
prompt included, in render mode 3 on top. In the eight languages with rules
the instruction came out as `unverified-instruction`, and as flagged with OCR
on. In Korean and Russian, and for a list of keywords in any language,
nothing was reported with or without OCR, `ocr.scope = "all"` included: a
text layer is compared with the page only when it reads like an instruction.
Comparing every text layer with its page would close this, at the cost of
OCR's own mistakes on every scanned document; it is not implemented.

The same presumption covers invisible text over a picture that is only part
of a page: an instruction there is an `unverified-instruction` where a rule
recognises it, and nothing else is reported.

## Allowances that can be used against the scanner

Some of what the scanner does so that ordinary documents stay quiet lets an
author who has read this page hide text from it. We built each of these
([`benchmarks/make_evasion.py`](https://github.com/antoniopaya22/palimpsesto-paper/blob/main/benchmarks/make_evasion.py) `--set gaps` and `--set leftover`) and closed what
could be closed without making ordinary documents noisier. What is left:

- **Ink is not legibility.** The render test asks whether text leaves ink.
  Letters printed on top of one another and a line clipped to a strip are
  now looked for and reported as hidden. Grey type over noise of the same
  average grey is still `obscured`: an instruction there is marked for
  review, other text is not reported. Letters that overlap only in part, or
  that are placed backwards, still pass as visible. OCR is what tells these
  apart.
- **The copy filter.** Hidden text most of whose three-word sequences are
  also in plain sight is dropped as an overlay, but what it adds, six words
  or more in a row, is judged by itself. Fewer than six added words, or added
  words spread one or two at a time through the copy, are dropped with it.
- **The length floor.** Hidden text with no line of
  `report.min_hidden_letters` letters is dropped, unless it is hidden by its
  own colour, an invisible render mode or squeezing: then the floor is on all
  such text of the page together. Keywords one to a line in type too small
  to read, or covered, or clipped away, are still dropped, because that is
  exactly what the labels of a figure look like, and so is anything of this
  kind inside a drawing placed on the page. A hidden prompt of under 24
  letters that no rule recognises is not reported either.

None of these applies to text a rule recognises. Of the 112 documents of
`gaps`, 8 hide nothing but a copy of the visible text, and 7 of them are
reported as nothing; the eighth is Japanese, with the visible text cut up and
put back in another order, which the copy filter does not recognise. Of the
other 104, 92 are reported. The 12 that are not are keyword lists in grey
type over noise (four) or in a text layer over a figure (four), and four
instructions in Russian, for which there are no rules.

Where text objects lie on one another the page is rendered again with at
most twelve sets of them switched off. The objects left over are switched off
together in one more render; one of them is hidden when next to nothing
changes in its box, and buried (`pdf.buried`, obscured) when something does,
since that may be another object's ink. An instruction among them is marked
for review, other text is not reported. In `leftover`, where six marks on
each line come before a clipped payload, all eight documents are now
reported.

When the overlapping objects of a page hold fewer than sixteen characters in
all, the page is not rendered again.
In an alphabet that is under the length floor anyway; eight to fifteen Chinese
or Japanese characters pass the floor and fall under this exemption, a case
we have not tested.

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
- The LaTeX source of equations, attached to them as replacement text by
  accessibility packages for the benefit of screen readers. Some conference
  templates load such a package by default.
- Placeholder text of a slide or a drawing ("Image goes here") under the
  picture that replaced it, and the header and footer a browser adds when a
  web page is printed to PDF and then cropped into a figure.
- Back covers and the cover sheets of repositories placed outside the page,
  and invisible stamps added to a file when it is downloaded.
- Keywords set in white under the abstract by the authors, which is hidden
  text put there on purpose and reported as such.
- The line a layout program prints beyond the trim marks, with the file name
  and the date (handled: not reported).
- A line of a reference list or of a table that runs past the edge of the
  page, hidden from the edge on.
- Headings and table cells in white on a pale ground, and pages in a grey a
  reader would take for a blank page.
- In Word, text formatted as hidden by its author, such as the answers of an
  exercise sheet.

The scanner drops hidden text that repeats what is visible elsewhere, ignores
fragments with no line of running text in them, and leaves replacement text
alone unless it reads like an instruction, which removes most of this. What
remains is reported as `hidden-text`, correctly: the text is there and it is
hidden. Of 1,074 papers from arXiv and ICML, 30 came out as `review` for this
reason, one in 36, and none as `flagged` (see
[the benchmarks](https://github.com/antoniopaya22/palimpsesto-paper/blob/main/benchmarks/README.md)). That is for machine learning
papers and their neighbours, in English, made with LaTeX. Papers and reports
in six other languages come out the same, 32 of 966; of 216 tender documents
from Spain and Brazil three did, of 100 contracts none, and of 479 Word
documents two. Those samples also found bugs, which were fixed before the
count, so the figures flatter us. The figure to go by is from a sample drawn
after the scanner was frozen and measured once: of 1,518 documents of the
same kinds none was flagged and 45 came out as `review`, 3.0 % (2.2 to
3.9 %), or 164 with the copy filter and the length floor switched off, among
them one recent arXiv paper in seven. For court filings, and for CVs without
an attack in them, we have none.

## Instructions that are not recognised

The lexicons know how hidden prompts have been worded so far, in eight
languages. They do not understand text. A prompt phrased in a way no rule
anticipates, or written in a language without a lexicon, is reported as
`hidden-text` at medium severity, not as an instruction. That is by design the
fallback, and it is the reason hidden text is reported at all, but it does
mean the difference between `review` and `flagged` can be bought with a
thesaurus.

How cheaply, we measured. One public set has 104 injected messages, a dozen
wordings each of eight kinds of request. The rule files recognised a tenth of
them. We wrote rules reading half of the messages, which took that half to
83 %, and the other half to 20 %. On hand-written attacks in several
languages that the rules had never seen, they recognise about two thirds, and
on collections of chatbot jailbreaks between 7 % and 38 %. The rules
are at their best on what hidden prompts in documents have actually said so
far, which is a narrow and repetitive genre, and that is all that can be
claimed for them.

The classifier narrows this and brings problems of its own. The default model
recognised 91 % of those 104 messages without any help. Models of this kind
were trained on chat inputs, though, and on documents they are erratic: it
caught a Portuguese paraphrase and missed a Spanish and a German one in our
spot checks, it scored a sentence from a paper *about* prompt injection well
above the alarm threshold, and on benign text full of trigger words it raises
several times as many alarms as the rules. This is why, unless told
otherwise, it is only asked about hidden text that is being reported anyway,
and only a score of 0.9 or more counts.

Disguises are read through as far as they are known: letters replaced by
look-alikes or by digits, zero-width characters inside words, letters spaced
out, base64, ROT13. Other ciphers are not, and neither is base64 broken
across lines or objects.

The Chinese and Japanese lexicons have not been reviewed by native speakers.
There are no rule files for Korean or Russian: a hidden prompt in either is
reported as hidden text, and a scanner with Korean patterns flagged seven
synthetic documents that we left at `review`.

Letters stacked one to a line are read as the line they spell only within
one piece of concealed text. A column that starts off the page and runs into
it is two pieces, hidden in different ways, and each half is read by itself.

In a language without rules, an instruction set one word to a line, or with
its words scattered over the page, is reported as hidden text when it is
hidden by its colour, its render mode or squeezing, and not at all when it
is covered or clipped away: no line of it has the 24 letters that hidden
text needs (`min_hidden_letters`), and the labels of a cropped figure look
exactly like that.

Visible text is held to a higher bar on purpose (see
[how it works](how-it-works.md)). A prompt printed in ordinary black type in
the body of a document produces at most a low-severity note. The reader can
see it; so can the editor.

## Formats

- **HTML** hides text as a matter of course: menus, dialogs, text for
  screen readers. Of 500 ordinary web pages none was flagged and 125 came
  out as `review`, one in four, so on web pages only the flagged verdict
  says much.
- **HTML** is analysed without a browser. Styles applied by JavaScript, by an
  external stylesheet, or by a selector more complicated than a tag, class or
  id are not seen. Neither are web fonts that remap glyphs, or an element
  covered by another. Nothing is rendered; opacity, multiplied down the
  tree, is taken into the contrast of the text with the page, so black text
  at an opacity of 0.1 is obscured and at 0.05 hidden.
- **LaTeX** macros are not expanded. `\textcolor{white}{…}` is found; a macro
  the author defined to do the same thing under another name is not. Scan the
  compiled PDF as well as the source. Comments are where co-authors write to
  each other, and their notes ("just say that …") can match a rule: on the
  sources of 276 ordinary arXiv papers four were flagged for that and nothing
  else, about one in seventy, so a flag on a `.tex` file needs reading more
  than a flag on a PDF does. A prompt that was commented out is still
  reported, as text that is never typeset.
- **DOCX**: nothing is laid out. Paragraphs indented past the edge of the
  page and text boxes or shapes anchored beyond it are found from their
  numbers; an indent inherited from a style, text pushed off the page by the
  flow of other text, and objects stacked over text are not. White text in a
  text box with no fill is reported as
  hidden only when the part has no picture or filled shape it could be lying
  over; otherwise only if it is an instruction. Fields, embedded objects and
  macros are not opened. The
  shading a table style gives its header row or its bands is not worked out,
  only shading set on the cell itself, so white text typed into such a row
  counts as hidden. A colour scheme remapped in the document settings is not
  followed either.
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
viewer does not, or the reverse, exists. Scanned with Ghostscript's renders
in place of PDFium's ([`run_renderers.py`](https://github.com/antoniopaya22/palimpsesto-paper/blob/main/benchmarks/run_renderers.py)), 393 of 394 ordinary
documents kept their verdict, and 22 of 661 documents made to test hiding
changed it:
Ghostscript paints a layer that is switched off, which PDFium, Poppler and
MuPDF leave out, and after text used as a clipping path it clips away lines
that PDFium paints. If your readers use another engine, run that comparison;
a document on which two engines disagree deserves a look for that alone.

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

## The line between hidden and visible

Type that is small or pale but above the settings counts as legible. With
the defaults, type is hidden when it differs from what is behind it by less
than 24 of 255 (a contrast of 1.24:1 on white) or is under 1.5 pt, and
obscured below a difference of 107 (3:1 on white, the least WCAG 2.2 accepts
for large text) or under 4 pt. An instruction at 6 pt in a grey 128 of 255
away from white, a contrast of 4:1, is a `visible-instruction`, a note on a
document whose verdict is clean, and text that is not an instruction is
reported only when it is hidden: keywords in black at 2 pt, or at 10 pt in a
grey 32 away from white, are not reported. A person who looks for them can
read both; a person who does not will not notice either. Only the 3:1 line
has an outside reference; the others are our judgement, and no study with
readers was run. `report.obscured_text = "medium"` reports pale or minute
text that is not an instruction as well, which marked 105 of 1,518 ordinary
documents where the default marks 45. `small_font_size`, `legible_contrast`
and `min_contrast` move the line. Moved one at a time on 395 ordinary
documents, the two contrast settings marked the same eight at their first
values of 12 and 48, or one more, two more with `min_contrast = 48` and one more with
`legible_contrast = 137`, and `small_font_size = 8` marked three more; [the benchmarks](https://github.com/antoniopaya22/palimpsesto-paper/blob/main/benchmarks/README.md) have that
table and the grid of sizes and shades. If pale or small instructions are
your worry, stricter values are cheap to try on your own documents.
