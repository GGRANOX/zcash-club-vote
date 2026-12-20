"""Small helpers shared by the command-line tools."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

LOG_PATH = os.environ.get("CLUBVOTE_LOG")  # optional JSONL event log (used to render the demo video)


def say(actor: str, text: str, **data):
    """Print a human-readable line and, if CLUBVOTE_LOG is set, append a structured event."""
    stamp = time.strftime("%H:%M:%S")
    print(f"[{stamp}] {actor:9} {text}", flush=True)
    if LOG_PATH:
        with open(LOG_PATH, "a") as f:
            f.write(json.dumps({"t": time.time(), "actor": actor, "text": text, **data}) + "\n")


def read_json(path) -> dict:
    return json.loads(Path(path).read_text())


def write_json(path, obj, secret: bool = False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
    if secret:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def audit_bin() -> str:
    """Path of the Rust note-decryption tool (built with `cargo build --release` in auditor-rs/)."""
    env = os.environ.get("CLUBVOTE_AUDIT_BIN")
    if env:
        return env
    here = Path(__file__).resolve().parent.parent
    for cand in (here / "auditor-rs/target/release/clubvote-audit", Path(shutil.which("clubvote-audit") or "")):
        if cand and cand.is_file():
            return str(cand)
    raise SystemExit("clubvote-audit not found: run `cargo build --release` in auditor-rs/ or set CLUBVOTE_AUDIT_BIN")


def derive_uivk(network: str, ufvk: str) -> str:
    return subprocess.run([audit_bin(), "uivk", network, ufvk], check=True, capture_output=True, text=True).stdout.strip()
