"""SSRF-protected async media downloader over HTTPX."""

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

from ponki_worker.errors import PonkiError

ALLOWED_SCHEMES = frozenset({"https", "http"})
ALLOWED_MIME_PREFIXES = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/svg+xml",
)
DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_REDIRECTS = 3


class MediaSecurityError(PonkiError):
    """Blocked URL, SSRF violation, unsafe redirect, or oversized/disallowed media."""


@dataclass(frozen=True, slots=True)
class DownloadedMedia:
    data: bytes
    mime_type: str
    size_bytes: int


def _is_private_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_media_url(
    url: str,
    *,
    allowed_hosts: frozenset[str],
    allow_http_hosts: frozenset[str] = frozenset({"127.0.0.1", "localhost"}),
) -> str:
    """Validate URL scheme, allowlisted host, and SSRF IP rules."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise MediaSecurityError(f"disallowed URL scheme: {scheme!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise MediaSecurityError("URL missing hostname")
    if parsed.username or parsed.password:
        raise MediaSecurityError("embedded URL credentials are not allowed")
    if host not in allowed_hosts:
        raise MediaSecurityError(f"host {host!r} is not in authorized target allowlist")
    if scheme == "http" and host not in allow_http_hosts:
        raise MediaSecurityError(f"plain HTTP not allowed for non-local host {host!r}")
    # Block SSRF to private/internal networks unless explicitly authorized local lab host.
    if host not in allow_http_hosts:
        if _is_private_ip(host):
            raise MediaSecurityError(f"blocked private IP destination: {host}")
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80))
            for info in infos:
                addr = info[4][0]
                if _is_private_ip(str(addr)):
                    raise MediaSecurityError(f"host {host!r} resolved to private address")
        except OSError:
            # DNS resolution errors are handled when HTTPX connects (or mocked via transport).
            pass
    return url


class SafeMediaDownloader:
    """Downloads authenticated Moodle images with strict SSRF, redirect, and size controls."""

    def __init__(
        self,
        *,
        allowed_hosts: Iterable[str],
        allow_http_hosts: Iterable[str] = ("127.0.0.1", "localhost"),
        cookies: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        timeout_seconds: float = 15.0,
        concurrency: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts if h)
        self.allow_http_hosts = frozenset(h.lower() for h in allow_http_hosts if h)
        self._cookies = dict(cookies or {})
        self._headers = dict(headers or {})
        self.max_bytes = max_bytes
        self.timeout_seconds = timeout_seconds
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "SafeMediaDownloader":
        self._client = httpx.AsyncClient(
            transport=self._transport,
            timeout=self.timeout_seconds,
            follow_redirects=False,
            verify=True,
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                transport=self._transport,
                timeout=self.timeout_seconds,
                follow_redirects=False,
                verify=True,
            )
        return self._client

    async def download(self, url: str) -> DownloadedMedia:
        """Download one media URL validating every redirect hop and enforcing byte limits."""
        async with self._sem:
            current = validate_media_url(
                url,
                allowed_hosts=self.allowed_hosts,
                allow_http_hosts=self.allow_http_hosts,
            )
            client = self._get_client()
            for _ in range(MAX_REDIRECTS + 1):
                async with client.stream(
                    "GET", current, cookies=self._cookies, headers=self._headers
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise MediaSecurityError("redirect missing location header")
                        next_url = urljoin(current, location)
                        current = validate_media_url(
                            next_url,
                            allowed_hosts=self.allowed_hosts,
                            allow_http_hosts=self.allow_http_hosts,
                        )
                        continue
                    if response.status_code >= 400:
                        raise MediaSecurityError(
                            f"media fetch returned HTTP {response.status_code}"
                        )

                    content_type = (
                        response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    )
                    if content_type and not any(
                        content_type == prefix for prefix in ALLOWED_MIME_PREFIXES
                    ):
                        raise MediaSecurityError(f"disallowed media MIME type: {content_type!r}")

                    declared_len = response.headers.get("content-length")
                    if (
                        declared_len
                        and declared_len.isdigit()
                        and int(declared_len) > self.max_bytes
                    ):
                        raise MediaSecurityError("media exceeds max_bytes limit")

                    buf = bytearray()
                    async for chunk in response.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > self.max_bytes:
                            raise MediaSecurityError("media stream exceeded max_bytes limit")

                    raw = bytes(buf)
                    return DownloadedMedia(
                        data=raw,
                        mime_type=content_type or "application/octet-stream",
                        size_bytes=len(raw),
                    )
            raise MediaSecurityError("too many redirects while fetching media")

    async def download_pdf(self, url: str, *, max_bytes: int = 4 * 1024 * 1024) -> bytes:
        """Download an authenticated PDF URL with the same SSRF, redirect, and byte limits."""
        limit = min(self.max_bytes, max_bytes)
        async with self._sem:
            current = validate_media_url(
                url,
                allowed_hosts=self.allowed_hosts,
                allow_http_hosts=self.allow_http_hosts,
            )
            client = self._get_client()
            for _ in range(MAX_REDIRECTS + 1):
                async with client.stream(
                    "GET", current, cookies=self._cookies, headers=self._headers
                ) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise MediaSecurityError("redirect missing location header")
                        next_url = urljoin(current, location)
                        current = validate_media_url(
                            next_url,
                            allowed_hosts=self.allowed_hosts,
                            allow_http_hosts=self.allow_http_hosts,
                        )
                        continue
                    if response.status_code >= 400:
                        raise MediaSecurityError(f"PDF fetch returned HTTP {response.status_code}")
                    content_type = (
                        response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    )
                    if content_type and content_type not in (
                        "application/pdf",
                        "application/x-pdf",
                        "application/octet-stream",
                    ):
                        raise MediaSecurityError(f"disallowed PDF MIME type: {content_type!r}")
                    declared_len = response.headers.get("content-length")
                    if declared_len and declared_len.isdigit() and int(declared_len) > limit:
                        raise MediaSecurityError("PDF exceeds max_bytes limit")
                    buf = bytearray()
                    async for chunk in response.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > limit:
                            raise MediaSecurityError("PDF stream exceeded max_bytes limit")
                    raw = bytes(buf)
                    if not raw.startswith(b"%PDF-"):
                        raise MediaSecurityError("response is not a valid PDF document")
                    return raw
            raise MediaSecurityError("too many redirects while fetching PDF")
