"""Cloudflare Python Workers entrypoint (ASGI). Not imported under CPython.

Run locally with ``UV_NO_EDITABLE=1 uv run --group cloudflare pywrangler dev`` from
``apps/api``. Each request opens one asyncpg connection to ``env.HYPERDRIVE`` (caching
disabled) and closes it at the end of the request; secrets come from ``env``.
"""

from workers import asgi  # provided by the Workers runtime (workers-runtime-sdk)

from ponki_api.asgi import create_workers_app

app = create_workers_app()

Default = asgi.entrypoint(app)
