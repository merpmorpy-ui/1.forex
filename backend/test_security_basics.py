"""Security checks that need no database or internet.   Run from backend/:   python test_security_basics.py
Covers: the sign-in rate limiter, the password rules, the username rules, and the dollar conversion."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.currency import is_cross, usd_factor  # noqa: E402
from app.web_security import RateLimiter, normalize_username, password_problems  # noqa: E402


def test_limiter_blocks_then_recovers():
    limiter = RateLimiter(3, 60)
    for second in (0, 1, 2):
        limiter.record("k", second)
    assert limiter.retry_after("k", 3) > 0
    assert limiter.retry_after("other", 3) == 0
    assert limiter.retry_after("k", 70) == 0


def test_limiter_reset():
    limiter = RateLimiter(1, 60)
    limiter.record("k", 0)
    limiter.reset("k")
    assert limiter.retry_after("k", 1) == 0


def test_weak_passwords_are_refused():
    for weak in ("short1!", "passwordpassword", "aaaaaaaaaaaaaaa1", "123456789012", "alllowercaseletters", "Password123456"):
        assert password_problems(weak, "carl"), weak


def test_password_with_username_is_refused():
    assert password_problems("Carl-Trades-2026!", "carl")


def test_good_passwords_are_accepted():
    for good in ("correct horse battery staple", "Tr4de-Mango-Lantern!"):
        assert not password_problems(good, "carl"), good


def test_usernames_are_case_insensitive():
    assert normalize_username("  CarL ") == "carl"


def test_dollar_conversion_for_pairs_with_usd():
    assert usd_factor("EUR/USD", 1.1) == 1.0
    assert abs(usd_factor("USD/JPY", 150.0) - 1 / 150.0) < 1e-12
    assert is_cross("EUR/JPY") and not is_cross("USD/JPY")


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"{len(tests)} checks passed")
