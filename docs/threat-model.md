# Threat model

This page says what mentionscope protects, where the trust boundaries are, what can go wrong at each one, and which test proves the answer. It covers version 0.5.1. Update it when a command gains a new network call, a new file it writes or a new MCP tool, and at least with every minor release.

mentionscope runs on your own machine. ESSPRY runs no server for it and receives nothing. See [PRIVACY.md](../PRIVACY.md) for what leaves your machine and [SECURITY.md](../SECURITY.md) for how to report a problem.

## 1. Scope and data classification

| Data | Classification | Where it rests | Where it flows | Retention |
|---|---|---|---|---|
| API keys (`OPENROUTER_API_KEY` and the other provider variables) | Restricted | Your environment, or the Windows user registry (`HKCU\Environment`) | Read into memory by `visibility`. Sent only to the provider's own `https://` host, in a header. | Process lifetime. Never written by mentionscope. |
| Your brand, questions, answers, results files, reports | Confidential, local only | The folder you choose (`--out`, `--json`, `fix` output) | To the providers you name in `--models`, under their terms. Back to you in the CLI output or an MCP result. | Until you delete the files. |
| Fetched pages, robots.txt, llms.txt, sitemaps | Untrusted input | Memory only | Parsed as text. Short quotes appear in reports and MCP results. | Process lifetime. |
| Model answers | Untrusted input | Results file (Confidential once saved) | Parsed for names. Short quotes appear in reports and MCP results. | Until you delete the file. |
| OpenRouter's public price list | Public, untrusted input | Memory only | Used to price a run. | Process lifetime. |

**System classification: Restricted**, because one Restricted item (the keys) passes through the process.

## 2. Trust boundaries

```
 +--------------------------- user machine ---------------------------+
 |                                                                    |
 |  AI agent  --stdio, JSON-RPC-->  MCP server process  (B2)          |
 |  (Claude Code, Codex, ...)       mentionscope mcp                  |
 |      ^                              |        |                     |
 |      | tool results                 |        +--> local files (B6) |
 |      | (B2, text from the web       |             the working      |
 |      |  is marked as data)          |             folder only      |
 |  user --- shell ---> CLI (same code, no MCP layer)                 |
 |                                     |                              |
 +-------------------------------------|------------------------------+
                                       |
        +------------------------------+----------------------+
        |                |                     |              |
   (B3) target       (B4) AI providers    (B5) openrouter.ai   (B7) local
   websites          OpenRouter, OpenAI,  public price list     model server
   GET only,         Anthropic, Google,   GET, no key           MENTIONSCOPE_
   public hosts      Perplexity, xAI,     https                 LOCAL_URL
   (MCP default)     DeepSeek, Groq,
                     Mistral. https,
                     key in a header

 GitHub Action runner (B8): runs scan and pages against your site in CI,
 with no key. Separate from everything above.
```

| # | Boundary | What crosses it | Authentication at the crossing |
|---|---|---|---|
| B1 | User to the CLI | Command line arguments, environment variables | The operating system. The CLI is unrestricted by design. |
| B2 | AI agent to the MCP server, and back | Tool calls in, tool results out, over stdin and stdout | None beyond the agent starting the process. The agent's tool-approval prompt is the user's control. |
| B3 | mentionscope to target websites | GET requests out, HTML, robots.txt, llms.txt, sitemaps in | None. Public pages only. The MCP server refuses private and local addresses. |
| B4 | mentionscope to AI providers | Questions out, answers in | The user's key, in a header, over `https://` only. |
| B5 | mentionscope to openrouter.ai | A GET for the public model list | None. No key is sent. |
| B6 | MCP server to the file system | Results files, `fix` output, questions and facts files | The operating system, plus a check that every path stays inside the working folder. |
| B7 | mentionscope to a local model server | Questions out, answers in | None. `MENTIONSCOPE_LOCAL_URL` is set by whoever starts the process. |
| B8 | GitHub Action runner | The repository checkout, the report | The workflow's own token with `contents: read`. No provider key. |

## 3. STRIDE per boundary crossing

