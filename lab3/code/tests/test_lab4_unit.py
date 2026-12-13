"""Boundary cases for the date ordering rules of a single session."""

import unittest

from campus.domain import RuleError, require_order


class SessionTimeTests(unittest.TestCase):
    def test_typical_schedule(self):
        require_order(10000, 11000, 6500, 8500, 8000)

    def test_signup_equal_cancel(self):
        require_order(10000, 11000, 7500, 7500, 8000)

    def test_cancel_equal_start(self):
        require_order(10000, 11000, 7500, 10000, 8000)

    def test_one_second_session(self):
        require_order(10000, 10001, 7500, 9500, 8000)

    def test_offer_exactly_thirty_minutes_before_start(self):
        require_order(10000, 11000, 7500, 9500, 8200)

    def test_offer_thirty_minutes_and_one_second_before_start(self):
        require_order(10000, 11000, 7500, 9500, 8199)

    def test_signup_one_second_after_cancel(self):
        with self.assertRaisesRegex(RuleError, "时间关系"):
            require_order(10000, 11000, 9501, 9500, 8000)

    def test_cancel_one_second_after_start(self):
        with self.assertRaisesRegex(RuleError, "时间关系"):
            require_order(10000, 11000, 7500, 10001, 8000)

    def test_zero_length_session(self):
        with self.assertRaisesRegex(RuleError, "时间关系"):
            require_order(10000, 10000, 7500, 9500, 8000)

    def test_reversed_session(self):
        with self.assertRaisesRegex(RuleError, "时间关系"):
            require_order(10000, 9999, 7500, 9500, 8000)

    def test_offer_one_second_too_late(self):
        with self.assertRaisesRegex(RuleError, "前半小时"):
            require_order(10000, 11000, 7500, 9500, 8201)

    def test_offer_at_start(self):
        with self.assertRaisesRegex(RuleError, "前半小时"):
            require_order(10000, 11000, 7500, 9500, 10000)
