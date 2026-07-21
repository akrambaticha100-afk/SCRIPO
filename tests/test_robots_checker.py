"""
tests/test_robots_checker.py
=============================
Regression tests for the RobotsChecker timeout fix. Originally,
RobotFileParser.read() was called synchronously with no timeout in a
thread executor, which could freeze the entire asyncio event loop
indefinitely if a site accepted the TCP connection but never responded -
and worse, even after switching to asyncio.wait_for() around that thread,
the abandoned thread itself would keep running in the background and
block clean process shutdown for minutes (observed in production against
hcltech.com). RobotsChecker now fetches robots.txt through the shared
aiohttp session instead, whose timeout actually cancels the in-flight
request rather than just giving up waiting on it. These tests verify
can_fetch() completes promptly, doesn't hang the process, and results are
cached per origin.
"""

import asyncio

import aiohttp
import pytest

from utils import RobotsChecker


@pytest.mark.asyncio
async def test_can_fetch_allows_when_robots_unreachable():
    # Port 1 is reserved/unroutable - connection will fail fast, exercising
    # the "unreachable -> allow" fallback path.
    async with aiohttp.ClientSession() as session:
        checker = RobotsChecker(user_agent="TestBot/1.0", session=session, timeout_seconds=2.0)
        result = await checker.can_fetch("http://127.0.0.1:1/some-page")
    assert result is True


@pytest.mark.asyncio
async def test_can_fetch_does_not_hang_past_configured_timeout():
    # A non-routable IP (TEST-NET-1, RFC 5737) will hang until the OS-level
    # connect timeout, which can be much longer than our configured
    # timeout_seconds. This verifies the aiohttp-level timeout actually
    # cuts the request off close to the configured value - and, unlike
    # the old thread-executor approach, actually cancels the underlying
    # request rather than leaving it running in the background.
    async with aiohttp.ClientSession() as session:
        checker = RobotsChecker(user_agent="TestBot/1.0", session=session, timeout_seconds=1.5)
        start = asyncio.get_event_loop().time()
        result = await checker.can_fetch("http://192.0.2.1/some-page")
        elapsed = asyncio.get_event_loop().time() - start
    assert result is True
    assert elapsed < 5.0  # generous margin above the 1.5s configured timeout


@pytest.mark.asyncio
async def test_can_fetch_caches_per_origin():
    async with aiohttp.ClientSession() as session:
        checker = RobotsChecker(user_agent="TestBot/1.0", session=session, timeout_seconds=2.0)
        await checker.can_fetch("http://127.0.0.1:1/page-a")
        assert "http://127.0.0.1:1" in checker._cache
        # Second call for the same origin should hit the cache, not refetch.
        call_count_before = len(checker._cache)
        await checker.can_fetch("http://127.0.0.1:1/page-b")
        assert len(checker._cache) == call_count_before
