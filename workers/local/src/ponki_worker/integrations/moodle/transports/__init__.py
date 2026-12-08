"""Pluggable transports for Moodle Core (browser service, Playwright, HTTP/REST)."""

from ponki_worker.integrations.moodle.transports.base import (
    BrowserSession,
    MoodleTransport,
    QuizInfo,
    QuizPageState,
)
from ponki_worker.integrations.moodle.transports.browser import (
    BrowserMoodleTransport,
    CamofoxBrowserSession,
    PlaywrightBrowserSession,
)
from ponki_worker.integrations.moodle.transports.rest import MoodleRestTransport

__all__ = [
    "BrowserMoodleTransport",
    "BrowserSession",
    "CamofoxBrowserSession",
    "MoodleRestTransport",
    "MoodleTransport",
    "PlaywrightBrowserSession",
    "QuizInfo",
    "QuizPageState",
]
