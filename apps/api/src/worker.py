"""Cloudflare Python Workers entrypoint (ASGI). Not imported under CPython.

Run locally with ``uv run --group cloudflare pywrangler dev`` from ``apps/api``.
"""

from workers import asgi  # provided by the Workers runtime (workers-runtime-sdk)

from ponki_api.main import app

Default = asgi.entrypoint(app)
