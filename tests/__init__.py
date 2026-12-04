"""Downstream's tests.

The tests run in Modernized and the legacy look, the two Downstream has. The modern look is retired for now
(downstream.config.MODERN_LOOK), but its code is kept working, so the tests have it on: a few look at its own effects, and
test_looks.RetiredTests at Downstream as it ships, without it."""

from downstream import config

config.MODERN_LOOK = True
