# Club Vote: private, verifiable club voting on Zcash

A student club votes on how to spend its budget. Only members on the club roster can vote, each member votes once, **nobody, not even the organizer, can tell who voted for what**, anyone with the published viewing key can **recount the result straight from the Zcash chain**, and the budget is **paid automatically to the winning option** in the same shielded transaction that publishes the result.

Every message is an Orchard shielded Zcash transaction with an encrypted memo. Test funds only (regtest coins). This is a prototype for clubs and communities, not a system for government elections.

| | |
|---|---|
| Category | IV. Governance & Coordination (starter idea: Student Club Voting; also touches Participatory budgeting, Voting verification and Voting accessibility) |
| Challenge | None |
| Network | Local Zcash **regtest** chain: four real `zcashd` v6.20.0 nodes, NU6.1 rules, Orchard. Testnet: same RPC interface, see [Running on testnet](#running-on-testnet) |
| Demo video | `demo-out/club-vote-demo.mp4` (2:55); Telegram post: _link goes here_ |
| Submitted version | _commit hash goes here_ |

## 1. Team

- Name: Artyom (GitHub `GGRANOX`), solo
- Role: project owner: goal and scope, review, testing, demo

## 2. Project Description

**Problem.** Club and community votes usually run on a Google Form or a show of hands. The organizer sees who voted for what, members can't check the count, and "we'll spend the money on the winner" is a promise, not a guarantee. A public blockchain fixes the count but makes every vote public. The Build Weekend guide puts it plainly: shielded transactions alone do not establish voter eligibility, prevent duplicate votes or guarantee election integrity.

**Who it is for.** Student clubs, local Zcash communities and small DAOs that need a secret ballot people can actually verify, and that want the budget to follow the vote.

**How it works.**

```
 member wallet                       ballot box (club wallet)                      auditor
   | REQ: blinded credential + member signature  |                                     |
   |-------------------------------------------->|  checks roster signature           |
   |   TOKEN: blind signature (shielded)          |  signs WITHOUT seeing the credential|
   |<--------------------------------------------|                                     |
   |  unblinds: a valid credential nobody can link to the member                      |
   |                      ...registration closes...                                   |
   | BALLOT: option + credential + signature  (from any wallet, sender hidden)         |
   |-------------------------------------------->|  checks signature, one use only     |
   |                      ...voting closes...                                         |
   |                                             |  RESULT (hash of results.json)      |
   |                                             |  + PAYOUT of the budget to the      |
   |                                             |  winner's payee, in ONE transaction |
   |                                             |                                     |
   |                                   viewing key + any node: decrypt, recount, compare
```

1. **Eligibility.** The organizer publishes a manifest: question, options, roster (name, Ed25519 public key and Zcash address per member), block-height windows, the club's RSA blind-signing public key, the ballot box address and its viewing key. The election id is the hash of the manifest, so nobody can quietly change it later.
2. **Anonymous credentials (Chaum blind signatures).** Each member makes a random 32-byte credential, blinds it, signs the request with their member key and sends it to the ballot box in a shielded memo. The club checks the roster signature and returns a blind signature. The member unblinds it. The club has signed the credential without ever seeing it, so it cannot link the credential to the member later.
3. **Voting.** After registration closes, the member sends `option + credential + signature` to the ballot box. Orchard hides the sender, and the credential is unlinkable to the member, so the ballot is anonymous even to the organizer. The rules accept the first ballot per credential and reject forged credentials, second ballots and ballots outside the voting window.
4. **Results and budget, atomically.** When voting closes, the organizer publishes `results.json` and sends one shielded transaction with two outputs: a RESULT memo with the results hash to the ballot box, and the budget to the payee of the winning option (tie or no ballots: no payout).
5. **Verification.**
   - Any member checks that their own credential is in the published ballot list (`member check`).
   - Anyone with the manifest runs the **auditor**: it reads raw blocks from any Zcash node (no wallet, no trust in the club's node), decrypts the ballot box's Orchard notes **with its own Rust decryptor built on librustzcash**, recounts with the same rules, and checks the published results, the on-chain anchor and that the budget went to the actual winner. It writes an HTML report in English, Russian or Kazakh.

### Wire format

| Message | From → to | Amount | Memo (text, ≤ 512 bytes) |
|---|---|---|---|
| REQ | member → ballot box | 0 | `CLUBVOTE1 REQ <election> <member#> <blinded> <member_sig>` (462 B) |
| TOKEN | ballot box → member | 0 | `CLUBVOTE1 TOKEN <election> <member#> <blind_sig>` |
| BALLOT | anyone → ballot box | 0 | `CLUBVOTE1 BALLOT <election> <option#> <credential> <signature>` |
| RESULT | ballot box → itself | 0 | `CLUBVOTE1 RESULT <election> <sha256(results.json)>` |
| PAYOUT | ballot box → winner's payee | budget | `CLUBVOTE1 PAYOUT <election> <option#> <sha256(results.json)>` |

Binary values are base64url. RSA-2048 full-domain-hash blind signatures, bound to the election id; Ed25519 member keys.

## 3. Zcash Integration

- **How it uses Zcash.** Zcash is the transport, the clock, the bulletin board and the treasury. Orchard gives an anonymous channel (sender hidden, memo encrypted), block heights give the registration and voting windows, the chain is the permanent ballot record, and the shielded value transfer pays the budget.
- **Tools, libraries, protocols.**
  - `zcashd` v6.20.0 JSON-RPC: `z_sendmany` with `FullPrivacy` (Orchard to Orchard only), `z_listreceivedbyaddress`, `z_getaddressforaccount` (Orchard-only unified addresses), `z_exportviewingkey` (unified full viewing key), `getblock`, `getrawtransaction`.
  - Rust auditor (`auditor-rs/`): `orchard` 0.17, `zcash_primitives` 0.32, `zcash_keys` 0.18, `zcash_note_encryption` 0.5. It parses v5 transactions, trial-decrypts Orchard actions with the incoming viewing key and recovers the ballot box's outgoing payments with the outgoing viewing key.
  - ZIP 316 unified addresses and viewing keys, ZIP 302 memos, ZIP 317 fees.
- **What stays private.**
  - On chain, everything is encrypted: an observer sees only Orchard actions and the fee. `demo-out/chain-view.txt` shows a ballot transaction: 0 transparent inputs and outputs, 2 Orchard actions, value balance = fee.
  - Who voted for what is hidden from everybody, including the organizer: the blind signature unlinks the credential from the member, and Orchard hides which wallet sent the ballot.
  - Members' votes are never stored next to their names. `results.json` lists who registered and, separately, ballots by anonymous credential.
- **Who can access what.**

| Party | Sees |
|---|---|
| Chain observer | that Orchard transactions happened; nothing else |
| Organizer (spending key + blind-signing key) | who registered; every ballot's option and credential; **not** who cast which ballot |
| Anyone with the manifest (viewing key) | the same as the organizer, and can recount and audit the payout; cannot spend |
| A member | their own credential, and that it was counted |

The manifest publishes the ballot box's **full** viewing key so the auditor can check the payout (outgoing). Clubs that don't need payout audits can publish only the incoming viewing key (`create --viewing-key incoming`): ballots can still be recounted, and the credential messages the club sends stay hidden.

## 4. Installation

- **Prerequisites:** Linux or macOS, Docker, Python 3.10+, Rust (stable, for the auditor).
- **Dependencies:** Python `cryptography` (Ed25519, RSA key generation); Rust crates listed in `auditor-rs/Cargo.toml`; Docker image `electriccoinco/zcashd:v6.20.0`.
- **Installation steps:**

```bash
git clone https://github.com/GGRANOX/zcash-club-vote && cd zcash-club-vote
python3 -m pip install -r requirements.txt
(cd auditor-rs && cargo build --release)      # builds auditor-rs/target/release/clubvote-audit
bash scripts/regtest_up.sh                    # 4 zcashd nodes on a private regtest chain, funded wallets (~1 min)
```

`regtest_up.sh` starts `miner` (blocks), `club` (ballot box and treasury), `members` (one account each for alice, bob, carol, dave, mallory, plus three payee accounts) and `auditor` (no wallet funds, only serves blocks).

## 5. Running the Project

- **Configuration:** RPC URL per command (`--rpc`), RPC user and password from `CLUBVOTE_RPC_USER` / `CLUBVOTE_RPC_PASSWORD` (the regtest defaults `clubvote` / `regtest-only` are placeholders for a throwaway local chain, not secrets). Member secrets live in `~/.clubvote/<name>.json` (mode 0600, or `CLUBVOTE_HOME`); the organizer's blind-signing key in `<election>/organizer-secret.json` (mode 0600, git-ignored). `CLUBVOTE_SEND_LOCK` is a regtest-only workaround, see [Known issues](#known-issues).
- **Whole demo in one command** (after installation):

```bash
python3 scripts/demo.py
```

It runs the full story on chain in about 3 minutes: four members register, mallory (not a member) tries to register in alice's place, four members vote, dave tries to vote twice, mallory forges a credential, the club tallies and pays the winner, alice checks her ballot, the auditor verifies, and a tampered results file is caught. Outputs go to `demo-out/`.

- **Step by step** (blocks: `CLUBVOTE_SEND_LOCK=/tmp/clubvote-regtest.lock python3 scripts/miner.py 3` in another terminal):

```bash
export CLUBVOTE_SEND_LOCK=/tmp/clubvote-regtest.lock
CLUB=http://127.0.0.1:18432 MEMBERS=http://127.0.0.1:18442 AUDITOR=http://127.0.0.1:18452

# members make keys; their public part goes into the roster
python3 -m clubvote.member --name alice keygen --rpc $MEMBERS --account 0 --roster club/roster.json
python3 -m clubvote.member --name bob   keygen --rpc $MEMBERS --account 1 --roster club/roster.json

# organizer creates the vote (payees: one address per option; budget in ZEC)
python3 -m clubvote.organizer create --rpc $CLUB --out club --roster club/roster.json \
  --title "Robotics Club: spring budget" --question "What should we spend it on?" \
  --option "Competition travel" --payee <ua1> --option "New 3D printer" --payee <ua2> \
  --budget 0.2 --registration-blocks 8 --voting-blocks 10
python3 -m clubvote.organizer run --rpc $CLUB --election club &      # issues credentials, tallies, pays

python3 -m clubvote.member --name alice register --rpc $MEMBERS --manifest club/manifest.json
python3 -m clubvote.member --name alice vote --rpc $MEMBERS --manifest club/manifest.json --option 1
# ... after voting closes:
python3 -m clubvote.member --name alice check --results club/results.json
python3 -m clubvote.auditor --rpc $AUDITOR --manifest club/manifest.json --results club/results.json \
  --html audit.html --lang ru        # en | ru | kk
```

### Running on testnet

All tools talk to a zcashd-compatible JSON-RPC wallet and use Orchard unified addresses only, so they work against a testnet `zcashd` (`testnet=1`) with Orchard accounts funded from a TAZ faucet: pass `--network test` to `organizer create`, don't set `CLUBVOTE_SEND_LOCK`, and use longer windows (testnet blocks are 75 s). The auditor supports `test` and `main` key encodings. This path was **not exercised**: testnet faucets and lightwalletd servers were not reachable from the build environment, so the demo runs on regtest, which uses the same consensus rules and Orchard circuits.

## 6. Testing

```bash
python3 -m unittest discover -s tests -t . -v
```

Expected: `Ran 30 tests ... OK`. They cover blind signatures (unblinding, unlinkability of the signed value, binding to one election, forgeries), memo encoding and the 512-byte limit, manifest tampering, every registration rule (non-member, wrong signature, second request, window), every ballot rule (double vote, forged or stolen signature, too early, too late, bad option, other election, duplicate outputs, order independence), the budget rules (winner paid, tie and no ballots pay nothing) and results hashing.

End-to-end on chain: `python3 scripts/demo.py`. Expected (from the run in `demo-out/`):

- `organizer REJECTED REQ ...: member signature is invalid` (mallory claiming alice's seat)
- `organizer REJECTED BALLOT ...: credential already used: double vote` (dave's second ballot)
- `organizer REJECTED BALLOT ...: credential is not signed by the club` (mallory's forgery)
- `Tally: Competition travel: 1, New 3D printer: 2, Weekly workshop snacks: 1`, `winner "New 3D printer": paid 0.2 ZEC`, printer shop wallet balance 0.2
- `alice my ballot is in the published results`
- auditor: 7 × `PASS`, `VERDICT: VERIFIED`; on the tampered file: `FAIL Published results equal the independent recount`, `FAIL ... anchored on chain`, `VERDICT: PROBLEMS FOUND`

`demo-out/` holds the event log (`demo-log.jsonl`), the full terminal output (`demo-terminal.txt`), `manifest.json`, `results.json`, `results-tampered.json`, the audit reports (`audit.html`, `audit-ru.html`, `audit-kk.html`, `audit.json`), `chain-view.txt`, the unit test run (`tests.txt`) and the demo video `club-vote-demo.mp4`.

The video is rendered from those files by `scripts/render_video.py`: every line on screen is text the programs printed, in order; waiting for blocks is shortened and marked "time compressed" with the real duration. Artyom records the voice-over from `demo-out/narration.md`.

## 7. Project Limitations

### Incomplete features

- Demonstrated on regtest only (see [Running on testnet](#running-on-testnet)).
- Command-line tools and a static HTML audit report; no web or mobile voting UI.
- The Russian and Kazakh translations cover the report's interface; check names and reasons stay in English. The Kazakh text was machine-written and needs review by a native speaker.

### Known issues

- **The organizer is trusted for eligibility issuance.** One key signs credentials, so a dishonest organizer could mint extra credentials and cast ballots for members who don't vote. The auditor catches more ballots than registered members, and members catch missing ballots, but not stuffing up to turnout. Next step: threshold blind signatures (several club officers must cooperate, in the spirit of FROST).
- **Timing.** If a member votes the instant voting opens, right after their own registration, timing could hint at who they are. Voting only opens after registration closes for everyone, and the client can wait extra blocks before voting (`--delay`). Many members voting in the same window is what hides each one.
- **No coercion resistance.** A member can prove their vote by showing their credential. Fine for a club, not for high-stakes elections.
- **Textbook RSA-FDH blind signatures**, not RFC 9474 (RSABSSA), and not audited.
- **Anyone can send junk memos to the ballot box.** They cost the sender a fee and are rejected with a reason; a flood would slow the organizer, not change the count.
- **zcashd wallet race on regtest.** zcashd v6.20 can abort if a block is connected while its wallet builds an Orchard transaction. On regtest, the miner and every send share a lock file (`CLUBVOTE_SEND_LOCK`) and the miner waits for all wallets to catch up. Not needed on testnet or mainnet. zcashd is being replaced by Zebra + Zallet; the wallet layer is one small file (`clubvote/wallet.py`).
- `zcashd` cannot import unified viewing keys, which is why the auditor decrypts notes itself in Rust instead of using a watch-only wallet.

## Existing work and AI assistance

- **Before Build Weekend:** nothing. Idea, design and all code were made on 19–20 December 2026.
- **Third-party components:** `zcashd` (MIT) via the official Docker image; Rust crates from the Zcash project (`orchard`, `zcash_primitives`, `zcash_keys`, `zcash_note_encryption`, `zcash_protocol`; MIT/Apache-2.0); Python `cryptography` (Apache-2.0/BSD). The regtest setup scripts reuse the approach of Artyom's other Build Weekend entry (Zcash Arena).
- **AI assistance (significant):** the design, code, tests and this README were written with Claude (Anthropic) at Artyom's request. Artyom set the goal and scope, reviewed and ran the project, and answers for it.

## Submitted version and demo

- Repository: https://github.com/GGRANOX/zcash-club-vote
- Submitted commit: _full hash goes here_
- Demo video: _Telegram link goes here_
- License: MIT
