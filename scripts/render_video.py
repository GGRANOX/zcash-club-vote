"""Render the demo video from the real recorded run (no audio, captions burned in).

Input:  demo-out/demo-log.jsonl   every event printed by the organizer, members and auditor, with timestamps
        demo-out/demo-terminal.txt  the full terminal output of scripts/demo.py
        demo-out/chain-view.txt     a ballot transaction as an outside node sees it
        demo-out/tests.txt          the unit test run
Output: demo-out/club-vote-demo.mp4  (1920x1080, 10 fps, H.264)

Every line on screen is text the programs printed, in order. Waiting for blocks is shortened,
and the screen says so ("time compressed") with the real duration of each step.
"""
import json
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo-out"
W, H, FPS = 1920, 1080, 10
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/opentype/inter/Inter-Regular.otf"
SANS_B = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"
SANS_SB = "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf"
BG, PANEL, LINE = (15, 17, 21), (23, 26, 33), (38, 43, 54)
TEXT, MUTED, GOLD = (232, 234, 240), (138, 147, 166), (244, 183, 40)
GREEN, RED, BLUE, PURPLE = (76, 195, 138), (239, 91, 91), (110, 168, 254), (190, 140, 255)
ACTOR = {"organizer": GOLD, "auditor": PURPLE, "mallory": RED}

f_mono = ImageFont.truetype(MONO, 20)
f_title = ImageFont.truetype(SANS_B, 32)
f_small = ImageFont.truetype(SANS, 22)
f_cap = ImageFont.truetype(SANS_SB, 36)
f_big = ImageFont.truetype(SANS_B, 72)
f_card = ImageFont.truetype(SANS, 36)
CHAR_W = f_mono.getlength("x")
COLS = int((W - 120) // CHAR_W)

# stage prefix -> (seconds on screen, caption)
SCENES = [
    ("1.", 9, "Four club members create keys. Their public keys and Zcash addresses form the roster."),
    ("2.", 13, "The organizer publishes the vote: question, options, roster, block windows, and a 0.2 ZEC budget."),
    ("3.", 14, "Each member sends a blinded credential, signed with their member key, in a shielded memo."),
    ("Attack 1", 13, "Mallory is not a member and claims Alice's seat. The signature check rejects her. "
                     "The club blind-signs credentials for the real members."),
    ("4.", 18, "Members unblind their credentials and vote in shielded transactions. "
               "The organizer sees each vote, but not who cast it."),
    ("Attack 2", 9, "Dave tries to vote a second time with the same credential."),
    ("Attack 3", 9, "Mallory forges a credential without the club's signature."),
    ("5.", 17, "Double vote and forgery rejected. One transaction publishes the result hash "
               "and pays the budget to the winner."),
    ("6.", 8, "Alice checks that her anonymous credential is in the published results."),
    ("7.", 20, "An independent auditor reads raw blocks, decrypts the ballot box with its viewing key, "
               "recounts, and checks the payout."),
    ("8.", 14, "Someone edits the results file to change the outcome. The auditor catches it."),
    ("9.", 10, "What everyone else sees on chain: Orchard actions and a fee. No sender, amount, or memo."),
]


def wrap(text, cols=COLS):
    out = []
    while len(text) > cols:
        cut = text.rfind(" ", 0, cols)
        cut = cut if cut > cols // 2 else cols
        out.append(text[:cut])
        text = "    " + text[cut:].lstrip()
    return out + [text]


def color_for(line):
    if "REJECTED" in line or "FAIL" in line or "PROBLEMS FOUND" in line:
        return RED
    if "PASS" in line or "VERIFIED" in line or "paid 0.2" in line or "is in the published" in line:
        return GREEN
    for actor, col in ACTOR.items():
        if re.match(rf"\[\d\d:\d\d:\d\d\] {actor}\b", line):
            return col
    return TEXT


def load_stages():
    stages, cur = [], None
    for raw in (OUT / "demo-log.jsonl").read_text().splitlines():
        e = json.loads(raw)
        if e["actor"] == "stage":
            cur = {"title": e["text"], "lines": [], "t0": e["t"], "t1": e["t"]}
            stages.append(cur)
            continue
        stamp = __import__("time").strftime("%H:%M:%S", __import__("time").localtime(e["t"]))
        cur["lines"].append(f"[{stamp}] {e['actor']:9} {e['text']}")
        cur["t1"] = e["t"]
    term = (OUT / "demo-terminal.txt").read_text().splitlines()
    for s in stages:
        if s["title"].startswith("5."):
            s["lines"] += [l for l in term if l.startswith("printer shop wallet balance")]
        if s["title"].startswith("7."):  # the same audit then runs again for the ru/kk reports: show it once
            first = next(i for i, l in enumerate(s["lines"]) if "VERDICT" in l)
            s["lines"] = s["lines"][: first + 1]
        if s["title"].startswith("9."):
            s["lines"] = (OUT / "chain-view.txt").read_text().splitlines()
    for a, b in zip(stages, stages[1:]):
        a["real"] = max(0, b["t0"] - a["t0"])
    stages[-1]["real"] = 1
    return stages


def frame_terminal(title, lines, shown, caption, badge):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 70], fill=PANEL)
    d.text((40, 17), "Club Vote", font=f_title, fill=GOLD)
    d.text((250, 23), title, font=f_small, fill=TEXT)
    d.text((W - 610, 23), "real run · local Zcash regtest · 4 zcashd nodes", font=f_small, fill=MUTED)
    rows = []
    for line in lines[:shown]:
        col = color_for(line)
        rows += [(r, col) for r in wrap(line)]
    max_rows = (H - 70 - 170 - 40) // 30
    rows = rows[-max_rows:]
    y = 95
    for text, col in rows:
        d.text((60, y), text, font=f_mono, fill=col)
        y += 30
    if badge:
        bw = d.textlength(badge, font=f_small) + 40
        d.rounded_rectangle([W - bw - 40, H - 230, W - 40, H - 190], 10, fill=LINE)
        d.text((W - bw - 20, H - 224), badge, font=f_small, fill=MUTED)
    d.rectangle([0, H - 170, W, H], fill=PANEL)
    d.line([0, H - 170, W, H - 170], fill=LINE, width=2)
    cy = H - 150
    for cl in wrap_px(caption, f_cap, W - 160):
        d.text((80, cy), cl, font=f_cap, fill=TEXT)
        cy += 48
    return img