Status values: FIXED means a mitigation exists and a test proves it. ACCEPTED means the risk is in section 7.

### B4 and B5: AI providers and the price list (Restricted data)

| ID | STRIDE | Threat | Likelihood | Severity | Mitigation | Test | Status |
|---|---|---|---|---|---|---|---|
| F-01 | Spoofing | A look-alike host receives the key because a redirect or a changed URL points there. | Low | Critical | Provider URLs are fixed in the code and all use `https://`. Calls never follow a redirect: the call fails and names only the status and the host. Over plain `http://` only `Content-Type`, `User-Agent` and `Accept` may be sent. | `test_every_direct_provider_url_is_https`, `test_a_chat_call_through_a_redirecting_provider_fails_without_leaking` | FIXED |
| F-02 | Tampering | A redirect carries the key to a third host, because urllib copies request headers to the redirect target. | Low | Critical | The key goes in headers added with `add_unredirected_header`, and redirects are refused outright. | `test_bearer_key_is_not_sent_to_the_redirect_target`, `test_x_api_key_is_not_sent_to_the_redirect_target`, `test_every_status_that_redirects_is_refused`, `test_secret_headers_are_not_in_the_copied_header_set`, `test_over_http_only_three_headers_may_be_sent` | FIXED |
| F-03 | Info disclosure | The key crosses the network in clear text. | Low | Critical | A call that carries a key to a non-`https://` URL is refused before any connection is made. | `test_key_over_http_is_refused_before_any_connection`, `test_refusal_happens_before_the_network_is_touched` | FIXED |
| F-04 | Info disclosure | The key shows up in an error message, a log line, a results file or an MCP result. | Low | High | Keys are never put in URLs or error text. As a second layer, `redact()` replaces the exact value (any letter case, quotes and spaces stripped) of every key this run loaded, and every key-shaped token at a word edge, in error and log text that is printed, written or returned. Questions, answers, names and URLs only get the exact-value rule, so a stored question is never rewritten and resume keeps working. A catch-all in the command line prints one redacted line instead of a traceback. | `test_known_shapes`, `test_a_key_the_run_loads_is_found_by_exact_value_for_every_variable`, `test_shapes_need_a_word_edge_so_ordinary_slugs_survive`, `test_a_rerun_after_redaction_makes_no_paid_calls`, `test_a_value_found_through_the_registry_path_is_redacted`, `test_cli_stderr_and_results_file_never_hold_the_key`, `test_json_file_never_holds_the_key`, `test_mcp_job_status_and_results_never_hold_the_key`, `test_mcp_error_results_and_logs_never_hold_the_key` | FIXED |
| F-05 | Info disclosure | Questions and answers are kept by the provider. | High | Medium | None in the code. The provider's terms apply. | None | ACCEPTED (R3) |
| F-06 | Repudiation | A user cannot tell what a run spent. | Low | Low | Every record in the results file carries its cost, model and time. The budget cap is reserved per call. | `tests/test_031.py` budget tests | FIXED |
| F-07 | DoS | A provider hangs or a run spends more than planned. | Medium | Medium | Timeouts on every call, a budget cap that stops before the next call could pass it, and a stop on the first 402. | `test_402_stops_the_run_and_keeps_paid_answers` | FIXED |
| F-08 | Elevation of privilege | The price list (untrusted JSON) makes mentionscope run something. | Low | Low | It is parsed as JSON data and used only for numbers. Nothing in it is executed. | `tests/test_providers.py` price tests | FIXED |

### B3: target websites (Untrusted input)

