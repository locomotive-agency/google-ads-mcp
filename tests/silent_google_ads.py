"""A local GoogleAdsService that never answers, and the setup to point at it.

ads_mcp.utils builds its client at import time. Anonymous credentials and a
placeholder token let it import; nothing here reaches Google.
"""

import os
import threading
from concurrent import futures
from unittest import mock

import grpc
from google.ads.googleads.interceptors.exception_interceptor import (
    ExceptionInterceptor,
)
from google.ads.googleads.v21.services.services.google_ads_service import (
    GoogleAdsServiceClient,
)
from google.ads.googleads.v21.services.services.google_ads_service.transports import (
    GoogleAdsServiceGrpcTransport,
)
from google.auth.credentials import AnonymousCredentials

os.environ.setdefault("GOOGLE_ADS_DEVELOPER_TOKEN", "test-token")
with mock.patch(
    "google.auth.default", return_value=(AnonymousCredentials(), None)
):
    import ads_mcp.utils  # noqa: F401


class SilentGoogleAds:
    """Accepts SearchStream calls and never sends a response."""

    def __init__(self):
        self.released = threading.Event()
        self.calls = 0
        self._calls_lock = threading.Lock()
        self.channels = []

        def hang(request, context):
            with self._calls_lock:
                self.calls += 1
            self.released.wait(60)
            yield b""

        handler = grpc.method_handlers_generic_handler(
            "google.ads.googleads.v21.services.GoogleAdsService",
            {
                "SearchStream": grpc.unary_stream_rpc_method_handler(
                    hang,
                    request_deserializer=lambda b: b,
                    response_serializer=lambda b: b,
                )
            },
        )
        self.server = grpc.server(futures.ThreadPoolExecutor(64))
        self.server.add_generic_rpc_handlers((handler,))
        self.port = self.server.add_insecure_port("127.0.0.1:0")
        self.server.start()

    def stop(self):
        self.released.set()
        for channel in self.channels:
            channel.close()
        self.server.stop(0)


def service_at(port: int, channels: list):
    """Returns get_googleads_service for a server on localhost:port.

    Keeps google-ads' ExceptionInterceptor, which decides the exception type a
    missed deadline surfaces as.
    """

    def get_service(_service_name):
        channel = grpc.insecure_channel(f"127.0.0.1:{port}")
        channels.append(channel)
        intercepted = grpc.intercept_channel(
            channel, ExceptionInterceptor("v21", use_proto_plus=True)
        )
        return GoogleAdsServiceClient(
            transport=GoogleAdsServiceGrpcTransport(channel=intercepted)
        )

    return get_service
