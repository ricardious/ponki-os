"""Authorized Moodle lab client adapted from MoodleSolver ``client.py`` (MIT License)."""

from pathlib import Path

from ponki_contracts.quizzes import QuizEngine
from ponki_worker.integrations.moodle.browser import PersistentBrowserService
from ponki_worker.integrations.moodle.errors import MoodleManualAuthRequiredError
from ponki_worker.integrations.moodle.session import MoodleLabTarget
from ponki_worker.integrations.moodle.transports.base import MoodleTransport
from ponki_worker.integrations.moodle.transports.browser import BrowserMoodleTransport
from ponki_worker.integrations.moodle.transports.rest import MoodleRestTransport


class MoodleClient:
    """Factory and lifecycle wrapper selecting the configured MoodleTransport."""

    def __init__(
        self,
        target: MoodleLabTarget,
        *,
        engine: QuizEngine = QuizEngine.PERSISTENT_BROWSER,
        browser_service: PersistentBrowserService | None = None,
        transport: MoodleTransport | None = None,
        attempt_scope: str = "default",
        config_dir: Path | None = None,
    ) -> None:
        self.target = target
        self.engine = engine
        self._browser_service = browser_service
        self._owns_browser = False
        self._transport = transport
        self._attempt_scope = attempt_scope
        self._config_dir = config_dir

    async def connect(self) -> MoodleTransport:
        if self._transport is not None:
            return self._transport
        if self.engine is QuizEngine.REST:
            self._transport = MoodleRestTransport(self.target)
            return self._transport
        if self.target.academic_user_id is not None:
            raise MoodleManualAuthRequiredError(
                "La sesión académica sirve para la API de Moodle. El motor de navegador "
                "requiere una conexión web autorizada independiente."
            )
        if self._browser_service is None:
            self._browser_service = PersistentBrowserService()
            self._owns_browser = True
        session = await self._browser_service.new_session(
            self.target, attempt_scope=self._attempt_scope, config_dir=self._config_dir
        )
        self._transport = BrowserMoodleTransport(self.target, session)
        return self._transport

    async def close(self) -> None:
        if self._transport is not None:
            await self._transport.close()
            self._transport = None
        if self._owns_browser and self._browser_service is not None:
            await self._browser_service.close()
            self._browser_service = None
            self._owns_browser = False
