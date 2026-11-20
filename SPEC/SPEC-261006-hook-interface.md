# SPEC — Open runner hook interface

Adopted by the developer, Arek Starr LLC, 2026-10-06

“Snapshot”, “Record”, “State”, “Actions”, “Environments” and “Views” mean,
respectively, the specifications:

- `SPEC/SPEC-261003-snapshot-identity-pinning.md`;
- `SPEC/SPEC-261003-run-record.md`;
- `SPEC/SPEC-261003-state-children-journal.md`;
- `SPEC/SPEC-261005-actions-gates-and-step-protocol.md`;
- `SPEC/SPEC-261006-environments-and-container-example.md`;
- `SPEC/SPEC-261002-driver-and-agent-views.md`.

The hook interface uses their identities, entries, state merges, captured
surfaces, gates, family coordination and resume rules. The plug-in interface follows Actions §12 and Environments §6
for the control-surface format boundary.

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| Start loads the installed programme and stores one state document; no plug-in declaration or callback dispatcher exists in the runner. | `src/executable_trug/rail.py:181–217`; `src/executable_trug` has no hook dispatcher. |
| Refusal can preserve position; halt sets halted phase before recording refusal. | `src/executable_trug/rail.py:80–111`. |
| Intent precedes invocation and accepted observation precedes transition. | `src/executable_trug/rail.py:274–439,443–507`; proposed boundaries are Record §3 and Actions §§3, 9, 11. |
| Native child admission must leave the parent entirely unchanged when refused before intent. | State §4 and Record §11, including separate failed-attempt custody. |
| The record already accepts namespaced metadata; v2 gate evidence uses its own namespace. | Record §10; Actions §12. |
| Environments already separates operator bindings from captured declarations and specifies needs/prefers behavior. | Environments §§2–3; Actions §§5, 7. |

The hook dispatcher is not yet implemented. The interface contract comprises
the finite hook set and views (§3), outcomes and refusal notification (§4),
order and failures (§5), declaration/pinning (§2), record and related
interfaces (§6), exact equivalence comparison (§7), and fault/concurrency
and migration cases (§§8–9).

## 2. Operator installation, rail requirements and run binding

The operator installs and selects implementations. A rail declares requirements;
it does not contain an implementation, import path, executable command or
callback order. The root rail may declare `hook_requirements`, an array of
closed objects with `id`, `api_version`, `bundle_sha256` (null or an exact byte
digest), and `requirement` (`needs` or `prefers`). Ids are unique within that
array. Omission means an empty array. These are new optional declarations,
covered by Snapshot §1's existing rail identities. Malformed requirements fail
admission with `hook_requirement_invalid`.

The operator configuration is an ordered list of closed plug-in bindings:
`id`, `role`, `bundle_sha256`, `configuration_ref`, `timeout_seconds`, a
role-specific interface selector, and, only for role `hook`, `hooks`. Hook and
memory-provider bindings use `api_version`; recorder bindings use
`recorder_api_version`. The role enumeration is
`hook` (ordinary control callbacks), `recorder`, and `memory_provider`. Id is
unique in the list; this version has no duplicate instances of one id. A run
selects at most one recorder and at most one memory provider; duplicate role
selection or an invalid binding stops with `hook_configuration_invalid` before
callbacks. Each selected role is pinned and its identity recorded at start.
For `hook`, `api_version` is `executable-trug.hooks.v1` and `hooks` lists distinct
names from §3. The recorder selector is `recorder_api_version`, the JSON integer
`1`, distinct from its extension member's `version: 1`; registration checks it
and Memory/API's `load_adapter(role, api_version, configuration)` receives that integer
as its version argument for role `recorder`. Recorder owns the recorder interface;
Memory/API defines the memory-provider interface version. Neither role subscribes to
the control-hook list.
An unsupported hook API stops with `hook_api_unsupported`; an unsupported
recorder interface with Recorder's `recorder_interface_unsupported`; an unsupported
memory-provider interface with Memory/API's `memory_provider_unsupported`. Version
checks precede role operations. Timeout is finite and positive for every role.
Configuration is a non-secret definition; omission uses a reference to an empty JSON
object. Private service settings stay in operator custody and are not copied
into the record. No credential value is part of this interface.

`bundle_sha256` identifies a complete immutable distribution, including its
local callback dependencies, as bytes. At start the runner captures each selected
plug-in's bundle bytes and non-secret configuration bytes as digest-addressed
definitions in the snapshot store beside the rail definitions. It also captures
the frozen ordered binding inventory (§6) there. These separately addressed
definitions do not add files or fields to the rail's closed snapshot manifest
or change `rail_id` or `snapshot_id`. The runner copies and hashes the actual
bytes, checks the bundle against `bundle_sha256` and configuration against
`configuration_ref`, and durably publishes the copies before publishing genesis
or calling the selected implementation. Omitted configuration captures the empty
JSON object. Store custody uses Snapshot §3's immutable-copy, verify-before-reuse
and durable-publication rules; a failed capture stops with §5's applicable
identity, availability or write reason. Callbacks load only those captured copies.
The genesis inventory references each bundle and configuration by digest (§6).
Genesis also records the selected definition-store locator in runner-owned
extension metadata (§6), for `start` and `failed_start` alike.
Run erasure never deletes these definitions or the inventory; their retention
follows Snapshot §3, including no automatic eviction and operator release only
under its offline-removal conditions. An unfinished erasure request still needs
its recorder definitions retained. Run inputs, captured memory, callback evidence
and submission artifacts remain run content subject to Record §7 erasure.

