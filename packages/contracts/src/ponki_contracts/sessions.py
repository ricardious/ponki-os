"""Dashboard sign-in: one-use login codes exchanged for revocable sessions (ADR-0029)."""

from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field, SecretStr

from ponki_contracts.common import RequestModel, ResponseModel, UtcDateTime

LOGIN_CODE_LENGTH = 10
# Crockford base32: no I, L, O or U, so a code can be read aloud or typed on a phone.
LOGIN_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # 5 bits per character: 50 bits
LOGIN_CODE_TTL_MINUTES = 5
SESSION_TTL_DAYS = 30

_LOOKALIKES = str.maketrans({"O": "0", "I": "1", "L": "1", "-": None, " ": None})


def normalize_login_code(raw: str) -> str:
    """Canonical form of a typed code. Raises ``ValueError`` when it cannot be one."""
    code = raw.strip().upper().translate(_LOOKALIKES)
    if len(code) != LOGIN_CODE_LENGTH or any(c not in LOGIN_CODE_ALPHABET for c in code):
        raise ValueError("invalid login code")
    return code


def format_login_code(code: str) -> str:
    half = LOGIN_CODE_LENGTH // 2
    return f"{code[:half]}-{code[half:]}"


def _valid_code(value: SecretStr) -> SecretStr:
    return SecretStr(normalize_login_code(value.get_secret_value()))


class SessionCreateRequest(RequestModel):
    model_config = ConfigDict(hide_input_in_errors=True)  # the code is a credential

    code: Annotated[SecretStr, Field(max_length=32), AfterValidator(_valid_code)]


class LoginCodeResponse(ResponseModel):
    code: str = Field(description="Returned once; only its keyed hash is stored.", repr=False)
    expires_at: UtcDateTime


class SessionCreateResponse(ResponseModel):
    token: str = Field(description="Returned once; only its keyed hash is stored.", repr=False)
    expires_at: UtcDateTime


class SessionRevokeResponse(ResponseModel):
    revoked: int = Field(ge=0)
