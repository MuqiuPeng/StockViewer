"""
Exchange-rate monitoring.

Kept apart from the OHLCV providers on purpose. A central-parity fixing is one
number a day and a bank board is four prices with a timestamp; neither has an
open, high, low or volume, and the OHLCV contract would force fabricating
them — the same reason Fiscal.ai was left disabled. So FX gets its own
sources, its own tables and its own endpoints, and shares only the gateway's
rate limiting, circuit breaking and licence posture.
"""