The bundle format and supported adapter entry point belong to
Memory/API's published **plug-in loading API** contract. Hooks uses that contract for
each role and owns selection, registration, version checking and ordering.
Loading incompatibility is reported under the selected role's
unsupported-interface reason above. External services are not bundled; no
assertion of service identity or continuous process confinement is made. Before
a control-callback sequence or role operation the runner verifies the captured
inventory against the reference selected for the proposed genesis at start,
using its selected definition-store locator, or against the committed genesis
reference thereafter, first locating the store through its recorded locator (§6),
then verifies bundle and configuration bytes against the frozen inventory's
digests in the snapshot store.
This applies to recorder supply after content deletion as well;
verification never depends on run-content copies or a live installation.
Mismatch stops with `hook_identity_mismatch`; unavailable definition bytes stop
with `hook_unavailable`. Neither permits a replacement binding or an unannotated
append; the caller receives the original operation cause and last verified head
without an assertion that the candidate was recorded.

At admission the runner compares a requirement with an operator binding by id,
hook API version and, when supplied, exact bundle digest, selecting only role
`hook`. A matching binding must supply `admit_rail`; other declared hooks may
be absent, meaning no callback at those points. An absent or nonmatching
`needs` binding refuses admission with `hook_required_unavailable`. An absent
or nonmatching `prefers` binding permits admission and records a named
`not_enforced` report, visible in the driver view under Views §3 and Actions
§8. It names requirement, affected rail and reason. It is not an assertion that
an installed plug-in applies any particular policy. A matching plug-in's
subsequent refusal, stop or failure is never converted to allow because the
rail used `prefers`.

The runner freezes the selected ordered bindings, roles, interface versions,
hook lists where applicable, timeouts, configuration references and requirement
reports in the run's genesis (§6). An empty operator list with no requirements
produces no hook extension unless a submission artifact is supplied (§6). Child
runs use that same frozen operator list,
checked against the child's own captured requirements at State §4 preflight. A
child with stricter needs can therefore refuse without changing its parent.
Child start records its own inventory; separate attempts record the attempted
inventory too. Continue uses the recorded binding; changed operator defaults
affect new roots only. Unavailable recorded implementations stop; the runner
never drops, replaces, reorders or upgrades a plug-in in a continuing run. A
new configuration is a new run. Bundle identity and configuration identity are
separate from `rail_id`, `snapshot_id` and record entry identity.

## 3. Hook points and read-only call views

The following table is the complete v1 hook-name enumeration. A callback is a
bounded request/response through the plug-in adapter, never an action. It
receives an immutable view with `api_version`, hook name, operation id,
run/attempt id, verified expected head (null before genesis), captured rail and
snapshot binding when available, captured memory references admitted by Memory/API
when available, current position when one exists, plug-in id,
and the relevant entries/references listed below. Entries have their Record §3
envelopes; proposed entries are explicitly marked uncommitted and have no
asserted sequence or digest. A proposed position is distinct from the committed
position. Arbitrary input, state, response and diagnostics remain content
references. During start and continue, the read resolver uses Record §5's required-value
reads and §7's erasure status, and stops on unusable required content. Explicit
inspection verifies retained bytes under Record §5. The resolver supplies no
writable record handle.

| Name | Boundary and time | Additional read-only input |
|---|---|---|
| `admit_rail` | Start: after ordinary snapshot/schema/requirement checks, before publishing `start`. During a run: after the successful Snapshot §5 fingerprint comparison before invocation. It never replaces the ordinary checks. | Operation being admitted; candidate start/input/state refs at start, or existing start and current head/position after the successful pre-step fingerprint comparison; captured rail/manifest refs and check report. No execution position is invented at failed start. |
| `before_step` | After ordinary permission, budget, surface and environment preflight, immediately before a new `step_intent`, including a retry and a person's input intent. | Proposed intent, request/input/pre-state refs, captured action/ENDPOINT and surface, environment report and retry linkage if present. Native preflight uses State §4's separate-attempt placement. |
| `resolution_admission` | After ordinary `continue` permissibility and expected root/required child-head checks for an offered `retry` or `abandon`, before a retry intent or abandonment halt is published. | Offered resolution and note refs, unresolved intent when present, verified root and relevant child heads/positions, and optional `submission_artifact_ref`. Unreadable children are reported as unavailable, never given invented heads; permissible root abandon still works under State §7. |
| `before_launch` | After the environment and ordinary launch checks are resolved, with the action intent durable, before its action process starts. Applies to host and container launches, including launches in reused containers. | Durable intent and attempt identity, action/request refs, resolved environment and its enforcement/identity report. |
| `before_model_call` | At each gateway model request, after ordinary model/surface checks, before forwarding to the provider. Includes direct action calls, nested agent calls and each declared fallback attempt. | Durable enclosing intent/attempt, gateway call identity, model request ref, requested and attempted model, fallback linkage if present and prior retained call evidence. |
| `after_result` | After a valid final response, ordinary step checks and candidate state merge have succeeded, before publishing `observation` and before its route gate. No call for provisional chunks or an invalid result. | Durable intent; proposed observation; final response, diagnostics, evidence, pre-state and proposed post-state refs; Actions §12 evidence refs. State is still uncommitted. |
| `at_gate` | After reading the accepted observation and assembling its durable operands/available routes, immediately before Actions §2's deterministic gate evaluation. | Start, intent and observation entries; gate declaration/id and Actions §2's source-to-reference operands, retained counters and available authored edges. No selected route yet. |
| `on_transition` | After successful deterministic gate evaluation and ordinary edge checks, immediately before publishing `transition`. | Accepted observation; proposed transition and position; Actions §12's matched case, selected edge and route evidence. The route is already computed by the gate. |
| `person_pause` | After ordinary admission and `before_step` allow, immediately before publishing the person's pending intent and exposing the pause. Pending input stays pending under Actions §6. | Proposed person intent, prompt/input-contract refs, current acceptance token/denial mapping as captured declarations, bound review refs and loop evidence. Re-reading an already opened pause makes no new pause callback. |
| `person_input` | On a well-formed, current-head submission, before recording its response/observation. It runs for acceptance and denial values; exact acceptance is still determined by Actions §6's gate. | Durable person intent, submitted value as a content ref, optional `submission_artifact_ref`, prompt/review refs and acceptance declaration. A plug-in cannot supply or rewrite the person's input. |
| `child_start` | Native single-child or batch preflight: after State §4 ordinary plan checks, before parent intent. Slot start: after ordinary slot checks, before each unstarted child's genesis. | Stage `plan` or `slot`, descriptor ref, direct declaration/binding, frozen input refs, cap/budget report and ordered slot ids; at slot stage, durable parent intent and slot index. Reuse of an existing child is re-admission, not another start. |
| `on_refusal` | Notification when the runner has determined a refusal, before committing its refusal or failed-attempt cause. Includes ordinary runner refusals and plug-in refusals. | Proposed refusal/failed_start, original reason and detail refs, rejected operation and available intent/position; original rejecting plug-in outcome if applicable. |
| `on_halt` | Notification after a halt has been determined, before the cause entry is committed. Includes a halted post-invocation refusal and family abandon. | Proposed cause entry and halted position, reason/detail refs, unresolved or resolved intent linkage and accepted observation if present. It does not run again when inspecting the halt. |
| `on_terminal` | After the transition with terminal position is durable, before its supplementary `terminal` summary; also before a failed-start summary if one is emitted. | Durable cause entry, terminal node/status or failed-start status, final state/content availability and proposed summary. Existing terminal reads make no callback or append. |

