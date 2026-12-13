"""Shared test fixtures."""

import gc

import pycares
import pytest


# pycares closes DNS channels from a daemon thread started on first use, which
# the per-test thread leak check would otherwise blame on the first HTTP test
@pytest.fixture(autouse=True, scope="session")
def start_pycares_shutdown_thread():
    """Start the pycares shutdown thread before any test runs."""
    channel = pycares.Channel()
    if hasattr(channel, "close"):
        channel.close()
    del channel
    gc.collect()
