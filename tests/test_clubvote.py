"""Unit tests for the Club Vote rules. No network, no wallet: run with
    python3 -m unittest discover -s tests -t . -v
"""
import secrets
import unittest

from clubvote import crypto, tally
from clubvote import protocol as P

SIGNER = crypto.BlindSigner.generate()
MEMBERS = {n: crypto.new_member_key() for n in ("alice", "bob", "carol")}
OUTSIDER = crypto.new_member_key()


def manifest(**kw):
    args = dict(title="Test club", question="Pick one", options=["A", "B", "C"],
                roster=[{"name": n, "pubkey": pub, "address": f"uregtest1{n}"} for n, (_, pub) in MEMBERS.items()],
                ballot_box="uregtest1box", blind_key=SIGNER.public(), opens_at=100, registration_ends=110,
                voting_ends=120, viewing_key="uivkregtest1x")
    args.update(kw)
    return P.Manifest.create(**args)


M = manifest()
EID = M.election_id


class Voter:
    """A member going through registration and voting, as the member CLI does."""

    def __init__(self, name, idx, key=None):
        self.name, self.idx = name, idx
        self.priv = (key or MEMBERS[name])[0]
        self.credential = secrets.token_bytes(32)
        self.blinded, self.r = M.blind_key.blind(EID, self.credential)

    def req_memo(self):
        sig = crypto.ed_sign(self.priv, P.req_signed_part(EID, self.idx, self.blinded))
        return P.encode_req(EID, self.idx, self.blinded, sig)

    def credential_signature(self):
        return M.blind_key.unblind(SIGNER.sign_blinded(self.blinded), self.r)

    def ballot_memo(self, option):
        return P.encode_ballot(EID, option, self.credential, self.credential_signature())


_n = 0


def note(memo, height):
    global _n
    _n += 1
    return tally.Note(f"{_n:064x}", 0, height, memo)


def registered(*voters):
    return [note(v.req_memo(), 101) for v in voters]


class BlindSignatureTests(unittest.TestCase):
    def test_unblinded_signature_verifies(self):
        v = Voter("alice", 0)
        self.assertTrue(M.blind_key.verify(EID, v.credential, v.credential_signature()))

    def test_signer_never_sees_the_credential_hash(self):
        v = Voter("alice", 0)
        self.assertNotEqual(v.blinded, M.blind_key.fdh(EID, v.credential))
        # the blind signature the club returns is different from the unblinded one that goes in the ballot
        self.assertNotEqual(SIGNER.sign_blinded(v.blinded), v.credential_signature())

    def test_credential_is_bound_to_one_election(self):
        v = Voter("alice", 0)
        self.assertFalse(M.blind_key.verify("0" * 16, v.credential, v.credential_signature()))

    def test_random_signature_does_not_verify(self):
        self.assertFalse(M.blind_key.verify(EID, secrets.token_bytes(32), secrets.randbelow(M.blind_key.n)))


class ProtocolTests(unittest.TestCase):
    def test_all_memos_fit_in_512_bytes(self):
        v = Voter("alice", 0)
        for memo in (v.req_memo(), P.encode_token(EID, 0, SIGNER.sign_blinded(v.blinded)), v.ballot_memo(2),
                     P.encode_result(EID, "f" * 64)):
            self.assertLessEqual(len(memo.encode()), 512, memo[:30])

    def test_roundtrip(self):
        v = Voter("bob", 1)
        b = P.parse(v.ballot_memo(1))
        self.assertEqual((b.option, b.credential), (1, v.credential))
        r = P.parse(v.req_memo())
        self.assertEqual((r.member, r.blinded), (1, v.blinded))

    def test_foreign_memo_ignored_and_garbage_rejected(self):
        self.assertIsNone(P.parse("faucet: welcome alice"))
        with self.assertRaises(P.MemoError):
            P.parse(f"CLUBVOTE1 BALLOT {EID} 1 notbase64!! x")

    def test_manifest_tampering_detected(self):
        d = M.to_json()
        d["options"] = ["A", "B", "Z"]
        with self.assertRaises(ValueError):
            P.Manifest.from_json(d)

    def test_manifest_validation(self):
        with self.assertRaises(ValueError):
            manifest(options=["only one"])
        with self.assertRaises(ValueError):
            manifest(registration_ends=130)


