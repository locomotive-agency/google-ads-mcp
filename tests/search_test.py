"""A Google Ads call that never returns must not take the server down.

On 2026-12-03 a change_event search got no answer from Google. The call had no
deadline and ran on the event loop, so the server stopped answering anything,
tools/list included.
"""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from silent_google_ads import SilentGoogleAds, service_at

from ads_mcp.server import mcp

DEADLINE = 1.0

SEARCH_ARGS = {
    "customer_id": "1234567890",
    "fields": ["change_event.change_date_time"],
    "resource": "change_event",
    "limit": 10,
}


class SilentGoogleAdsTestCase(unittest.IsolatedAsyncioTestCase):

    deadline = DEADLINE

    def setUp(self):
        self.google = SilentGoogleAds()
        self.addCleanup(self.google.stop)
        for target, value in (
            (
                "ads_mcp.utils.get_googleads_service",
                service_at(self.google.port, self.google.channels),
            ),
            ("ads_mcp.utils.REQUEST_TIMEOUT", self.deadline),
        ):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def wait_for_calls(self, count):
        while self.google.calls < count:
            await anyio.sleep(0.05)


class SearchDeadlineTest(SilentGoogleAdsTestCase):

    async def test_search_fails_when_google_misses_the_deadline(self):
        async with create_connected_server_and_client_session(
            mcp._mcp_server
        ) as session:
            started = time.monotonic()
            with anyio.fail_after(10):
                result = await session.call_tool("search", SEARCH_ARGS)
            elapsed = time.monotonic() - started

        self.assertTrue(result.isError)
        self.assertIn(
            "Google Ads did not answer within 1s", result.content[0].text
        )
        self.assertLess(elapsed, 5)

    async def test_tools_list_answers_while_a_search_is_stuck(self):
        async with create_connected_server_and_client_session(
            mcp._mcp_server
        ) as session:
            async with anyio.create_task_group() as tg:
                tg.start_soon(session.call_tool, "search", SEARCH_ARGS)
                with anyio.fail_after(5):
                    await self.wait_for_calls(1)
                    tools = await session.list_tools()

        self.assertEqual(
            {t.name for t in tools.tools},
            {"search", "list_accessible_customers"},
        )


class ManyStuckSearchesTest(SilentGoogleAdsTestCase):
    """Over stdio the transport reads and writes on anyio's worker threads.

    Searches that fill every worker thread would leave none to read the next
    request or write a response.
    """

    deadline = 30.0
    STUCK = 45

    async def test_tools_list_answers_with_every_worker_thread_requested(self):
        env = dict(os.environ, GOOGLE_ADS_REQUEST_TIMEOUT="30")
        tests_dir = Path(__file__).parent
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(tests_dir / "stdio_server.py"), str(self.google.port)],
            env=env,
            cwd=str(tests_dir),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                async with anyio.create_task_group() as tg:
                    for _ in range(self.STUCK):
                        tg.start_soon(session.call_tool, "search", SEARCH_ARGS)
                    with anyio.fail_after(10):
                        await self.wait_for_calls(10)
                        tools = await session.list_tools()
                    tg.cancel_scope.cancel()

        self.assertIn("search", {t.name for t in tools.tools})


class SearchDescriptionTest(unittest.TestCase):

    def test_description_carries_the_field_table_from_any_directory(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir("/")
        from ads_mcp.tools.search import _search_tool_description

        description = _search_tool_description()

        self.assertNotIn("table of selectable fields is missing", description)
        self.assertIn("change_event.change_date_time", description)