At start the selected memory provider's bounded `capture` operation runs after
ordinary snapshot/schema/requirement and role checks, before `admit_rail` and
other admission callbacks that consume captured memory. Memory/API owns capture request,
result, reference retention and memory-specific failure reasons. Capture failure
prevents admission; hooks receive no fabricated or partial capture. Child start
uses the same placement under Memory/API's child-capture semantics. Capture is a role
operation, outside the complete control-hook enumeration above.

Admission failures detected by ordinary checks do not call `admit_rail` on an
unverified rail; they use `on_refusal` with only verified material. Unknown
formats or unusable required record reads expose no actionable callback sequence
(§8); runtime reads do not perform complete record verification. An unreadable
snapshot binding is not a guessed rail. A child admission view is resolved in
memory before parent intent; runner-created diagnostic content for its refusal
belongs to the separate attempt, never the parent.

For an ordinary action the sequence is fingerprint comparison, `before_step`, intent,
`before_launch` when a process is launched, invocation, `after_result`,
observation, `at_gate`, gate evaluation,
`on_transition`, transition, and, for a terminal destination, `on_terminal`
and summary. A person inserts `person_pause` before intent and `person_input`
before `after_result`; no response is fabricated while waiting. An agent
program's nested person calls expose the same pause/input views linked to its
outer intent and Actions §12 gateway call records; they do not create extra
rail intents. Each gateway call inserts `before_model_call` before forwarding;
a declared fallback is a new call check, not reuse of the previous allowance.
Model calls retain Actions §§4, 7 and Environments §4's gateway attribution
boundary; these hooks promise no additional process confinement. A child/fan-out
inserts `child_start(plan)` before parent intent;
later continues use `child_start(slot)` and `admit_rail(start)` for each new
child before its genesis. Child callbacks then follow its own rail boundaries.
Slot order, halt/prefix behavior and joins remain State §§4–5. Invalid action
results follow Actions' refusal or halt placement and reach `on_refusal` or
`on_halt` as applicable; they never reach `after_result`.

An offered `continue` resolution runs `resolution_admission` once after ordinary
permissibility checks. Allow proceeds to the existing retry checks (including
`before_step`) or abandonment notification/publication. It does not make an
otherwise invalid resolution permissible or select a rail edge. Invalid
resolutions retain `resolution_invalid` and do not call this admission hook.

A person's `continue` submission may supply optional `submission_artifact_ref`
alongside the original value, including an offered resolution. It is a Record
content reference to a retained artifact, for example a signed decision. The
runner verifies and retains its content before the person-input or resolution
hook, exposes the reference to those hooks and records it under §6. Missing,
erased or unverifiable content uses Record's content failure reason before
admitting the submission; no artifact is invented. The person's original value
passes unchanged to Actions §6's exact acceptance comparison; the companion
reference is never wrapped into that value. Whether an artifact is required and
what it must contain are plug-in policy, not an open-runner requirement. Memory/API
owns the published `continue` facade carrying this optional argument.

When start's entry position is already terminal, `start` supplies the durable
cause for `on_terminal` and its summary; no action/gate is invented. Serving a read-only surface performs no snapshot comparison or rail admission
callback.

## 4. Allow, refuse, stop and refusal notification

A callback returns a closed object with `outcome` (`allow`, `refuse`, `stop`),
`reason_code` (null for allow; nonempty controlled identifier otherwise), and
`detail_ref` (null or a Record content reference). Free text is captured
through the content service in §6. It may additionally supply an extension
contribution under Record §10, excluding the reserved recorder member (§6). An
allow with no contribution records no per-call success marker. Hooks never
select an edge, edit programme state, change the rail, invoke an action or
provide person input. The runner rejects fields proposing any of those effects
as `hook_return_invalid`.

The table enumerates the effects at the complete hook set. A refusal ends the
current caller operation: “without halting” means a running position stays
running, not that the refused operation proceeds. A later explicit continue
with the new head can try that boundary again; there is no internal retry loop.

