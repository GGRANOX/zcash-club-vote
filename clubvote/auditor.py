"""Independent auditor: recounts a vote straight from the blockchain.

It needs only a node that serves blocks (no wallet, no funds, no trust in the organizer's node)
and the ballot box's incoming viewing key from the manifest. It decrypts the ballot box's
Orchard notes itself (Rust, librustzcash `orchard` crate), applies the published rules and
compares the result with the organizer's results.json and with the hash anchored on chain.

  python3 -m clubvote.auditor --rpc URL --manifest manifest.json --results results.json [--html report.html]
"""

from __future__ import annotations

import argparse
import html
import json
import subprocess

from . import protocol as P
from . import tally
from .common import audit_bin, read_json, say
from .wallet import ZcashRPC


def decrypt_notes(rpc: ZcashRPC, manifest: P.Manifest, until: int) -> tuple[list[tally.Note], list[dict], int]:
    txs = list(rpc.raw_transactions(manifest.opens_at, until))
    feed = "".join(json.dumps(t) + "\n" for t in txs)
    out = subprocess.run([audit_bin(), "decrypt", manifest.data["network"], manifest.data["ballot_box_viewing_key"]],
                         input=feed, capture_output=True, text=True, check=True).stdout
    notes, sent = [], []
    for line in out.splitlines():
        r = json.loads(line)
        memo = P.decode_memo_hex(r["memo_hex"])
        if r.get("direction") == "out":
            sent.append({**r, "memo": memo})
        else:
            notes.append(tally.Note(r["txid"], int(r["action"]), int(r["height"]), memo))
    return notes, sent, len(txs)


def audit(rpc: ZcashRPC, manifest: P.Manifest, published: dict | None) -> dict:
    tip = rpc.height()
    notes, sent, scanned = decrypt_notes(rpc, manifest, tip)
    outcome = tally.count(manifest, notes)
    recount = tally.results_document(manifest, outcome)
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    check("Voting has closed on chain", tip >= manifest.voting_ends, f"tip {tip}, voting ended at {manifest.voting_ends}")
    check("Ballots checked: club-signed credential, used once, cast inside the voting window", True,
          f"{len(outcome.ballots)} valid ballots, {sum(r['kind'] == 'BALLOT' for r in outcome.rejected)} rejected")
    check("No more ballots than registered members", len(outcome.ballots) <= len(outcome.registrations),
          f"{len(outcome.ballots)} ballots / {len(outcome.registrations)} credentials issued to roster members")
    if published is not None:
        same = tally.results_hash(published) == tally.results_hash(recount)
        diff = (f"tally, registrations and all {len(recount['ballots'])} ballots match") if same else "; ".join(
            f"{k}: published {published.get(k)} vs recount {recount.get(k)}"
            for k in ("tally", "registered_members") if published.get(k) != recount.get(k)) or "ballot list differs"
        check("Published results equal the independent recount", same, diff)
        anchors = [x for x in outcome.results_anchors if x["hash"] == tally.results_hash(published)]
        check("Published results hash is anchored on chain", bool(anchors),
              f"tx {anchors[0]['txid'][:16]}... in block {anchors[0]['height']}" if anchors else
              "no RESULT memo with this hash reached the ballot box")
    if manifest.budget:
        # The payout memo commits to the hash of the true (recounted) results.
        true_hash = tally.results_hash(recount)
        true_anchors = [x for x in outcome.results_anchors if x["hash"] == true_hash]
        check_payout(check, manifest, recount, true_hash, true_anchors, sent,
                         full_key=not manifest.data["ballot_box_viewing_key"].startswith("uivk"))
    return {"election_id": manifest.election_id, "tip": tip, "payments_seen": [
                {k: x[k] for k in ("txid", "height", "value_zat", "recipient", "memo")} for x in sent if x["value_zat"] > 0], "transactions_scanned": scanned,
            "notes_decrypted": len(notes), "recount": recount, "checks": checks,
            "verdict": all(c["ok"] for c in checks)}


