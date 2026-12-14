#!/usr/bin/env python3
"""
End-to-end article-to-EPUB orchestrator using OpenCode + local Qwen + Playwright MCP.

Flow:
  1. Pre-flight check: verify `opencode` and Ollama model are available.
  2. Launch `opencode run -m ollama/qwen4-35b-a3b:iq3_xxs --auto --archived`
     from ~/workspace/epubber with Playwright MCP enabled.
  3. Qwen navigates to the URL in Playwright, dismisses benign cookie/modal popups,
     scrolls & captures rendered DOM + in-browser images directly to disk via
     `browser_evaluate(filename=..., format="string")`, runs `epubber.py`,
     verifies the extracted word count/preview (retrying with `--selector` if needed),
     and closes the browser.
  4. Wrapper validates the final EPUB, falls back to building from captured HTML if
     needed, and moves the EPUB to your current working directory.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import uuid
import warnings
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

warnings.filterwarnings("ignore", message=".*urllib3 v2 only supports OpenSSL.*")
import requests

# Allow importing validate_epub / slugify from sibling epubber.py
PROJECT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_DIR))
import epubber  # noqa: E402

DEFAULT_MODEL = "ollama/qwen4-35b-a3b:iq3_xxs"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"

CAPTURE_JS = """\
async () => {
  for (let y = 0; y < document.body.scrollHeight; y += 700) {
    window.scrollTo(0, y);
    await new Promise(r => setTimeout(r, 150));
  }
  window.scrollTo(0, 0);
  await new Promise(r => setTimeout(r, 600));
  const imgs = Array.from(document.querySelectorAll('article img, .article-content img, .entry-content img, main img, img'));
  const skipSel = '.code-block, [class*="inline-promo"], [class*="gpt-ad"], [class*="share-button"], [class*="pk-share"], [class*="social-share"], [class*="sponsored"], [class*="related-post"], [class*="newsletter"], [class*="recirc"], [data-event-module*="recirc"], [data-event-module*="related"], [data-event-module*="recommended"]';
  const relatedHeadRe = /^(recommended reading|related content|related stories|related articles|related posts|more stories|read next|explore more topics)/i;
  const seen = new Set();
  for (const img of imgs) {
    if (seen.has(img)) continue;
    seen.add(img);
    if (img.closest(skipSel)) continue;
    const sec = img.closest('section, aside');
    if (sec) {
      const h = sec.querySelector('h2, h3, h4');
      if (h && relatedHeadRe.test((h.textContent || '').trim())) continue;
    }
    if (img.naturalWidth > 0 && img.naturalWidth <= 3 && img.naturalHeight <= 3) continue;
    const src = img.getAttribute('data-pk-src') || img.getAttribute('data-src') || img.currentSrc || img.src;
    if (!src || src.startsWith('data:')) continue;
    try {
      const resp = await fetch(src, { credentials: 'include' });
      if (resp.ok) {
        const blob = await resp.blob();
        if (blob.type.startsWith('image/') && !blob.type.includes('svg')) {
          const dataUrl = await new Promise((res, rej) => {
            const fr = new FileReader();
            fr.onloadend = () => res(fr.result);
            fr.onerror = rej;
            fr.readAsDataURL(blob);
          });
          img.setAttribute('data-captured-src', dataUrl);
          continue;
        }
      }
    } catch (e) {}
    try {
      if (img.complete && img.naturalWidth > 0) {
        const c = document.createElement('canvas');
        c.width = img.naturalWidth;
        c.height = img.naturalHeight;
        c.getContext('2d').drawImage(img, 0, 0);
        img.setAttribute('data-captured-src', c.toDataURL('image/png'));
      }
    } catch (e) {}
  }
  return '<!DOCTYPE html>\\n' + document.documentElement.outerHTML;
}"""


def find_opencode_bin() -> str:
    found = shutil.which("opencode")
    if found:
        return found
    candidate = Path.home() / ".opencode" / "bin" / "opencode"
    if candidate.exists():
        return str(candidate)
    raise FileNotFoundError(
        "Could not find `opencode` on PATH or at ~/.opencode/bin/opencode."
    )


def check_ollama(model: str) -> None:
    """Verify Ollama is reachable and has the requested model."""
    if not model.startswith("ollama/"):
        return
    ollama_name = model[len("ollama/"):]
    try:
        resp = requests.get(OLLAMA_TAGS_URL, timeout=4)
        resp.raise_for_status()
        models = [m.get("name", "") for m in resp.json().get("models", [])]
    except Exception as exc:
        raise RuntimeError(
            f"Cannot reach Ollama at {OLLAMA_TAGS_URL} ({exc}). "
            "Start Ollama first (e.g. `ollama serve` or launch the Ollama app)."
        ) from exc

    if ollama_name not in models and f"{ollama_name}:latest" not in models:
        print(
            f"[warn] Model '{ollama_name}' not found in `ollama list` ({len(models)} models found). "
            "Proceeding anyway in case it is aliased in OpenCode.",
            file=sys.stderr,
        )


def build_shepherd_prompt(
    url: str,
    rel_html: str,
    rel_epub: str,
    custom_selector: Optional[str] = None,
) -> str:
    selector_flag = f' --selector "{custom_selector}"' if custom_selector else ""
    build_cmd = (
        f'./.venv/bin/python3 epubber.py '
        f'--html "{rel_html}" '
        f'--base-url "{url}" '
        f'-o "{rel_epub}"{selector_flag}'
    )

    return f"""\