class RegistrationTests(unittest.TestCase):
    def test_members_register(self):
        out = tally.count(M, registered(Voter("alice", 0), Voter("bob", 1)))
        self.assertEqual(sorted(r["name"] for r in out.registrations.values()), ["alice", "bob"])
        self.assertEqual(out.rejected, [])

    def test_outsider_claiming_a_seat_is_rejected(self):
        out = tally.count(M, [note(Voter("mallory", 0, OUTSIDER).req_memo(), 101)])
        self.assertEqual(out.registrations, {})
        self.assertIn("signature is invalid", out.rejected[0]["reason"])

    def test_index_outside_roster_rejected(self):
        out = tally.count(M, [note(Voter("mallory", 7, OUTSIDER).req_memo(), 101)])
        self.assertIn("not a member", out.rejected[0]["reason"])

    def test_second_credential_for_same_member_rejected(self):
        out = tally.count(M, registered(Voter("alice", 0), Voter("alice", 0)))
        self.assertEqual(len(out.registrations), 1)
        self.assertIn("already received", out.rejected[0]["reason"])

    def test_registration_window(self):
        out = tally.count(M, [note(Voter("alice", 0).req_memo(), 111)])
        self.assertEqual(out.registrations, {})
        self.assertIn("registration is open only", out.rejected[0]["reason"])


class BallotTests(unittest.TestCase):
    def setUp(self):
        self.alice, self.bob, self.carol = Voter("alice", 0), Voter("bob", 1), Voter("carol", 2)
        self.base = registered(self.alice, self.bob, self.carol)

    def test_honest_vote_and_tally(self):
        notes = self.base + [note(self.alice.ballot_memo(1), 112), note(self.bob.ballot_memo(0), 113),
                             note(self.carol.ballot_memo(1), 120)]
        out = tally.count(M, notes)
        self.assertEqual(out.tally(M), {"A": 1, "B": 2, "C": 0})
        self.assertEqual(out.rejected, [])

    def test_double_vote_counts_once(self):
        notes = self.base + [note(self.alice.ballot_memo(1), 112), note(self.alice.ballot_memo(2), 113)]
        out = tally.count(M, notes)
        self.assertEqual(out.tally(M), {"A": 0, "B": 1, "C": 0})
        self.assertIn("double vote", out.rejected[0]["reason"])

    def test_forged_credential_rejected(self):
        forged = P.encode_ballot(EID, 0, secrets.token_bytes(32), secrets.randbelow(M.blind_key.n))
        out = tally.count(M, self.base + [note(forged, 112)])
        self.assertEqual(out.ballots, [])
        self.assertIn("not signed by the club", out.rejected[0]["reason"])

    def test_signature_of_another_credential_rejected(self):
        sig = self.alice.credential_signature()
        stolen = P.encode_ballot(EID, 0, secrets.token_bytes(32), sig)
        self.assertEqual(tally.count(M, self.base + [note(stolen, 112)]).ballots, [])

    def test_voting_window(self):
        out = tally.count(M, self.base + [note(self.alice.ballot_memo(0), 110), note(self.bob.ballot_memo(0), 121)])
        self.assertEqual(out.ballots, [])
        self.assertIn("too early", out.rejected[0]["reason"])
        self.assertIn("too late", out.rejected[1]["reason"])

    def test_bad_option_and_wrong_election(self):
        other = manifest(title="Another vote")
        wrong = P.encode_ballot(other.election_id, 0, self.bob.credential, self.bob.credential_signature())
        out = tally.count(M, self.base + [note(self.alice.ballot_memo(5), 112), note(wrong, 112)])
        self.assertEqual(out.ballots, [])
        self.assertIn("no such option", out.rejected[0]["reason"])
        self.assertEqual(len(out.rejected), 1)  # the other vote's ballot is simply not ours
        self.assertEqual(out.ignored, 1)

    def test_same_output_listed_twice_processed_once(self):
        n = note(self.alice.ballot_memo(0), 112)
        out = tally.count(M, self.base + [n, n])
        self.assertEqual(len(out.ballots), 1)
        self.assertEqual(out.rejected, [])

    def test_order_independent(self):
        notes = self.base + [note(self.alice.ballot_memo(1), 112), note(self.bob.ballot_memo(0), 113)]
        a = tally.results_document(M, tally.count(M, notes))
        b = tally.results_document(M, tally.count(M, list(reversed(notes))))
        self.assertEqual(tally.results_hash(a), tally.results_hash(b))


