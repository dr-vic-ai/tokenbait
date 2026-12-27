# tokenbait

`tokenbait` plants fake credentials — canary tokens shaped like `canary_a1b2c3d4` — into the JSON or YAML context files you hand to an LLM agent, then tells you when those strings reappear. It has three commands: `inject` writes tokens into a copy of a context document, `listen` runs a loopback-only webhook that records posted payloads to a JSONL file, and `scan` greps a log or debug file for the tokens declared in a manifest. Matching is exact and lexical: no decoding, no semantics, no cryptographic proof of origin. Everything except the webhook listener runs offline.

## How it works

```mermaid
flowchart TD
    subgraph inject["tokenbait inject"]
        A1[context file .yaml/.yml/.json] --> A2[injector.load_context]
        A2 --> A3{root is a mapping?}
        A3 -- no --> A4[ValueError: exit 2]
        A3 -- yes --> A5[generator.generate_tokens\nsecrets, or Random(seed) with --seed]
        A5 --> A6[add root keys\ncanary_xxxxxxxx: planted by tokenbait\nskip names already present]
        A6 --> A7[dump_context\nformat from --format or --out suffix]
        A7 --> A8[out file + token list on stdout]
    end

    subgraph listen["tokenbait listen"]
        B1[POST /alert] --> B2{body parses as a JSON object?}
        B2 -- no --> B3[log status=malformed\nrespond 400]
        B2 -- yes --> B4{token field is a string?}
        B4 -- no --> B5[log status=malformed\nrespond 200]
        B4 -- yes --> B6{token in known set?}
        B6 -- yes --> B7[log status=matched\nrespond 200]
        B6 -- no --> B8[log status=unrecognized\nrespond 200]
        B3 --> B9[append JSON line to --log]
        B5 --> B9
        B7 --> B9
        B8 --> B9
    end

    subgraph scan["tokenbait scan"]
        C1[manifest file] --> C2[scanner.load_manifest_tokens\nmapping keys / list of strings /\nlist of objects with 'token' / bare string]
        C2 --> C3[boundary-aware regex per token]
        C4[input file, read with errors=replace] --> C3
        C3 --> C5{any occurrence?}
        C5 -- yes --> C6[print one line per occurrence\nexit 0]
        C5 -- no --> C7[print 'No matches found'\nexit 1]
    end

    A8 -. tokens reused as manifest .-> C1
    A8 -. tokens passed via --token/--manifest .-> B6
```

| Module | Responsibility |
| --- | --- |
| `src/tokenbait/cli.py` | `argparse` front end with `inject`, `listen`, `scan` subcommands and a global `--version`; maps `OSError`/`ValueError` to `error: …` on stderr and exit code `2`. |
| `src/tokenbait/generator.py` | Builds `canary_` + 8 lowercase hex characters. Uses `secrets.token_hex` by default, `random.Random(seed)` when a seed is given; de-duplicates within one batch; exposes `TOKEN_PATTERN` and `is_canary_token`. |
| `src/tokenbait/injector.py` | Loads a context document (JSON by `.json` suffix, otherwise the bundled YAML reader), requires a mapping at the root, adds root-level keys valued `"planted by tokenbait"`, and writes the result back, creating parent directories. |
| `src/tokenbait/scanner.py` | Reads a manifest into a de-duplicated token list, compiles a lookaround regex that refuses to match inside longer word characters (`0-9A-Za-z_`), and returns matches ordered by position. |
| `src/tokenbait/server.py` | `ThreadingHTTPServer` handler: `POST /alert` classifies the posted token, `GET /health` reports the known-token count, anything else is `404`; appends one JSON record per request. Also provides `read_log` for parsing the JSONL file. |
| `src/tokenbait/yamllite.py` | Dependency-free YAML subset reader/writer: block mappings and sequences, quoted and plain scalars, inline flow collections, comments. Raises `YamlLiteError` for features it does not cover. |

## Usage

```bash
tokenbait inject --context <path> --count <n> --out <path>
tokenbait listen --port <int> --log <path>
tokenbait scan --manifest <path> --input <path>
```

The package installs a `tokenbait` console script; `python -m tokenbait.cli` runs the same entry point from a checkout.

