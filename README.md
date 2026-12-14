# epubber

End-to-end article-to-EPUB 3.0 pipeline using **OpenCode + `ollama/qwen4-35b-a3b:iq3_xxs` + Playwright MCP** to fetch articles and shepherd extraction, backed by a deterministic Python EPUB builder & validator.

## Architecture

1. **`article2epub` / `article2epub.py` (Orchestrator CLI)**
   - Pre-flight checks Ollama (`127.0.0.1:11434`) and `opencode`.
   - Creates an isolated run folder `.runs/<run_id>/`.
   - Invokes `opencode run -m ollama/qwen4-35b-a3b:iq3_xxs --auto --archived` in this workspace.
   - Falls back to running `epubber.py` directly if Qwen captured the HTML but exited before the build step.
   - Re-validates the final `.epub`, moves it to your current working directory, and cleans up `.runs/<run_id>/`.

2. **OpenCode + Qwen + Playwright MCP (Browser Fetch & Shepherd)**
   - Navigates with `browser_navigate` and checks `browser_snapshot` (dismisses cookie/newsletter banners or "Read more" buttons; stops cleanly on CAPTCHAs/login walls).
   - Runs `browser_evaluate(..., filename=".runs/<run_id>/capture.html", format="string")` to scroll for lazy images, inline article images in-browser as `data-captured-src` (using the browser's cookies/TLS), and write the rendered DOM **directly to disk** so Qwen's context window never fills up with HTML/base64.
   - Invokes `epubber.py` and checks `WORDS` / `PREVIEW` — retrying with `--selector` if a site's layout wasn't matched by default selectors.

3. **`epubber.py` (Deterministic EPUB 3.0 Builder & Validator)**
   - Strips nav/header/footer/scripts/ads (`.ht-dm-article-toggle-wrap`, `gpt.js`, `doubleclick`, `.gpt-ad-*`).
   - Embeds inlined images (or downloads remaining ones), validates MIME types from magic bytes, serializes strict UTF-8 XHTML via `lxml`, packages EPUB 3.0 (`mimetype` uncompressed first, `container.xml`, `content.opf`, `nav.xhtml`, `title.xhtml`, `chapter.xhtml`, `style.css`), and verifies every XML file and image reference.

## Usage

```bash
cd ~/workspace/epubber
./article2epub "https://example.com/some-article"
```

Optional flags:
- `-o my-article.epub` — custom output path
- `-m ollama/qwen3.8:27b` — swap model
- `--selector ".post-body"` — hint a specific CSS selector
- `--standalone` — run OpenCode with a private server instead of the background service
- `--keep-capture` — keep `.runs/<run_id>/capture.html` for debugging
- `--open` — open the generated EPUB on macOS after creating it

### Optional: make `article2epub` available from any folder
```bash
ln -sf ~/workspace/epubber/article2epub ~/.local/bin/article2epub
```