class BudgetTests(unittest.TestCase):
    PAYEES = ["uregtest1travel", "uregtest1printer", "uregtest1snacks"]

    def setUp(self):
        self.m = manifest(budget_zat=20_000_000, payees=self.PAYEES)
        self.v = [Voter("alice", 0), Voter("bob", 1), Voter("carol", 2)]

    def _doc(self, choices):
        global M, EID
        saved = M, EID
        M, EID = self.m, self.m.election_id
        try:
            voters = [Voter(n, i) for i, n in enumerate(("alice", "bob", "carol"))][: len(choices)]
            notes = [note(v.req_memo(), 101) for v in voters] + [note(v.ballot_memo(c), 112) for v, c in zip(voters, choices)]
            return tally.results_document(M, tally.count(M, notes))
        finally:
            M, EID = saved

    def test_winner_gets_the_budget(self):
        doc = self._doc([1, 1, 0])
        self.assertEqual(doc["winner"], "B")
        self.assertEqual(doc["payout"], {"option": 1, "address": "uregtest1printer", "amount_zat": 20_000_000})

    def test_tie_pays_nothing(self):
        doc = self._doc([0, 1])
        self.assertIsNone(doc["winner"])
        self.assertIsNone(doc["payout"])

    def test_no_ballots_pays_nothing(self):
        self.assertIsNone(self._doc([])["payout"])

    def test_budget_needs_a_payee_per_option(self):
        with self.assertRaises(ValueError):
            manifest(budget_zat=1, payees=["only-one"])

    def test_payout_memo_roundtrip_and_not_counted(self):
        memo = P.encode_payout(EID, 2, "cd" * 32)
        self.assertEqual(P.parse(memo), P.Payout(EID, 2, "cd" * 32))
        out = tally.count(M, [note(memo, 125)])
        self.assertEqual((out.ballots, out.rejected, out.ignored), ([], [], 1))


class ResultsTests(unittest.TestCase):
    def test_results_hide_who_voted_what(self):
        alice = Voter("alice", 0)
        doc = tally.results_document(M, tally.count(M, registered(alice) + [note(alice.ballot_memo(2), 112)]))
        self.assertEqual(doc["registered_members"], ["alice"])
        self.assertNotIn("alice", str(doc["ballots"]))
        self.assertEqual(doc["ballots"][0]["credential"], crypto.b64e(alice.credential))

    def test_tampered_results_change_the_hash(self):
        alice = Voter("alice", 0)
        doc = tally.results_document(M, tally.count(M, registered(alice) + [note(alice.ballot_memo(2), 112)]))
        h = tally.results_hash(doc)
        doc["tally"]["A"] += 1
        self.assertNotEqual(h, tally.results_hash(doc))

    def test_result_anchor_is_recorded(self):
        out = tally.count(M, [note(P.encode_result(EID, "ab" * 32), 125)])
        self.assertEqual(out.results_anchors[0]["hash"], "ab" * 32)


if __name__ == "__main__":
    unittest.main()