| ID | STRIDE | Threat | Likelihood | Severity | Mitigation | Test | Status |
|---|---|---|---|---|---|---|---|
| F-09 | Spoofing | An agent is steered to scan an internal address (the cloud metadata service, a router). | Medium | High | The MCP server refuses loopback, private, link-local, shared, multicast and reserved addresses, for the first request and at every redirect. IPv6 forms that carry an IPv4 address (mapped, compatible, NAT64, 6to4) are checked by the address inside. | `test_scan_and_pages_refuse_local_and_private_targets_without_a_request`, `test_a_redirect_to_a_private_address_becomes_a_clear_error`, `test_ipv6_forms_that_carry_a_private_ipv4_are_refused` | FIXED |
| F-10 | Spoofing | DNS rebinding: a name resolves to a public address when checked and a private one when connected. | Low | Medium | None in the code. | None | ACCEPTED (R1) |
| F-11 | Tampering | A page carries text that tries to give the agent instructions (prompt injection). | High | High | MCP results strip ANSI sequences, control characters and invisible characters (bidi, zero-width, private-use and tag characters, variation selectors, fillers), collapse whitespace, keep hidden characters in page addresses percent-encoded, cap each field (about 200 characters, URLs 300), and end with a fixed notice that this text is data. `estimate` with `models=free` quotes OpenRouter's list and gets the same treatment. The tool descriptions and the skill say the same. | `test_scan_result_is_clean_capped_and_carries_the_notice`, `test_pages_result_is_clean_capped_and_carries_the_notice`, `test_visibility_report_and_compare_are_clean_and_carry_the_notice`, `test_estimate_with_free_models_cleans_the_catalog_ids_and_carries_the_notice`, `test_every_invisible_category_is_stripped`, `test_a_hidden_text_in_a_page_link_never_reaches_the_output`, `test_every_tool_and_cli_format_strips_hidden_characters`, `test_descriptions_tell_the_agent` | FIXED, residual risk in R4 |
| F-12 | Tampering | A page carries terminal escape sequences that rewrite what the user sees in the CLI. | Medium | Medium | CLI table, md and json output strip escapes and control characters from page text. | `test_every_tool_and_cli_format_strips_hidden_characters` | FIXED |
| F-13 | Info disclosure | A page makes mentionscope send local data to it. | Low | High | mentionscope never runs scripts from a page and sends no data in a request except the User-Agent. `scan` and `pages` send plain GET requests only. | `test_every_command_and_every_mcp_tool_contacts_only_the_test_server` | FIXED |
| F-14 | DoS | A huge page, a sitemap bomb or a slow server ties up the process. | Medium | Low | A 5 MB read cap per document, at most 50 pages, 5 child sitemaps, timeouts. | `tests/test_031.py` and `tests/test_pages.py` size tests | FIXED |
| F-15 | Elevation of privilege | A fetched page is executed. | Low | Critical | Pages are parsed as text with `html.parser` and regular expressions. No script runs. | The parser tests in `tests/test_pages.py` | FIXED |

### B2 and B6: the MCP server

| ID | STRIDE | Threat | Likelihood | Severity | Mitigation | Test | Status |
|---|---|---|---|---|---|---|---|
| F-16 | Spoofing | Another program talks to the server. | Low | Medium | The server opens no network port. It speaks only to the process that started it, over stdin and stdout. | `tests/test_mcp.py` subprocess test | FIXED |
| F-17 | Tampering | An agent writes or reads outside the working folder, through `..`, an absolute path or a symlink. | Medium | High | Every path is resolved and must stay inside the working folder (or `MENTIONSCOPE_MCP_ROOT`). Results files must end in `.jsonl`. `fix` refuses to overwrite unless told. | `test_fix_out_dir_traversal_and_absolute_paths_are_refused`, `test_symlink_out_of_the_folder_is_refused`, `test_a_symlinked_output_file_is_refused_even_with_overwrite`, `test_out_must_be_a_jsonl_inside_the_folder` | FIXED |
| F-18 | Repudiation | A spend with no record. | Low | Low | The results file records every call. | `tests/test_mcp.py` job tests | FIXED |
| F-19 | Info disclosure | A tool result or a log line leaks a key. | Low | High | No tool takes a key. All results and logs pass through `redact()`. | `test_mcp_error_results_and_logs_never_hold_the_key` | FIXED |
| F-20 | DoS | An agent starts many paid or long jobs. | Medium | Medium | `visibility_start` needs `confirm_spend=true` and a `budget_usd`, and a run stops at the budget. | `test_start_refuses_without_confirm` | FIXED |
| F-21 | Elevation of privilege | An agent spends money without the user's yes. | Medium | High | The tool description tells the agent to show the estimate first. The server cannot check that the user agreed. The agent's tool-approval prompt is the yes. | `test_start_refuses_without_confirm` | ACCEPTED (R5) |

