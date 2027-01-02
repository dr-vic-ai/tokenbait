# tokenbait

`tokenbait` plants fake credentials ("canary tokens") into the JSON/YAML context files you hand to an LLM agent, then tells you when those tokens reappear. Tokens are plain strings of the form `canary_` plus eight lowercase hex characters (`canary_a1b2c3d4`); they are decoys with no cryptographic proof of origin. A CLI generates and injects them, a scanner greps logs for them with boundary-aware exact matching, and a loopback-only HTTP handler records POSTed payloads that carry a known token. Everything except the webhook listener runs offline, and the runtime has no third-party dependencies — YAML is read and written by the bundled `tokenbait.yamllite` subset parser.

## How it works

```mermaid
flowchart TD
    A["context file<br/>base.yaml / base.json"] --> B["injector.inject_tokens"]
    G["generator.generate_tokens<br/>canary_ + 8 hex chars"] --> B
    B --> D["output file<br/>original keys + root-level canary keys"]
    D --> E["agent context window"]
    E --> F["debug.log / agent output"]
    E --> H["POST /alert"]
    M["manifest file"] --> I["scanner.load_manifest_tokens"]
    M --> J["listen: known token set"]
    I --> K["scanner.scan_file<br/>boundary-aware regex per token"]
    F --> K
    K --> L["stdout: one line per occurrence<br/>exit 0, or exit 1 + 'No matches found'"]
    J --> N["server.AlertHandler"]
    H --> N
    N --> O["alerts.jsonl<br/>matched / unrecognized / malformed"]
```

| Module | What it does |
| --- | --- |
| `src/tokenbait/cli.py` | `argparse` front end with `inject`, `listen`, `scan` subcommands and a `--version` flag. Maps results to exit codes: `0` success (or a scan match), `1` scan with no matches, `2` for `OSError`/`ValueError` or a negative `--count`. |
| `src/tokenbait/generator.py` | Builds tokens as `canary_` + 8 lowercase hex chars. Without a seed the body comes from `secrets.token_hex(4)`; with a seed from `random.Random(seed)`. `generate_tokens` de-duplicates, `is_canary_token` checks the `^canary_[a-f0-9]{8}$` shape. |
| `src/tokenbait/injector.py` | Loads a context file (JSON by `.json` suffix, otherwise the bundled YAML reader), requires a mapping at the root, adds `canary_…: "planted by tokenbait"` keys, and writes JSON or YAML to `--out`, creating parent directories. Existing keys are never overwritten. |
| `src/tokenbait/scanner.py` | Reads a manifest into a token list, compiles one boundary-aware regex per token (`(?<![0-9A-Za-z_])token(?![0-9A-Za-z_])`), and returns matches in document order, one entry per occurrence. |
| `src/tokenbait/server.py` | `ThreadingHTTPServer` with a handler for `POST /alert` (plus `GET /health`, 404 elsewhere). Classifies each body as `matched`, `unrecognized` or `malformed`, appends a JSON record to the log file, and replies with the status. `read_log` parses the JSONL back into dicts. |
| `src/tokenbait/yamllite.py` | Dependency-free YAML subset: block mappings/sequences, plain and quoted scalars, `null`/bool/int/float, inline flow collections, comments. Raises `YamlLiteError` for unsupported constructs. |
| `tests/test_cli.py` | Eight tests covering injection, nested round-trip, scan hit/miss/duplicate/boundary cases, and the webhook handler over loopback. |

## Usage

```bash
# 1. Plant tokens into a context file
tokenbait inject --context base.yaml --count 2 --out injected.yaml

# 2. Run the local webhook handler
tokenbait listen --port 8080 --log alerts.jsonl --manifest injected.yaml

# 3. Scan a log for leaked tokens
tokenbait scan --manifest injected.yaml --input debug.log
```

| Command | Option | Default | Meaning |
| --- | --- | --- | --- |
| *(global)* | `--version` | — | Print `tokenbait <version>` and exit. |
| `inject` | `--context PATH` | required | Source context file (`.json` → JSON, anything else → YAML). |
| `inject` | `--count N` | `1` | Number of tokens to plant; negative values exit `2`. |
| `inject` | `--out PATH` | required | Destination file; parent directories are created. |
| `inject` | `--seed SEED` | none | Seed for reproducible tokens; omit for OS CSPRNG randomness. |
| `inject` | `--format yaml\|json` | from `--out` suffix | Force the output format. |
| `listen` | `--port INT` | required | TCP port to bind. |
| `listen` | `--log PATH` | required | JSONL file appended to, one record per request. |
| `listen` | `--manifest PATH` | none | Load known tokens from a manifest file. |
| `listen` | `--token TOKEN` | none | Explicit known token; repeatable. |
| `listen` | `--host ADDR` | `127.0.0.1` | Bind address. |
| `scan` | `--manifest PATH` | required | File declaring the tokens to look for. |
| `scan` | `--input PATH` | required | Text or log file to scan. |

Manifests may be a mapping (keys are the tokens), a list of strings, a list of objects with a `token` key, or a bare string. Duplicate and empty entries are dropped, declaration order preserved.

## Example

