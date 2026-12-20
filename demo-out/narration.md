# Club Vote: narration for the demo video (read over demo-out/club-vote-demo.mp4)

Total 2:55. About 130 words per minute: read calmly, pauses are fine. Each block starts at the time shown.

| Start | Screen | Say |
|---|---|---|
| 0:00 | Title card | Hi, I'm Artyom. This is Club Vote: private, verifiable voting for a student club on Zcash, where the budget follows the vote. Everything you'll see is a real run on four zcashd nodes on a local regtest chain, with test funds. |
| 0:07 | Unit tests | First, thirty unit tests cover every rule: who may vote, double votes, forgeries, block windows and payouts. |
| 0:13 | 1. Keys | Four members create keys. Their public keys and Zcash addresses form the club roster. |
| 0:22 | 2. Create vote | The organizer publishes the vote: the question, three options, the roster, registration and voting windows in blocks, and a budget of 0.2 ZEC for the winner. |
| 0:35 | 3. Registration | Each member makes a secret credential, blinds it, signs the request with their member key, and sends it to the ballot box in a shielded memo. |
| 0:49 | Attack 1 | Mallory isn't a member and tries to take Alice's seat. Her signature doesn't match, so she's rejected. The club blind-signs credentials for the real members without ever seeing them. |
| 1:02 | 4. Voting | Members unblind their credentials and vote in shielded transactions. The organizer sees every vote, but can't link any vote to a person. |
| 1:20 | Attack 2 | Dave tries to vote a second time with the same credential. |
| 1:29 | Attack 3 | And Mallory forges a credential without the club's signature. |
| 1:38 | 5. Tally | Both are rejected. When voting closes, one transaction publishes the hash of the results and pays the budget to the winning option, the 3D printer. |
| 1:55 | 6. Check | Alice checks that her anonymous credential is in the published results. |
| 2:03 | 7. Audit | Now an independent auditor. It reads raw blocks from any node, decrypts the ballot box with its viewing key using our Rust tool, recounts, and checks the anchor and the payout. Verified. |
| 2:23 | 8. Tamper | If someone edits the results file, the recount and the on-chain hash don't match, and the auditor flags it. |
| 2:37 | 9. Chain view | Everyone else sees only Orchard actions and a fee: no sender, no amount, no memo. |
| 2:47 | End card | Club Vote: one vote per member, secret ballots, a recount anyone can run, and a budget that follows the result. Thanks! |
