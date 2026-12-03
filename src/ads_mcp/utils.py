#!/usr/bin/env python

# Copyright 2025 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Common utilities used by the MCP server."""

import math
from typing import Any, Callable, TypeVar
import anyio
import proto
import logging
import json
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.v21.services.services.google_ads_service import (
    GoogleAdsServiceClient,
)

from google.ads.googleads.util import get_nested_attr
import google.auth
from google.api_core.exceptions import DeadlineExceeded
from google.oauth2 import service_account
from ads_mcp.mcp_header_interceptor import MCPHeaderInterceptor
import os
from pathlib import Path

GAQL_FILEPATH = Path(__file__).parent / "gaql_resources.txt"


def _request_timeout() -> float:
    """Returns the seconds a Google Ads API call may take before it fails.

    Without a deadline a call Google never answers holds the server forever.
    """
    raw = os.environ.get("GOOGLE_ADS_REQUEST_TIMEOUT", "120")
    try:
        seconds = float(raw)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(
            f"GOOGLE_ADS_REQUEST_TIMEOUT must be a positive number of "
            f"seconds, got {raw!r}."
        )
    return seconds


REQUEST_TIMEOUT = _request_timeout()

# Google Ads calls get their own threads so the stdio transport, which also
# reads and writes on anyio's worker threads, always has one free.
_API_THREADS = anyio.CapacityLimiter(10)

T = TypeVar("T")

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# Read-only scope for Analytics Admin API and Analytics Data API.
_READ_ONLY_ADS_SCOPE = "https://www.googleapis.com/auth/adwords"


def _get_subject() -> str:
    """Returns the subject for impersonation from the environment variable GOOGLE_ADS_SUBJECT."""
    return os.environ.get("GOOGLE_ADS_SUBJECT")


def _create_credentials() -> google.auth.credentials.Credentials:
    """Returns credentials with optional subject delegation support."""
    subject = _get_subject()
    credentials_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    
    if subject and credentials_path:
        logger.info(f"Subject specified: {subject}")
        
        try:
            # Check if it's a service account file
            with open(credentials_path, 'r') as f:
                creds_info = json.load(f)
            
            if creds_info.get('type') == 'service_account':
                logger.info("Using service account with subject delegation")
                # Service account credentials with subject delegation
                credentials = service_account.Credentials.from_service_account_file(
                    credentials_path,
                    scopes=[_READ_ONLY_ADS_SCOPE]
                )
                # Apply subject delegation
                delegated_credentials = credentials.with_subject(subject)
                logger.info(f"Successfully applied subject delegation for: {subject}")
                return delegated_credentials
            else:
                # OAuth credentials - subject parameter is logged but ignored
                logger.info(f"Subject '{subject}' specified but using OAuth credentials. Subject delegation requires service account credentials. Proceeding with OAuth.")
                
        except Exception as e:
            logger.warning(f"Error processing credentials file for subject delegation: {e}. Falling back to default authentication.")
    
    # Default behavior: no subject or fallback
    if subject:
        logger.info("Using default authentication (subject parameter ignored)")
    else:
        logger.info("Using default authentication (no subject specified)")
    
    (credentials, _) = google.auth.default(scopes=[_READ_ONLY_ADS_SCOPE])
    return credentials


def _get_developer_token() -> str:
    """Returns the developer token from the environment variable GOOGLE_ADS_DEVELOPER_TOKEN."""
    dev_token = os.environ.get("GOOGLE_ADS_DEVELOPER_TOKEN")
    if dev_token is None:
        raise ValueError(
            "GOOGLE_ADS_DEVELOPER_TOKEN environment variable not set."
        )
    return dev_token


def _get_login_customer_id() -> str:
    """Returns login customer id, if set, from the environment variable GOOGLE_ADS_LOGIN_CUSTOMER_ID."""
    return os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID")


def _get_googleads_client() -> GoogleAdsClient:
    # Use this line if you have a google-ads.yaml file
    # client = GoogleAdsClient.load_from_storage()
    client = GoogleAdsClient(
        credentials=_create_credentials(),
        developer_token=_get_developer_token(),
        login_customer_id=_get_login_customer_id()
    )

    return client


_googleads_client = _get_googleads_client()


def get_googleads_service(serviceName: str) -> GoogleAdsServiceClient:
    return _googleads_client.get_service(
        serviceName, interceptors=[MCPHeaderInterceptor()]
    )


def get_googleads_type(typeName: str):
    return _googleads_client.get_type(typeName)


def format_output_value(value: Any) -> Any:
    if isinstance(value, proto.Enum):
        return value.name
    else:
        return value


def format_output_row(row: proto.Message, attributes):
    return {
        attr: format_output_value(get_nested_attr(row, attr))
        for attr in attributes
    }


async def call_api(fn: Callable[..., T], *args: Any) -> T:
    """Runs a blocking Google Ads call on a worker thread.

    Raises TimeoutError when Google does not answer within REQUEST_TIMEOUT.
    """
    try:
        return await anyio.to_thread.run_sync(fn, *args, limiter=_API_THREADS)
    except DeadlineExceeded as e:
        raise TimeoutError(
            f"Google Ads did not answer within {REQUEST_TIMEOUT:g}s."
        ) from e
