"""k4Opt Studio's container, its OpenShift manifests and its workflows agree with each other: one
name, one port, one health path, the exact image built, nothing run as root or writable, no TLS
check skipped, no deployment without its credentials, and one check that can be required."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
NAME, NAMESPACE, PORT, HEALTH = "k4opt-dashboard", "k4opt", 8080, "/healthz"
IMAGE = "ghcr.io/key4hep/k4opt-dashboard"


def manifest(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((ROOT / "openshift" / name).read_text())
    return data


def workflow(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
    return data


def test_the_manifests_name_one_service_on_one_port_with_its_health_probes() -> None:
    deployment, service, route = (manifest(f"{n}.yaml") for n in ("deployment", "service", "route"))
    for document in (deployment, service, route):
        assert (document["metadata"]["name"], document["metadata"]["namespace"]) == (
            NAME,
            NAMESPACE,
        )
    pod = deployment["spec"]["template"]["spec"]
    (container,) = pod["containers"]
    assert container["name"] == "dashboard" and container["image"] == f"{IMAGE}:latest"
    assert container["ports"] == [{"containerPort": PORT, "protocol": "TCP"}]
    for probe in ("readinessProbe", "livenessProbe"):
        assert container[probe]["httpGet"] == {"path": HEALTH, "port": PORT}
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }
    assert set(container["resources"]) == {"requests", "limits"}
    (mount,), (volume,) = container["volumeMounts"], pod["volumes"]
    assert mount == {"name": volume["name"], "mountPath": "/tmp"} and "emptyDir" in volume
    assert deployment["spec"]["selector"]["matchLabels"] == service["spec"]["selector"]
    assert service["spec"]["ports"][0]["targetPort"] == PORT == route["spec"]["port"]["targetPort"]
    assert route["spec"]["to"] == {"kind": "Service", "name": NAME}
    assert route["spec"]["tls"] == {
        "termination": "edge",
        "insecureEdgeTerminationPolicy": "Redirect",
    }
    # reachable from outside CERN: an empty whitelist admits every address
    assert route["metadata"]["annotations"] == {"haproxy.router.openshift.io/ip_whitelist": ""}


def test_the_image_serves_the_built_files_on_the_port_as_any_user() -> None:
    dockerfile = (ROOT / "studio" / "Dockerfile").read_text()
    images = re.findall(r"^FROM (\S+)", dockerfile, re.MULTILINE)
    assert [re.sub(r":.*", "", image) for image in images] == [
        "docker.io/library/node",
        "docker.io/nginxinc/nginx-unprivileged",
    ]
    assert all(re.search(r"@sha256:[0-9a-f]{64}$", image) for image in images)
    assert "npm ci" in dockerfile and re.search(r"^USER 101$", dockerfile, re.MULTILINE)
    assert f"EXPOSE {PORT}" in dockerfile
    nginx = (ROOT / "studio" / "nginx.conf").read_text()
    assert f"listen {PORT};" in nginx and f"location = {HEALTH} " in nginx
    written = re.findall(r"^\s*(?:pid|\w+_temp_path) (\S+);", nginx, re.MULTILINE)
    assert len(written) == 6 and all(path.startswith("/tmp/") for path in written)


def test_the_planning_notes_never_reach_the_image() -> None:
    # they are not in the repository, but may lie beside Studio's files where an image is built
    assert "*.md" in (ROOT / "studio" / ".dockerignore").read_text().splitlines()


def run_step(step: dict[str, Any], directory: Path, **environment: str) -> int:
    command = ["bash", "-e", "-o", "pipefail", "-c", step["run"]]
    return subprocess.run(command, cwd=directory, env={**os.environ, **environment}).returncode


@pytest.mark.parametrize(
    ("changed", "needed"),
    [
        ("studio/src/App.tsx", True),
        ("studio/requirements.txt", True),
        ("k4opt/visualization/trials.py", True),
        ("k4opt/optimization/_results.py", True),
        ("k4opt/frozen.py", True),
        ("pyproject.toml", True),
        ("openshift/deployment.yaml", True),
        (".github/workflows/studio.yml", True),
        ("k4opt/execution/_work.py", False),
        ("docs/index.md", False),
        ("tests/unit/auth/test_cli.py", False),
    ],
)
def test_studio_is_checked_when_something_it_depends_on_changes(
    tmp_path: Path, changed: str, needed: bool
) -> None:
    (step,) = (s for s in workflow("studio.yml")["jobs"]["changes"]["steps"] if "run" in s)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-qm", "0", "--allow-empty"], cwd=tmp_path, check=True)
    (tmp_path / changed).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / changed).write_text("x")
    subprocess.run([*git, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-qm", "1"], cwd=tmp_path, check=True)
    output = tmp_path / "output"
    environment = {"GITHUB_OUTPUT": str(output), "GITHUB_EVENT_NAME": "pull_request"}
    assert run_step(step, tmp_path, RUNNER_TEMP=str(tmp_path), **environment) == 0
    assert output.read_text() == f"studio={str(needed).lower()}\n"


@pytest.mark.parametrize(
    ("needed", "ended", "passes"),
    [
        ("true", {}, True),
        ("false", {"build": "skipped", "examples": "skipped", "container": "skipped"}, True),
        ("true", {"build": "failure"}, False),
        ("true", {"examples": "cancelled"}, False),
        ("true", {"container": "skipped"}, False),
        ("false", {"build": "skipped", "examples": "failure", "container": "skipped"}, False),
        ("", {"changes": "failure"}, False),
        ("true", {"changes": "cancelled"}, False),
    ],
)
def test_the_required_check_passes_only_if_every_job_did_or_none_was_needed(
    tmp_path: Path, needed: str, ended: dict[str, str], passes: bool
) -> None:
    jobs = workflow("studio.yml")["jobs"]
    required = jobs["studio"]
    others = set(jobs) - {"studio"}
    assert required["if"] == "always()" and set(required["needs"]) == others
    (step,) = required["steps"]
    # each job by its name: the order GitHub lists the results of several in is not documented
    given = {"NEEDED": "${{ needs.changes.outputs.studio }}"}
    given |= {job.upper(): f"${{{{ needs.{job}.result }}}}" for job in others}
    assert step["env"] == given
    results = {job.upper(): ended.get(job, "success") for job in others}
    assert (run_step(step, tmp_path, NEEDED=needed, **results) == 0) is passes


def test_the_deployment_runs_the_exact_image_built_and_only_once_provisioned() -> None:
    deploy = workflow("deploy-dashboard.yml")
    assert deploy["env"] == {"IMAGE": IMAGE, "NAMESPACE": NAMESPACE}
    on = deploy[True]  # YAML reads the key "on" as true
    assert set(on) == {"push", "workflow_dispatch"} and on["push"]["branches"] == ["main"]
    assert "studio/**" in on["push"]["paths"] and "openshift/**" in on["push"]["paths"]
    image, job = deploy["jobs"]["image"], deploy["jobs"]["deploy"]
    assert image["permissions"] == {"contents": "read", "packages": "write"}
    assert "permissions" not in job and deploy["permissions"] == {"contents": "read"}
    assert job["needs"] == "image"
    assert job["if"] == "vars.DASHBOARD_DEPLOY == 'true' && github.ref == 'refs/heads/main'"
    assert job["environment"]["name"] == "production"
    steps = "\n".join(step.get("run", "") for step in job["steps"])
    assert "RepoDigests" in "\n".join(step.get("run", "") for step in image["steps"])
    assert 'oc set image --local -f openshift/deployment.yaml "dashboard=${NEW_IMAGE}"' in steps
    assert f"deployment/{NAME}" in steps and "--timeout=" in steps


def test_no_workflow_skips_a_tls_check_or_puts_a_secret_in_a_command() -> None:
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = path.read_text()
        assert "insecure-skip-tls-verify" not in text, path.name
        assert not re.search(r"curl[^\n]*\s-k\b|--insecure", text), path.name
        for line in text.splitlines():
            if "secrets." in line and "run:" in line:
                raise AssertionError(f"{path.name}: a secret inline in a command: {line}")
