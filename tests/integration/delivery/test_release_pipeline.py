from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import pytest

from scripts.ci_cd import (
    ReleaseError,
    validate_artifact,
    validate_run_id,
    validate_source_run,
    preflight,
    deploy_render,
    poll_render_deploy,
    check_readiness,
)


SHA = "a" * 40
REPOSITORY = "aeizaguerri/wikiGraph"


def _step_named(workflow: str, source: str, name: str) -> tuple[int, str]:
    steps = workflow.split("      - name: ")[1:]
    for index, block in enumerate(steps):
        if block.startswith(name + "\n"):
            return index, block
    raise AssertionError(f"Missing {source} step: {name}")


def _job(workflow: str, job_id: str) -> str:
    jobs = re.split(r"^  (?=[a-z0-9_-]+:\n)", workflow.split("\njobs:\n", 1)[1], flags=re.MULTILINE)
    for block in jobs:
        if block.startswith(job_id + ":\n"):
            return block
    raise AssertionError(f"Missing CI workflow job: {job_id}")


def test_ci_runs_every_test_level_and_browser_tests_the_uploaded_frontend() -> None:
    from pathlib import Path

    workflow = Path(".github/workflows/ci.yml").read_text()
    frontend, python, e2e = (_job(workflow, job) for job in ("frontend", "python", "e2e"))

    def step(job: str, name: str) -> tuple[int, str]:
        return _step_named(job, "CI workflow", name)

    assert step(frontend, "Install frontend dependencies")[0] < step(frontend, "Run frontend unit tests")[0] < step(frontend, "Build frontend")[0] < step(frontend, "Upload tested frontend static artifact")[0]
    assert "npm --prefix frontend test" in step(frontend, "Run frontend unit tests")[1]
    assert "node --test cloudflare/worker.test.js" in step(frontend, "Run Cloudflare Worker tests")[1]
    assert "name: frontend-${{ github.sha }}" in step(frontend, "Upload tested frontend static artifact")[1]

    assert "uv run mypy src" in step(python, "Run mypy")[1]
    assert "uv run pytest tests/unit" in step(python, "Run Python unit tests")[1]
    assert "uv run pytest tests/integration" in step(python, "Run Python integration tests")[1]

    # Browser tests run against the exact bytes the deploy workflow ships.
    assert "needs: frontend" in e2e
    download_index, download = step(e2e, "Download tested frontend static artifact")
    e2e_index, e2e_step = step(e2e, "Run Python end-to-end tests")
    assert download_index < e2e_index
    assert "name: frontend-${{ github.sha }}" in download and "path: src/wikigraph/static" in download
    assert "uv run pytest tests/e2e" in e2e_step
    assert 'WIKIGRAPH_GRAPH_CLICK_DIAGNOSTICS: "1"' in e2e_step
    assert "WIKIGRAPH_GRAPH_CLICK_DIAGNOSTICS" not in frontend + python


def run(**overrides: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "repository": {"full_name": REPOSITORY},
        "path": ".github/workflows/ci.yml",
        "event": "push",
        "head_branch": "main",
        "head_sha": SHA,
        "status": "completed",
        "conclusion": "success",
        "created_at": "2026-02-01T12:00:00Z",
    }
    result.update(overrides)
    return result


