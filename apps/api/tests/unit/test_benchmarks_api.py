"""Unit tests for Benchmark FastAPI endpoints, worker sync, deferred & manual grading."""

from ponki_contracts.jobs import Capability


def test_benchmark_full_lifecycle_deferred_and_manual_grading(client, admin, make_worker):
    # 1. Register authorized Moodle target
    resp = client.post(
        "/api/v1/benchmarks/targets",
        json={
            "slug": "moodle-lab",
            "label": "Lab Moodle",
            "base_url": "https://lab.example.edu",
            "auth_mode": "session",
        },
        headers=admin,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["slug"] == "moodle-lab"

    # Unregistered target rejected
    bad = client.post(
        "/api/v1/benchmarks",
        json={"target": "unknown-lab", "quiz_id": "42", "model": "gpt-4o-mini"},
        headers=admin,
    )
    assert bad.status_code == 404

    # 2. Create benchmark run -> queues job
    created = client.post(
        "/api/v1/benchmarks",
        json={
            "target": "moodle-lab",
            "quiz_id": "42",
            "mode": "mcp",
            "engine": "persistent_browser",
            "provider": "openai",
            "model": "gpt-4o-mini",
        },
        headers=admin,
    )
    assert created.status_code == 201, created.text
    run = created.json()
    run_id = run["id"]
    assert run["execution_status"] == "pending"
    assert run["evaluation_status"] == "pending"
    assert run["job_id"] is not None

    # 3. Worker syncs questions & results with deferred/unavailable grades (idempotent events)
    worker = make_worker(capabilities=frozenset({Capability.BENCHMARK_MOODLE}))
    sync_payload = {
        "attempt_number": 1,
        "moodle_attempt_id": "att-999",
        "execution_status": "completed",
        "evaluation_status": "unavailable",
        "questions": [
            {
                "question_id": "att-999:q1",
                "question_key": "qkey_11111111",
                "question_index": 0,
                "question_type": "single_choice",
                "content": [{"type": "text", "value": "Capital de Guatemala?"}],
                "options": [
                    {
                        "id": 0,
                        "option_key": "opt_guatemala_1",
                        "content": [{"type": "text", "value": "Ciudad de Guatemala"}],
                    },
                    {
                        "id": 1,
                        "option_key": "opt_antigua_2",
                        "content": [{"type": "text", "value": "Antigua"}],
                    },
                ],
                "has_images": False,
            },
            {
                "question_id": "att-999:q2",
                "question_key": "qkey_22222222",
                "question_index": 1,
                "question_type": "multiple_choice",
                "content": [
                    {"type": "text", "value": "Identifica la gráfica"},
                    {"type": "image", "value": "asset_abc", "asset_id": "asset_abc"},
                ],
                "options": [
                    {
                        "id": 0,
                        "option_key": "opt_x_1111",
                        "content": [{"type": "text", "value": "A"}],
                    },
                    {
                        "id": 1,
                        "option_key": "opt_y_2222",
                        "content": [{"type": "text", "value": "B"}],
                    },
                ],
                "has_images": True,
            },
        ],
        "results": [
            {
                "question_id": "att-999:q1",
                "question_key": "qkey_11111111",
                "question_index": 0,
                "question_type": "single_choice",
                "is_visual": False,
                "provider": "openai",
                "model": "gpt-4o-mini",
                "raw_response": '{"selected":[0]}',
                "selected": [0],
                "selected_option_keys": ["opt_guatemala_1"],
                "extraction_ms": 10.0,
                "inference_ms": 100.0,
                "submission_ms": 15.0,
                "total_ms": 130.0,
                "status": "answered",
                "mcp_calls": 2,
            },
            {
                "question_id": "att-999:q2",
                "question_key": "qkey_22222222",
                "question_index": 1,
                "question_type": "multiple_choice",
                "is_visual": True,
                "provider": "openai",
                "model": "gpt-4o-mini",
                "raw_response": '{"selected":[0]}',
                "selected": [0],
                "selected_option_keys": ["opt_x_1111"],
                "extraction_ms": 20.0,
                "inference_ms": 220.0,
                "submission_ms": 18.0,
                "total_ms": 260.0,
                "status": "answered",
                "mcp_calls": 3,
                "image_count": 1,
                "image_bytes": 2048,
            },
        ],
        "events": [
            {
                "event_uid": "ev-sync-0001",
                "event_type": "execution_finished",
                "payload": {"ok": True},
            }
        ],
    }
    sync1 = client.post(
        f"/api/v1/benchmarks/{run_id}/worker-sync", json=sync_payload, headers=worker.headers
    )
    assert sync1.status_code == 200, sync1.text
    assert sync1.json()["synced_events"] == 1
    # Replay same batch -> event deduplicated
    sync2 = client.post(
        f"/api/v1/benchmarks/{run_id}/worker-sync", json=sync_payload, headers=worker.headers
    )
    assert sync2.status_code == 200
    assert sync2.json()["synced_events"] == 0

    # Verify execution=completed, evaluation=unavailable, accuracy=None (NOT 0!)
    metrics = client.get(f"/api/v1/benchmarks/{run_id}/metrics", headers=admin).json()
    assert metrics["total_questions"] == 2
    assert metrics["graded_questions"] == 0
    assert metrics["pending_grading_questions"] == 2
    assert metrics["incorrect"] == 0
    assert metrics["accuracy"] is None
    assert metrics["mcp_calls"] == 5

    # 4. Import manual answer key for Q1 (by stable question_key + option_key) -> partially_graded
    imp = client.post(
        f"/api/v1/benchmarks/{run_id}/answer-keys",
        json={
            "entries": [
                {
                    "question_key": "qkey_11111111",
                    "correct_option_keys": ["opt_guatemala_1"],
                    "max_score": 1.0,
                }
            ]
        },
        headers=admin,
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["run"]["evaluation_status"] == "partially_graded"
    assert imp.json()["run"]["metrics"]["accuracy"] == 1.0
    assert imp.json()["run"]["metrics"]["pending_grading_questions"] == 1

    # 5. Manually grade Q2 with partial credit (0.5 / 1.0) -> graded
    mg = client.post(
        f"/api/v1/benchmarks/{run_id}/grade",
        json={
            "grades": [
                {
                    "question_id": "att-999:q2",
                    "correct": False,
                    "score": 0.5,
                    "max_score": 1.0,
                    "note": "half credit for 1 of 2 options",
                }
            ]
        },
        headers=admin,
    )
    assert mg.status_code == 200, mg.text
    body = mg.json()
    assert body["run"]["evaluation_status"] == "graded"
    assert body["run"]["metrics"]["total_score"] == 1.5
    assert body["run"]["metrics"]["max_score"] == 2.0
    assert body["run"]["metrics"]["partial"] == 1
    assert body["run"]["metrics"]["textual"]["accuracy"] == 1.0
    assert body["run"]["metrics"]["visual"]["score"] == 0.5

    # 6. Queue deferred Moodle grade sync job
    sg = client.post(f"/api/v1/benchmarks/{run_id}/sync-grades", json={}, headers=admin)
    assert sg.status_code == 202, sg.text
    assert sg.json()["run_id"] == run_id

    # 7. Compare endpoint & events endpoint
    comp = client.get("/api/v1/benchmarks/compare?quiz_id=42", headers=admin)
    assert comp.status_code == 200
    assert len(comp.json()["items"]) == 1
    evs = client.get(f"/api/v1/benchmarks/{run_id}/events", headers=admin)
    assert evs.status_code == 200
    assert len(evs.json()["items"]) == 1


def test_benchmark_cancel_cancels_linked_job(client, admin):
    client.post(
        "/api/v1/benchmarks/targets",
        json={"slug": "lab-c", "label": "Lab C", "base_url": "https://lab-c.example.edu"},
        headers=admin,
    )
    run = client.post(
        "/api/v1/benchmarks",
        json={"target": "lab-c", "quiz_id": "7", "model": "gpt-4o-mini"},
        headers=admin,
    ).json()
    cancelled = client.post(
        f"/api/v1/benchmarks/{run['id']}/cancel",
        json={"reason": "user abort"},
        headers=admin,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["execution_status"] == "cancelled"
    job = client.get(f"/api/v1/jobs/{run['job_id']}", headers=admin).json()
    assert job["status"] == "CANCELLED"


def test_moodle_url_resolution_creation_and_user_defaults(client, admin):
    # 1. Register two Moodle instances (including subpath disambiguation)
    client.post(
        "/api/v1/benchmarks/targets",
        json={"slug": "campus-main", "label": "Main", "base_url": "https://campus.example.edu"},
        headers=admin,
    )
    client.post(
        "/api/v1/benchmarks/targets",
        json={
            "slug": "campus-lab",
            "label": "Subpath Lab",
            "base_url": "https://campus.example.edu/lab",
        },
        headers=admin,
    )

    # 2. Save user defaults
    put_def = client.put(
        "/api/v1/benchmarks/defaults",
        json={
            "default_target": "campus-lab",
            "mode": "mcp",
            "engine": "rest",
            "provider": "ollama",
            "model": "llama3.2-vision",
            "execution": {"question_timeout_ms": 22000, "exam_timeout_ms": 300000},
            "multimodal": {"enabled": True, "mode": "native"},
        },
        headers=admin,
    )
    assert put_def.status_code == 200, put_def.text
    assert put_def.json()["model"] == "llama3.2-vision"

    got_def = client.get("/api/v1/benchmarks/defaults", headers=admin)
    assert got_def.status_code == 200
    assert got_def.json()["mode"] == "mcp"
    assert got_def.json()["execution"]["question_timeout_ms"] == 22000

    # 3. Unregistered domain -> resolve tells user to register first; create returns 404
    unreg_res = client.post(
        "/api/v1/benchmarks/resolve-url",
        json={"url": "https://unregistered.example.edu/mod/quiz/view.php?id=9"},
        headers=admin,
    )
    assert unreg_res.status_code == 200
    assert unreg_res.json()["registered"] is False
    assert unreg_res.json()["recommended_action"] == "register_target"

    unreg_create = client.post(
        "/api/v1/benchmarks",
        json={"moodle_url": "https://unregistered.example.edu/mod/quiz/view.php?id=9"},
        headers=admin,
    )
    assert unreg_create.status_code == 404

    # 4. SSRF URL rejected with validation error
    ssrf = client.post(
        "/api/v1/benchmarks/resolve-url",
        json={"url": "https://169.254.169.254/mod/quiz/view.php?id=1"},
        headers=admin,
    )
    assert ssrf.status_code == 422

    # 5. Create benchmark passing ONLY a Moodle attempt URL -> resolves subpath target + defaults!
    created = client.post(
        "/api/v1/benchmarks",
        json={
            "moodle_url": "https://campus.example.edu/lab/mod/quiz/attempt.php?attempt=77&cmid=42&page=1"
        },
        headers=admin,
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["target_slug"] == "campus-lab"
    assert run["quiz_id"] == "42"
    assert run["mode"] == "mcp"
    assert run["provider"] == "ollama"
    assert run["model"] == "llama3.2-vision"
    assert run["config"]["requested_attempt_id"] == "77"
    assert run["config"]["start_page"] == 1

    # 6. Resolve review.php URL finds the existing run and recommends sync_grades
    rev = client.post(
        "/api/v1/benchmarks/resolve-url",
        json={"url": "https://campus.example.edu/lab/mod/quiz/review.php?attempt=77&cmid=42"},
        headers=admin,
    )
    assert rev.status_code == 200
    assert rev.json()["registered"] is True
    assert rev.json()["recommended_action"] == "sync_grades"
    assert rev.json()["existing_run_id"] == run["id"]


def test_multi_account_same_domain_and_connection_statuses(client, admin, make_worker):
    # Two accounts registered on the exact same Moodle domain without a default
    for slug, acct, mode in (
        ("lab-acct-1", "Cuenta 1", "credentials"),
        ("lab-acct-2", "Cuenta 2", "api_token"),
    ):
        r = client.post(
            "/api/v1/benchmarks/targets",
            json={
                "slug": slug,
                "label": f"Lab {acct}",
                "account_label": acct,
                "base_url": "https://multi.example.edu",
                "auth_mode": mode,
            },
            headers=admin,
        )
        assert r.status_code == 201, r.text
        assert r.json()["connection_status"] == "disconnected"

    # Resolving URL with multiple accounts and no default asks to select one
    amb = client.post(
        "/api/v1/benchmarks/resolve-url",
        json={"url": "https://multi.example.edu/mod/quiz/view.php?id=10"},
        headers=admin,
    )
    assert amb.status_code == 200
    assert amb.json()["requires_account_selection"] is True
    assert amb.json()["recommended_action"] == "select_account"
    assert len(amb.json()["matching_targets"]) == 2

    # Creating without target returns 409 conflict listing accounts
    c_amb = client.post(
        "/api/v1/benchmarks",
        json={"moodle_url": "https://multi.example.edu/mod/quiz/view.php?id=10"},
        headers=admin,
    )
    assert c_amb.status_code == 409

    # Explicit target disambiguates immediately
    c_ok = client.post(
        "/api/v1/benchmarks",
        json={
            "target": "lab-acct-2",
            "moodle_url": "https://multi.example.edu/mod/quiz/view.php?id=10",
        },
        headers=admin,
    )
    assert c_ok.status_code == 201
    assert c_ok.json()["target_slug"] == "lab-acct-2"

    # Marking lab-acct-1 as default auto-selects it for URLs without explicit target
    client.post(
        "/api/v1/benchmarks/targets",
        json={
            "slug": "lab-acct-1",
            "label": "Lab Cuenta 1",
            "account_label": "Cuenta 1",
            "base_url": "https://multi.example.edu",
            "auth_mode": "credentials",
            "is_default": True,
        },
        headers=admin,
    )
    res_def = client.post(
        "/api/v1/benchmarks/resolve-url",
        json={"url": "https://multi.example.edu/mod/quiz/view.php?id=10"},
        headers=admin,
    )
    assert res_def.json()["requires_account_selection"] is False
    assert res_def.json()["target"]["slug"] == "lab-acct-1"

    # Admin & Worker status updates across all 7 canonical states
    worker = make_worker(capabilities=frozenset({Capability.BENCHMARK_MOODLE}))
    for st in ("connected", "session_expired", "awaiting_manual_auth", "access_denied"):
        upd = client.post(
            "/api/v1/benchmarks/targets/lab-acct-1/worker-status",
            json={"connection_status": st, "status_detail": f"state={st}"},
            headers=worker.headers,
        )
        assert upd.status_code == 200
        assert upd.json()["connection_status"] == st

    adm_upd = client.post(
        "/api/v1/benchmarks/targets/lab-acct-1/status",
        json={"connection_status": "quiz_unavailable", "status_detail": "closed"},
        headers=admin,
    )
    assert adm_upd.status_code == 200
    assert adm_upd.json()["connection_status"] == "quiz_unavailable"