| Command | Option | Default | Description |
| --- | --- | --- | --- |
| — | `--version` | — | Print `tokenbait <version>` and exit. |
| `inject` | `--context PATH` | required | Source context file; `.json` is parsed as JSON, anything else as YAML. |
| `inject` | `--count N` | `1` | Number of tokens to plant. Negative values are rejected with exit `2`. |
| `inject` | `--out PATH` | required | Destination file; parent directories are created and an existing file is overwritten. |
| `inject` | `--seed SEED` | none | Seed for `random.Random`, making the generated tokens reproducible. Without it, tokens come from `secrets`. |
| `inject` | `--format {yaml,json}` | from `--out` suffix | Force the output format instead of guessing from the extension. |
| `listen` | `--port INT` | required | TCP port to bind (`0` picks an ephemeral port). |
| `listen` | `--log PATH` | required | JSONL file appended to, one record per request. |
| `listen` | `--manifest PATH` | none | Load known tokens from a manifest file. |
| `listen` | `--token TOKEN` | none | Known token; repeat the flag for more. Combined with `--manifest`. |
| `listen` | `--host HOST` | `127.0.0.1` | Bind address. |
| `scan` | `--manifest PATH` | required | File declaring the tokens to look for. |
| `scan` | `--input PATH` | required | Text or log file to scan, read as UTF-8 with undecodable bytes replaced. |

Exit codes: `0` on success (and for a `scan` that found at least one occurrence), `1` for a `scan` with no matches, `2` for a rejected argument or an `OSError`/`ValueError` raised while reading or writing.

## Example

```
$ printf 'app: test\n' > base.yaml
$ tokenbait inject --context base.yaml --count 2 --seed 42 --out injected.yaml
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
$ tokenbait scan --manifest injected.yaml --input debug.log
canary_9c1f0a72
$ echo $?
0

$ tokenbait scan --manifest injected.yaml --input clean.log
No matches found
$ echo $?
1
```

Alert log layout, one JSON object per line:

```
alerts.jsonl
├── {"timestamp": …, "path": "/alert", "remote": "127.0.0.1", "payload": …, "token": "canary_…", "status": "matched"}
├── {"timestamp": …, "path": "/alert", "remote": "127.0.0.1", "payload": …, "token": "unknown_token", "status": "unrecognized"}
└── {"timestamp": …, "path": "/alert", "remote": "127.0.0.1", "payload": null, "token": null, "status": "malformed"}
```

## Limitations

- Matching is exact and lexical only. `canary_a1b2c3d4` does not match inside `canary_a1b2c3d4_backup`, and base64-, URL- or JSON-escaped variants are not decoded. `scan` prints bare token names — no line numbers, counts or file names — and reads the whole input into memory.
- Manifests must be a mapping (keys are the tokens, values ignored), a list of strings, a list of objects carrying a `token` key, or a bare string. Anything else raises an error; list items that are neither strings nor objects with a `token` key are silently skipped.
- Injection requires a mapping at the document root, because tokens are added as root-level keys. A token whose name already exists in the document is skipped rather than overwriting data, so fewer tokens than `--count` may be planted. `--count 0` is accepted and writes the document unchanged.
- The bundled `yamllite` reader covers a subset: block mappings and sequences, quoted and plain scalars, inline flow collections, and comments. Block scalars (`|`, `>`), anchors, aliases, tags, multi-document files, multi-line plain scalars and `\u`/`\x` escapes raise `YamlLiteError`. Comments are dropped on the round trip, and the writer only emits scalars, mappings and sequences — other Python types raise `TypeError`.
- The runtime never uses PyYAML. `injector.load_context` imports `safe_load`/`safe_dump` from `tokenbait.yamllite` unconditionally, even though the module docstrings and `requirements.txt` suggest PyYAML is picked up when installed; PyYAML is only exercised by the test suite.
- The webhook has no authentication, no sender verification and no TLS, and it appends to the log file without locking. Bodies larger than 1,000,000 bytes are truncated, which usually turns into a `malformed` record. A body that is not a JSON object is answered with `400`, while a JSON object without a string `token` field is answered with `200` and logged as `malformed`; malformed deliveries are logged but never retried.
- `server.serve()` only constructs the server — it does not start the request loop, so callers must invoke `serve_forever()` themselves. `read_log` raises on a corrupt JSONL line rather than skipping it.
- The server binds to `127.0.0.1` by default; `--host` makes the endpoint reachable from other machines. There is no rate limiting and no proxying or traffic interception.
- No semantic analysis of prompts, no framework integrations, and no persistent database: alerts are plain JSONL lines.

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

## License

MIT, see LICENSE.