Convert this article URL into a validated EPUB 3.0 file using Playwright MCP and the local Python builder.

Target URL: {url}

Follow these exact steps in order:

1. Navigate:
   Call Playwright `browser_navigate` to `{url}`.

2. Inspect & dismiss benign overlays:
   Call `browser_snapshot` to verify the article loaded.
   - If a cookie consent banner, newsletter modal, or "Continue reading" / "Read more" button blocks the article, click it with `browser_click` and wait 1-2 seconds.
   - If the page is gated by a CAPTCHA, human verification check, or hard login/paywall, DO NOT attempt to bypass it: call `browser_close`, reply starting with `BLOCKED:` explaining why, and stop.

3. Capture rendered DOM + images directly to disk (do NOT dump HTML into chat):
   Call `browser_evaluate` with:
   - `filename`: `{rel_html}`
   - `format`: `string`
   - `function`:
```js
{CAPTURE_JS}
```
   Do NOT read or print `{rel_html}`.

4. Build & validate the EPUB using the bash tool:
   Run this exact command:
   `{build_cmd}`

5. Verify the builder output (`STATUS`, `TITLE`, `WORDS`, `IMAGES`, `IMAGE_ALTS`, `PREVIEW`, `TAIL_PREVIEW`):
   - If `STATUS: VALID`, `WORDS >= 100`, `PREVIEW` and `TAIL_PREVIEW` look like clean article prose (no leftover ads, share counts, promo banners, or related-post lists), and `IMAGE_ALTS` contain no obvious ad banners, proceed to Step 6.
   - If `WORDS < 100` or `PREVIEW` looks like menus/sidebar instead of the article, run ONE tiny `browser_evaluate` (without `filename`) to identify the CSS selector of the element containing the main article text, then re-run `epubber.py` with `--selector "<that-selector>"` and `-o "{rel_epub}"`.
   - If `TAIL_PREVIEW` or `IMAGE_ALTS` still show leftover ads/promos/social-share widgets, find their CSS selector and re-run `epubber.py` adding `--remove-selector "<css>"`.

6. Cleanup & report:
   Call `browser_close`. Then reply concisely with:
   - `DONE` (or `BLOCKED: <reason>`)
   - Title, word count, and embedded image count.
"""


def read_epub_title(epub_path: Path) -> str:
    """Extract <dc:title> from OEBPS/content.opf inside an EPUB."""
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            opf = ET.fromstring(zf.read("OEBPS/content.opf"))
            title_el = opf.find(".//{http://purl.org/dc/elements/1.1/}title")
            if title_el is not None and title_el.text and title_el.text.strip():
                return title_el.text.strip()
    except Exception:
        pass
    return "article"


def run_fallback_builder(
    html_path: Path,
    url: str,
    epub_path: Path,
    selector: Optional[str],
) -> None:
    """Run epubber.py directly if Qwen captured the HTML but didn't finish building."""
    venv_python = PROJECT_DIR / ".venv" / "bin" / "python3"
    cmd = [
        str(venv_python),
        str(PROJECT_DIR / "epubber.py"),
        "--html",
        str(html_path),
        "--base-url",
        url,
        "-o",
        str(epub_path),
    ]
    if selector:
        cmd.extend(["--selector", selector])
    print("[article2epub] Running epubber.py fallback on captured HTML...", file=sys.stderr)
    subprocess.run(cmd, cwd=str(PROJECT_DIR), check=True)