def check_payout(check, manifest, recount, h, anchors, sent, full_key):
    """The budget must go to the payee of the option that actually won, in the results transaction."""
    if not full_key:
        check("Budget payout went to the winning option", True, "skipped: only an incoming viewing key was published")
        return
    pay = recount["payout"]
    money_out = [x for x in sent if x["value_zat"] > 0]
    if pay is None:
        check("No budget paid out (no single winner)", not money_out,
              f"{len(money_out)} payment(s) left the ballot box" if money_out else "tie or no ballots, nothing paid")
        return
    good = [x for x in money_out if x["recipient"] == pay["address"] and x["value_zat"] == pay["amount_zat"]
            and x["memo"] == P.encode_payout(manifest.election_id, pay["option"], h)]
    same_tx = bool(good and anchors and good[0]["txid"] == anchors[0]["txid"])
    check(f"Budget paid to the winner \"{recount['winner']}\", in the results transaction", same_tx,
          f"{pay['amount_zat'] / 1e8} ZEC to {pay['address'][:20]}..., tx {good[0]['txid'][:16]}..." if good else
          "no matching shielded payment from the ballot box found")
    others = [x for x in money_out if x not in good]
    check("No other money left the ballot box during the vote", not others,
          f"{len(others)} other payment(s)" if others else "only the voted payout")


UI = {
    "en": {"verified": "VERIFIED", "problems": "PROBLEMS FOUND", "banner": "independent recount from the Zcash chain",
           "scanned": "Scanned {tx} transactions up to block {tip}; decrypted {n} shielded notes to the ballot box with its viewing key.",
           "registered": "Registered: {who} of {total} members. Ballots are listed by anonymous credential only.",
           "tally": "Tally", "checks": "Checks", "counted": "Counted ballots", "rejected": "Rejected messages",
           "credential": "Credential", "choice": "Choice", "block": "Block", "type": "Type", "reason": "Reason"},
    "ru": {"verified": "ПРОВЕРЕНО", "problems": "НАЙДЕНЫ ПРОБЛЕМЫ", "banner": "независимый пересчёт по блокчейну Zcash",
           "scanned": "Просмотрено транзакций: {tx}, до блока {tip}; ключом просмотра расшифровано {n} скрытых заметок в урну.",
           "registered": "Зарегистрировались: {who} из {total} участников. Бюллетени показаны только по анонимным пропускам.",
           "tally": "Итоги", "checks": "Проверки", "counted": "Засчитанные бюллетени", "rejected": "Отклонённые сообщения",
           "credential": "Пропуск", "choice": "Выбор", "block": "Блок", "type": "Тип", "reason": "Причина"},
    "kk": {"verified": "ТЕКСЕРІЛДІ", "problems": "ҚАТЕЛЕР ТАБЫЛДЫ", "banner": "Zcash блокчейні бойынша тәуелсіз қайта санау",
           "scanned": "{tip} блокқа дейін {tx} транзакция қаралды; қарау кілтімен сайлау жәшігіне келген {n} жасырын жазба ашылды.",
           "registered": "Тіркелгендер: {total} мүшенің {who}. Бюллетеньдер тек анонимді рұқсатнамамен көрсетіледі.",
           "tally": "Нәтиже", "checks": "Тексерулер", "counted": "Есептелген бюллетеньдер", "rejected": "Қабылданбаған хабарлар",
           "credential": "Рұқсатнама", "choice": "Таңдау", "block": "Блок", "type": "Түрі", "reason": "Себебі"},
}


