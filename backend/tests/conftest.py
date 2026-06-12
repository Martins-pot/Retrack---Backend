"""Shared test setup.

Set a generous login rate limit for the suite so ordinary login tests never trip
the limiter. The dedicated rate-limit test lowers it (a different limit string =
a separate counter bucket), keeping tests deterministic and isolated. This runs
before settings are first read, so it lives at top level here.
"""

import os

os.environ.setdefault("LOGIN_RATE_LIMIT", "1000/minute")
