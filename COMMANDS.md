# Command reference

## Authoring and execution commands

New runs use step protocol 2. `start` creates a run and `continue` advances it;
`run` and `test` are authoring wrappers over those operations. The draft contains
a pinned program, a person descriptor, explicit gates, BINDS and sample expectations.
Run these commands from an empty working directory with the engine installed
(or with an absolute `PYTHONPATH` pointing to this checkout's `src`):

[Command block](README.md#authoring-and-execution-reference).

The linked authoring commands all exit 0. `check` captures and validates definitions without
publishing a snapshot or starting work. `test` creates a fresh temporary record
and snapshot store for each sample, checks exact route sequences, cursor and
stop reason, and removes them afterward; mismatched expectations exit 21.
`run` drives only start/continue and returns at a pause, halt or terminal.
A person pause exits 0 and includes `pending_person`; it submits no choice.
`start` performs no action. `continue` takes the complete external head JSON
object, never a response envelope or an internally refreshed head. Only update
that file from a returned head, or explicitly recover it from the verified stopped
record using the [letter driver procedure](README.md#when-a-run-is-interrupted). Person input files contain a closed
`{"source":"person","value":...}` submission, with exact JSON values including
null; initial input files contain any JSON value selected by the rail's BINDS.

Missing or stale heads, malformed JSON/submissions, invalid declarations,
existing draft directories and unsupported verbs exit 2. The parser refuses
`execute`, `transition`, `surface`, `resume` and `--outcome`. Continue can resolve
an offered stop with `--resolution retry|abandon`, `--processes-stopped` when
required, and an optional JSON `--operator-note-file`. Returned halted positions
exit 21; structured execution refusals/errors exit 2. Pinning edits installed
source only; captured run definitions remain immutable. Inspection and erasure
remain the existing maintenance API.

## Model gateway operations

The operator starts the host gateway separately and supplies its control socket
on each model operation. `gateway_socket` on `continue_run`, `run`, `test_samples`
and `drive` is the API equivalent of `--gateway-socket` on CLI `continue`, `run`
and `test`. `start` captures the rail and makes no call. The runner uses the
explicit locator; the operator manages gateway startup and shutdown.

Keep the gateway JSON configuration outside installations, snapshots and run
stores. It contains `gateway_protocol_version: 1`, absolute `runtime_dir` and
`control_socket` paths (the socket is directly inside that directory), a positive
`call_timeout_seconds` (default 300), and `models`. The directory uses mode 0700
and sockets use 0600. Each `models` key is an exact requested model identifier;
its value selects `provider_id` and private `settings`. For `local-vllm`, settings
contain a loopback `base_url` and the same exact `served_model`. For `sol`, use
the executable/version/identity and existing login settings described in
[the gateway contract](SPEC/SPEC-261006-environments-and-container-example.md#4-gateway-process-and-key-placement).
Sol's structured output service requires every object's properties to be listed as required and refuses other schemas; such a refusal stops the call at `model_call_failed` with the service's message retained.
Provider configuration and login data stay with the gateway. The driver records
safe provider identities and content references.

Set `GATEWAY_CONFIG` to that configuration's absolute path. Run this in a
separate terminal and wait for its `ready` event:

[Command block](README.md#model-gateway-reference).

Press Ctrl-C in that terminal to stop it; SIGTERM also closes the gateway and
its attempt sockets. Stop active work first when preparing an operator retry.
Each action attempt registers a fresh socket. Losing the gateway during a call
stops the runner with `gateway_unreachable` and records whether invocation may
have begun; the stop establishes no completion of provider work.

For a model rail, set `GRAPH`, `INPUT` and `SAMPLES` to its graph, JSON input
and authoring samples, `SNAPSHOTS` to its snapshot store, and `GATEWAY_SOCKET`
to the configured control socket. The first command creates a fresh `gateway-run`.
The last operates on an existing `run` and its complete retained head in
`head.json`, prepared with the start/head procedure above. These are alternative
operator operations:

[Command block](README.md#model-gateway-reference).

The driver adds `model_call_summary` beside its head: retained provider,
requested/attempted/reported identities, explicit missing metadata, reported token
components, status/stop reason, attempt, gateway provenance and call/response/
diagnostic references. A transition shows its sending action's call beside the
receiving cursor; the next work intent or nonmodel transition ends that
association. `model` remains the current action's declaration.
`fallback_models` shows captured declarations marked `inactive`; the gateway
asks only the requested model. The agent receives its selected task and response
contract. Raw task, response and transcript bytes stay in referenced content.

Missing locator or daemon stops `gateway_unreachable`; an unavailable requested
model stops `model_unavailable`; missing provider login stops
`gateway_key_missing`; reported identity mismatch stops `model_identity_mismatch`.
Provider failure, deadline or cancellation stops `model_call_failed`. Invalid or
incomplete output retains its response stop reason. Each stop retains available
call evidence. For model-call and gate halts, `run` returns a halted driver view
(exit 21); `continue` returns its structured error and retained driver view
(exit 2). No automatic
fallback or second call follows a failed call. An absent reported model stays
null, and absent token components remain absent.

After a stop, inspect its retained evidence and recover the exact head as above.
Continue follows the existing safe-repeat and operator-choice rules. An unresolved
unsafe invocation reports `invocation_unresolved`; when offered, the operator
chooses `--resolution retry` or `--resolution abandon`, with
`--processes-stopped` when required. A retry supplies the locator again and gets
a fresh intent/socket. Replaying an accepted observation evaluates its gate from
retained values with the gateway stopped.

The gateway checker verifies retained evidence offline. Run `capture` once on a
completed custom case before transporting it; the live driver already captures
its cases. `bundle` writes a bounded frame to stdout. `extract` checks its length,
digest and complete inventory, then replays the extracted cases in a temporary
copy with original modes and empty directories restored. `verify` takes an
independently authored expectation file. Use new output/log paths.

[Command block](README.md#gateway-checker-reference).

Host live checks require an explicit `live` command and a separately started
operator gateway. They use public start/continue, retain each isolated case and
collect mismatches into an ordered report. Missing prerequisites are blocked;
dependent cases are unrun with the cause. Each provider uses at most three
attempts by default (`--call-limit`); `--case-timeout` bounds each case to 310
host seconds by default. Choose that ceiling above the configured gateway
deadline plus cleanup time. The Sol deadline probe requests a 600-second wait;
a normal completion is a mismatch. Configure its gateway deadline below that
wait. The local unknown-model probe requests `MODEL.gateway-check-unknown`,
which must be absent from the registry. Ordinary task mismatches keep their
failed gates; the checker records no person acceptance to turn them into success.

[Command block](README.md#gateway-checker-reference).

Only unexpected configuration/destination, detected credential output, loss of
process control or an operator limit stops further live calls. Reports preserve
available evidence and mark omissions/redactions explicitly. Credential-output
detection omits the affected run as a unit and retains its safe receipt; its
original content identities are not claimed. Reported model/usage absence stays
explicit and supplies no identity/usage confirmation. Replay of live evidence
runs offline. The checker uses the supplied socket and leaves provider setup to
the operator.

## Local records and snapshots

`start` and `continue` use the directory log. A retained stage-1 record reports
`unsupported_step_protocol` with its recorded version when continued. Inspection
verifies its retained entries and content. Historical records are never converted.
Legacy `run.json` directories report `legacy_record_requires_original_runner`;
mixed layouts report `ambiguous_record_layout`. Both preserve the retained bytes.
Success includes `head`, `recorded` and `sequence_interval`; errors include an
`error` and structured `evidence`. Continue requires the complete external expected
head and returns the next head. A stale head stops with a report.

`run --snapshot-store /absolute/path` selects a shared store. Otherwise the store
is `$XDG_DATA_HOME/executable-trug/snapshots` when XDG_DATA_HOME is absolute, or
`.local/share/executable-trug/snapshots` under the user's home directory. Its resolved path is retained in each
run's binding. Snapshots are retained by default. Offline removal requires
stopping every runner and publisher using the store, inventorying all retained
run bindings (including runs outside the store and failed starts), and removing
only unreferenced snapshots. A store-only scan or an age rule cannot establish
that a snapshot is unused. Follow snapshot specification §3; no collector ships.

The Python execution API is `executable_trug.rail.start` and
`executable_trug.rail.continue_run`. The `actions_v2` keyword on `start` and
`snapshot.readmit_snapshot` accepts only `True`; omission has the same v2 behavior.
Any other value reports `invalid_actions_v2`. The keyword selects no execution path.
`rail.read_state`, `record.read_record` and `maintenance.inspect_record` verify
retained material without advancing it. `rail.RailError` names `RecordError` for
existing application imports. The old execute/transition/surface/resume mutation
routes and the construction command-line flag are removed.

Maintenance uses the existing Python API. These commands inspect the authoring
walkthrough's paused run and erase its content after explicit confirmations:

[Command block](README.md#local-maintenance-reference).

After an interrupted invocation, `--processes-stopped` is an explicit operator
confirmation that managed descendants have stopped; inspection alone does not
establish quiescence. Content erasure separately requires external-writer
quiescence. Inspect with `maintenance.inspect_record` and use `maintenance.erase`
with an expected head and explicit confirmations. Erasure preserves the record,
shared snapshots and independent development subruns.