def main() -> int:
    orig_cwd = Path.cwd()

    parser = argparse.ArgumentParser(
        description="End-to-end article-to-EPUB pipeline powered by OpenCode + Qwen + Playwright MCP."
    )
    parser.add_argument("url", help="Article URL to fetch and convert.")
    parser.add_argument("-o", "--output", help="Output .epub path (defaults to ./<article-title>.epub).")
    parser.add_argument(
        "-m",
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenCode model ID (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument("--selector", help="Optional CSS selector hint for the article container.")
    parser.add_argument(
        "--standalone",
        action="store_true",
        help="Run OpenCode with a private server instead of the background service.",
    )
    parser.add_argument(
        "--keep-capture",
        action="store_true",
        help="Keep .runs/<run_id>/capture.html after finishing for debugging.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=420,
        help="Timeout in seconds for the OpenCode shepherd run (default: 420).",
    )
    parser.add_argument(
        "--open",
        dest="open_after",
        action="store_true",
        help="Open the generated EPUB on macOS after creating it.",
    )
    parser.add_argument("--no-open", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    try:
        opencode_bin = find_opencode_bin()
        check_ollama(args.model)
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1

    run_id = f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    run_dir = PROJECT_DIR / ".runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    rel_html = f".runs/{run_id}/capture.html"
    rel_epub = f".runs/{run_id}/output.epub"
    abs_html = PROJECT_DIR / rel_html
    abs_epub = PROJECT_DIR / rel_epub

    prompt = build_shepherd_prompt(args.url, rel_html, rel_epub, args.selector)

    cmd = [
        opencode_bin,
        "run",
        "-m",
        args.model,
        "--auto",
        "--archived",
        "--title",
        f"epubber: {args.url[:60]}",
    ]
    if args.standalone:
        cmd.append("--standalone")
    cmd.append(prompt)

    print(f"[article2epub] Launching OpenCode ({args.model}) with Playwright MCP...", file=sys.stderr)
    print(f"[article2epub] Run workspace: {run_dir}", file=sys.stderr)

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(PROJECT_DIR),
            timeout=args.timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        print(f"[error] OpenCode timed out after {args.timeout}s.", file=sys.stderr)
        return 1

    # Fallback: if OpenCode captured HTML cleanly but exited before running epubber.py
    if not abs_epub.exists() and abs_html.exists() and abs_html.stat().st_size > 200:
        try:
            run_fallback_builder(abs_html, args.url, abs_epub, args.selector)
        except Exception as exc:
            print(f"[error] Fallback EPUB build failed: {exc}", file=sys.stderr)
            return 1

    if not abs_epub.exists():
        print(
            f"[error] No EPUB was produced (OpenCode exit code {proc.returncode}). "
            f"Captured HTML present: {abs_html.exists()}. "
            f"Inspect {run_dir} if needed.",
            file=sys.stderr,
        )
        return 1

    # Final strict verification before moving to destination
    try:
        epubber.validate_epub(abs_epub)
    except Exception as exc:
        print(f"[error] Generated EPUB failed validation: {exc}", file=sys.stderr)
        return 1

    if args.output:
        dest = Path(args.output)
        if not dest.is_absolute():
            dest = orig_cwd / dest
    else:
        title = read_epub_title(abs_epub)
        dest = orig_cwd / f"{epubber.slugify(title)}.epub"

    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(abs_epub), str(dest))

    if not args.keep_capture:
        shutil.rmtree(run_dir, ignore_errors=True)

    print(f"\n[article2epub] Ready: {dest.resolve()}")

    if args.open_after and not args.no_open and sys.platform == "darwin":
        subprocess.run(["open", str(dest)], check=False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