def test_release_identity_is_rechecked_after_environment_from_workflow_source() -> None:
    from pathlib import Path

    workflow = Path(".github/workflows/deploy.yml").read_text()
    step_named = lambda name: _step_named(workflow, "workflow", name)

    original_index, original = step_named("Resolve and validate CI run and artifact")
    source_index, source_checkout = step_named("Check out workflow source")
    approved_source_index, approved_source_checkout = step_named("Check out workflow source for post-environment recheck")
    recheck_index, recheck = step_named("Recheck release identity after environment")
    deploy_checkout_index, deploy_checkout = step_named("Check out the validated source commit")
    render_index, _ = step_named("Deploy exact source commit to Render and verify readiness")
    cloudflare_index, _ = step_named("Deploy tested frontend to Cloudflare Worker")

    assert source_index < original_index
    assert original_index < approved_source_index < recheck_index < deploy_checkout_index < render_index < cloudflare_index
    assert "ref: ${{ github.sha }}" in source_checkout
    assert "ref: ${{ github.sha }}" in approved_source_checkout
    assert "RELEASE_PREFLIGHT_TOKEN" not in workflow
    assert "deployments: read" not in workflow
    assert "python scripts/ci_cd.py select-run" in original
    assert "python scripts/ci_cd.py preflight" in original
    assert "python scripts/ci_cd.py preflight" in recheck
    for env_name, value in (
        ("GITHUB_TOKEN", "${{ github.token }}"),
        ("GITHUB_REPOSITORY", "${{ github.repository }}"),
        ("GITHUB_REF", "${{ github.ref }}"),
    ):
        assert f"{env_name}: {value}" in original
        assert f"{env_name}: {value}" in recheck
    assert "CI_RUN_ID: ${{ inputs.ci_run_id }}" in original
    assert 'CI_RUN_ID="$run_id" python scripts/ci_cd.py preflight' in original
    assert "CI_RUN_ID: ${{ needs.preflight.outputs.run_id }}" in recheck
    assert "run-id: ${{ needs.preflight.outputs.run_id }}" in step_named("Download the exact tested frontend artifact")[1]
    assert "run_id: ${{ steps.verify.outputs.run_id }}" in workflow
    assert 'if [[ "$sha" != "${{ needs.preflight.outputs.sha }}" ]]' in recheck
    assert "ref: ${{ needs.preflight.outputs.sha }}" in deploy_checkout


