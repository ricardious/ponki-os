import pytest
from pydantic import ValidationError

from ponki_contracts.jobs import (
    JOB_HANDLERS,
    MAX_ARTIFACTS_BYTES,
    AgentRunPayload,
    AgentRunResult,
    ArtifactInfo,
    JobCreateRequest,
    JobType,
    requires_approval,
    result_digest,
)

AGENTS = [JobType.AGENT_CODEX, JobType.AGENT_OPENCODE]


def artifact(**kw):
    return {
        "name": "out/a.md",
        "media_type": "text/markdown",
        "size_bytes": 1,
        "sha256": "a" * 64,
    } | kw


@pytest.mark.parametrize("job_type", AGENTS)
def test_agent_defaults_are_the_safe_ones(job_type):
    req = JobCreateRequest(type=job_type, payload={"prompt": "resume"})
    assert req.payload == {
        "prompt": "resume",
        "mode": "read_only",
        "timeout_seconds": 900,
        "requires_approval": True,
    }
    assert requires_approval(req.payload)
    assert JOB_HANDLERS[job_type].retryable is False


@pytest.mark.parametrize(
    "extra",
    [
        {"command": "rm -rf /"},
        {"cwd": "/home"},
        {"env": {"A": "b"}},
        {"args": ["--yolo"]},
        {"model": "x"},
        {"mode": "danger-full-access"},
        {"timeout_seconds": 59},
        {"timeout_seconds": 3601},
        {"prompt": ""},
        {"prompt": "x" * 32_001},
    ],
)
def test_agent_payload_rejects_execution_controls_and_bad_limits(extra):
    with pytest.raises(ValidationError):
        AgentRunPayload.model_validate({"prompt": "x"} | extra)


@pytest.mark.parametrize(
    "name", ["/etc/passwd", "../x", "a/../b", "a//b", "a/", ".", "a\\b", "a\nb", "x" * 201]
)
def test_artifact_names_cannot_escape(name):
    with pytest.raises(ValidationError):
        ArtifactInfo.model_validate(artifact(name=name))


def test_artifact_limits():
    base = {"summary": "ok", "duration_ms": 1}
    with pytest.raises(ValidationError, match="unique"):
        AgentRunResult.model_validate(base | {"artifacts": [artifact(), artifact()]})
    half = MAX_ARTIFACTS_BYTES // 2 + 1
    big = [artifact(name="a", size_bytes=half), artifact(name="b", size_bytes=half)]
    with pytest.raises(ValidationError, match="total size"):
        AgentRunResult.model_validate(base | {"artifacts": big})


def test_digest_ignores_key_order_and_changes_with_artifacts():
    a = {"summary": "ñ", "artifacts": [artifact()]}
    assert result_digest(a) == result_digest(dict(reversed(a.items())))
    assert result_digest(a) != result_digest(a | {"artifacts": [artifact(sha256="b" * 64)]})


def test_echo_never_needs_approval():
    assert not requires_approval({"message": "x"})