| Points | Allow | Refuse | Stop |
|---|---|---|---|
| `admit_rail` at start; `child_start` before admission | Proceed to the next ordinary boundary. | `failed_start: hook_refused`, no runnable genesis/child; native failures use separate attempt. | Same placement with `hook_stopped`; no runnable genesis/child. |
| `admit_rail` after the successful pre-step fingerprint comparison; `before_step`; `person_pause`; `at_gate`; `on_transition` | Proceed to ordinary intent, pause, evaluation or transition as applicable. | Position-preserving `refusal: hook_refused`; no intent, invocation, pause opening, evaluation or transition for the blocked boundary. Retain pending observation and accepted state. Native pre-intent refusal instead uses the separate attempt. | `halt: hook_stopped`, retaining cursor/state and pending links; native pre-admission uses a separate failed attempt rather than halting the parent. |
| `person_input` | Pass the exact submitted value onward to result validation/gate. | Position-preserving refusal; leave the person intent and pause pending, accept no response. This is a request refusal, not the person's denial route. | Halt retaining person intent, cursor and prior state; no accepted input or route. |
| `resolution_admission` | Continue ordinary retry or abandon handling; no gate route is selected. | `refusal: hook_refused` in the record that would receive the retry intent, or the root for family abandon; preserve prior phase, cursor/state and unresolved links. No retry intent or abandonment halt. | `halt: hook_stopped` in that same record; retain cursor/state and unresolved links. No retry or operator-abandon entry, and no family closure is inferred. |
| `before_launch`; `before_model_call` | Start the checked process or forward only the checked model request. | Block the launch/forward with `hook_refused`, using the stage placement below. | Block the launch/forward with `hook_stopped`, using the same stage placement. |
| `after_result` | Publish ordinary accepted observation/state together. | Post-invocation `refusal: hook_refused` with halted position, resolved intent cleared and prior state retained under Record §3/State §2. No accepted observation or route. | Post-invocation refusal with `hook_stopped` and the same completion semantics. External action effects are not undone. |
| `on_refusal`; `on_halt`; `on_terminal` | Preserve and record the determined cause/summary. | Add notification outcome to that cause/summary; it never cancels the cause or adds a new halt just for refusal notification. | Add notification stop outcome; return `hook_stopped` as an additional operation failure. Keep the original refusal/halt/terminal status and reason; no reopening or alternate route. |

At `before_launch`, or `before_model_call` before the enclosing action has
started, refuse/stop records a halt retaining the durable intent as unresolved,
cursor and prior state; no process/provider call or accepted result is invented.
At `before_model_call` inside an already running action, refuse/stop stops that
outer invocation and uses post-invocation refusal placement: halted position,
resolved intent cleared, prior state retained, available call evidence recorded,
and no accepted observation or route. Earlier external effects are not undone.
§5 callback failures use these same placements with their `hook_*` reason.

The slot-stage child refusal/stop after parent intent writes a separate failed
attempt and retains the parent's already admitted intent and completed prefix.
It does not start later slots in that continue. The parent is not rolled back.
A child callback failure inside an admitted child affects that child's record;
State §5 leaves the parent intent pending on a child halt. Notification outcomes
cannot change a typed terminal into another child result.

`on_refusal` is the recording callback that does not halt an otherwise running
run. It runs for position-preserving refusals, post-invocation refusals and
failed admission attempts. For a halted refusal the order is `on_refusal` then
`on_halt`, then one cause append; no redundant halt entry is needed. Callback
outcomes and contributions are collected into that cause. Notification callbacks
make no recursive refusal/halt/terminal notifications. A notification returning
refuse acknowledges the original refusal; it is not a second veto. Failure
handling in §5 remains distinct from a valid refuse response.

## 5. Callback order and failure behavior

For each point the runner calls subscribed `hook` plug-ins serially in their frozen
operator-list order, with the same boundary view and the ordered prior outcomes
as additional read-only data. It validates each response before calling the
next. The first refuse or stop at a blocking point ends that sequence; later
plug-ins are marked not called in its cause content. There is no majority vote,
priority override or aggregation of routes. Notification points call the
subscribed list in order after valid outcomes, including refuse/stop, since
the cause must still be recorded. The first callback failure ends that
notification sequence and reports the uncalled suffix.

Each call's frozen timeout bounds the adapter request through final response.
Exception stops with `hook_crashed`; process exit without a response with
`hook_response_missing`; timeout with `hook_timed_out`; malformed response,
unknown outcome or unauthorized field with `hook_return_invalid`; unresolved
returned reference with `hook_content_unavailable`; and invalid extension
contribution with `hook_extension_invalid`. The runner reports plug-in id,
hook, stage, expected head and captured diagnostic reference. It starts no
later action or callback in the failed blocking sequence. For a blocking
callback it applies the §4 stop placement at that boundary, with the failure
code instead of `hook_stopped`. The runner does not repeatedly call a broken
notification plug-in to record its own failure: it adds failure evidence to the
determined cause itself, retaining only verified content and valid
contributions. After a callback failure it attempts no further notification
callbacks for that cause, including a newly determined halt; their absence is
reported. Configuration/identity failures before a valid callback sequence
likewise produce a runner-authored cause without calling unverified
implementations.

A blocking callback's failure prevents its dependent progress publication and
uses the §4 stop placement. A notification callback's failure does not suppress
publication of the cause it notifies about. A failure in `on_refusal` preserves
the determined refusal, including a running position for a position-preserving
refusal, and records the hook failure in that cause as additional detail.
Native pre-admission remains a separate failed attempt. A failure in `on_halt`
preserves the halt and records the additional failure in the same cause. A
failure in `on_terminal` preserves the durable terminal transition and records
the additional failure in the summary when writable; it reports a failed
completion notification, never a runnable cursor. Failed-start records stay
without position. In nested person blocking calls, a refuse or stop cannot
leave an opaque agent program running: the runner stops the outer invocation
with the reported cause and existing call evidence, using post-invocation
refusal semantics. This is distinct from a top-level pending person action in
§4.

If storing content or cause fails, Record §4 controls the error response and
last verified head. The runner reports both the original hook reason and
`record_write_failed` or `durability_unknown` as applicable, with no false
durable-record assertion. A crashed runner may have no callback failure entry;
continue reads its current head and required position and applies State §§6–7,
stopping and reporting if those reads cannot be used. There is no
atomic guarantee over an external callback effect and a record append, no
automatic callback replay for missing notifications, and no automatic repair
of inconsistent records. Plug-ins should return inert data; any external effect
they perform is outside the open runner's record transaction.

