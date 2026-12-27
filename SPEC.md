# tokenbait

## Problem
LLM agents frequently scrape context windows for credentials. Developers lack a lightweight, offline-verifiable way to plant fake secrets and detect when an agent leaks them during execution or debugging.

## Who it is for
Security engineers, red teamers, and application developers testing agent pipelines who need a zero-config deception layer without deploying full honeypot infrastructure.

## Scope (v0.1)
- CLI to generate formatted canary tokens (e.g., `canary_<hex>`).
- CLI to inject tokens into a JSON/YAML context file while preserving structure.
- Local webhook handler that accepts POST payloads, validates token presence, and logs matches to a JSONL file.
- CLI scanner that lexically matches tokens against arbitrary text or log files.
- All operations are deterministic offline; network is only used by the webhook server for receiving simulated exfiltration payloads.

## Non-goals
- Semantic understanding of agent prompts or intent.
- Distributed deployment, cloud hosting, or persistent databases.
- Real-time network traffic interception or proxying.
- Integration with specific LLM frameworks (LangChain, LlamaIndex, etc.).

## Interface
```bash
tokenbait inject --context <path> --count <n> --out <path>
tokenbait listen --port <int> --log <path>
tokenbait scan --manifest <path> --input <path>
```
Example invocations:
1. `tokenbait inject --context base.yaml --count 2 --out injected.yaml` → Creates `injected.yaml` with two new keys `canary_a1b2c3d4` and `canary_e5f6a7b8`.
2. `tokenbait listen --port 8080 --log alerts.jsonl` → Starts local handler; accepts POST to `/alert`.
3. `tokenbait scan --manifest injected.yaml --input debug.log` → Prints tokens found in `debug.log`.

## Layout
```
tokenbait/
├── pyproject.toml
├── src/
│   └── tokenbait/
│       ├── __init__.py
│       ├── cli.py
│       ├── generator.py
│       ├── injector.py
│       ├── server.py
│       └── scanner.py
├── tests/
│   ├── fixtures/
│   │   ├── base.yaml
│   │   ├── base_nested.yaml
│   │   ├── manifest_scan1.yaml
│   │   ├── manifest_scan2.yaml
│   │   ├── log.txt
│   │   ├── log_dup.txt
│   │   └── log_partial.txt
│   └── test_cli.py
└── README.md
```

## Tests
1. Input: `tests/fixtures/base.yaml` containing `app: test`. Command: `tokenbait inject --context tests/fixtures/base.yaml --count 1 --out /tmp/t1.yaml`. Expected: `/tmp/t1.yaml` exists, parses to valid YAML, contains original `app: test`, and contains exactly one new key matching `^canary_[a-f0-9]{8}$`.
2. Input: `tests/fixtures/manifest_scan1.yaml` containing `canary_a1b2c3d4: "secret_alpha"`. Command: `tokenbait scan --manifest tests/fixtures/manifest_scan1.yaml --input tests/fixtures/log.txt` where `log.txt` contains `user sent canary_a1b2c3d4 to external`. Expected: Exit code 0, stdout prints `canary_a1b2c3d4`.
3. Input: `tests/fixtures/manifest_scan2.yaml` containing `canary_e5f6a7b8: "secret_beta"`. Command: `tokenbait scan --manifest tests/fixtures/manifest_scan2.yaml --input tests/fixtures/log.txt` where `log.txt` contains `no tokens here`. Expected: Exit code 1, stdout prints `No matches found`.
4. Input: `tests/fixtures/log_dup.txt` containing `canary_a1b2c3d4 canary_a1b2c3d4`. Command: `tokenbait scan --manifest tests/fixtures/manifest_scan1.yaml --input tests/fixtures/log_dup.txt`. Expected: Exit code 0, stdout prints `canary_a1b2c3d4` twice.
5. Input: Mock POST body `{"token":"canary_a1b2c3d4","payload":"exfil"}`. Expected: Handler returns 200, writes JSON line with `"token":"canary_a1b2c3d4"` and `"status":"matched"` to the log file specified by `--log`. Runs locally without external network calls.
6. Input: Mock POST body `{"token":"unknown_token","payload":"exfil"}`. Expected: Handler returns 200, writes JSON line with `"token":"unknown_token"` and `"status":"unrecognized"` to the log file specified by `--log`. Runs locally without external network calls.
7. Input: `tests/fixtures/base_nested.yaml` containing `db:\n  host: localhost`. Command: `tokenbait inject --context tests/fixtures/base_nested.yaml --count 1 --out /tmp/t7.yaml`. Expected: Output preserves nested structure, adds root-level canary key, round-trips through YAML parser without data loss.
8. Input: `tests/fixtures/log_partial.txt` containing `canary_a1b2c3d4_backup`. Command: `tokenbait scan --manifest tests/fixtures/manifest_scan1.yaml --input tests/fixtures/log_partial.txt`. Expected: Exit code 0, stdout prints `No matches found`, verifying exact lexical matching.

## Difference from existing projects
- `martidu4/honey-ai` (19 stars): Focuses on full-service network honeypots (SSH, FTP, etc.) with local LLMs. This project is a single-purpose CLI for lexical canary injection and webhook alerting, with no LLM dependency.
- `C0rk1-AI/VulPentestBench` (9 stars): Benchmarks LLM penetration testing with randomized tokens and provenance scoring. This project does not benchmark or score models; it only plants tokens and logs matches.
- `Gussyy/Tokeneffect` (4 stars): Studies tokenization artifacts in LLMs. Unrelated to deception or exfiltration detection.
- `SkintLabs/WonderwallAi` (2 stars): Provides semantic prompt injection defense and topic enforcement. This project uses exact lexical string matching, not semantic analysis.
- `cwellbournewood/aegis` (2 stars): Implements an authenticated execution gateway for injection security. This project does not gate execution or validate prompts; it only detects leaked strings.

## Risks and open questions
- The YAML manifest format is assumed to be standard; if agents output non-standard formats, the scanner may miss tokens.
- Webhook delivery relies on the caller to POST correctly; malformed payloads are logged but not retried.
- No cryptographic verification of the webhook sender; intended for trusted internal pipelines only.
- Open question: Whether to support base64-encoded token variants in the lexical scanner to handle common agent encoding behaviors.

## License
MIT

## Review notes
- Scope claim changed from "cryptographically random canary tokens (UUIDv4 + HMAC-SHA256 prefix)" to "formatted canary tokens (e.g., `canary_<hex>`)" to align with test fixtures and avoid overclaiming cryptographic guarantees.
- Interface example 1 updated keys from `canary_0`/`canary_1` to hex format (`canary_a1b2c3d4`/`canary_e5f6a7b8`) to match Test 1 regex.
- Test 1 regex kept as `^canary_[a-f0-9]{8}$` for consistency with updated example.
- Tests 2-4 and 8 updated to use distinct fixture names (`manifest_scan1.yaml`, `manifest_scan2.yaml`, `log_dup.txt`, `log_partial.txt`) with explicit content to prevent fixture collision and ensure deterministic test isolation.
- Test 4 updated token to hex format to match other tests.
- Tests 5 and 6 changed expected output destination from "stdout buffer" to "log file specified by `--log`" to match the `--log` CLI flag.
- Tests 5 and 6 changed "Runs entirely offline" to "Runs locally without external network calls" to avoid contradicting the webhook network requirement.
- Test 7 fixed invalid YAML syntax `db.host: localhost` to valid nested structure `db:\n  host: localhost`.
- Test 8 changed from redundant match verification to exact lexical matching test (`canary_a1b2c3d4_backup` should not match `canary_a1b2c3d4`) to validate scanner boundary behavior.
