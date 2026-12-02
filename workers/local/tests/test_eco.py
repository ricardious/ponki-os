import asyncio
from dataclasses import replace

import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from ponki_contracts.workers import ECO_POLL_INTERVAL_SECONDS, WORKER_ONLINE_WINDOW_SECONDS
from ponki_worker import cli
from ponki_worker.backoff import AdaptivePoller
from ponki_worker.client import PonkiClient
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError
from ponki_worker.runtime import WorkerRuntime
from ponki_worker.settings import WorkerConfig
from ponki_worker.wake import WakeFile


@pytest.fixture
async def client(api):
    async with PonkiClient(api.url, SecretStr(api.worker_token), transport=api.transport()) as c:
        yield c


def test_poller_enters_and_leaves_eco():
    now = [0.0]
    p = AdaptivePoller(5, 60, jitter=0.0, eco_after=600, eco_poll=1800, clock=lambda: now[0])
    assert p.on_empty() == 5
    now[0] = 599
    assert p.on_empty() == 10
    now[0] = 600
    assert p.eco
    assert p.on_empty() == 1800
    p.mark_activity()
    assert not p.eco
    assert p.on_empty() == 5


def test_online_window_covers_one_eco_interval_with_jitter():
    cfg = WorkerConfig()
    longest = ECO_POLL_INTERVAL_SECONDS * (1 + cfg.poll_jitter) + cfg.request_timeout_seconds
    assert longest < WORKER_ONLINE_WINDOW_SECONDS


def test_eco_interval_is_bounded():
    with pytest.raises(ConfigurationError):
        WorkerConfig(eco_poll_seconds=ECO_POLL_INTERVAL_SECONDS + 1)


async def test_eco_silences_heartbeats_until_poked(api, client, fast_config, tmp_path):
    api.retry_after = api.poll_interval = 1
    wake = WakeFile(tmp_path)
    config = replace(
        fast_config, eco_after_seconds=0.0, eco_poll_seconds=60, wake_check_seconds=0.01
    )
    rt = WorkerRuntime(client, api.credentials(), config=config, wake_file=wake)
    task = asyncio.create_task(rt.run(max_jobs=1))
    await asyncio.sleep(0.4)
    # fast_config beats every 0.05 s; in eco only the claim and the start-up beats remain.
    assert len(api.calls_to("job_claim")) == 1
    assert len(api.calls_to("worker_heartbeat")) <= 2
    job_id = api.add_job()
    wake.touch()
    await asyncio.wait_for(task, 3)
    assert api.jobs[job_id].status == "COMPLETED"


async def test_heartbeat_follows_each_eco_claim(api, client, fast_config):
    api.retry_after = 0
    api.poll_interval = 1
    config = replace(
        fast_config, eco_after_seconds=0.0, eco_poll_seconds=0.3, worker_heartbeat_seconds=0.01
    )
    rt = WorkerRuntime(client, api.credentials(), config=config)
    task = asyncio.create_task(rt.run())
    await asyncio.sleep(1.5)
    rt.request_stop()
    await asyncio.wait_for(task, 3)
    claims = len(api.calls_to("job_claim"))
    assert claims >= 2
    assert abs(len(api.calls_to("worker_heartbeat")) - claims) <= 1


async def test_stop_is_immediate_in_eco(api, client, fast_config):
    config = replace(fast_config, eco_after_seconds=0.0, eco_poll_seconds=60)
    rt = WorkerRuntime(client, api.credentials(), config=config)
    task = asyncio.create_task(rt.run())
    await asyncio.sleep(0.2)
    rt.request_stop()
    await asyncio.wait_for(task, 1)


def test_poke_command_touches_wake_file(api, tmp_path):
    store = CredentialStore(tmp_path / "cfg")
    wake = WakeFile(store.directory)
    assert wake.stamp() == 0
    state = cli.CliState(api_url=api.url, transport=api.transport(), store=store)
    result = CliRunner().invoke(cli.app, ["worker", "poke"], obj=state)
    assert result.exit_code == 0, result.output
    assert wake.stamp() > 0