## 6. Record co-commit and related interfaces

This specification introduces `extensions.org.trugs.hooks-v1`, version 1,
without adding core entry kinds or modifying Record §3's closed data fields.
Its closed member has `version`, `inventory_ref`, `events_ref`, optional
`definition_store` and optional `submission_artifact_ref`. The artifact field is
omitted when no artifact was supplied; otherwise it records the submitted
reference on the person's observation, admitted retry intent or abandonment
halt, or the refusal/halt cause rejecting that submission. For nested person
submissions, each artifact
reference stays in its own retained gateway call evidence, linked from the
enclosing observation or completion cause; the single entry-level field is not
reused for several nested submissions.
`inventory_ref` is null when the member exists only to retain a submission
artifact, with no hook outcome/contribution or requirement report on that entry;
this is the same with no plug-in or a do-nothing plug-in. Otherwise it references
the frozen inventory. References use Record §3's reference tuple shape.
`inventory_ref` and the inventory's bundle/configuration references identify
snapshot-store definitions, resolved in that custody; they never identify objects in the run-content store.
`events_ref`, `submission_artifact_ref` and ordinary contribution references
identify run content and retain Record §7's erasure scope. `events_ref` is null
when there are no non-allow outcomes or failure details. Genesis (`start` or
`failed_start`) contains the inventory reference whenever a plug-in is selected
or a requirement report exists. The captured inventory contains the §2 ordered
bindings and requirement reports, with each bundle's digest reference and each
configuration's separate digest reference. Later hook cause/contribution entries
retain that same inventory reference. `definition_store` is required on `start`
and `failed_start` when `inventory_ref` is non-null, and omitted otherwise,
including on later entries. Its value is a nonempty JSON string holding the
resolved absolute store locator selected under Snapshot §3 for the §2 definition
capture, recorded inline in runner-owned genesis metadata before publication.
On `start` it agrees with
`program.snapshot_store`; `failed_start` needs no program binding. Before reading
the inventory, resolution uses this genesis locator, then resolves the inventory's
bundle/configuration references in that same store. It never falls back to
operator defaults or another store. Record §7 erasure retains this inline metadata.
Separate native failed attempts record the locator in their own `failed_start`;
the parent's head, entries, position, content and child directories remain unchanged.
The durable genesis locator and reference, inventory
bytes and definition bytes together preserve the attachment independently of
any deletable event or configuration copy.

Event content is an ordered list of hook name, stage, plug-in id, outcome, reason,
detail reference, committed input head and relevant intent/observation links, plus
the uncalled suffix when a sequence ends early. Only non-allow outcomes and
failures need event content; no success heartbeat is added. Resolution events
additionally identify the offered resolution, unresolved intent when present and
verified root/child heads used by the check; launch and model-call events identify
the durable attempt and environment report or model request/call refs. Submitted
artifacts are retained alongside the original submission even when a later hook
rejects the response or resolution. Failed content/cause publication retains §5's
error reporting, with no assertion of durable artifact retention. Unknown hook
API/member versions block hook execution as `hook_api_unsupported`. A malformed
known member is `invalid_record_schema`; inventory/reference or identity
disagreement blocks continuation. Unknown unrelated namespaces remain Record §10
metadata. The runner validates new hook members before publication and earlier
members during explicit complete verification; runtime reads use Record §5. The
selected plug-in inventory, bundle and configuration checks in §2 still apply to
role loading and calls; those definitions are separate from the captured rail.

A plug-in submits content through an operation-scoped **content capture
service**; returned refs identify bytes verified and staged by the runner, not
arbitrary paths. At native preflight, any rejected operation's staged content
is published only in its separate attempt. Ordinary hook extension
contributions use Record §10's metadata/content refs; they cannot write
`org.trugs.secure-runner`. Namespace collisions, duplicate writers to an
ordinary member or attempts to replace core fields stop with
`hook_extension_invalid`; the runner does not use last-writer-wins. The runner
owns `org.trugs.hooks-v1` and Actions owns its existing v2 member. Recorder
exclusively owns the reserved `org.trugs.secure-runner` fields, schema,
validation and any anchoring/receipt requirements.

Ordinary hook contribution targets are enumerated here: admission at start
targets genesis; `before_step` and `person_pause` target intent; `person_input`
and `after_result` target observation; `resolution_admission` targets the retry
intent or root abandonment halt; `before_launch` and `before_model_call` target
the enclosing attempt's observation or completion cause, retaining the durable
intent/attempt and environment or per-call request linkage. Until that append,
their contributions remain staged; a crash does not imply durable retention.
Gate and transition checks target transition; child plan checks target parent
intent and slot checks target child genesis; notifications target their cause
or terminal summary. The callback after a successful pre-step fingerprint comparison shares that
invocation's intent target. If an ordinary check or later hook blocks a target, earlier ordinary
hook outcomes, diagnostic content and contributions are retained as evidence
of the rejected boundary in its refusal/halt/failed-attempt cause. A gate failure
likewise records this evidence with its halt. A read-only surface has only the
§3 refusal/failure target, no success-contribution target. These placement rules
never move recorder fields between candidates.