def wrap_px(text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if font.getlength(test) > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = test
    return lines + [cur]


def card(lines):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    y = 300
    for i, (text, font, col) in enumerate(lines):
        for l in wrap_px(text, font, W - 300):
            d.text(((W - d.textlength(l, font=font)) / 2, y), l, font=font, fill=col)
            y += font.size + 22
        y += 18
    return img


def main():
    stages = load_stages()
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                           "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                           str(OUT / "club-vote-demo.mp4")], stdin=subprocess.PIPE)
    total = 0.0
    written = 0
    marks = []

    def emit(img, seconds):
        nonlocal total, written
        total += seconds
        data = img.tobytes()
        while written < round(total * FPS):   # carry rounding so the scene timings stay exact
            ff.stdin.write(data)
            written += 1

    emit(card([("Club Vote", f_big, GOLD),
               ("Private, verifiable club voting on Zcash, where the budget follows the vote", f_card, TEXT),
               ("Real run: four zcashd v6.20 nodes on a local regtest chain, Orchard shielded transactions. "
                "Test funds only. Not for government elections.", f_small, MUTED)]), 7)
    tests = (OUT / "tests.txt").read_text().splitlines()
    emit(frame_terminal("Unit tests: python3 -m unittest", tests[-26:], len(tests),
                        "30 unit tests cover every rule: eligibility, double votes, forgeries, block windows, payouts.",
                        ""), 6)
    marks.append(("intro", 0.0))
    for prefix, secs, caption in SCENES:
        marks.append((prefix, total))
        s = next(x for x in stages if x["title"].startswith(prefix))
        n = len(s["lines"])
        badge = f"time compressed · real step: {s['real']:.0f} s" if s["real"] > secs else ""
        reveal = secs * 0.6
        for i in range(1, n + 1):  # lines appear one by one, in the order they were printed
            emit(frame_terminal(s["title"], s["lines"], i, caption, badge), reveal / n)
        emit(frame_terminal(s["title"], s["lines"], n, caption, badge), secs - reveal)
    marks.append(("outro", total))
    emit(card([("Verified from the chain", f_big, GREEN),
               ("Eligible members only · one vote each · nobody knows who voted what · "
                "anyone with the viewing key can recount · budget paid to the winner in the result transaction",
                f_card, TEXT),
               ("github.com/GGRANOX/zcash-club-vote · AI-assisted build, disclosed in the README", f_small, MUTED)]), 8)
    ff.stdin.close()
    ff.wait()
    print(f"rendered {total:.1f} s")
    for name, t in marks:
        print(f"  {int(t // 60)}:{t % 60:04.1f}  {name}")


if __name__ == "__main__":
    main()