### B7: the local model server

| ID | STRIDE | Threat | Likelihood | Severity | Mitigation | Test | Status |
|---|---|---|---|---|---|---|---|
| F-22 | Info disclosure | `MENTIONSCOPE_LOCAL_URL` points at a remote host, and questions go there. | Low | Medium | A one-line notice on stderr names the host when the address is not loopback. A local model carries no key. | `test_a_remote_host_is_named_on_stderr_once`, `test_loopback_addresses_say_nothing`, `test_the_notice_does_not_print_credentials` | ACCEPTED (R6), notice in place |
| F-23 | Info disclosure | A key is sent to the local server, or a proxy sees the questions. | Low | High | The `local` provider has no key. Local calls bypass `HTTP_PROXY` and `HTTPS_PROXY`, so a proxy never sees them. The connection error names only scheme, host and port. | `test_local_models_carry_no_key_and_may_use_http`, `test_a_proxy_never_sees_a_local_model_call`, `test_the_unreachable_message_shows_only_scheme_host_and_port` | FIXED |

### Whole package: telemetry

| ID | STRIDE | Threat | Likelihood | Severity | Mitigation | Test | Status |
|---|---|---|---|---|---|---|---|
| F-24 | Info disclosure | A future change adds telemetry, an update check or crash reporting. | Medium | High | A test reads every `.py` file in the package and fails on a host that is not on a list (string joins, f-strings and bytes are folded first; the project's own GitHub URL is allowed by its exact text only), and on networking imports outside the files that need them. A second test runs every command and every MCP tool against a local server while `socket.connect`, `connect_ex`, `create_connection`, `getaddrinfo` and the urllib openers are watched, and raises an exception that `except Exception` cannot swallow for any other host. A third imports every module with networking disabled. These tests do not prove that nothing can ever be added: code that connects only on a path they do not run would pass, so changes to the files that import networking need a human review. | `test_every_url_in_the_whole_package_is_on_the_allowlist`, `test_every_command_and_every_mcp_tool_contacts_only_the_test_server`, `test_the_watch_catches_what_the_old_checks_missed`, `test_only_listed_files_import_networking`, `test_no_import_connects` | FIXED |

### B8: supply chain and the GitHub Action runner

| ID | STRIDE | Threat | Likelihood | Severity | Mitigation | Test | Status |
|---|---|---|---|---|---|---|---|
| F-25 | Tampering | An install command pulls a moving branch. | Medium | High | Every install command in the docs names the release tag. | `test_every_install_command_is_pinned_to_this_release` | FIXED |
| F-26 | Tampering | A workflow action, a dev tool or the build backend is swapped for a bad version. | Medium | High | Actions are pinned by commit SHA. Dev tools and the build backend (`hatchling`) are pinned to exact versions in `requirements-dev.txt` and `pyproject.toml`, and CI installs its tools only from that file, with no pip upgrade. One CI step also runs `pip install .`, where pip fetches the pinned `hatchling` and its own dependencies. The job that builds and signs the release installs from `requirements-release.txt`, where every package is also pinned by SHA-256, and builds without fetching anything else. Dependabot proposes updates. CI's own dev tools are not pinned by hash; that job has no secrets and cannot write to the repository. | `test_workflow_actions_are_pinned_by_sha`, `test_dev_tools_are_pinned_exactly_and_ci_uses_the_file`, `test_no_workflow_installs_an_unpinned_tool`, `test_the_build_backend_is_pinned_exactly_and_matches_the_dev_pins`, `test_the_release_build_installs_only_hashed_files` | FIXED |
| F-27 | Tampering | A release file is replaced after publishing. | Low | High | Releases are built once in CI and carry build provenance. Verify a file with `gh attestation verify` (see [SECURITY.md](../SECURITY.md)). The workflow creates the release as a draft, uploads the files and then publishes it. Immutability itself is a repository setting (immutable releases), turned on on 2026-12-25. The workflow cannot enforce it, and this row only holds while that setting is on. | `test_release_workflow_uses_a_draft_release` | FIXED, precondition: the repository setting for immutable releases is on |
| F-28 | Elevation of privilege | A workflow token has more rights than it needs. | Low | High | Top-level `permissions: contents: read`. Jobs add only what they need. Checkouts do not keep credentials. OpenSSF Scorecard runs weekly. | `test_scorecard_workflow` | FIXED |

## 4. Permissions

mentionscope has no accounts or roles. The rights in play are these.

| Principal | Rights | Why this is the minimum |
|---|---|---|
| The process | The rights of the user who started it. | It must read the key variables and write results files. It asks for nothing more. |
| The MCP server | The same, limited to the working folder by its own path check. | Tools write only results files and `fix` output. |
| CI jobs | `contents: read`. The scorecard job adds `security-events: write` and `id-token: write`. The release jobs add `attestations: write`, `contents: write` and `id-token: write`. | Each is the smallest set the step needs. |

## 5. Encryption and handling per classification

| Data | At rest | In transit | In logs and errors | Owner |
|---|---|---|---|---|
| API keys | Your environment or registry. mentionscope never writes them. | TLS (`https://`) only, enforced in code. | Never. Redacted as a second layer. | You |
| Questions, answers, results | Plain files you choose. Use disk encryption if you need it. | TLS to providers. A local server may use `http://` on loopback. | Questions can appear in reports. Never keys. | You |
| Fetched pages and answers | Not stored. | TLS where the site offers it. | Capped, cleaned quotes only. | n/a |

## 6. Blast radius

| Component | Score | If fully compromised, the attacker reaches | Lateral path | Containment |
|---|---|---|---|---|
| The mentionscope process (a malicious release or dependency) | High | Your keys and results files, with your user's rights. | Anything your user can reach. | Zero runtime dependencies, tag-pinned installs, build provenance, SHA-pinned actions, exact-pinned build tools (no hashes). |
| The MCP server driven by a hostile prompt | Medium | The working folder, public websites, and spend up to the budget you approve. | Paid provider calls with your keys. | Path checks, private-address refusal, spend confirmation and budget cap, provider-side limits on keys. |
| One provider key | Medium | That provider's spend on that key. | None. | Scope each key and set a provider-side budget limit. |
| The CI workflow | Low | A read-only checkout. | None. | Read-only token, no provider key in the Action. |

No component scores Critical.

## 7. Accepted risks

| Item | Risk | Mitigation meanwhile | Owner | Target date |
|---|---|---|---|---|
| R1 | DNS rebinding can defeat the private-address check, because the name is resolved once to check and again to connect. | The check also runs at every redirect. Run the MCP server only from agents you trust. | ESSPRY maintainers | Review at 0.6.0 |
| R2 | The CLI (`scan`, `pages`) is unrestricted by design. You type the address yourself. | None needed. The MCP server is the restricted path. | ESSPRY maintainers | None |
| R3 | Providers may keep your questions and answers under their own terms. | Choose providers whose terms you accept, or use a local model. | You | None |
| R4 | Prompt injection cannot be removed by cleaning text. A capped, cleaned quote can still contain a sentence that looks like an instruction. | The fixed notice, the tool descriptions and the skill rules tell the agent to treat it as data. The agent's tool-approval prompt is the last control. | ESSPRY maintainers | Review at 0.6.0 |
| R5 | The server cannot verify that you said yes to a spend. The agent's tool-approval prompt is the spending yes. | A required `confirm_spend=true` and `budget_usd`, and a hard budget cap. | You | None |
| R6 | A user who points `MENTIONSCOPE_LOCAL_URL` at a remote host sends questions there. | A one-line stderr notice naming the host. | You | None |

## Verification checklist

- Every dataset in section 1 has a classification. The system classification is the highest one.
- Every trust boundary in section 2 names what crosses it and how.
- Every boundary has a STRIDE table, and each row has a mitigation and a test, or an accepted-risk row.
- A test checks that every test named here exists (`test_every_test_the_threat_model_names_exists`).
- Revisit this model when a command gains a network call, a file it writes or an MCP tool.
