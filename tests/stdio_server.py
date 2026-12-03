"""Runs the MCP server over stdio against a Google Ads at localhost:<port>."""

import sys
from unittest import mock

from silent_google_ads import service_at

from ads_mcp import server

if __name__ == "__main__":
    port = int(sys.argv[1])
    with mock.patch(
        "ads_mcp.utils.get_googleads_service", service_at(port, [])
    ):
        server.run_server()
