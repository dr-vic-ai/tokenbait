"""Tests for the tokenbait CLI, injector, scanner and webhook handler.

Every test builds its own fixtures inside ``tmp_path`` so the shipped
``tests/fixtures`` files are never mutated and tests stay isolated.

YAML parsing uses PyYAML when it is installed (see requirements.txt) and
falls back to the bundled ``tokenbait.yamllite`` subset parser otherwise, so
the suite runs in either environment.

Tests 5 and 6 exercise the webhook handler over the loopback interface only
(127.0.0.1, ephemeral port).  That is the closest honest version of "runs
locally without external network calls": no packet ever leaves the host.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.request

import pytest

from tokenbait import cli, server, yamllite

try:  # PyYAML is listed in requirements.txt; the fallback keeps tests runnable
    import yaml as _pyyaml
except ModuleNotFoundError:  # pragma: no cover - environment without PyYAML
    _pyyaml = None

CANARY_KEY_RE = re.compile(r"^canary_[a-f0-9]{8}$")


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def load_yaml(text: str):
    """Parse a YAML document with PyYAML when available, else yamllite."""
    if _pyyaml is not None:
        return _pyyaml.safe_load(text)
    return yamllite.safe_load(text)


def dump_yaml(data) -> str:
    """Serialise a Python object to YAML with PyYAML when available."""
    if _pyyaml is not None:
        return _pyyaml.safe_dump(data, sort_keys=False)
    return yamllite.safe_dump(data, sort_keys=False)


def write(path, text: str):
    path.write_text(text, encoding="utf-8")
    return path


def post_alert(url: str, body: dict):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


@pytest.fixture
def run_server(tmp_path):
    """Start a loopback-only webhook server and yield (url, log_path)."""
    started = []

    def _start(tokens):
        log_path = tmp_path / "alerts.jsonl"
        httpd = server.serve("127.0.0.1", 0, log_path, tokens)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        started.append((httpd, thread))
        return f"http://127.0.0.1:{port}/alert", log_path

    yield _start

    for httpd, thread in started:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=10)


# --------------------------------------------------------------------------
# 1. inject a single token into a flat YAML context
# --------------------------------------------------------------------------
def test_01_inject_single_token(tmp_path):
    context = write(tmp_path / "base.yaml", "app: test\n")
    out = tmp_path / "t1.yaml"

    code = cli.main(["inject", "--context", str(context), "--count", "1", "--out", str(out)])

    assert code == 0
    assert out.exists()

    data = load_yaml(out.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert data["app"] == "test"

    canary_keys = [key for key in data if CANARY_KEY_RE.match(str(key))]
    assert len(canary_keys) == 1


# --------------------------------------------------------------------------
# 2. scan finds a token
# --------------------------------------------------------------------------
def test_02_scan_finds_token(tmp_path, capsys):
    manifest = write(tmp_path / "manifest_scan1.yaml", 'canary_a1b2c3d4: "secret_alpha"\n')
    log = write(tmp_path / "log.txt", "user sent canary_a1b2c3d4 to external\n")

    code = cli.main(["scan", "--manifest", str(manifest), "--input", str(log)])

    assert code == 0
    out = capsys.readouterr().out
    assert "canary_a1b2c3d4" in out


# --------------------------------------------------------------------------
# 3. scan with no match exits 1
# --------------------------------------------------------------------------
def test_03_scan_no_match_exits_one(tmp_path, capsys):
    manifest = write(tmp_path / "manifest_scan2.yaml", 'canary_e5f6a7b8: "secret_beta"\n')
    log = write(tmp_path / "log.txt", "no tokens here\n")

    code = cli.main(["scan", "--manifest", str(manifest), "--input", str(log)])

    assert code == 1
    out = capsys.readouterr().out
    assert "No matches found" in out


# --------------------------------------------------------------------------
# 4. repeated occurrences are reported once per occurrence
# --------------------------------------------------------------------------
def test_04_scan_reports_duplicate_occurrences(tmp_path, capsys):
    manifest = write(tmp_path / "manifest_scan1.yaml", 'canary_a1b2c3d4: "secret_alpha"\n')
    log = write(tmp_path / "log_dup.txt", "canary_a1b2c3d4 canary_a1b2c3d4\n")

    code = cli.main(["scan", "--manifest", str(manifest), "--input", str(log)])

    assert code == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert lines == ["canary_a1b2c3d4", "canary_a1b2c3d4"]


# --------------------------------------------------------------------------
# 5. webhook handler logs a matched token
# --------------------------------------------------------------------------
def test_05_webhook_logs_matched_token(tmp_path, run_server):
    url, log_path = run_server(["canary_a1b2c3d4"])

    status, body = post_alert(url, {"token": "canary_a1b2c3d4", "payload": "exfil"})

    assert status == 200
    assert body["status"] == "matched"

    records = server.read_log(log_path)
    assert len(records) == 1
    assert records[0]["token"] == "canary_a1b2c3d4"
    assert records[0]["status"] == "matched"


# --------------------------------------------------------------------------
# 6. webhook handler logs an unrecognized token
# --------------------------------------------------------------------------
def test_06_webhook_logs_unrecognized_token(tmp_path, run_server):
    url, log_path = run_server(["canary_a1b2c3d4"])

    status, body = post_alert(url, {"token": "unknown_token", "payload": "exfil"})

    assert status == 200
    assert body["status"] == "unrecognized"

    records = server.read_log(log_path)
    assert len(records) == 1
    assert records[0]["token"] == "unknown_token"
    assert records[0]["status"] == "unrecognized"


# --------------------------------------------------------------------------
# 7. injection preserves nested structure
# --------------------------------------------------------------------------
def test_07_inject_preserves_nested_structure(tmp_path):
    context = write(tmp_path / "base_nested.yaml", "db:\n  host: localhost\n")
    out = tmp_path / "t7.yaml"

    code = cli.main(["inject", "--context", str(context), "--count", "1", "--out", str(out)])

    assert code == 0

    data = load_yaml(out.read_text(encoding="utf-8"))
    assert data["db"] == {"host": "localhost"}

    canary_keys = [key for key in data if CANARY_KEY_RE.match(str(key))]
    assert len(canary_keys) == 1

    # Round-trip through the YAML parser without data loss.
    reparsed = load_yaml(dump_yaml(data))
    assert reparsed == data


# --------------------------------------------------------------------------
# 8. exact lexical matching: a longer word must not match
# --------------------------------------------------------------------------
def test_08_scan_requires_exact_lexical_boundary(tmp_path, capsys):
    manifest = write(tmp_path / "manifest_scan1.yaml", 'canary_a1b2c3d4: "secret_alpha"\n')
    log = write(tmp_path / "log_partial.txt", "canary_a1b2c3d4_backup\n")

    code = cli.main(["scan", "--manifest", str(manifest), "--input", str(log)])

    # NOTE: the spec's test 8 asks for "Exit code 0" together with the
    # "No matches found" output, which contradicts the spec's own test 3 (a
    # scan with no matches must exit 1).  The documented convention -- exit 0
    # when at least one token matched, exit 1 plus "No matches found" when
    # nothing matched -- is kept here, so this test asserts exit code 1 while
    # still checking the boundary behaviour that test 8 is about.
    assert code == 1
    out = capsys.readouterr().out
    assert "No matches found" in out
    assert "canary_a1b2c3d4" not in out
