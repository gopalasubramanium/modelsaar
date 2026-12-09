# Audit export: format and hash-chain specification

**Status.** Specified in WO 5.1. The export side, `modelsaar audit export` and `GET /admin/audit/export`, is
implemented in WO 5.2 (`src/modelsaar/audit_export.py`) and tested with fixture data in `tests/test_audit_export.py`.
`modelsaar audit verify` is implemented in WO 5.3 (`src/modelsaar/audit_verify.py`, section 6.4) and tested with
fixture exports in `tests/test_audit_verify.py`. Format identifier: `modelsaar.audit.v1`; projection identifier:
`projection.v1`.

## Using it (Phase 5 summary)

```bash
modelsaar audit export --from 2026-12-01 --to 2026-12-08 --format json --out decisions.jsonl
modelsaar audit verify decisions.jsonl          # exit 0: intact; exit 1: the first failure is named
```

* **Export.** `modelsaar audit export` reads the retained decision records in `[--from, --to)` (UTC, inclusive
  start, exclusive end) and writes a JSON Lines (`--format json`) or CSV (`--format csv`) data file plus
  `PATH.manifest.json`. Each record is reduced to the 32 fields of the `projection.v1` allow-list (section 3) and
  sealed into one SHA-256 chain that both formats share. An empty range gives `count: 0`. `--via gateway` reads
  the same export from `GET /admin/audit/export`, which requires the admin key; an inference key gets 403.
  <!-- claim: AE01 -->
* **Verify.** `modelsaar audit verify PATH` checks the manifest, the record format, the range, `seq` and every
  link of the chain, and names the first failure: a modified field, a deleted, inserted or reordered record, a
  truncated tail, a manifest mismatch or a bad `seq` are each detected, in JSON and in CSV. The chain is not a
  signature: an export whose data and manifest were both rewritten consistently still verifies, so keep the
  manifest's hashes apart from the data (section 5). <!-- claim: AE02 -->
* **No content.** Canary strings in prompts, system and instruction text, reasoning, tool arguments, tool results,
  image text parts and completions reach no decision record, log, admin response or export in either format, with
  `security.log_prompts` off and on. The export test also plants canaries in tool definitions and names, a
  session id, the `user` field and the `model` field, and finds none in the data file or the manifest
  (section 7). <!-- claim: AE03 -->
* **Evidence.** These statements rest on fixture stores and fixture gateways only (`tests/test_audit_export.py`,
  `tests/test_audit_verify.py`, `tests/test_no_content_leak.py`). An export and verification of a real gateway's
  decision history on a real machine is NOT RUN. <!-- claim: AE04 -->

## 1. Scope and source

* **Source of truth.** The export reads only the `decisions` table of the gateway's SQLite state store
  (`store.py`): one row per request, `(request_id TEXT PRIMARY KEY, created_at REAL, record TEXT)`, where
  `record` is the JSON of `routing.decision.Decision.as_dict()`. It never reads another table, a log, a backend
  or a client, and it never reconstructs or invents a record or a field that the row does not hold.
* **Retention.** Rows are kept for `observability.retention_days` (default 7). `Store.save_decision` deletes rows
  older than `now - retention_days * 86400` **each time a decision is written**, so pruning happens only on
  writes: rows older than the nominal window can still be present if nothing has been written since. With
  `observability.decision_log: false` no new decision rows are recorded, but rows already retained stay in the
  database and are exported until they are pruned; since nothing is written while the log is off, nothing prunes
  them either. The manifest's `warnings` say so. Without a state database nothing is retained and every export is
  empty.
* **Snapshot semantics.** `save_decision` uses `INSERT OR REPLACE` and stamps the row with `time.time()` at each
  write, so a record written more than once for one request keeps only its last version, and the row's
  `created_at` is the time of that last write. An export is a snapshot of the store at export time; the chain
  proves that an export file was not altered after it was produced, not that the store was never changed before.
* **Dry runs** leave no record (`Router._record` returns before saving), so they never appear in an export.

## 2. Range selection

* `--from` and `--to` are UTC instants (ISO 8601; a bare date means `00:00:00Z` that day; a time with an offset is
  converted to UTC; a time without an offset is read as UTC).