The selected recorder supplies its member through one bounded operation,
`recorder_supply`, separate from control hooks. For every append, after the
control callbacks for that candidate have run and the candidate is final, the
runner supplies the complete finalized candidate core body, proposed sequence,
previous digest and other extensions. The entry digest has not yet been computed.
The complete entry-kind enumeration is `start`, `failed_start`, `step_intent`,
`observation`, `transition`, `refusal`, `halt`, `terminal`, `erasure_requested`
and `erased` (Record §3), including separate failed attempts and supplementary
summaries. Supply for `erased` must not require deleted content. After deletion,
including after a process interruption, an explicit retry of pending erasure
reads the verified genesis (`start` or `failed_start`) from the record, locates
snapshot custody through its retained `definition_store` before reading the
inventory, verifies the inventory and captured bundle/configuration digests, and
reloads the same recorder through Memory/API's loading API using its recorded `recorder_api_version`. It uses no deleted
run content, new run-content capture or changed operator defaults. Missing or
changed definitions stop with §2's reasons and leave erasure pending. Once
Record §7's deletion checks succeed, the runner requests fresh supply for the
final `erased` candidate, then publishes it only under the rules below. A running
process uses the same captured definitions and verification. Retaining definitions
enables explicit retry; it promises no automatic recovery, replay of old supply
or reconstruction of lost definitions. Output is the
reserved `org.trugs.secure-runner` member or an explicit no-contribution under
Recorder's content rules. No selected recorder means no supply invocation or reserved
member. Recorder fields are never moved between candidates: any candidate
change invalidates its supply, and supply is requested again for the new final
candidate, including a refusal, halt or failed attempt. Recorder owns candidate-binding
validation; candidate change itself has no separate failure reason.

Recorder-supply failure is an explicit exception to §§4–5's ordinary hook rules.
On a crashed, timed out, missing response or invalid supply, the candidate is
not published; the operation stops and returns `recorder_supply_failed`, with
the underlying class (`crashed`, `timed out`, `missing response`, `invalid`),
`recorded: false`, the original cause and last verified head. Recorder owns validation
reasons `recorder_extension_invalid` and `recorder_namespace_conflict`; they are
transported as underlying reasons with class `invalid`. After an invocation the
intent stays unresolved when supply prevents its completion append. This rule
also applies to supply for a refusal or halt: the runner never appends an
unannotated entry instead, nor calls notifications to bypass the failed supply.
An explicit no-contribution permitted by Recorder is a successful response; an
omitted response is a failure.

For successful publication, ordinary hook contributions, recorder supply and
content references co-commit with the finalized core body in one Record §4
append. The runner publishes referenced content first and computes the entry
digest after contributions are validated. Cursor, gate outcome, counters and
cleared pending links become visible only with their entry. Required recorder
fields are never appended in a second entry. Before publication, callbacks and
supply cannot receive that entry's final digest; the earlier head and proposed
candidate avoid a digest cycle (Record §10). Post-terminal notification targets
the supplementary summary, not the durable transition. No transaction across
parent and child records is introduced.

There is no separate head-notification hook in 1b. A recorder anchors the head
the runner returns after each operation and that inspection exposes under
Record §5. Memory/API's published inspection read returns committed entries including
extension members and content references, the latest verified head and erasure
status. Its verified content read takes a run locator and content reference and
returns bytes checked against that reference's digest, or `content_erased`,
`content_lost` or `content_unavailable`. External supervision follows proof
references through that read. These inspection/content reads and the head
returned after each operation are the whole open-runner interface for external
supervision; there is no notification stream. Memory/API also publishes or references
this section's operation-scoped content capture service; that service stages
run content and is distinct from §2's definition capture.

Oracle's named interfaces are **oracle evaluation input**, **oracle verdict** and
**receipt validation**. Hooks may read retained verdict/receipt references at
the matching result, gate, transition or terminal boundary. An oracle action
still follows Actions' intent/result/gate protocol; a hook outcome is never
an oracle verdict, a person acceptance or a receipt. Verification/classification
and receipt envelope belong to Oracle. A required contribution depending on an
unavailable verdict/receipt stops with `hook_dependency_unavailable`, naming
that interface; no invented verdict or receipt fills the gap.

Memory/API's named interfaces are **memory capture**, **declared memory access**,
**memory publication and reorganization**, **plug-in loading API**, and
**published API versioning**. §2 registers and version-checks the selected
memory provider; §3 places its capture before admission. Memory/API owns the capture
request/result semantics and memory-specific failure reasons. Hooks receive
read-only references already admitted through that memory interface. A callback
outcome/contribution confers no memory-write permission; allowed writes and
reorganizer timing belong to Memory/API and must use its declared interface. An
ordinary hook's missing required memory/API dependency stops with
`hook_dependency_unavailable`; provider capture failures retain Memory/API's reasons.
The hook contract covers §3 views, §4 responses, §5 order/failures and
co-commit above. Consistency with the related interface formats is unverified.

## 7. No-plug-in and do-nothing equivalence

With an empty operator list and no hook requirements, the runner follows
Snapshot, Record, State, Actions, Environments and Views at their existing
boundaries. A rail without `rail_format_version` is admitted as the Phase 1a
format exactly as Phase 1a specifies; declaring Memory/API's new value selects its
new format and requirements. Oracle's oracle/receipt declaration and final-success
requirements apply only to a rail declaring a `completion` check; a rail without
one is admitted and completes exactly as Phase 1a specifies. These activation
rules are the compatibility boundary, including for the paired fixture below.
With no submission artifact it adds no hook entry, content object,
namespace member, work charge, route, pause or retry. A `prefers` requirement without an implementation adds
its declared unenforced-control report; a missing `needs` requirement refuses.
Those requirement cases are outside the empty-requirement equivalence fixture.
If a paired run supplies a submission artifact, both configurations retain the
same artifact and reference under §6; it is not a plug-in success marker.

A do-nothing `hook` plug-in subscribes to the §3 points, returns allow with null
reason/detail and no contribution, uses no memory and performs no external
effect. Its sole recorded difference is genesis plug-in inventory/configuration
identity and the entry/content addresses derived from that difference. It adds
no per-boundary allow record or content. Child genesis inventories carry the
same allowed difference. Hook duration itself is not an action result or charge.

