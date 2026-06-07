# Dow Story Archive.org Extractor

This repo contains a text-first extractor for the Archive.org item:

https://archive.org/details/dowstoryhistoryo00whit

The script uses Archive.org's metadata endpoint to discover stable source files. For this specific item, the public metadata currently lists OCR and image derivatives, but the OCR XML and page-image endpoints return Archive.org's "Item not available" page. The script does not try to bypass that restriction. It will extract the book when the source files are publicly available or when you provide an authorized local OCR file.

## Setup

Use Python 3.11+.

There are no third-party Python packages, so no install step is required for the text extractor. If you prefer using a virtual environment anyway:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

The logged-in Chrome screenshot/OCR workflow also needs the system `tesseract` binary.

## Text Extraction

Try the default text extraction:

```bash
python3 scripts/archive_to_markdown.py \
  --url https://archive.org/details/dowstoryhistoryo00whit \
  --output outputs/dowstoryhistoryo00whit.md
```

For this item, expect a clear access-restricted error unless the OCR derivative becomes publicly downloadable.

If you already have an authorized local DjVu XML OCR file, use it directly:

```bash
python3 scripts/archive_to_markdown.py \
  --identifier dowstoryhistoryo00whit \
  --djvu-xml /path/to/dowstoryhistoryo00whit_djvu.xml \
  --output outputs/dowstoryhistoryo00whit.md
```

The Markdown output is page-aware. It uses `*_scandata.xml` when available to add leaf numbers, page numbers, and page types.

## Image Extraction Flag

Images are disabled by default. Run with `--extract-images` when you are ready for the larger download:

```bash
python3 scripts/archive_to_markdown.py \
  --identifier dowstoryhistoryo00whit \
  --djvu-xml /path/to/dowstoryhistoryo00whit_djvu.xml \
  --extract-images \
  --image-width 1600 \
  --output outputs/dowstoryhistoryo00whit.md
```

The image flag downloads one JPEG per leaf through Archive.org's page image endpoint and embeds those local image paths in the Markdown. For this item, the same access restriction currently blocks page images too.

## Logged-In Chrome Screenshot/OCR Path

Because this item is access-restricted, the practical path is to use a Chrome tab where you are logged in and have the book borrowed. The Chrome reader renders protected pages as in-browser image blobs; those can be screenshot-cropped and OCRed locally.

Requirements:

- Chrome is logged in to Archive.org.
- The item page shows `Return now`, meaning the loan is active.
- `tesseract` is installed. This machine has `/opt/homebrew/bin/tesseract`.

In Codex with the Chrome browser session connected, run this from the Node REPL after claiming/opening the Archive.org tab:

```js
const { captureBookReaderSpreads } = await import(
  "/Users/rakshithaloori/Projects/the-dow-story-the-history-of-the-dow-chemical Company /scripts/chrome_bookreader_capture.mjs"
);

const result = await captureBookReaderSpreads({
  tab,
  identifier: "dowstoryhistoryo00whit",
  startLeaf: 1,
  maxSpreads: 172,
  delayMs: 1800
});

nodeRepl.write(JSON.stringify(result, null, 2));
```

The capture helper writes to `nodeRepl.tmpDir` because Chrome-side file writes are not allowed directly into this workspace. Copy the capture directory into `outputs/`, then OCR it:

```bash
cp -R /path/from/result/outputDir outputs/dowstoryhistoryo00whit_chrome_capture

python3 scripts/assemble_chrome_ocr_markdown.py \
  --manifest outputs/dowstoryhistoryo00whit_chrome_capture/manifest.json \
  --output outputs/dowstoryhistoryo00whit_chrome_ocr.md
```

Add `--embed-images` when you want the Markdown to include page images:

```bash
python3 scripts/assemble_chrome_ocr_markdown.py \
  --manifest outputs/dowstoryhistoryo00whit_chrome_capture/manifest.json \
  --output outputs/dowstoryhistoryo00whit_chrome_ocr.md \
  --embed-images
```

For quick testing, use a smaller capture:

```js
await captureBookReaderSpreads({ tab, identifier: "dowstoryhistoryo00whit", startLeaf: 1, maxSpreads: 2 });
```

Then run the assembler with `--limit-pages 4`.

## Sources Checked

- Item page: https://archive.org/details/dowstoryhistoryo00whit
- Metadata endpoint: https://archive.org/metadata/dowstoryhistoryo00whit
- Download pattern: `https://archive.org/download/{identifier}/{filename}`
- Page image pattern: `https://archive.org/download/{identifier}/page/n{leaf}_w{width}.jpg`