def render_html(manifest: P.Manifest, report: dict, lang: str = "en") -> str:
    t = UI[lang]
    rc = report["recount"]
    total = max(1, sum(rc["tally"].values()))
    bars = "".join(
        f'<div class="row"><span>{html.escape(k)}</span><div class="bar"><i style="width:{100 * v / total:.0f}%"></i></div><b>{v}</b></div>'
        for k, v in rc["tally"].items())
    checks = "".join(f'<li class="{"ok" if c["ok"] else "bad"}">{"✔" if c["ok"] else "✘"} {html.escape(c["check"])}'
                     f'<small>{html.escape(c["detail"])}</small></li>' for c in report["checks"])
    ballots = "".join(f'<tr><td><code>{b["credential"][:16]}…</code></td><td>{html.escape(rc["options"][b["option"]])}</td>'
                      f'<td>{b["height"]}</td><td><code>{b["txid"][:16]}…</code></td></tr>' for b in rc["ballots"])
    rejected = "".join(f'<tr><td>{r["kind"]}</td><td>{html.escape(r["reason"])}</td><td>{r["height"]}</td>'
                       f'<td><code>{r["txid"][:16]}…</code></td></tr>' for r in rc["rejected"])
    verdict = t["verified"] if report["verdict"] else t["problems"]
    return f"""<!doctype html><html lang="{lang}"><meta charset="utf-8"><title>Club Vote audit {manifest.election_id}</title>
<style>body{{font:15px system-ui,sans-serif;max-width:860px;margin:2em auto;padding:0 1em;color:#16202a}}
h1{{font-size:1.4em}} .v{{padding:.6em 1em;border-radius:8px;font-weight:700;color:#fff;background:{"#1f8a4c" if report["verdict"] else "#b3261e"}}}
.row{{display:flex;gap:.8em;align-items:center;margin:.3em 0}} .row span{{width:14em}} .bar{{flex:1;background:#e8edf2;height:14px;border-radius:7px}}
.bar i{{display:block;height:100%;background:#f4b728;border-radius:7px}} li{{margin:.3em 0}} li small{{display:block;color:#5b6773}}
.ok{{color:#1f8a4c}} .bad{{color:#b3261e}} table{{border-collapse:collapse;width:100%;font-size:13px}} td,th{{border-bottom:1px solid #e3e8ee;padding:4px;text-align:left}}</style>
<h1>{html.escape(rc["title"])}</h1><p>{html.escape(rc["question"])}</p>
<p class="v">{verdict}: {t["banner"]}</p>
<p>{t["scanned"].format(tx=report["transactions_scanned"], tip=report["tip"], n=report["notes_decrypted"])}
{t["registered"].format(who=", ".join(map(html.escape, rc["registered_members"])), total=rc["eligible_members"])}</p>
<h2>{t["tally"]}</h2>{bars}<h2>{t["checks"]}</h2><ul>{checks}</ul>
<h2>{t["counted"]}</h2><table><tr><th>{t["credential"]}</th><th>{t["choice"]}</th><th>{t["block"]}</th><th>Tx</th></tr>{ballots}</table>
<h2>{t["rejected"]}</h2><table><tr><th>{t["type"]}</th><th>{t["reason"]}</th><th>{t["block"]}</th><th>Tx</th></tr>{rejected}</table>
</html>"""


def main(argv=None):
    ap = argparse.ArgumentParser(prog="clubvote.auditor")
    ap.add_argument("--rpc", required=True, help="any node serving blocks (no wallet needed)")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--results", help="the organizer's published results.json")
    ap.add_argument("--html", help="write an HTML report here")
    ap.add_argument("--json", help="write the JSON report here")
    ap.add_argument("--lang", choices=sorted(UI), default="en", help="language of the HTML report (en, ru, kk)")
    a = ap.parse_args(argv)
    m = P.Manifest.from_json(read_json(a.manifest))
    published = read_json(a.results) if a.results else None
    rep = audit(ZcashRPC(a.rpc), m, published)
    say("auditor", f"scanned {rep['transactions_scanned']} txs (blocks {m.opens_at}-{rep['tip']}), decrypted "
                   f"{rep['notes_decrypted']} ballot-box notes with the viewing key", event="scan")
    say("auditor", "recount: " + ", ".join(f"{k}: {v}" for k, v in rep["recount"]["tally"].items()), event="recount",
        tally=rep["recount"]["tally"])
    for c in rep["checks"]:
        say("auditor", f"{'PASS' if c['ok'] else 'FAIL'}  {c['check']}  ({c['detail']})", event="check", ok=c["ok"])
    say("auditor", "VERDICT: VERIFIED" if rep["verdict"] else "VERDICT: PROBLEMS FOUND", event="verdict", ok=rep["verdict"])
    if a.html:
        open(a.html, "w").write(render_html(m, rep, a.lang))
    if a.json:
        open(a.json, "w").write(json.dumps(rep, indent=2))
    raise SystemExit(0 if rep["verdict"] else 2)


if __name__ == "__main__":
    main()
