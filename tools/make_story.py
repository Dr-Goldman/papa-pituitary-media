#!/usr/bin/env python3
"""Make a 1080x1920 Instagram story image for each queued post.

Story = the post's cover art, the paper's title and journal, and the paper's DOI
link printed underneath (the Instagram API can't add tappable link stickers).
Only text already in the approved caption.txt is used: title, journal, DOI.

  python3 tools/make_story.py [queue/NNN-slug ...]    # default: every queue folder
Writes stories/<folder name>.jpg
"""
import os, re, sys
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.environ.get("STORY_FONTS", os.path.join(ROOT, "tools", "fonts"))
W, H = 1080, 1920
BG, INK, MUTED, ACCENT = (15, 18, 32), (240, 242, 248), (170, 176, 196), (140, 178, 240)


def font(name, size):
    return ImageFont.truetype(os.path.join(FONTS, name), size)


def parse(caption):
    ig = re.split(r"\n-+\s*X\s*/\s*Twitter\s*-+\n", caption)[0]
    lines = ig.split("\n")
    art = None
    if lines and lines[0].startswith("Cover art:"):
        m = re.match(r'Cover art:\s*"(.+?)"', lines[0])
        art = m.group(1) if m else None
        # research starts after the first blank line
        i = lines.index("") if "" in lines else 0
        lines = lines[i + 1:]
    first = next(l for l in lines if l.strip())
    m = re.match(r"(.+?)\s+(?:New in|Published in) (.+?)\.?\s*$", first.strip())
    title, journal = (m.group(1).strip(), m.group(2).strip()) if m else (first.strip(), "")
    if not m:
        # "New in <Journal>" may also sit on its own line under the title
        j = re.match(r"(?:New in|Published in) (.+?)\.?\s*$", "\n".join(lines).split(first, 1)[1].strip().split("\n")[0])
        journal = j.group(1).strip() if j else ""
    d = re.search(r"DOI:\s*(?:https?://)?doi\.org/(\S+)", ig)
    if not d:
        body = ig.split("Explainer")[0]
        d = re.search(r"(?:https?://)?doi\.org/(\S+)", body)
    doi = d.group(1).rstrip(".,)") if d else None
    return art, title, journal, doi


def wrap(draw, text, fnt, width):
    words, out, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=fnt) <= width:
            cur = t
        else:
            out.append(cur); cur = w
    if cur:
        out.append(cur)
    return out


def make(folder, out_dir):
    name = os.path.basename(folder.rstrip("/"))
    art, title, journal, doi = parse(open(os.path.join(folder, "caption.txt")).read())
    if not doi:
        print("skip %s: no DOI in caption" % name); return None
    # Keep text inside Instagram's story safe zone (~250 px clear top and bottom).
    CW, CH, CY = 816, 1020, 300
    cover = Image.open(os.path.join(folder, "01-art.jpg")).convert("RGB").resize((CW, CH), Image.LANCZOS)
    im = Image.new("RGB", (W, H), BG)
    x = (W - CW) // 2
    im.paste(cover, (x, CY))
    d = ImageDraw.Draw(im)
    maxw = CW
    if art:
        d.text((x, CY - 62), art, font=font("Caladea-Italic.ttf", 42), fill=MUTED)
    else:
        d.text((x, CY - 56), "New research post", font=font("Inter-SemiBold.otf", 34), fill=MUTED)
    y = CY + CH + 32
    tf = font("Caladea-Bold.ttf", 40)
    tl = wrap(d, title, tf, maxw)
    while len(tl) > 3 and tf.size > 32:
        tf = font("Caladea-Bold.ttf", tf.size - 2); tl = wrap(d, title, tf, maxw)
    if len(tl) > 4:
        tl = tl[:4]; tl[-1] = tl[-1].rstrip(".,;:") + "…"
    for l in tl:
        d.text((x, y), l, font=tf, fill=INK); y += int(tf.size * 1.2)
    if journal:
        y += 6
        d.text((x, y), journal, font=font("Inter-Regular.otf", 30), fill=MUTED); y += 44
    y += 14
    d.text((x, y), "Read the paper:", font=font("Inter-SemiBold.otf", 28), fill=MUTED)
    d.text((x, y + 38), "doi.org/" + doi, font=font("Inter-SemiBold.otf", 34 if len(doi) < 34 else 30), fill=ACCENT)
    if y + 38 + 40 > H - 220:
        print("warning %s: text reaches %d px (safe limit %d)" % (name, y + 78, H - 220))
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, name + ".jpg")
    im.save(out, quality=90)
    print("wrote", out)
    return out


if __name__ == "__main__":
    folders = sys.argv[1:] or sorted(os.path.join(ROOT, "queue", n) for n in os.listdir(os.path.join(ROOT, "queue"))
                                     if os.path.isdir(os.path.join(ROOT, "queue", n)))
    for f in folders:
        make(f, os.path.join(ROOT, "stories"))
