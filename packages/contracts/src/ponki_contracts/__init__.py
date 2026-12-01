"""PonkiOS shared contracts (API <-> local worker). Pure Python + Pydantic; Pyodide-safe."""

from ponki_contracts.common import API_PREFIX, API_VERSION, CONTRACTS_VERSION

__all__ = ["API_PREFIX", "API_VERSION", "CONTRACTS_VERSION"]
