"""Vercel entrypoint (auto-detected: ``src/index.py`` exposing ``app``). See ADR-0008."""

from ponki_api.asgi import create_vercel_app

app = create_vercel_app()
