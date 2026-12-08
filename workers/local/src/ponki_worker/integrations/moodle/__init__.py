"""Authorized Moodle Lab Core, transports, parser, and scoped MCP server (ADR-0027)."""

from ponki_worker.integrations.moodle.browser import PersistentBrowserService
from ponki_worker.integrations.moodle.client import MoodleClient
from ponki_worker.integrations.moodle.errors import (
    ERRORS,
    MoodleAuthError,
    MoodleError,
    MoodleGradesUnavailableError,
    MoodleSessionError,
    MoodleStateMismatchError,
    MoodleTargetError,
)
from ponki_worker.integrations.moodle.ipc import MoodleIpcClient, MoodleIpcServer
from ponki_worker.integrations.moodle.jsonapi import JsonAPI
from ponki_worker.integrations.moodle.mcp_server import (
    REQUIRED_MCP_TOOLS,
    create_moodle_mcp_server,
)
from ponki_worker.integrations.moodle.parser import (
    parse_extracted_dom,
    parse_page,
    parse_quiz_html,
    parse_review_html,
    stable_option_key,
    stable_question_key,
)
from ponki_worker.integrations.moodle.quiz import QuizController, question_state_hash
from ponki_worker.integrations.moodle.service import MoodleService
from ponki_worker.integrations.moodle.session import MoodleLabTarget, MoodleTargetStore

__all__ = [
    "ERRORS",
    "REQUIRED_MCP_TOOLS",
    "JsonAPI",
    "MoodleAuthError",
    "MoodleClient",
    "MoodleError",
    "MoodleGradesUnavailableError",
    "MoodleIpcClient",
    "MoodleIpcServer",
    "MoodleLabTarget",
    "MoodleService",
    "MoodleSessionError",
    "MoodleStateMismatchError",
    "MoodleTargetError",
    "MoodleTargetStore",
    "PersistentBrowserService",
    "QuizController",
    "create_moodle_mcp_server",
    "parse_extracted_dom",
    "parse_page",
    "parse_quiz_html",
    "parse_review_html",
    "question_state_hash",
    "stable_option_key",
    "stable_question_key",
]
