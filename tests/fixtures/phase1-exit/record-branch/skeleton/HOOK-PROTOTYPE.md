# Exit-check hook prototype

This retained prototype uses v1 rail execution and the walking skeleton.

## Operator selection and callback contract

Set `EXECUTABLE_TRUG_HOOK_CONFIG` to a JSON file with exactly these fields:

```json
{"id":"do-nothing","path":"allow_hook.py","timeout_seconds":5}
```

The path is resolved relative to the configuration file. One standalone Python
file is supported, with standard-library dependencies only. At start its bytes
are copied to `.prototype-hook.py` beside `run.json`. The run records its id,
API version, source digest and timeout, and reloads this captured file for later
calls. Each call verifies its bytes. Changed installed source or operator
defaults do not change an existing run's binding. Missing or changed captured
bytes stop the operation. With no configuration, no file or metadata is added;
continue never adopts a subsequently configured plug-in.

Each callback is a new Python subprocess, receiving one JSON document on stdin
and returning one JSON document on stdout. The call view includes API version,
hook, plug-in and run ids, current position/state/pending links, programme
binding, proposed request/result/transition and ordered prior outcomes. This
is a detached JSON view with no writable engine handle. Plug-ins run under the
operator's host identity; the adapter does not confine their processes.

The response has exactly `outcome`, `reason_code` and `detail_ref`. Outcomes are
`allow`, `refuse` and `stop`. Allow requires a null reason; refuse/stop require
a lowercase controlled identifier. `detail_ref` must be null in this prototype;
content resolution and extension contributions are outside its boundary.
Unknown fields and malformed outcomes stop with `hook_return_invalid`.
Crashes, missing responses and timeouts receive distinct recorded reasons.

For each ordinary FAQ action the sequence is:

1. `admit_rail` at re-admission, then `before_step` before durable intent.
2. `before_launch` after durable intent and before starting the capability.
3. `after_result` after ordinary result/state checks, before accepting state.
4. `admit_rail`, then `at_gate` at the v1 transition's route-check boundary.
5. `on_transition` after the authored route is checked, before cursor movement.
6. `on_terminal` after a terminal transition is durable, then metadata commit.

Start calls `admit_rail` before publishing the running state. A failed admission
records `failed_start` with no cursor and no invocation. A blocking refuse at
re-admission, before-step, gate or transition preserves the position. Stop halts
it. Before-launch refuse/stop retains unresolved intent and prevents launch.
After-result refuse/stop halts, clears resolved intent, and retains prior state,
without accepting an observation or route. Existing runner refusals also notify
`on_refusal`; halted refusals notify `on_refusal` then `on_halt` before the cause
commit. Notifications preserve the determined cause. A notification stop reports
an additional operation failure. A callback failure skips further notifications
for that cause. Finished-run reads do not replay terminal callbacks.

## Deliberate prototype differences from the full specification

The prototype records identity **and every outcome**, including allow,
in the state file. These live in the top-level `prototype_hooks` member. This
is a prototype-only deviation from SPEC §7's inventory-only do-nothing record
and its prohibition on per-call allow markers. The member does not modify event
or refusal chain payloads. It has no encompassing digest, just as existing v1
state/input fields have no encompassing digest.

This is one plug-in, one file, and the FAQ path's hooks only. There is no general
bundle/API loader, subscribed operator list, recorder, memory provider, child or
person hook, resolution API, captured content-reference view, snapshot definition
store, family lock or erasure protocol. V1 routing is retained; no Phase 1 gate
evaluator is built. Read-only `surface` calls perform the existing programme
checks and do not invoke plug-ins. The existing worker has no engine model
request gateway, so `before_model_call` is not implemented. Start checks failing
before a verified programme/binding exists retain their existing failure path.
The prototype does not implement all SPEC §§2–9.

## Live paired check

From the skeleton checkout, as the ordinary Docker-enabled user, with the local model
already available at `127.0.0.1:8000` and the skeleton's base image cached:

```sh
export PATH="$VIRTUAL_ENV/bin:$PATH"
bash skeleton/run_exit_check.sh /tmp/etrug-hook-exit-results
```

Use a new, nonexistent results directory. Each pass delegates to
`run_skeleton.sh`, retaining its no-pull/no-build-network container build, socket
forwarder, isolation checks, all four questions, per-run rechecks and cleanup.
The first pass explicitly unsets inherited hook configuration. The second
selects `allow_hook.json`. Existing `run_skeleton.sh` behavior is preserved when
its optional paired-capture environment variables are absent.

Both passes invoke the live container worker through the local model socket.
The first captures its exact prompt, stdout, stderr and exit code. The second
requires an identical prompt, retains a fresh live response, then **replays the
first stdout into the rail**. A failed fresh live call fails the run instead of
being hidden by replay. Thus engine-visible worker responses are controlled for
the equivalence check; independent fresh provider answers are not evidence of
paired equality. Full provider HTTP bodies and reasoning are not captured;
comparison is at the existing worker answer interface. `live_response_equal`
separately reports equality of the two freshly generated worker outputs. A false
value does not invalidate the controlled replay comparison.

`run_exit_check.sh` opts into `EXECUTABLE_TRUG_EXIT_TRACE=1`. The rail appends
`exit-trace.jsonl` in each question's run directory after every state publication,
before each capability invocation, and after each accepted result. Each result
retains returned evidence, stdout/stderr as decoded by the v1 capability interface,
and exit code. The paired worker additionally retains exact worker stderr bytes
as `worker.stderr` in each run directory (both successful and failed calls).
No trace is written by default, and no trace field is added to `run.json`.
The default no-plug-in byte-identity test remains required.

`comparison.json` and `comparison.log` compare terminal records, the ordered
requests/results and every publication, worker stderr bytes, evidence-directory
file bytes, authored routes, counters and oracle re-evaluations. Originals are
validated before normalization. Trace chains must be retained prefixes of the
validated final chains, and the last trace publication must equal the final record.
Only core run UUID/timestamps and the request's run UUID/evidence-directory
locator are normalized; dependent chain digests are rebuilt. Accepted result
and evidence content and diagnostic bytes are not normalized. Plug-in metadata
is removed only after validating the identity and exact final callback sequence,
and each publication's metadata prefix. The extra terminal metadata publication
is retained, checked against the preceding complete core state, and reported as
a prototype deviation along with the per-call allow markers. This deviation is
outside literal §7's inventory-only definition; no full §7 conformance is claimed.
Missing trace or worker diagnostic files fail comparison. `not_compared` explicitly
lists all §7 surfaces unavailable in this v1 FAQ check, including views, receipts,
person/child protocols, semantic work charges and broader diagnostics/environment
bindings. Fresh provider stdout equality is reported separately from controlled
replay equivalence; differing worker stderr fails equivalence.
The oracle must report `audit_passed`. The command exits nonzero on a failed run,
recheck, cleanup or comparison. Offline tests execute the actual `run_skeleton.sh`
with substitutes for Docker build, socket forwarder, container isolation probe,
and container/model dispatch; the paired command construction, question loop,
per-run exit tracking, rechecks and cleanup integration are exercised directly.

Offline tests substitute only container/model setup and use the real rail,
capture/replay wrapper, rechecker and comparator. Live container/model behavior
is unverified.