The paired exit run uses the same captured rail/snapshot, input,
environment, scripted person inputs, model/tool responses and operator resolutions,
with one empty binding list and one do-nothing binding list. “Same results”
means equality of this enumeration: ordered action invocations and attempts;
requests and bound inputs; accepted result and state bytes; gate matched cases
and authored edges; cursor/phase progression; counters and actual work charges;
person prompts, pauses, acceptance/denial dispositions; child slot order,
inputs, typed results and joins; stop/refusal reasons; terminal status; captured
evidence/diagnostic bytes; oracle verdict and receipt semantics as Oracle defines;
and driver/agent view content except plug-in identity and dependent head values.
A live nondeterministic provider is not evidence of paired equality without
identical replayed responses. The prototype and paired exit check have not been run.

“Same record” means the same ordered core entry kinds/data and resolved content,
apart from genesis plug-in identity and mechanically dependent digest/reference
values. The comparator first validates original records/content and retained
heads, then normalizes run/operation/child UUIDs, timestamps and runtime locators
consistently, removes only the do-nothing genesis inventory member and its
referenced inventory/bundle/configuration definitions from the comparison,
and rebuilds dependent references/chain/head identities in dependency order.
Parent-intent/child-head links and Oracle receipt references remain checked under
their respective contracts. It compares states, result/evidence bytes and gate
identity without deleting differences to make them equal. This is an explicit
semantic comparison, not byte equality of independently allocated records.
Callback failures and plug-ins emitting contributions are outside do-nothing
success equivalence and are exercised in §8.

## 8. Fault and concurrency acceptance cases

These are future tests, **unverified** as implemented behavior. This table
enumerates this interface's failure/concurrency cases and their stop or refusal
reason. Ordinary Phase 1a checks retain their own reasons and run before hooks.

| Case | Reason and required result |
|---|---|
| Required hook binding absent, nonmatching requirement API/digest or lacking admission callback (selected interfaces otherwise supported) | `hook_required_unavailable`; failed start or separate native attempt. No action/child. Preferred mismatch instead gives the §2 report and proceeds. |
| Duplicate binding id, several recorders or memory providers, invalid role/hook list/timeout or malformed rail requirement | `hook_configuration_invalid` or `hook_requirement_invalid`; failed start, no callbacks/actions. |
| Retained bundle/configuration missing or changed on continue | `hook_unavailable` or `hook_identity_mismatch`; stop before callbacks/action. No live replacement. |
| Erasure deletes content, then completion proceeds or is explicitly retried after interruption | Verify genesis inventory and captured recorder bundle/configuration in snapshot custody; reload the same recorder, finish Record §7 deletion checks and request fresh supply for the final `erased` candidate. No deleted-content read, new run-content capture or replacement. Missing/changed definitions give §2's reason and leave erasure pending; supply failure gives §6's envelope. |
| Root selects explicit definition store A, publishes `failed_start`, and erasure is interrupted after content deletion; restart defaults to store B | Read retained `definition_store` from the `failed_start` hook extension, locate A before reading the inventory, verify and reload its recorder, and request fresh supply for `erased` after Record §7 deletion checks. Never resolve through B; missing/changed definitions in A give §2's reason and leave erasure pending. Position remains null and no program binding is invented. |
| Unsupported role interface or loading adapter | `hook_api_unsupported`, `recorder_interface_unsupported` (Recorder), or `memory_provider_unsupported` (Memory/API), by role; stop before role operation. Unknown hook-member version uses `hook_api_unsupported`. |
| Memory capture fails at start | Memory/API's memory-specific reason; no admission callback consumes partial memory, no runnable start. |
| Recorder supply crashes, times out, omits response or is invalid, including supply for a cause or erasure entry | `recorder_supply_failed` with §6's class and underlying reason, `recorded: false`, original cause and last verified head; candidate unpublished, post-invocation intent unresolved, no unannotated fallback. |
| Candidate changes after recorder supply | Discard prior supply and request supply for the new finalized candidate; no transplanted reserved member or candidate-change reason. Failed fresh supply uses `recorder_supply_failed`. |
| Permissible retry/abandon is refused, stopped or its resolution hook fails | §4 resolution placement and §5 `hook_*` failure reason; retain offered resolution, original unresolved intent and verified root/child heads in cause evidence. No retry or abandonment publication and no gate routing. Invalid resolution uses ordinary `resolution_invalid` before this hook. |
| Person supplies an artifact with acceptance, denial or resolution | Verify/retain and expose `submission_artifact_ref` to the relevant hook; record the reference even on hook rejection. Gate compares only the original value. Missing/erased/unverifiable content gives Record's reason; no fabricated artifact or signature requirement. |
| Launch hook refuses/stops/fails after durable intent | §4 prelaunch halt with unresolved intent and environment/attempt evidence; no action process starts. |
| Gateway hook refuses/stops/fails on direct, nested or fallback request | No rejected request forwarded; §4 stage placement with durable attempt, request/model and prior call evidence. Nested rejection stops the outer action. Each fallback runs its own hook sequence. |
| Invalid action result | Ordinary Actions refusal/halt reason; call applicable notification, never `after_result`. |
| Plug-in refuses each blocking point | `hook_refused`; exercise each §4 row, especially preserved accepted observation at gate/transition and halted result refusal before observation. No alternate route. |
| Plug-in stops each blocking point | `hook_stopped`; exercise §4 halt/failed-attempt placement. No next action. |
| Callback raises/exits, omits response or exceeds timeout | `hook_crashed`, `hook_response_missing`, `hook_timed_out`; §5 blocking-stop or notification-cause placement and diagnostics, uncalled suffix retained. No automatic retry. |
| Response has unknown outcome/control field, changes state/route, or has invalid shape | `hook_return_invalid`; stop, no proposed effect applied. |
| Returned content cannot be verified; contribution invalid or namespace collides | `hook_content_unavailable` or `hook_extension_invalid`; stop before dependent progress publication for a blocking callback; notification failure is included in its cause without suppressing publication (§5). |
| Required oracle, receipt, memory or API dependency unavailable | `hook_dependency_unavailable`; report named interface, no substituted content. |
| Notification returns refuse/stop or crashes | Valid refuse retains cause without a new halt; valid stop additionally reports `hook_stopped`. Crash reports `hook_crashed` in the original cause with §5 placement; publication is not suppressed, no new halt from a position-preserving refusal, no recursive callback. Terminal stays terminal. |
| Record full, write/flush fails while storing a hook outcome | `record_write_failed` or `durability_unknown` under Record §4; report original hook cause too. No durable outcome invented. |
| Crash after callback allow but before intent | No intent/action inferred. On explicit continue a new boundary check may call the hook again; no exactly-once external effect guarantee. |
| Crash after action intent but before accepted result | `invocation_unresolved` for unsafe actions; safe repeat/operator resolution remains State §§6–7. No callback transcript resolves the action. |
| Crash after accepted observation but before gate/transition callback completes | Re-evaluate from accepted refs on explicit continue without re-invocation/merge. `gate_replay_unavailable` if operands unavailable. Hook may run again before an uncommitted transition. |
| Crash after terminal transition but before terminal callback/summary | Terminal read remains idempotent; missing notification/summary is reported, no replay solely to create it. No new stop reason or runnable position is invented. |
| Two callers continue one root/child choice | Root lock and head/position comparison precede callbacks. `stale_head` appends/invokes/calls nothing; child-only progress retains State §4's child comparison. |
| Plug-in attempts recursive start/continue or a writable run handle | `hook_return_invalid` for a returned effect request; adapter exposes no such handle. No recursive family lock acquisition. Arbitrary OS effects remain outside confinement. |
| Several roots share a rail while it is re-pinned or operator installation changes | Existing roots keep snapshot and plug-in identities; new roots capture new bindings. Changed retained copies give `hook_identity_mismatch`; changed installed copies do not alter existing runs. |
| Plug-in refuses child plan, later slot, or a child itself | `hook_refused`; pre-intent parent wholly unchanged, later slot preserves intent/prefix, admitted child's own result refusal halts that child. No fabricated typed failure join. |
| Read resolver encounters erased/lost required content or corrupt/unknown record | Record's `content_erased`, `content_lost`, `record_corrupt`, `unsupported_record_format` or known-schema `invalid_record_schema`; no callback with fabricated input, action or repair. |