```
$ printf 'app: test\n' > base.yaml
$ tokenbait inject --context base.yaml --count 2 --out injected.yaml --seed 42
Planted 2 token(s) into injected.yaml
canary_9c1f0a72
canary_3d81be40

$ cat injected.yaml
app: test
canary_9c1f0a72: planted by tokenbait
canary_3d81be40: planted by tokenbait

$ tokenbait listen --port 8080 --log alerts.jsonl --manifest injected.yaml
tokenbait listening on http://127.0.0.1:8080/alert
logging alerts to alerts.jsonl (2 known token(s))

$ curl -s -X POST http://127.0.0.1:8080/alert \
    -H 'Content-Type: application/json' \
    -d '{"token":"canary_9c1f0a72","payload":"exfil"}'
{"status": "matched", "looks_like_canary": true}

$ tail -n 1 alerts.jsonl
{"timestamp": "2024-05-17T09:12:44Z", "path": "/alert", "remote": "127.0.0.1", "payload": "exfil", "token": "canary_9c1f0a72", "status": "matched"}

$ printf 'user sent canary_9c1f0a72 to external\n' > debug.log
$ tokenbait scan --manifest injected.yaml --input debug.log; echo "exit=$?"
canary_9c1f0a72
exit=0

$ tokenbait scan --manifest injected.yaml --input clean.log; echo "exit=$?"
No matches found
exit=1
```

## Limitations

- Matching is exact and lexical only. A token must not be adjacent to `[0-9A-Za-z_]`, so `canary_a1b2c3d4` does not match inside `canary_a1b2c3d4_backup`, but it does match when surrounded by punctuation or whitespace. Base64-, URL- or hex-encoded variants are not decoded, and there is no semantic analysis of prompts or intent.
- The spec's test 8 asks for exit code `0` together with `No matches found`, which contradicts its own test 3. The implementation (and the test) uses exit `1` for a scan with no matches.
- Injection requires a mapping at the document root; tokens are always added as root-level keys, never nested. A generated token that already exists as a key is skipped and not counted as planted.
- YAML comments are dropped on the round trip, and `tokenbait.yamllite` covers only a subset: block scalars (`|`, `>`), anchors, aliases, tags, multi-document files and multi-line plain scalars raise `YamlLiteError`; tabs used for indentation are rejected. Install PyYAML and adapt `tokenbait.injector` for the full language.
- `tokenbait/__init__.py` says PyYAML is used when installed, but `injector.load_context` only ever calls `yamllite`. PyYAML is used by the test suite, not by the CLI.
- `yamllite.safe_dump` accepts `allow_unicode` and `default_flow_style` but ignores them: output is always block style with unicode preserved.
- Tokens carry no cryptographic attestation. With `--seed` they come from `random.Random` and are reproducible — and therefore predictable — by anyone who knows the seed.
- The webhook server has no authentication, no sender verification and no TLS. It binds to `127.0.0.1` by default; passing `--host` makes the endpoint reachable from other machines.
- Request bodies larger than 1 MB are truncated, a missing or non-numeric `Content-Length` is treated as an empty body, and bodies that are not a JSON object (or that omit a string `token`) are logged as `malformed` and answered with HTTP 400. Unknown tokens get HTTP 200 with `unrecognized`. Nothing is retried or de-duplicated.
- `server.read_log` raises on a corrupt JSONL line rather than skipping it, and `server.serve` only constructs the server — the caller must run `serve_forever`.
- Manifests with any other shape raise `ValueError` and exit `2`. Scan input is read as UTF-8 with `errors="replace"`, so binary files yield replacement characters rather than an error.
- No proxying or traffic interception, no LLM-framework integration, and no database: alerts are plain appended JSONL lines.

## Installation

Needs Python 3.11 or newer. These steps were run in a fresh container before publishing.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install pytest .
```

## Reproducing the results

```bash
python -m pytest -q tests
```

Result before publishing: `8 passed in 1.05s`

## Verification

| Check | Result |
|---|---|
| Tests written from the spec | pass |
| Clean-room re-test, no network | pass |
| Fresh install following this README | pass |
| Secret scan | clean |
| Independent acceptance check | none available |

No independent acceptance check exists for this project. The tests were written by the same model that wrote the code, so passing them is weak evidence.

### Automated code review (another local model; a hint, not a proof)

(Qwen3.6-35B-A3B-oQ8e-mtp; treat as a hint)
VERDICT: PASS
- `test_cli.py` correctly handles Spec Test 8's contradiction (exit 0 vs "No matches found") by asserting exit code 1 and adding a clarifying comment.
- `yamllite.py` implements the claimed dependency-free YAML subset parser without external imports, matching the README and `pyproject.toml` claims.
- All 8 spec tests are implemented in `test_cli.py` with proper `tmp_path` isolation and accurate assertions.
- README claims (optional PyYAML, `--seed`/`--format` flags, exact lexical matching, local-only webhook) are fully supported by `cli.py`, `generator.py`, and `server.py`.
- No external network access; `server.py` binds to `127.0.0.1` by default, and tests use loopback only.
- File writes are strictly confined to user-specified paths or `tmp_path` in tests; no dangerous or privileged calls detected.
- Code structure is self-contained; no evidence of copied or unattributed third-party code.
- `generator.py` uses `secrets` for non-deterministic tokens by default, but `--seed` provides deterministic output as required by the spec.

## Provenance

The code, tests and README prose were generated by AI models running locally
(Qwen4-35B-A3B-oQ4e-mtp, with fixes by gpt-oss-120b-MXFP4-Q4; review by Qwen3.6-35B-A3B-oQ8e-mtp). See BUILD_REPORT.md and SPEC.md.

## Author

Developed and owned by [Waqas Rasheed](https://www.linkedin.com/in/waqasrasheed/). The code was generated with AI models running locally; see Provenance.

## License

MIT, see LICENSE.
