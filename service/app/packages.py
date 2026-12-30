"""Builds the content package: plain files that can be opened without the application."""
import hashlib
import html
import io
import json
import shutil
import tempfile
import textwrap
import zipfile
from pathlib import Path

from .content import words

CAPTION_WIDTH, CAPTION_LINES = 42, 2


def clock(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def subtitles(content):
    """SRT captions. Each scene's time is shared by its captions, in proportion to their words."""
    blocks, start, number = [], 0.0, 1
    for scene in content["scenes"]:
        lines = textwrap.wrap(content["paragraphs"][scene["paragraph"] - 1]["text"], CAPTION_WIDTH)
        captions = ["\n".join(lines[i:i + CAPTION_LINES]) for i in range(0, len(lines), CAPTION_LINES)]
        total = sum(len(words(c)) for c in captions) or 1
        for caption in captions:
            end = start + scene["seconds"] * len(words(caption)) / total
            blocks.append(f"{number}\n{clock(start)} --> {clock(end)}\n{caption}\n")
            start, number = end, number + 1
    return "\n".join(blocks)


def script(content):
    return f"# {content['title']}\n\n" + "\n\n".join(p["text"] for p in content["paragraphs"]) + "\n"


def preview(content):
    e = html.escape
    cards = "".join(
        f"<article><header>Scene {i} <span>{s['seconds']:g} s</span></header><p class='shot'>{e(s['visual'])}</p>"
        f"<p>{e(content['paragraphs'][s['paragraph'] - 1]['text'])}</p></article>"
        for i, s in enumerate(content["scenes"], 1))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>{e(content['title'])}</title>
<meta name="viewport" content="width=device-width"><style>
body{{font:16px/1.55 system-ui,sans-serif;max-width:60rem;margin:3rem auto;padding:0 1.25rem;color:#1d2433}}
main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(17rem,1fr));gap:1rem}}
article{{border:1px solid #d9dee8;border-radius:10px;overflow:hidden}}article p{{margin:.9rem 1rem}}
header{{padding:.6rem 1rem;font-weight:600}}header span{{float:right;font-weight:400;color:#5b6577}}
.shot{{margin:0!important;padding:1.5rem 1rem;background:#e9eef8;min-height:4.5rem}}</style>
<h1>{e(content['title'])}</h1><p>Storyboard of a fictional story. The text comes from a mock AI.</p>
<main>{cards}</main></html>
"""


def build(root: Path, run, version, approval, content):
    """Write all files, then move the folder into place, so a half-written package is never visible."""
    files = {
        "script.md": script(content),
        "subtitles.srt": subtitles(content),
        "scenes.json": json.dumps(content["scenes"], indent=2, ensure_ascii=False) + "\n",
        "preview.html": preview(content),
    }
    files["manifest.json"] = json.dumps({
        "run": run["id"], "version": version["number"], "content_sha256": approval["sha256"],
        "approved_at": approval["created_at"], "ai": "mock", "fictional": True,
        "files": {name: hashlib.sha256(text.encode()).hexdigest() for name, text in files.items()},
    }, indent=2) + "\n"
    root.mkdir(parents=True, exist_ok=True)
    name = f"{run['id']}-v{version['number']}"
    temporary = Path(tempfile.mkdtemp(prefix=".building-", dir=root))
    try:
        for file, text in files.items():
            (temporary / file).write_text(text, encoding="utf-8", newline="\n")
        shutil.rmtree(root / name, ignore_errors=True)
        temporary.replace(root / name)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return name


def as_zip(folder: Path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(folder.iterdir()):
            archive.write(file, f"{folder.name}/{file.name}")
    return buffer.getvalue()
