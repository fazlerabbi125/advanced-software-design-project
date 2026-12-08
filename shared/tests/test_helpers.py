import unittest
from unittest.mock import patch

from shared.helpers import backoff_delay

BASE_SECONDS = 1.0
CAP_SECONDS = 30.0


class BackoffDelayTests(unittest.TestCase):
    def test_delay_doubles_per_attempt_and_jitter_stays_in_the_upper_half(self) -> None:
        # attempt: the un-jittered delay (doubling from the base, capped).
        expected = {1: 1.0, 2: 2.0, 3: 4.0, 4: 8.0, 10: CAP_SECONDS}
        for attempt, delay in expected.items():
            with self.subTest(attempt=attempt):
                with patch("shared.helpers.random.uniform", side_effect=lambda low, high: low):
                    self.assertEqual(backoff_delay(attempt, BASE_SECONDS, CAP_SECONDS), delay / 2)
                with patch("shared.helpers.random.uniform", side_effect=lambda low, high: high):
                    self.assertEqual(backoff_delay(attempt, BASE_SECONDS, CAP_SECONDS), delay)

    def test_real_jitter_is_within_bounds(self) -> None:
        for _ in range(100):
            delay = backoff_delay(3, BASE_SECONDS, CAP_SECONDS)
            self.assertGreaterEqual(delay, 2.0)
            self.assertLessEqual(delay, 4.0)


if __name__ == "__main__":
    unittest.main()