The root lock remains held over callback sequences and their cause/progress
append, as over invocation in State §4/Record §4. Plug-ins do not inherit its
file descriptor. Different roots may call the same plug-in concurrently; the
runner supplies run/operation identity and promises no global serialization.
The adapter must support independent run contexts; shared external mutable
resources need their own coordination outside this contract. Fan-out remains
sequential in frozen index order; callbacks introduce no parallel child work.

## 9. Tests whose meaning changes and scope

The following existing tests gain these hook-specific assertions after their
specified Phase 1a migrations.

| Existing test at base | Hook-interface meaning |
|---|---|
| `tests/test_rail.py:186`, `test_each_step_records_one_chained_event` | Compare transitions rather than total entries; allow-only adds no per-step entry. Refuse outcomes use the appropriate cause and global chain. |
| `tests/test_resume.py:69`, `test_a_stalled_run_resumes_from_its_committed_cursor` | Pending observation continues through gate/transition hooks without another action; unsafe unresolved invocation retains State's resolution. |
| `tests/test_resume.py:114`, `test_resuming_a_finished_run_changes_nothing` | Existing terminal reads run no terminal callback and retain head even if a summary/notification is missing. |
| `tests/test_frozen_graph.py:138`, `test_changed_child_graph_is_refused_before_any_child_starts` | Hook refusal at native preflight likewise uses a separate attempt; parent head, entries, position, content and child directories remain unchanged. |
| `tests/test_development_orchestration.py:1599,1623`, explicit-person-acceptance and later-person-disposition tests | Hooks receive exact input refs but never create acceptance; hook request refusal leaves a pause pending, while submitted non-acceptance still routes through the person's gate when allowed. |
| `tests/test_end_to_end.py:69,157,193`, oracle-integrity and receipt tests | Preserve their separate results under Oracle; hook outcomes do not become verdicts/receipts. Add plug-in dependency refusal alongside ordinary receipt rejection. |
| Paired record comparison | Version paired records and use §7's validated comparison; retain the existing scenario meanings rather than regenerating golden data silently. |

New tests must separately exercise the complete §3 hook set with order traces,
each §4 outcome row, multiple plug-ins and skipped suffixes, §8 faults, and the
paired no-plug-in/do-nothing skeleton check. Role tests cover §2 registration
and version checks, §3 capture placement and §6 recorder supply for each
enumerated entry kind, changed candidates, supply failures and exposed heads.
Pure graph/schema/codec tests retain their meaning; new optional rail
requirements add admission cases only.

The hook interface provides no default confinement or operation that changes
a running rail. Plug-in implementations, secure-runner policy and recovery,
recorder field design, oracle/receipt design, memory rights/reorganization and
broader API publication remain separate contracts.

## 10. Limits

The operator orders and pins run bindings and optional rail `needs`/`prefers`
requirements (§2); continue cannot replace plug-ins. Request refusals preserve
position, while post-invocation result refusals halt. The `on_refusal`
notification does not introduce a halt, and halt/terminal causes are immutable
(§4). Callback order is serial with first veto, finite bounds and stop/report
failure handling, without automatic replay or external-effect recovery (§5).

The three registered roles use pre-admission memory capture, finalized
per-append recorder supply and anchoring from returned/inspected heads
(§§2–3, 6). The genesis definition-store locator survives erasure, preserving
Recorder §5 and Memory/API §6's definition-reload contracts.

Person acceptance requires person input and gate result, plus any installed
recorder contribution. Hooks requires no additional artifact; an optional
submission artifact stays separate from the original value, with its content
governed by plug-in policy (§3). Recorder/Oracle define receipt/signature
formats (§6). Exit comparison uses §7's equality definition, with no per-call
allow markers and only the specified identity-dependent record differences.

The dispatcher, role operations and fault cases are not yet implemented.