* A row is in range when `from <= row.created_at < to`: **inclusive start, exclusive end**, compared on the
  store row's `created_at` (the last write time, indexed as `decisions_created`), not on the record's own
  `created_at` (the decision's start).
* Rows are ordered by `(row.created_at ascending, request_id ascending)`; the tie-break makes the order total.
* `to` must be later than `from`; otherwise the export is refused with a usage error and no file is written.
* An empty range is valid: it produces a manifest with `count: 0` and data files with no records (section 6).
* **Completeness.** The export reads every row in the range, however many. It opens the state database
  read-only (SQLite URI `mode=ro`: a missing database is never created and nothing is written through that
  connection; SQLite may create the WAL sidecar files) in one read transaction, so every page and
  `oldest_retained_at` see one snapshot and a gateway writing meanwhile is neither blocked nor half-seen. It pages
  through the range with a keyset cursor on `(created_at, request_id)`, 500 rows a page; there is no row limit.
  `modelsaar audit export` streams each projected record to the data file, so its memory is bounded by a page;
  `GET /admin/audit/export` returns the whole projected export in one response body.

## 3. The allow-list projection (`projection.v1`)

The export never writes a stored record as it is. Each record is reduced to exactly the fields below, in this
order; any other key in the stored record, including keys added by later versions, is dropped. A field whose
source is missing, empty or of the wrong type is `null`: the projection never emits an empty string, so `null`
and `""` cannot be confused.

Types: `string`, `int` (JSON integer), `bool`, `json` (a JSON array or object). No field is a float (section 4).

| # | field | type | source in the stored record | why it is included |
|---|---|---|---|---|
| 1 | `request_id` | string | `request_id` (gateway-generated `req_` + 16 hex) | Identifies the decision; joins the export to `/admin/decisions/{id}` and `modelsaar explain`. Never client-chosen. |
| 2 | `created_at` | string | `created_at` (decision start, epoch seconds) as UTC ISO 8601 with microseconds and `Z` | When the request was routed. |
| 3 | `recorded_at` | string | the store row's `created_at` (last write), same format | The instant the range is selected on; makes range membership checkable from the export itself. |
| 4 | `endpoint` | string | `endpoint` (`chat`, `embeddings`, `decisions`, `vote`, `ensemble`, …; a fixed gateway set) | Which API surface the decision belongs to. |
| 5 | `caller_hash` | string or null | `caller_hash` (section 3.1): recorded for keyed requests since WO 5.2; `null` for loopback-trusted requests and every earlier record | Which authenticated caller made the request, as a pseudonym. |
| 6 | `caller_hash_status` | string | see section 3.1: `recorded`, `not_recorded` or `loopback_trusted` | Says why `caller_hash` is null, so a missing identity is never read as an anonymous one. |
| 7 | `requested_model` | string | `requested_model`, verbatim only when it is a recognised name (section 3.2); otherwise `"unrecognised:sha256:<64 hex>"` | What the caller asked for, without exporting client-chosen free text. |
| 8 | `alias` | string or null | `alias` (resolved alias name from the configuration) | Which routing policy applied. |
| 9 | `explicit` | bool | `explicit` | Whether a deployment was named directly rather than chosen by an alias. |
| 10 | `primary_task` | string or null | `requirements.primary_task` (a label from a fixed task set) | The task the ranking used. |
| 11 | `chosen` | string or null | `chosen` (a configured deployment id) | The deployment that answered, or null when none did. |
| 12 | `outcome` | string | `outcome` (a fixed gateway code: `ok`, `no_eligible`, `admission_rejected`, `burst_cap_exhausted`, …) | How the request ended. |
| 13 | `stream` | bool | `stream` | Whether the answer was streamed (affects latency fields). |
| 14 | `failover_allowed` | bool | `failover_allowed` | Invariant 3: tool follow-ups, continuations and pinned sessions record `false`. |
| 15 | `failover_note` | string or null | `failover_note`, sanitised (section 3.3) | Why failover was or was not allowed. |
| 16 | `pin_reason` | string or null | `pin_reason` (`tool_round_trip`, `continuation`, `session`) | What tied the request to one deployment. |
| 17 | `failover_attempts` | json | `failover[]`, each reduced to `{"deployment", "retryable"}` | Which deployments were tried before the answer; the upstream error text is excluded. |
| 18 | `blockers` | json | `exclusions` (deployment id → list of reasons), each reason sanitised (section 3.3) | Invariant 2: why each deployment could not serve the request. |
| 19 | `remedies` | json | `remedies` (list), each sanitised (section 3.3) | Invariant 2: what would make a deployment eligible. |
| 20 | `locality_mode` | string or null | `locality_mode` | The policy in force when the decision was made. |
| 21 | `escalated_to_cloud` | bool or null | `escalated_to_cloud`; `null` when absent (every mode but `local_first_burst`, and older records) | Phase 4 provenance: whether the request went to a cloud deployment. |
| 22 | `escalation_reason` | string or null | `escalation_reason` (a fixed code) | Why it did or did not escalate. |
| 23 | `redaction_mode` | string or null | `redaction.mode` | Which redaction applied to a cloud-bound body. |
| 24 | `redaction_counts` | json or null | `redaction.counts` (entity type → int) | What redaction did, as counts only; never matched text. |
| 25 | `spend_micros` | int or null | the chosen cloud deployment's `cloud[chosen].reservation`, by its `state` (section 3.4), times 1 000 000, rounded to the nearest integer | Cloud spend counted against the caps, in integer micro-units of the operator's price-table currency (no conversion). |
| 26 | `spend_state` | string or null | the same reservation's `state` (`reserved`, `reconciled`, `stood`, `released`), or `null` when there is no reservation | Says what `spend_micros` is: a reconciled cost, a reservation that stands as spent, or nothing (released). |
| 27 | `cap_exhausted` | string or null | `cap_exhausted.name` | Which hard cap refused the request, if one did. |
| 28 | `routing_ms` | int or null | `overhead_ms`, rounded | Gateway routing overhead. |
| 29 | `admission_wait_ms` | int or null | `timing.admission_wait_ms` | Time queued for admission. |
| 30 | `service_ms` | int or null | `timing.service_ms` | Time the answering deployment took. |
| 31 | `first_byte_ms` | int or null | `timing.ttft_ms` | Time to the first streamed byte. |
| 32 | `config_hash` | string or null | `config_hash` | Which configuration made the decision. |

Rounding: a millisecond value is rounded to the nearest integer with ties to even (Python's `round`); a missing
value stays `null` and is never 0. Latency fields come only from the record; nothing is measured at export time.

### 3.1 `caller_hash`

* **Definition.** A nullable SHA-256 pseudonym of the authenticated caller:
  `caller_hash = sha256("modelsaar.audit.caller.v1" || 0x00 || caller_digest)` as 64 lower-case hex, where
  `caller_digest` is the full SHA-256 hex digest of the caller's key that `security.Auth.caller(full=True)`
  computes. It is sourced only from that authenticated identity hash: never from a raw key, the 12-hex caller id
  that scopes affinity and keys the feedback binding, an alias, a session id or any other client-chosen value.
  The domain separation means the exported value is neither the caller id nor usable as the HMAC key of
  `feedback_binding`.
* **Capture (WO 5.2).** The value is computed once per request where the key is checked
  (`server._require_caller`, and the cluster-job owner check) by `security.bind_audit_caller`, and taken by every
  `Decision` created while that request runs; the record stores it as `caller_hash` and nothing else. The raw
  key, its full digest and the 12-hex caller id never enter a record. The binding lives in a request-scoped
  context variable that `security.AuditCallerScope` (ASGI middleware) clears when each request starts and resets in
  `finally` when it ends, so overlapping requests from different keys cannot exchange it. A request accepted
  without a key under `security.trust_loopback`, and any unauthenticated path, binds nothing.
* **Status.** The export reports `caller_hash_status: "recorded"` when the record holds a 64-hex `caller_hash`;
  otherwise `caller_hash: null` with `loopback_trusted` (the record says `caller: "loopback-trusted"`) or
  `not_recorded` (a keyed request recorded before WO 5.2, or any record without the field). Records of keyed
  requests written before WO 5.2 carry no caller field by design (WO 1.9, `security.recorded_caller`): no hash is
  derived, guessed or back-filled for them.
* **Privacy implications of capturing it.** `caller_hash` is a stable pseudonymous identifier: it links every
  request made with the same key, inside one export and across exports, for as long as the records are retained
  (`observability.retention_days`) and for as long as any export file is kept, which retention does not govern. It
  changes when the key is rotated. It is not anonymous: anyone who holds a key can compute its `caller_hash` and
  find that caller's requests in an export. Gateway keys are generated as 32 random bytes
  (`secrets.token_urlsafe(32)`), so the hash cannot be reversed by guessing; a short operator-chosen key could be
  guessed by hashing candidates. No per-installation secret is mixed into the derivation (section 9).
  `docs/privacy.md` states the field, its linkability and its retention.

### 3.2 `requested_model`

The `model` field is client-chosen and can hold any text. It is exported verbatim only when it equals the
record's `alias`, the record's `chosen`, a key of the record's `exclusions`, a `deployment` in its
`candidates`, or `auto`: names that come from the configuration or the gateway. Any other value is exported as
`unrecognised:sha256:` followed by the SHA-256 hex of its UTF-8 bytes, so a misdirected or deliberately crafted
model name never reaches the export as text while identical values remain comparable.

### 3.3 Sanitising gateway text fields

`failover_note`, every string in `blockers` and every string in `remedies` are gateway-generated sentences, but
some quote request-derived values (for example `model '<requested_model>' is neither an alias nor a known
deployment`). Each is, in order:

1. stripped of every occurrence of the raw `requested_model` when that value is not recognised (section 3.2),
   both as written and as quoted by Python's `repr` (the form gateway sentences use), replaced by
   `[requested_model]`;
2. passed through `admin_console.scrub_text` (URL credentials and query values removed);
3. passed through `security.redact` (key-like strings removed);
4. cut to 300 characters.

WO 5.2 must prove the result with canary strings (section 8), not assume it.

### 3.4 `spend_micros` by reservation state

The reservation is the chosen cloud deployment's `cloud[chosen].reservation` in an escalated record
(`routing/router.py`: `_burst_escalate` reserves, `burst_settle` reconciles or lets it stand, `burst_release`
releases). `spend_micros` follows its `state`:

| `state` | what it means in the ledger | `spend_micros` |
|---|---|---|
| `reconciled` | the answer reported usage; its actual cost replaced the reservation | `reconciled_cost` |
| `stood` | usage was missing; the maximum-cost reservation stands as spent | `cost` (the reserved maximum) |
| `reserved` | not normally stored: `Router._record` settles a still-reserved reservation as `stood` before it saves the record; if a stored record holds it anyway | `cost` (the reserved maximum, still counted against the caps) |
| `released` | nothing was sent (admission refused, connection failed, deadline, a refusal before dispatch); the reservation was freed | `null` |
| no reservation (not escalated, not burst mode, a dry run, an older record) | nothing was reserved | `null` |

If a stored state lacks its matching amount (`reconciled` without `reconciled_cost`; `stood` or `reserved` without
`cost`), or the state is not one of the four above, `spend_micros` is `null`: the export never falls back to a
different amount and never estimates one. `spend_state` is still exported as stored (`null` when there is no
reservation), so a missing amount stays visible.

## 4. Canonical JSON

`canonical(x)` is the UTF-8 encoding of `x` serialised with:

* object keys sorted by code point, at every level;
* no insignificant whitespace: separators `,` and `:` with no spaces, no trailing newline;
* strings as JSON strings with non-ASCII characters written as themselves (UTF-8), not `\u` escapes; control
  characters, `"` and `\` escaped as JSON requires;
* integers in plain decimal; `true`, `false`, `null`;
* no floats, NaN or infinities (the projection has none; an implementation must refuse to serialise one rather
  than pick a representation).

In Python: `json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")`.

## 5. The hash chain

* **Genesis.** The export parameters, as a canonical JSON object:
  `{"format":"modelsaar.audit.v1","from":<from>,"projection":"projection.v1","to":<to>}` with `from` and `to` as
  UTC ISO 8601 strings with microseconds and `Z`. Then
  `hash_0 = sha256("modelsaar.audit.genesis.v1" || 0x00 || canonical(params))`.
  The genesis depends only on the format, the projection and the range: not on the output format, the export time
  or the tool version, so the JSON and CSV exports of one range share one chain and a re-export of an unchanged
  store reproduces it.
* **Links.** For record `i` (1-based, in the order of section 2):
  `hash_i = sha256(hash_{i-1} || canonical(record_i))`, where `hash_{i-1}` is the 32 raw digest bytes (not hex)
  and `record_i` is the projected record (section 3). Hashes are written as 64 lower-case hex characters.
* **What it detects.** A modified field, a deleted, inserted or reordered record, and a truncated tail (against the
  manifest's `count` and `last_hash`) all change a hash that `modelsaar audit verify` (section 6.4) recomputes. It is
  not a signature: anyone can recompute a consistent chain for altered records, so the manifest's hashes must be
  kept or published separately from the data if they are to prove anything. Signatures and keys are out of scope
  (WO 5.3 non-goal).

## 6. Files

One export writes a data file and a manifest next to it (`--out PATH` names the data file; the manifest is
`PATH.manifest.json`). Each file is written to a temporary name and renamed into place; an existing file is
replaced only with `--force`. `--via store` (the default) reads the state database directly; `--via gateway`
calls `GET /admin/audit/export?from=…&to=…&format=json|csv` with the admin key, which answers
`{"manifest": {…}, "data": "<the data file>"}` (an inference key gets 403; a missing or bad range 400). The CLI
checks the data against the manifest's `data_file.sha256` and sets `data_file.name` to the file it writes.

### 6.0 `seq` (both formats)

`seq` is an integer, exactly `1, 2, …, count` in chain order: the first record has `seq` 1, each next record adds
1, and the last has `seq` equal to the manifest's `count`. It is envelope metadata, outside the projection and
outside the hashed bytes (`canonical(record_i)` does not contain it), so the chain alone cannot catch a bad `seq`.
`modelsaar audit verify` (section 6.4) therefore checks it explicitly and rejects, naming the first bad position:
a `seq` that is not an integer, does not start at 1, has a gap, repeats, is out of order, or ends at a value other
than `count`, even when every record hash still matches.

### 6.1 JSON (`--format json`): JSON Lines

One line per record, in chain order, each line the canonical JSON of
`{"hash": <hash_i>, "record": <record_i>, "seq": <i>}` followed by `\n` (LF). An empty export is an empty file.

### 6.2 CSV (`--format csv`)

* RFC 4180: comma separator, `"` quoting only where needed, CRLF line ends, UTF-8 without a byte-order mark.
* A header row, then one row per record in chain order.
* Column order: `seq` (section 6.0), `hash`, then the 32 projection fields in the order of section 3 (`request_id` …
  `config_hash`).
* Cells: `null` is an empty cell (the projection never emits `""`, so this is unambiguous); `bool` is `true` or
  `false`; `int` is plain decimal; `json` fields are the canonical JSON of the value. A verifier rebuilds each
  record from the cells using the column types of section 3 and recomputes the same chain as the JSON export.
* Spreadsheet formula injection: values are written verbatim (the chain requires it). Exported strings are
  configuration names, fixed codes, hashes and sanitised gateway sentences, but a configured alias or deployment
  name starting with `=`, `+`, `-` or `@` would be shown as a formula by some spreadsheet programs; open the CSV as
  text or import it with that column typed as text.

### 6.3 Manifest

A canonical JSON object (one line, LF-terminated) with exactly these keys:

| key | value |
|---|---|
| `format` | `modelsaar.audit.v1` |
| `projection` | `projection.v1` |
| `tool` | `{"name":"modelsaar","version":<package version>}` |
| `generated_at` | export time, UTC ISO 8601 with microseconds |
| `source` | `store` (read directly) or `admin_endpoint` (through `GET /admin/audit/export`) |
| `range` | `{"from":…,"to":…,"basis":"recorded_at","start":"inclusive","end":"exclusive","timezone":"UTC"}` |
| `count` | number of records |
| `genesis_hash` | `hash_0` |
| `first_hash` | `hash_1`, or `null` when `count` is 0 |
| `last_hash` | `hash_count`, or `null` when `count` is 0 |
| `retention_days` | `observability.retention_days` at export time |
| `retained_window_start` | `generated_at - retention_days` days: the start of the nominal retained window |
| `oldest_retained_at` | the earliest `recorded_at` in the store at export time, or `null` if it is empty |
| `range_starts_before_retained_window` | `true` when `from` is earlier than `retained_window_start` |
| `warnings` | a list of plain sentences; empty when there is nothing to warn about |
| `data_file` | `{"name":<file name>,"format":"json"|"csv","sha256":<hex of the file's bytes>}` |

When `range_starts_before_retained_window` is true, the export also warns on standard error, and `warnings`
says that records before `retained_window_start` may have been deleted by retention and that the export holds
only what the store still retains. `generated_at`, `source` and `data_file` are not part of the chain, so two
exports of an unchanged range agree on every hash.

### 6.4 Verification (`modelsaar audit verify PATH`)

`PATH` is the data file; the manifest is `PATH.manifest.json`. The exit status is 0 when the export is intact and 1
otherwise; a failure is printed on standard error as `FAILED: <kind> at record <index>: <detail>` (`--json` prints
`{"ok","count","kind","index","detail","last_hash","format"}` instead). `index` is the 1-based position of the first
bad record in chain order, or absent for a file- or manifest-level failure. There are no signatures or keys
(section 5): an intact result means the data file, its chain and its manifest agree, not who produced them.

Checks, in this order; the first failure is reported:

1. **The manifest** exists (`manifest_missing`), is canonical JSON on one LF-terminated line with exactly the keys
   and value types of section 6.3, and states `format`, `projection` and the `range` constants
   (`manifest_invalid`). Its `genesis_hash` is recomputed from the range; that hash and the agreement of
   `count`/`first_hash`/`last_hash` nullness and `range_starts_before_retained_window` (with a warning when it
   is true) are checked (`manifest_mismatch`).
2. **The data file** exists (`data_missing`) and has the name `data_file.name` gives (`manifest_mismatch`).
3. **Each record, in order:**
   * it parses: a JSON line is the canonical JSON of exactly `{hash, record, seq}` ending in LF; a CSV file has the
     exact header and 34 cells a row (`format_error`);
   * the record has exactly the 32 fields of section 3 with their types, never `""`; a CSV record is rebuilt from
     its cells by the column types, with JSON cells in canonical form (`record_invalid`);
   * its `recorded_at` lies in `[from, to)` (`out_of_range`);
   * its `seq` is its position. Otherwise, in this order of precedence: not an integer (`seq_invalid_type`), not
     1 at the first record (`seq_wrong_start`), a value already seen (`seq_duplicate`), a value that belongs
     elsewhere because its position's value is earlier or later in the file (`seq_out_of_order`), the last record's
     value is not its position (`seq_end_mismatch`), and otherwise a missing value (`seq_gap`). The seq column
     alone is read ahead for this precedence;
   * its `hash` is 64 lower-case hex (`format_error`) and equals `sha256(previous || canonical(record))`
     (`hash_mismatch`: this record, or one before it, was changed, removed, added or moved);
   * a record beyond the manifest's `count` is `extra_records`.
4. **The end:** fewer records than `count` is `truncated` (at the first missing position); `first_hash` and
   `last_hash` must equal the recomputed chain, and `data_file.sha256` the file's bytes (`manifest_mismatch`).

## 7. Excluded field classes

The projection is an allow-list, so everything not in section 3 is excluded. These classes are excluded by name,
whatever `security.log_prompts` is set to:

* **Prompt content:** messages, system prompts, instructions, any user, assistant or tool message text; the
  decisions endpoint's `state` and `questions`.
* **Completion content:** answer text, choices, decision answers.
* **Tool content:** tool definitions and schemas, tool arguments, tool results, tool call ids
  (`requirements.outstanding_tool_call_ids`) and called tool names (`response.tool_names`, which come from the
  client's tool definitions).
* **Reasoning content:** `reasoning_content` and any thinking or reasoning text or budget detail beyond the
  fields of section 3.
* **Media:** images, audio, video and any data URL.
* **Client-chosen identifiers and free text:** session ids and affinity keys, an unrecognised `requested_model`
  (hashed instead, section 3.2), the OpenAI `user` field, client metadata, and any header value.
* **Credentials and caller-derived secrets:** API and admin keys, the caller id, provider credentials or their
  references, and `feedback_binding` (a per-request HMAC keyed by the caller id).
* **Upstream and diagnostic free text:** `outcome_detail`, `failover[].error`, `classifier.note`,
  `translation_notes`, `requirements_note`, `compat` notes, cascade and research traces, and `reasons` (narrative
  sentences that can quote the requested model; the structured fields carry the same facts).
* **Routing internals not needed for audit:** `candidates` scores and estimates, `requirements.signals`,
  `deployment_facts`, `exclusion_remedies`, `load`, `budget`, `scheduling`, `evictions`, `affinity`, `evidence`,
  `served_fingerprint`, `local_classification` and the per-candidate `cloud` entries beyond the spend fields. They
  remain available, metadata only, through `/admin/decisions/{id}` and the console for whoever holds the admin key.
* **Fields this projection does not know:** any key added to records after `projection.v1`. A new field enters
  the export only through a new projection version and an update to this document.

## 8. Requirements on WO 5.2 and WO 5.3 tests

These are the checks that turn this specification into evidence. The WO 5.2 checks run in
`tests/test_audit_export.py` and the WO 5.3 checks in `tests/test_audit_verify.py`, on fixture data only:

* Range boundaries in UTC: a row at exactly `from` is included, one at exactly `to` is excluded.
* An empty range produces `count: 0`, `first_hash: null`, `last_hash: null` and the genesis hash.
* The JSON and CSV exports of one range carry the same hashes, and both match the manifest.
* The admin key is required on `GET /admin/audit/export` (an inference key is refused).
* Every manifest key above is present with the documented value.
* Canary strings sent in the prompt, a system message, tool definitions, tool names, tool arguments, tool results,
  a reasoning field, an image's text part, a session id header and body field, the `user` field and the `model`
  field are absent from every byte of the data file and the manifest.
* An extra unknown key holding a canary, injected into a stored record, does not reach the export, and the
  exported key set equals the 32 fields of section 3 exactly.
* Historical records export `caller_hash: null` with `not_recorded` or `loopback_trusted`; no test expects a
  derived hash for a record that did not capture one.
* `spend_micros` by state (section 3.4), with fixture cloud requests: a `reconciled` reservation exports
  `reconciled_cost`; a `stood` reservation (usage missing) exports the reserved `cost`; a `released` reservation
  (nothing sent, for example admission refused or a required-redaction refusal) exports `spend_micros: null` with
  `spend_state: "released"`, never the estimated cost; a non-escalated record exports `null` for both; a stored
  state without its matching amount exports `spend_micros: null`.
* WO 5.3: a modified field, a deleted row, an inserted row, reordered rows, a truncated tail and a manifest
  mismatch are each detected, for JSON and for CSV, and an intact export verifies.
* WO 5.3, sequence tampering: with every record and hash left intact, a `seq` gap, a duplicated `seq`, swapped
  `seq` values, a `seq` not starting at 1, a non-integer `seq` and a last `seq` different from `count` are each
  rejected, for JSON and for CSV, naming the first bad position.

## 9. Decisions (recorded in WO 5.2)

The orchestrator resolved the questions this specification left open:

* **`caller_hash` is captured** for keyed requests from WO 5.2 on (section 3.1), derived from the full
  `Auth.caller(full=True)` digest with the domain separation of section 3.1.
* **No per-installation secret.** The derivation has none. The consequences are accepted and stated: the value is
  a stable pseudonym that links all requests made with one key, across exports, until the key is rotated, and a
  weak operator-chosen key could be found by hashing guesses. Generated keys (32 random bytes) cannot.
* **Historical records stay null.** Records written before WO 5.2 export `not_recorded` or `loopback_trusted`;
  nothing is back-filled.
* **The 300-character cap on sanitised sentences stays** (section 3.3).