@pytest.mark.parametrize(
    ("command", "environment", "expected_error"),
    (
        ("preflight", {"CI_RUN_ID": "bad", "GITHUB_REPOSITORY": "", "GITHUB_TOKEN": "", "GITHUB_REF": "refs/heads/release"}, "CI run ID must contain digits only"),
        ("select-run", {"CI_RUN_ID": "bad", "GITHUB_REPOSITORY": "", "GITHUB_TOKEN": "", "GITHUB_REF": "refs/heads/release"}, "Repository or read-only GitHub token is missing"),
        ("preflight", {"CI_RUN_ID": "123", "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_TOKEN": "token", "GITHUB_REF": "refs/heads/release"}, "Manual releases may run only from main"),
        ("select-run", {"CI_RUN_ID": "", "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_TOKEN": "token", "GITHUB_REF": "refs/heads/release"}, "Manual releases may run only from main"),
    ),
)
def test_main_rejects_release_context_before_outbound_requests(
    command: str,
    environment: dict[str, str],
    expected_error: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.ci_cd as ci_cd

    for name in ("CI_RUN_ID", "GITHUB_REPOSITORY", "GITHUB_TOKEN", "GITHUB_REF"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    requests: list[str] = []
    monkeypatch.setattr(ci_cd, "_request", lambda url, **kwargs: requests.append(url))
    monkeypatch.setattr("sys.argv", ["ci_cd.py", command])

    assert ci_cd.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"Release stopped safely: {expected_error}\n"
    assert requests == []


def test_select_run_orders_all_bounded_pages_by_created_at(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    older = run()
    older.update(id=111, created_at="2026-01-01T00:00:00Z")
    first_page = [older] + [run(event="pull_request", id=number) for number in range(1000, 1099)]
    newest = run(head_sha="b" * 40)
    newest.update(id=222, created_at="2026-03-01T00:00:00Z")
    responses = {
        "1": {"workflow_runs": first_page},
        "2": {"workflow_runs": [newest]},
        f"/repos/{REPOSITORY}/compare/{SHA}...main": {"status": "ahead"},
        f"/repos/{REPOSITORY}/actions/runs/{older['id']}/artifacts": {"artifacts": [{"id": 11, "name": f"frontend-{SHA}", "expired": False}]},
        f"/repos/{REPOSITORY}/compare/{'b' * 40}...main": {"status": "ahead"},
        f"/repos/{REPOSITORY}/actions/runs/{newest['id']}/artifacts": {"artifacts": [{"id": 22, "name": f"frontend-{'b' * 40}", "expired": False}]},
    }
    listing_pages: list[str] = []
    listing_queries: list[dict[str, list[str]]] = []
    calls: list[tuple[str, str]] = []

    def request(url: str, *, token: str | None = None, method: str = "GET", body: Any = None) -> tuple[int, Any]:
        from urllib.parse import parse_qs, urlparse
        parsed = urlparse(url)
        calls.append((parsed.path, method))
        assert token == "read-only-test-token" and method == "GET"
        if parsed.path.endswith("/workflows/ci.yml/runs"):
            query = parse_qs(parsed.query)
            listing_queries.append(query)
            assert query["branch"] == ["main"] and query["event"] == ["push"]
            assert query["status"] == ["completed"] and query["per_page"] == ["100"]
            page = query["page"][0]
            listing_pages.append(page)
            return 200, responses[page]
        return 200, responses[parsed.path]

    monkeypatch.setattr(ci_cd, "_request", request)
    monkeypatch.setattr("sys.argv", ["ci_cd.py", "select-run"])
    assert ci_cd.main() == 0
    assert capsys.readouterr().out == f"222 {'b' * 40}\n"
    assert listing_pages == ["1", "2"]
    assert all(set(query) == {"branch", "event", "status", "per_page", "page"} for query in listing_queries)
    assert (f"/repos/{REPOSITORY}/actions/runs/{older['id']}/artifacts", "GET") not in calls


def test_select_run_fails_closed_on_malformed_ordering_metadata(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    candidate = run(created_at="2026-02-01 12:00:00Z", id=456)
    calls: list[str] = []

    def request(url: str, **kwargs: Any) -> tuple[int, Any]:
        from urllib.parse import urlparse
        calls.append(urlparse(url).path)
        return 200, {"workflow_runs": [candidate]}

    monkeypatch.setattr(ci_cd, "_request", request)
    monkeypatch.setattr("sys.argv", ["ci_cd.py", "select-run"])
    assert ci_cd.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Release stopped safely: GitHub workflow run has malformed created_at ordering metadata\n"
    assert calls == [f"/repos/{REPOSITORY}/actions/workflows/ci.yml/runs"]


def test_select_run_rejects_when_no_unexpired_exact_sha_artifact_exists(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    candidate = run()
    candidate["id"] = 123
    monkeypatch.setattr(ci_cd, "_request", lambda url, **kwargs: (200, {"workflow_runs": [candidate]} if "/workflows/" in url else {"status": "ahead"} if "/compare/" in url else {"artifacts": []}))
    monkeypatch.setattr("sys.argv", ["ci_cd.py", "select-run"])
    assert ci_cd.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Release stopped safely: No successful main CI run has a valid unexpired exact-SHA frontend artifact\n"


def test_select_run_does_not_hide_github_api_errors(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    calls: list[tuple[str, str]] = []

    def request(url: str, *, token: str | None = None, method: str = "GET", body: Any = None) -> tuple[int, Any]:
        from urllib.parse import urlparse
        calls.append((urlparse(url).path, method))
        return 403, {"message": "denied"}

    monkeypatch.setattr(ci_cd, "_request", request)
    monkeypatch.setattr("sys.argv", ["ci_cd.py", "select-run"])
    assert ci_cd.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Release stopped safely: GitHub GET /repos/aeizaguerri/wikiGraph/actions/workflows/ci.yml/runs?branch=main&event=push&status=completed&per_page=100&page=1 failed with HTTP 403\n"
    assert calls == [(f"/repos/{REPOSITORY}/actions/workflows/ci.yml/runs", "GET")]


def test_select_run_rejects_untrusted_explicit_id_without_api_calls(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "123;echo unsafe")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    calls: list[str] = []
    monkeypatch.setattr(ci_cd, "_request", lambda url, **kwargs: calls.append(url))
    monkeypatch.setattr("sys.argv", ["ci_cd.py", "select-run"])
    assert ci_cd.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Release stopped safely: CI run ID must contain digits only\n"
    assert calls == []


def test_select_run_preserves_explicit_run_id(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "123456")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    responses = {
        f"/repos/{REPOSITORY}/actions/runs/123456": run(),
        f"/repos/{REPOSITORY}/compare/{SHA}...main": {"status": "ahead"},
        f"/repos/{REPOSITORY}/actions/runs/123456/artifacts": {"artifacts": [{"id": 12, "name": f"frontend-{SHA}", "expired": False}]},
    }
    def request(url: str, **kwargs: Any) -> tuple[int, Any]:
        from urllib.parse import urlparse
        return 200, responses[urlparse(url).path]

    monkeypatch.setattr(ci_cd, "_request", request)
    monkeypatch.setattr("sys.argv", ["ci_cd.py", "select-run"])
    assert ci_cd.main() == 0
    assert capsys.readouterr().out == f"123456 {SHA}\n"


def test_run_id_accepts_digits_only() -> None:
    assert validate_run_id("123456") == "123456"
    for value in ("", "12x", "1/../2", " 12"):
        with pytest.raises(ReleaseError):
            validate_run_id(value)


def test_preflight_accepts_exact_main_artifact_without_environment_api_access(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    import scripts.ci_cd as ci_cd

    monkeypatch.setenv("GITHUB_REPOSITORY", REPOSITORY)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("CI_RUN_ID", "123456")
    monkeypatch.setenv("GITHUB_TOKEN", "read-only-test-token")
    monkeypatch.setenv("RELEASE_PREFLIGHT_TOKEN", "must-not-override")
    responses = {
        f"/repos/{REPOSITORY}/actions/runs/123456": run(),
        f"/repos/{REPOSITORY}/compare/{SHA}...main": {"status": "ahead"},
        f"/repos/{REPOSITORY}/actions/runs/123456/artifacts": {"artifacts": [{"id": 12, "name": f"frontend-{SHA}", "expired": False}]},
    }
    calls: list[tuple[str, str | None, str]] = []

    def request(url: str, *, token: str | None = None, method: str = "GET", body: Any = None) -> tuple[int, Any]:
        from urllib.parse import urlparse
        path = urlparse(url).path
        calls.append((path, token, method))
        if path.endswith("/environments/production") or "/deployment-branch-policies" in path:
            return 404, {"message": "unavailable"}
        return 200, responses[path]

    monkeypatch.setattr(ci_cd, "_request", request)
    result = preflight()
    assert result == SHA
    assert capsys.readouterr().out == ""
    assert calls == [
        (f"/repos/{REPOSITORY}/actions/runs/123456", "read-only-test-token", "GET"),
        (f"/repos/{REPOSITORY}/compare/{SHA}...main", "read-only-test-token", "GET"),
        (f"/repos/{REPOSITORY}/actions/runs/123456/artifacts", "read-only-test-token", "GET"),
    ]


def test_source_run_must_be_successful_main_ci_for_this_repository() -> None:
    validate_source_run(run(), REPOSITORY, SHA, "ahead")
    for bad_run in (
        run(repository={"full_name": "attacker/fork"}),
        run(path=".github/workflows/untrusted.yml"),
        run(event="pull_request"),
        run(head_branch="feature"),
        run(head_sha="not-a-commit"),
        run(status="in_progress", conclusion=None),
        run(conclusion="failure"),
    ):
        with pytest.raises(ReleaseError):
            validate_source_run(bad_run, REPOSITORY, SHA, "ahead")


def test_source_sha_must_still_be_an_ancestor_of_main() -> None:
    for relation in ("behind", "diverged", "unknown"):
        with pytest.raises(ReleaseError):
            validate_source_run(run(), REPOSITORY, SHA, relation)


def test_artifact_must_be_exact_and_unexpired() -> None:
    artifact = {"id": 12, "name": f"frontend-{SHA}", "expired": False}
    validate_artifact(artifact, SHA)
    for bad_artifact in (
        {"name": "frontend-" + "b" * 40, "expired": False},
        {"name": f"frontend-{SHA}", "expired": True},
        {"name": f"frontend-{SHA}"},
        {"name": f"frontend-{SHA}", "expired": False, "id": None},
    ):
        with pytest.raises(ReleaseError):
            validate_artifact(bad_artifact, SHA)


@dataclass
class FakeRender:
    service: dict[str, Any]
    post_response: tuple[int, dict[str, Any]]
    get_responses: list[tuple[int, dict[str, Any]]]
    deploy_requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def get_service(self, service_id: str) -> dict[str, Any]:
        return self.service

    def post_deploy(self, service_id: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.deploy_requests.append((service_id, payload.copy()))
        return self.post_response

    def get_deploy(self, service_id: str, deploy_id: str) -> tuple[int, dict[str, Any]]:
        return self.get_responses.pop(0)


def render_api(**overrides: Any) -> FakeRender:
    service = {"repo": "https://github.com/aeizaguerri/wikiGraph", "branch": "main", "autoDeploy": "no"}
    service.update(overrides)
    return FakeRender(service, (201, {"id": "dep-1", "commit": {"id": SHA}, "status": "created"}), [(200, {"id": "dep-1", "commit": {"id": SHA}, "status": "live"})])


def test_render_deploy_posts_exact_sha_without_clearing_cache() -> None:
    api = render_api()

    assert deploy_render(api, "svc", SHA, REPOSITORY, "main") == "dep-1"
    assert api.deploy_requests == [("svc", {"commitId": SHA, "clearCache": "do_not_clear"})]


@pytest.mark.parametrize(
    "service_overrides",
    [
        {"repo": "https://github.com/other/repo"},
        {"branch": "release"},
        {"autoDeploy": "yes"},
    ],
    ids=["wrong-repository", "wrong-branch", "automatic-deploys-enabled"],
)
def test_render_rejects_untrusted_service_without_creating_a_deploy(service_overrides: dict[str, Any]) -> None:
    api = render_api(**service_overrides)

    with pytest.raises(ReleaseError):
        deploy_render(api, "svc", SHA, REPOSITORY, "main")
    assert api.deploy_requests == []


@pytest.mark.parametrize(
    "response",
    [
        (202, {"status": "queued"}),
        (201, {"id": "dep-2", "commit": {"id": "b" * 40}, "status": "created"}),
        (500, {}),
    ],
    ids=["unconfirmed-identity", "wrong-commit", "server-error"],
)
def test_render_does_not_retry_an_uncertain_deploy_creation(response: tuple[int, dict[str, Any]]) -> None:
    api = render_api()
    api.post_response = response

    with pytest.raises(ReleaseError):
        deploy_render(api, "svc", SHA, REPOSITORY, "main")
    assert api.deploy_requests == [("svc", {"commitId": SHA, "clearCache": "do_not_clear"})]


def test_render_polling_requires_exact_commit_and_live_or_known_status() -> None:
    api = render_api()
    assert poll_render_deploy(api, "svc", "dep-1", SHA, max_polls=1, interval=0, sleep=lambda _: None)["status"] == "live"
    for response in (
        (200, {"id": "dep-1", "commit": {"id": "b" * 40}, "status": "live"}),
        (200, {"id": "dep-1", "commit": {"id": SHA}, "status": "unknown"}),
        (200, {"id": "dep-1", "commit": {"id": SHA}, "status": "build_failed"}),
        (200, {"id": "dep-1", "commit": {"id": SHA}, "status": "created"}),
    ):
        pending = render_api()
        pending.get_responses = [response]
        with pytest.raises(ReleaseError):
            poll_render_deploy(pending, "svc", "dep-1", SHA, max_polls=1, interval=0, sleep=lambda _: None)


def test_readiness_is_checked_only_at_fixed_render_origin() -> None:
    check_readiness("https://wikigraph-fra.onrender.com/readyz", lambda _: 200)
    for status in (404, 503):
        with pytest.raises(ReleaseError):
            check_readiness("https://wikigraph-fra.onrender.com/readyz", lambda _: status)
    with pytest.raises(ReleaseError):
        check_readiness("https://attacker.example/readyz", lambda _: 200)
