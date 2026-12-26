import unittest
from dataclasses import replace
from datetime import date

from case import Action, Case

FRIDAY = date(2026, 12, 18)
MONDAY = date(2026, 12, 21)


class CaseTests(unittest.TestCase):
    def test_landing(self):
        c = Case(24_000_000).commit(10_000_000, FRIDAY).claim()
        self.assertEqual(c.outstanding, 24_000_000)
        self.assertEqual(c.next_action(MONDAY), Action.VERIFY)
        c = c.verify_receipt("demo", 10_000_000)
        self.assertEqual(c.next_action(MONDAY), Action.VERIFY)
        c = c.resolve_claim()
        self.assertEqual(c.outstanding, 14_000_000)
        self.assertEqual(c.shortfall, 0)
        self.assertEqual(c.next_action(MONDAY), Action.REVIEW_INVOICE)
        self.assertEqual(c.verify_receipt("demo", 10_000_000), c)

    def test_shortfall_is_not_outstanding(self):
        c = Case(8_000_000).commit(5_000_000, FRIDAY).verify_receipt("a", 3_000_000)
        self.assertEqual(c.outstanding, 5_000_000)
        self.assertEqual(c.shortfall, 2_000_000)
        self.assertEqual(c.next_action(FRIDAY), Action.WAIT)
        self.assertEqual(c.next_action(MONDAY), Action.REVIEW_MISS)

    def test_pre_promise_payment(self):
        c = Case(20).verify_receipt("a", 5).commit(10, FRIDAY)
        self.assertEqual(c.shortfall, 10)

    def test_hold_and_stale(self):
        c = Case(20).commit(10, FRIDAY).claim()
        self.assertEqual(replace(c, hold=True).next_action(MONDAY), Action.RESOLVE)
        self.assertEqual(replace(c, stale=True).next_action(MONDAY), Action.REVIEW_BOOKS)

    def test_claim_check_can_fail(self):
        c = Case(9).claim().resolve_claim()
        self.assertEqual(c.outstanding, 9)

    def test_reversal_and_replay(self):
        c = Case(9).commit(9, FRIDAY).verify_receipt("a", 9)
        self.assertEqual(c.next_action(MONDAY), Action.CLOSED)
        c = c.reverse("a").reverse("a").verify_receipt("a", 9)
        self.assertEqual(c.outstanding, 9)
        self.assertEqual(c.shortfall, 9)
        with self.assertRaises(ValueError):
            c.reverse("b")

    def test_invalid_money(self):
        for v in (-1, 0, True, 5.1, "5", None):
            with self.assertRaises(ValueError):
                Case(v)
            with self.assertRaises(ValueError):
                Case(10).verify_receipt("a", v)

    def test_conflict(self):
        c = Case(10).verify_receipt("a", 4)
        for ref, amount in [("a", 3), ("b", 7), (" ", 1)]:
            with self.assertRaises(ValueError):
                c.verify_receipt(ref, amount)

    def test_ambiguous_promises(self):
        with self.assertRaises(ValueError):
            Case(10).commit(12, FRIDAY)
        with self.assertRaises(ValueError):
            Case(10).commit(4, FRIDAY).commit(2, MONDAY)

    def test_conservation(self):
        for principal in range(1, 51):
            for amount in range(1, principal + 1):
                c = Case(principal).verify_receipt("a", amount)
                self.assertEqual(c.outstanding + amount, principal)
                self.assertEqual(c.reverse("a").outstanding, principal)


if __name__ == "__main__":
    unittest.main()
