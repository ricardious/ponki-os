"""Moodle authentication challenge, SSO/2FA, quiz-password & Web Service error detection.

Respects all Moodle access controls and MFA/CAPTCHA protections: when SSO, 2FA, CAPTCHA,
or persistent-session login is detected, classifies the state as ``awaiting_manual_auth``
so the owner can intervene manually on the local machine. Never bypasses security controls.
"""

import re
from dataclasses import dataclass
from typing import Any

from ponki_contracts.quizzes import MoodleConnectionStatus

_SSO_URL_MARKERS = (
    "/auth/oauth2/",
    "/auth/saml2/",
    "/auth/shibboleth/",
    "/auth/cas/",
    "login.microsoftonline.com",
    "accounts.google.com",
    "samlrequest=",
    "openid-connect",
)
_MFA_MARKERS = (
    "tool_mfa",
    "two-factor",
    "two factor",
    "multi-factor",
    "multifactor",
    "autenticación en dos pasos",
    "verificación en dos pasos",
    "código de verificación",
    "verification code",
    "one-time password",
    "authenticator",
    "g-recaptcha",
    "h-captcha",
    "cf-turnstile",
)
_ACCESS_DENIED_MARKERS = (
    "nopermissions",
    "notenrolled",
    "enrol/index.php",
    "no tiene permiso",
    "no tienes permiso",
    "access denied",
    "acceso denegado",
    "you cannot enrol yourself",
    "no está matriculado",
    "not enrolled in this course",
)
_QUIZ_UNAVAILABLE_MARKERS = (
    "not currently available",
    "no está disponible",
    "no se encuentra disponible",
    "no more attempts are allowed",
    "no se permiten más intentos",
    "this quiz closed",
    "este cuestionario se cerró",
    "cuestionario cerrado",
    "недоступен",
)
_SESSION_EXPIRED_MARKERS = (
    "sessionexpired",
    "tu sesión ha expirado",
    "your session has timed out",
    "please log in again",
    "inicie sesión nuevamente",
)
_QUIZ_PASSWORD_RE = re.compile(
    r'name=["\']quizpassword["\']|id=["\']id_quizpassword["\']',
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class AuthChallenge:
    status: MoodleConnectionStatus
    error_code: str
    reason: str
    requires_manual: bool
    challenge_url: str | None = None


def has_mfa_or_captcha(url: str, html: str) -> bool:
    """Return True if the page contains MFA, 2FA, or CAPTCHA markers (never auto-submitted)."""
    low_url = (url or "").casefold()
    low_html = (html or "").casefold()
    return any(m in low_url or m in low_html for m in _MFA_MARKERS)


def detect_auth_challenge(
    url: str,
    html: str,
    *,
    status_code: int = 200,
) -> AuthChallenge | None:
    """Inspect a Moodle URL + HTML response for SSO, 2FA, quiz password, expiry or denial."""
    low_url = (url or "").casefold()
    low_html = (html or "").casefold()

    if status_code in (401,):
        return AuthChallenge(
            status=MoodleConnectionStatus.AUTHENTICATION_REQUIRED,
            error_code="E_AUTH_REQUIRED",
            reason="HTTP 401 authentication required",
            requires_manual=False,
            challenge_url=url or None,
        )
    if status_code == 403:
        return AuthChallenge(
            status=MoodleConnectionStatus.ACCESS_DENIED,
            error_code="E_ACCESS_DENIED",
            reason="HTTP 403 access denied by Moodle",
            requires_manual=False,
            challenge_url=url or None,
        )

    # 1. MFA / 2FA / CAPTCHA -> always requires authorized manual intervention.
    if any(m in low_url or m in low_html for m in _MFA_MARKERS):
        return AuthChallenge(
            status=MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
            error_code="E_MANUAL_AUTH_REQUIRED",
            reason="2FA / MFA o verificación interactiva requerida en Moodle",
            requires_manual=True,
            challenge_url=url or None,
        )

    # 2. SSO / SAML / OAuth2 IdP redirect or login wall -> manual intervention.
    if any(m in low_url for m in _SSO_URL_MARKERS) or (
        "login/index.php" in low_url
        and "auth/oauth2" in low_html
        and 'name="username"' not in low_html
        and "name=username" not in low_html
    ):
        return AuthChallenge(
            status=MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
            error_code="E_MANUAL_AUTH_REQUIRED",
            reason="Inicio de sesión SSO requerido mediante navegador persistente",
            requires_manual=True,
            challenge_url=url or None,
        )

    # 3. Additional quiz password form.
    if _QUIZ_PASSWORD_RE.search(html or ""):
        return AuthChallenge(
            status=MoodleConnectionStatus.AUTHENTICATION_REQUIRED,
            error_code="E_QUIZ_PASSWORD_REQUIRED",
            reason="El cuestionario requiere una contraseña adicional de acceso",
            requires_manual=True,
            challenge_url=url or None,
        )

    # 4. Access denied / not enrolled.
    if any(m in low_url or m in low_html for m in _ACCESS_DENIED_MARKERS):
        return AuthChallenge(
            status=MoodleConnectionStatus.ACCESS_DENIED,
            error_code="E_ACCESS_DENIED",
            reason="Acceso denegado o usuario no matriculado en Moodle",
            requires_manual=False,
            challenge_url=url or None,
        )

    # 5. Quiz unavailable / closed / attempts exhausted.
    if any(m in low_html for m in _QUIZ_UNAVAILABLE_MARKERS):
        return AuthChallenge(
            status=MoodleConnectionStatus.QUIZ_UNAVAILABLE,
            error_code="E_QUIZ_CLOSED",
            reason="El cuestionario no está disponible o no tiene intentos restantes",
            requires_manual=False,
            challenge_url=url or None,
        )

    # 6. Expired session or login page redirect.
    if "login/index.php" in low_url or any(m in low_html for m in _SESSION_EXPIRED_MARKERS):
        return AuthChallenge(
            status=MoodleConnectionStatus.SESSION_EXPIRED,
            error_code="E_SESSION_EXPIRED",
            reason="La sesión de Moodle expiró o requiere autenticación",
            requires_manual=False,
            challenge_url=url or None,
        )

    return None


def detect_ws_error(payload: Any) -> AuthChallenge | None:
    """Classify Moodle Web Services JSON errors (reusing academic/moodle.py conventions)."""
    if not isinstance(payload, dict) or "errorcode" not in payload:
        return None
    code = "".join(c for c in str(payload["errorcode"]) if c.isalnum() or c in "_-")[:60].lower()
    if code in ("invalidtoken", "expiredtoken", "requireloginerror", "sessionerror"):
        return AuthChallenge(
            status=MoodleConnectionStatus.SESSION_EXPIRED,
            error_code="E_SESSION_EXPIRED",
            reason=f"Moodle Web Service token inválido o expirado ({code})",
            requires_manual=False,
        )
    if code in ("accessexception", "nopermissions", "servicenotavailable", "notenrolled"):
        return AuthChallenge(
            status=MoodleConnectionStatus.ACCESS_DENIED,
            error_code="E_ACCESS_DENIED",
            reason=f"Moodle Web Service rechazó el acceso ({code})",
            requires_manual=False,
        )
    return AuthChallenge(
        status=MoodleConnectionStatus.DISCONNECTED,
        error_code="E_LOGIN",
        reason=f"Error de Moodle Web Service ({code or 'unknown'})",
        requires_manual=False,
    )
