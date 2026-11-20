# SPEC — Memory interface and published API boundary

Adopted by the developer, Arek Starr LLC, 2026-10-06

These are runner rules; their runtime behavior is **unverified**.
**A run never changes its rail.** The runner uses captured inputs in ordinary
operation, and stops with a reason when it cannot do so. Automatic crash-safe
repair is outside this design. The memory-write policy in §4 remains a proposed design and is not yet
implemented.

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| The action surface names memory inputs but does not settle writes. | `SPEC/SPEC-261005-actions-gates-and-step-protocol.md:270–308,632–648`, §§5, 13. |
| Current start retains a word and state, and the request supplies whole state; it has no memory capture field. | `src/executable_trug/rail.py:181–217,332–340`. |
| Current package exports and CLI are not the proposed start/continue facade. | `src/executable_trug/__init__.py:6`; `src/executable_trug/cli.py:24–27,61–76`; `pyproject.toml:1–6` declares package version `0.0.1`. |
| The record separates payload custody, erasure and extension metadata. | `SPEC/SPEC-261003-run-record.md` §§3, 5, 7, 10. |
| Captured definitions and child declarations already have identity and admission rules. | `SPEC/SPEC-261003-snapshot-identity-pinning.md` §§1–5; `SPEC/SPEC-261003-state-children-journal.md` §§3–7. |

The memory/API contract comprises declared reads and one captured view (§2),
a replaceable memory store with an explicit default (§3), write/visibility/
reorganization rules (§4), recorded content and erasure (§5), public contracts,
version changes and plug-in reliance (§§6–7), interface dependencies (§8),
fault stops (§9), migration and future tests (§10), and scope/limits (§11).

For section citations, **Actions** means
`SPEC/SPEC-261005-actions-gates-and-step-protocol.md`, **Record** means
`SPEC/SPEC-261003-run-record.md`, **Snapshot** means
`SPEC/SPEC-261003-snapshot-identity-pinning.md`, **State** means
`SPEC/SPEC-261003-state-children-journal.md`, **Views** means
`SPEC/SPEC-261002-driver-and-agent-views.md`, and **Environments** means
`SPEC/SPEC-261006-environments-and-container-example.md`. Their contracts are
used by this interface. The section map in Environments §6 supplies context
for `SPEC/SPEC-260831-control-surface.md`.

## 2. Declared reads and the fixed memory view

Memory is input data, distinct from rail definitions and changing programme
state. The runner supplies only memory selected by the current action's captured
`command_surface.memory` and `BINDS` declarations (Actions §5, Views §5).
This applies to the enumerated action kinds: `tool`, `program`, `model`,
`agent_program`, `person`, `child` and `fan_out` (Actions §2).

Proposed declaration encoding: each `memory` list member names a `DATA` node
in that rail with `properties.usage: "memory_input"` and a closed
`properties.memory` object containing `store` and `key`, both nonempty strings.
`store` is a logical adapter binding id, not a location; `key` is an opaque
lookup name, not a pathname. Such a node declares runtime input and has no
definition-file `path` or byte pin. A file-backed static value instead uses
ordinary pinned `DATA` under Snapshot §2. These are two explicit data uses;
memory values do not enter the shared definition snapshot.

A `BINDS` edge selects the named memory DATA as captured data, with the same
field-selection and missing-value rules as Actions §5. This specializes that
existing source category, not a second input channel. Admission checks that
the listed ids and memory binding source ids agree, that ids are unique within
the action list, and that each binding has an unambiguous input name. An empty
list and no memory bindings supplies no memory. A listed source without a
binding, a binding to an unlisted source, or a missing selected field stops with
§9's reason. An explicitly stored JSON null is a value; an absent key is not.
The operator cannot add an input by configuring a store alone.

The runner captures memory at these enumerated boundaries:

1. After admitting the definition snapshot and before publishing the root
   `start`, collect the memory sources and field selections in the entry rail
   and its recursively captured child rails (Snapshot §2). Select one configured
   store binding for that family and ask it for one fixed revision (§3), before
   the admission callbacks that consume captured memory (Hooks). Copy
   the selected JSON values into private root-run content. Even actions that
   might not execute have their declared memory captured now. Missing required
   values fail start; no action has run.
2. Before an action intent, resolve its `BINDS` from those retained copies and
   retain the exact selected input in Actions §12's existing `input_ref` and
   Record §3's request content. The program request, model view and selected
   mounts use the same values. Selection does not consult the store again.
3. Before admitting a native child intent, prepare that child's memory from
   the root's retained capture alongside its frozen slot input. Before the
   child `start`, copy its selected values into its own content store and
   reference them from its start extension (§5). Nested children and fan-out
   slots follow the same rule. This preserves State §§3–5's pre-admission
   placement, frozen slots and private records; no live child-start refresh
   or cross-run content hard link is used.
4. At `continue`, safe repetition, operator retry and gate replay, use retained
   values and recorded requests (State §§6–7, Actions §§2, 11–12). At a person
   pause or same-run discussion restart, retain that same memory view.

The selected revision can change for a separately started root run. A run
already started uses its own copies even if the store changes or disappears.
Missing or corrupt retained content stops progress; the runner obtains no
replacement from the store. Reproducibility here means the captured memory
input bytes and binding selections can be recovered while retained. It does
not promise identical model outputs or external effects. The view limits what
the runner supplies; host-process OS reachability remains Environments §§2–3's
reported boundary.

## 3. Memory store plug-in and open default

The open default is **no memory store**. With an empty family memory source set,
the runner makes no capture call and requires no store configuration.
With a nonempty set and no provider, start stops with `memory_store_unavailable`.
It neither imports ambient memory nor treats an unavailable store as empty data.
A secure runner can supply a memory store through this same interface. This
specification defines only that interface.

The named plug-in role is `memory_provider`, registered and selected through
Hooks. Operator configuration declares three roles: ordinary `hook` plug-ins
for control callbacks, at most one `recorder` per run, and at most one
`memory_provider` per run. Each selected binding is pinned and its identity
recorded at start. Hooks owns registration, selection, version checking and
ordering; §6 defines the loading contract shared by these roles.

For a memory-provider binding, `api_version` selects memory interface version
`1`; its nonempty `id` is the logical `store` named by §2. Its pinned bundle,
configuration reference and finite positive timeout use Hooks's common binding
fields. It has no control-hook list and occupies the memory-provider role,
not an ordinary hook binding. The selected id must equal the family's sole
declared store id; absence of a matching provider is `memory_store_unavailable`.
An unsupported provider interface stops with `memory_provider_unsupported`
before capture. The runner records the selected id, role, interface version,
bundle digest and configuration reference at start using Hooks's binding record.

Its logical Python operation is `capture(request) -> capture_result`; these
names specify the contract, not an implemented import path. The contract
enumeration is:

| Part | Public meaning |
|---|---|
| Request | Memory interface version `1`, the root run id and snapshot binding, one logical store id, and the finite source/selection set from §2. Source identity is `(rail_id, DATA node id)`; a repeated child declaration shares its source identity, not its run content. |
| Success | One immutable revision identifier and exactly the requested source/selection values as JSON, including explicit nulls. The revision identifier is opaque provenance; Record §5's object references identify copied bytes. |
| Failure | A controlled reason and detail content, distinguished from success. A crash, timeout, missing response, malformed result or inability to deliver one consistent revision stops under §9; no partial result is adopted. |
| Ownership | The provider returns values, never a live mapping, executable resolver, store handle, run-record writer or route choice. The runner copies and validates the result before publishing start. |
| Lifetime | Capture finishes before root start. After copying, execution uses no provider session or revision retention service. Capture has no runner-mediated store write operation. |

The runner checks exact response coverage, JSON validity and declared field
resolution. A provider that cannot obtain one fixed revision reports failure;
reading changing keys one by one is not successful capture. Provider fidelity
to its own revision is an adapter obligation, not independently established by
an opaque revision string. One store binding per root family avoids specifying
a transaction across stores; more than one distinct declared store id is
`memory_definition_invalid`. An operator may bind an adapter that aggregates
storage behind this one interface if it can fulfill the fixed-view contract.

Hooks owns callback placement, ordering and allow/refuse/stop results. Capture
runs at start before admission callbacks consume its result; the memory contract defines
the capture request/result semantics and memory-specific failures in §9.
Blocking callbacks (those that may allow, refuse or stop) prevent their dependent
publication on failure. A notification failure is recorded in the cause under
Hooks's placement rules and does not suppress publication of that cause. Invalid
action results reach refusal or halt notifications, not `after_result`.
With empty memory declarations, a do-nothing plug-in and no plug-in have the
same memory inputs, routes and terminal results; §10 specifies the exit-check comparison.

## 4. Memory writes, visibility and reorganization

**Proposed policy:** actions read captured memory; the open runner offers no
memory-write operation during
a run. Admission reports `memory_write_unsupported` for a declared tool whose
runner-adapter contract requests store writes. No write permission is inferred
from the `memory` list, `tools`, a state patch or a callback's ordinary return.

An action may emit a proposed memory update as ordinary declared `result` data
or a writable run artifact. The runner records that output through the existing
response/evidence contracts. It does not publish the output to the memory
store, including after an accepted gate, a halt, a terminal or a retry.
State patches still affect only programme state (State §2). Output that later
flows into another action follows Actions §§4–5's checks and bindings; calling
it memory does not change those requirements. A worker's external OS writes
are outside this runner-mediated supply contract.

Under this proposed policy, a reorganizer is an operator-invoked external process,
after the producing root family is terminal or explicitly abandoned. It reads
retained output explicitly selected by the operator, prepares a new store
revision, and publishes it through the store's own interface. The open runner
does not invoke a reorganizer at a step, transition, halt or run exit, and does
not define its algorithm, publication transaction or command spelling.
A temporarily halted, still resumable family has not reached this boundary.

Visibility has three enumerated cases: before revision publication, a new
capture gets the preceding revision or a reported failure; after publication,
a new root start can capture the new revision; a root already started and its
native children keep their previous captured values in either case. A failure
to reorganize does not alter the producing run's terminal result or record.
There is no runner promise to recover or repeat an external publication.

## 5. Recorded memory content and erasure

Use Record §§3, 5, 7 and 10, without adding a core entry kind or field. The
proposed known namespace is `org.trugs.memory-v1`, distinct from the reserved
`org.trugs.secure-runner` namespace. On a memory-using run's `start`, its closed
member has exactly `version: 1` and `view_ref`, a non-null Record §3 content
reference. On a run with no memory, the member is absent and means an empty
view. Missing membership on a memory-using start is `invalid_record_schema`.

`view_ref` addresses JSON content with exactly `store`, `revision` and `values`.
Each `values` row has exactly `rail_id`, `source_id`, `action_id`, `input_name`,
`selection` and `value_ref`. The rows follow captured rail path, action id and
input name order. `selection` retains the binding's declared selection;
`value_ref` identifies the exact selected JSON bytes using Record's existing codec
and byte-envelope algorithm. Creation and explicit complete verification check
unique row identities, exact coverage of the root's captured family bindings or
the child's own bindings, reference shape and content integrity. During start and
continue, the runner resolves only the retained memory values needed by the
current bindings or gate under Record §5, and stops and reports an unusable read.
Root content retains descendant rows too (§2); a child start retains only its own
rail's rows, copied into child-private objects. Store lookup keys and revision
strings live in content, not inline extension metadata. Binding declarations
remain rail definitions in the snapshot.

Actions §12's closed extension is unchanged: its existing `input_ref` includes
the selected memory values with the other resolved inputs. No new request or
response top-level field is added to step protocol v2. Observation and gate
replay retain its normal references; a gate never obtains a fresh memory value.
The covering digest covers the start extension and content references under
Record §5, while payload availability remains a separate check.

For every append of every entry kind defined by Record (including
`failed_start`, `erasure_requested` and `erased`), Hooks invokes the selected
recorder's one bounded `recorder_supply` operation after the control callbacks
have run and the candidate is final: core body complete, proposed sequence and
previous digest known, entry digest not yet computed. Its input is that core
body, proposed sequence, previous digest and other extensions; its output is
the reserved `org.trugs.secure-runner` member or explicit no-contribution.
Supply for `erased` must not require deleted content. A changed candidate
requires a new supply request; recorder fields never move between candidates.
Recorder owns content rules and `recorder_extension_invalid` and
`recorder_namespace_conflict` validation reasons.

Recorder supply failure is the exception to Hooks's general callback-failure
rules: the candidate is not published, and the operation returns
`recorder_supply_failed`, underlying class (`crashed`, `timed out`,
`missing response` or `invalid`), `recorded: false`, original cause and last
verified head. After an invocation, the intent stays unresolved. The runner
never substitutes an unannotated entry. There is no separate head-notification
hook in 1b; a recorder anchors the head returned after each operation and
exposed by inspection under Record §5.

Record §7's entire-run-content erasure includes the view object, selected
memory objects, request/input copies, proposed updates, outputs and evidence.
It retains identifiers and reference metadata and applies the existing
`content_erasure`, `erasure_pending`, `content_erased` and `content_lost`
distinctions. A parent and child each require their own erasure; neither shares
content inodes with the other or with the provider. Erasing a run's copy does
not delete the external memory store, exported proposals, backups or other
runs' copies. Store erasure is outside the open run-content contract. Erasure
of definitions remains Snapshot §3's retention matter.

## 6. Published Python API and CLI

Layer 2 exposes the following enumerated contracts. The Python facade is
versioned **0.x**; package version `0.0.1` at the base does not establish a
facade already implemented. Version **1.0 requires developer approval**.

| Python API contract | Runner promise |
|---|---|
| `start` | Accept a rail/install selection, input, new run locator, snapshot-store selection and explicit plug-in bindings; admit and capture before execution, return the recorded head and driver report with Record §5's chain-integrity status. Use Snapshot §§3–4, Record §§2–5 and §§2–3 here. |
| `continue` | Accept the root run locator, expected head and optional offered person input or operator resolution; a person's submission may include `submission_artifact_ref` alongside the person's value, as defined below. Use State §7 and Actions §§6, 8–10. Only gates select a route; a model never routes. |
| Driver and agent view construction/read | Return the distinct views in Actions §8 and Views §§3–5 after their required validation. Reading a view does not authorize an invocation or bypass the later head check. |
| Record inspection, verified content read and content erasure | Expose Record §§5, 7–9's verified head, committed entries, content references, availability, controlled failures and maintenance operation; resolve retained bytes as defined below. These do not add rail continuations. |
| Plug-in loading, registration, content capture and memory provider | Expose this section's loading contract, Hooks's role registration/selection contracts and operation-scoped content capture service (§6 there), Recorder's recorder interface and §3's memory capture contract; fail before invoking an incompatible plug-in. |

A person's optional `submission_artifact_ref` references a retained content
artifact supplied alongside the person's value, for example a signed decision.
The runner verifies and retains it as content under Record §§3, 5, records its
reference, and makes it visible to Hooks's person-input and resolution hooks.
The acceptance gate compares only the person's original value, unchanged.
What the artifact must be is plug-in policy, not an open-runner requirement.

The published inspection read returns committed entries including their
extension members and content references, the latest verified head, and erasure
status for an external supervisor. Inspection includes a **verified content
read**: given a run locator and a Record §3 content reference, return the retained
bytes only after checking the reference shape, object digest and byte length
under Record §5. An absent object under completed erasure returns
`content_erased`; an absent object without a covering erasure request returns
`content_lost`; other inability to expose verified bytes returns
`content_unavailable`, with the underlying Record reason, including
`erasure_pending`, `erasure_inconsistent` or `covering_digest_mismatch` as
applicable. No unchecked or replacement bytes are returned. Content reads do
not resume execution or refresh memory.

An external supervisor reads proof references through this verified content
read. These inspection reads, together with the head returned after each
operation, are the whole external-supervision surface the open runner offers;
there is no notification stream. Content availability and erasure follow
Record §§5, 7–9. Plug-in content capture is the published operation-scoped
service defined by Hooks §6: returned references identify bytes verified and
staged by the runner, not arbitrary paths. That service grants no record-writer
or routing authority.

The published **plug-in loading API**, version `1`, accepts one immutable ZIP
bundle per binding. The bundle contains `adapter.py` at its root and its local
Python source dependencies. Entries are relative regular files: no absolute
names, `..` components, links, duplicate names, native binaries or install
scripts. The digest pins the exact complete ZIP bytes; external services are
outside that bundle identity. At start, the runner captures each bound
plug-in's bundle bytes and configuration bytes into the snapshot store beside
the rail's definitions,
verifies their pins, and records their digest references in the start binding
record (Hooks). These are definitions, not run content: Record §7's run erasure
never deletes them; their retention follows Snapshot §3. The runner executes
from the captured bundle, without installing it or resolving dependencies from
a live operator installation. Runner APIs and
Python standard-library imports are the only dependencies outside the bundle.
Import resolution keeps different bindings' local modules separate.

The adapter entry point is `adapter.py`'s callable
`load_adapter(role, api_version, configuration)`. The runner supplies the
selected role/version and a copied JSON configuration value from the captured
configuration definition. `load_adapter` loads from those captured definitions,
verifying the bundle and configuration digests before use. After run erasure,
and after an interruption, the runner reloads and verifies the same recorder
binding from these definitions without deleted run content or a replacement
operator installation. It requests `recorder_supply` for the final `erased`
candidate under §5. Missing or invalid captured definitions stop under Hooks's
binding-verification rules; this is no automatic-recovery guarantee.
For `recorder`, `api_version` receives the selected
`recorder_api_version`, the integer `1`, independently of the recorder extension
member's own `version: 1`; an unsupported value stops with
`recorder_interface_unsupported` (Recorder). The returned adapter implements only the
selected role's contract: Hooks's declared control callbacks for `hook`, Recorder's
`recorder_supply` for `recorder`, or §3's `capture` for `memory_provider`.
The loader passes no mutable runner object. Hooks checks supported versions
before loading and owns the load order and bounded invocation. An unsupported
bundle format or entry point stops with the selected role's incompatibility
reason (§9); a load crash or timeout follows that role's failure contract.
This is a loading mechanism, not an implemented package import name; runtime
loading remains **unverified**.

The facade operations above are logical contracts. Their exact Python module
paths, callable signatures and type names must be published in a release
manifest before implementation users rely on them; they are **unverified and
not established at this base**.
That manifest identifies the facade version, exported symbols/signatures,
supported formats, loading-API version and role-specific plug-in interface
versions. The bundle entry point above is part of the loading API, not a deferred
facade signature. The manifest's implementation cannot expand the semantic
operation set above without a revised specification.

The CLI operation enumeration is `start`, `continue`, and Actions §10's
authoring wrappers `create`, `check`, `run`, `test`. `run` drives the same
start/continue contract; `test` uses isolated records and declared expectations;
`check` performs admission checks without creating a run. Snapshot §6's `pin`
remains a build-time tool. Inspection and erasure are the separate maintenance
contracts above, not execution or memory-publication operations.
The release manifest documents argument spelling and output schema for these
CLI contracts. Start and continue reports expose the recorded head, driver status and
Record §5's chain-integrity status; failure reports expose the controlled
reason, available recorded head and whether recording succeeded (Record §§2–5).
Explicit complete inspection supplies a verified head; recorder supply failure returns
the §5 failure envelope. A CLI failure exits nonzero.
Person denial is an authored gate result, not a transport failure (Actions §6).

The following enumerated internals carry no published caller or plug-in promise:
compiled `Program`/node objects; record writer and lock objects; staging paths
and caches; subprocess management; model/provider client internals; memory
adapter storage algorithms; and example-specific helpers. Current
`rail.execute`, `rail.transition`, `rail.commit_state`, `rail.read_state` and
`cli.drive` are not alternate public mutation contracts. Where Record specifies
on-disk layout, that layout remains a format obligation even though its writer
objects are internal. Moving an internal function does not change a wire format.

## 7. Three formats and incompatible changes

The runner negotiates these three formats independently of the Python/CLI
release and plug-in interfaces:

| Format | Version discriminator and public meaning |
|---|---|
| Rail | Proposed top-level `rail_format_version: 1`, an integer in the captured rail document. Version 1 composes Snapshot §§1–2, State §§2–5, Actions §§2–8, Environments §2 and §2's memory declarations here, with existing CORE fields preserved. This additive discriminator becomes part of the existing rail identity; it defines no new identity algorithm. |
| Step protocol | `step_protocol_version: 2`, exactly Actions §§9, 12's request, response, streaming and views; memory uses its existing bound input. |
| Run record | `format: "executable-trug.run-record"`, `record_version: 1`, Record §§2–5, 7, 9–10. Known extension versions are checked separately; §5 adds no core-schema change. |

The runner checks the rail discriminator at authoring check and run creation.
During the run it loads the captured rail without validating it again. A rail without `rail_format_version` is the Phase 1a format and
is admitted exactly as Phase 1a specifies. Declaring integer `1` selects the
new format and its requirements above; absence is not implicit version 1 and
is not a version fault. Selecting the new format requires an explicit authoring
change and re-pin; the runner never rewrites a rail to upgrade it. Existing run
compatibility follows Record §9; this specification does not convert historical
runs. An unknown integer discriminator stops with `unsupported_rail_format`;
a discriminator that is not an integer is `rail_format_invalid`.

Independently, Oracle's oracle/receipt contract applies only to a rail declaring a
`completion` check. A rail without one is admitted and completes exactly as
Phase 1a specifies; declaring it selects Oracle's declaration and final-success
requirements. The format discriminator alone does not select a completion check.

An incompatible Python symbol/signature, CLI argument/output shape or semantic
promise requires a new 0.x minor release, with an explicit migration note and
supported-version list. A patch release preserves those contracts. An
incompatible rail encoding/meaning, step wire/gate language or record envelope
requires a new version of that specific format, even if the package version
also changes. A new incompatible loading, memory, recorder or hook contract
gets a new interface version; a changed known extension schema gets its own
namespace/version transition under Record §10. No reader guesses a conversion.

Plug-ins may rely on exactly: the negotiated facade, loading and role-specific
interface versions; published callback inputs and order from Hooks; copied, fixed
memory values from §§2–3; recorded extension/content treatment from Record §10
and Recorder; and Oracle's oracle/receipt contract when a `completion` check is declared.
They may not rely on the enumerated internals in §6 or mutate the captured rail,
cursor, programme state or record
through an internal object. Plug-ins return declared data or hook results;
the runner performs its own validation and commits. A compatible plug-in does
not gain a route-selection API.

## 8. Interface dependencies

| Item | Interface point this specification needs |
|---|---|
| Hooks hook interface | Registration, selection, version checking and ordering of the three roles; references the §6 loading contract. Places capture before admission callbacks consume memory; provides before-step access to captured inputs and refusal/halt notifications, including invalid action results, with the blocking/notification distinction in §3. Owns `recorder_supply` placement and operation as §5 summarizes. |
| Recorder recorder extension | Owns reserved secure extension content and validation, including `recorder_extension_invalid` and `recorder_namespace_conflict`; §5 states the finalized-candidate supply, failure and published-head seams. Memory capture is not a store transaction coupled to a transition. |
| Oracle oracle and receipt | Versioned consumption of retained run content and references where a declared check uses memory-derived inputs. The memory/API contract defines no verdict alphabet, receipt field or signing rule. |

The hook interface requires a refusal notification that can record without
halting; §9's memory failures stop the affected operation and do not redefine
that general Hooks mechanism. Consistency with the named related interfaces is **unverified**.

## 9. Fault cases and stop reasons

These fault cases have no implementation tests yet.
Start faults use Record §3's failed-start attempt; native child pre-admission
faults use State §4's separate attempt and leave the parent unchanged. Other
pre-invocation faults invoke nothing. Post-intent failures retain journal
evidence and follow State §§6–7, without inventing a completed observation.
When record writes fail, report the original reason plus the storage failure
and `recorded: false` where applicable; no durable halt is asserted without one.

| Fault | Stop reason and effect |
|---|---|
| Missing/duplicate memory DATA declaration, invalid store/key, conflicting store ids, or list/binding disagreement | `memory_definition_invalid`; no start or action invocation. |
| Nonempty source set with no configured provider | `memory_store_unavailable`; failed start, no empty-value substitution. |
| Missing key or selected field | `binding_unresolved`; no action, no whole-source fallback. |
| Provider cannot obtain one fixed revision | `memory_capture_failed`; failed start, no mixed revision adopted. |
| Provider crashes, times out, supplies no response, returns malformed JSON/coverage or a live handle | `memory_capture_failed`, with the underlying class and diagnostic content when writable; no start. |
| Memory-provider interface or selected loading contract unsupported | `memory_provider_unsupported`; no capture or action invocation. |
| Hook API or selected loading contract unsupported | `hook_api_unsupported` (Hooks); no hook or action invocation. |
| Recorder interface or selected loading contract unsupported | `recorder_interface_unsupported` (Recorder); no recorder or action invocation. |
| Negotiated Python/CLI facade version unsupported | `facade_version_unsupported`; no plug-in or action invocation. |
| Recorder supply crashes, times out, supplies no response or is invalid | `recorder_supply_failed`; no candidate publication, `recorded: false`, original cause, underlying class and last verified head; post-invocation intent remains unresolved (§5). |
| Captured memory extension missing/malformed or rows disagree with declarations | Creation and explicit complete verification report `invalid_record_schema`. Runtime reads stop on unusable required values under Record §5; no refresh. |
| Retained memory/request bytes absent without erasure or changed against a reference | Runtime reads report missing or unusable required content under Record §5 and do not re-hash earlier payloads. Explicit complete verification reports `content_lost` for absence or `covering_digest_mismatch` for digest/length mismatch; no replacement from the store. |
| Erasure pending, completed, or present content inconsistent with completion | `erasure_pending`, `content_erased`, or `erasure_inconsistent` under Record §7; no renewed execution. Unfinished execution remains closed by `content_erasure`. |
| Required memory input unavailable specifically during gate replay | `gate_replay_unavailable` (Actions §11); keep accepted observation, select no edge and invoke no action. |
| Declared runner-mediated memory write under the proposed §4 policy | `memory_write_unsupported`; admission refusal. Ordinary result data is not such a request. |
| Memory content/start extension cannot be published | `record_write_failed` or Record §4's applicable storage reason; no action before durable start. |
| Rail discriminator unsupported or malformed | `unsupported_rail_format` or `rail_format_invalid`; no automatic upgrade or invocation. Absence selects Phase 1a admission (§7). |
| Unsupported step or record version/profile/codec | `unsupported_step_protocol` (Actions §9) or `unsupported_record_format` (Record §2); no guessed parse or requested append. |
| Continue uses a stale head | `stale_head` (State §4, Record §4); no append, capture refresh or invocation. |
| Process interrupted with unsafe pending intent | `invocation_unresolved` (State §6); offer only its existing resolutions, retain original memory input on retry. |

Store updates during an active run and store disappearance after successful
capture are not run faults: retained content supplies the fixed view. A refused
child's separate-attempt rules still apply if those retained inputs cannot be
prepared. External reorganizer failures report through its own operation, not
a retroactive run halt. Hook failures retain Hooks's reason and placement, rather
than being relabeled as memory or storage failures.

## 10. Tests that change meaning and future acceptance cases

Record §12,
Snapshot §8, State §9 and Actions §12 remain their migration inventories.
The additions here are:

| Existing test at the base | Future additional meaning |
|---|---|
| `tests/test_program.py::test_the_entry_and_budget_come_from_the_root` (:31) | Preserve Phase 1a admission without a discriminator; integer `1` selects new-format requirements alongside existing entry/budget semantics. |
| `tests/test_rail.py::test_the_surface_offers_only_the_capability_at_the_cursor` (:36) | Check only declared bound memory reaches that action's request/view; a configured provider alone supplies nothing. |
| `tests/test_resume.py::test_a_stalled_run_resumes_from_its_committed_cursor` (:69) | Store changes between start and continue leave captured input unchanged; observed variant replays the same input without reinvocation. |
| `tests/test_resume.py::test_resuming_a_finished_run_changes_nothing` (:114) | Terminal read neither recaptures memory nor publishes an update nor starts a reorganizer. |
| `tests/test_frozen_graph.py::test_changed_graph_refuses_every_public_operation` (:68) | Keep Snapshot's installed/captured split; a captured memory declaration change is a rail fault, while a store value change is not a definition change. |
| Public facade/CLI comparison | Version public facade/CLI representation explicitly; compare original references before normalization. Add memory cases rather than silently turning a no-memory scenario into one. |

Future tests exercise these enumerated groups:

1. Empty declarations with no provider and with a do-nothing plug-in: equal
   bound inputs, gate routes, action results and terminal status. Normalize
   only allocated ids/times/locators; validate each record separately. This
   contributes the memory/API portion of the paired exit comparison, not evidence of the
   walking-skeleton exit check already completed.
2. Exact named/selected reads, explicit null versus absent key, undeclared
   store configuration, malformed declarations and multi-store refusal.
3. Concurrent new root starts capture complete revisions; store publication
   during an existing root, person pause, retry, child start and fan-out leaves
   that family's values unchanged. Provider coverage/revision failures start
   no action. Store removal after capture does not require a provider call.
4. Child-private copied content, reuse of its recorded slot, separate parent
   and child erasure, root abandonment and missing inputs before native
   admission; preserve State's unchanged-parent and journal rules.
5. Memory provenance/reference tampering, lost and erased payloads, interrupted
   capture/start publication, and observation-before-transition gate replay.
6. Under the proposed §4 policy, ordinary updates remain recorded data;
   a memory-write adapter request is refused; external publication affects
   only new starts and never invokes an automatic reorganizer.
7. Python/CLI facade parity for success, pause, refusal and stop; supported and
   unsupported rail/step/record/interface versions; compatible extensions;
   Phase 1a admission without a discriminator or completion check; explicit
   selection of new-format and completion requirements; release migration
   notices and exclusion of internal mutation functions.
8. Pinned bundle loading and role-specific version rejection; memory-provider
   selection, capture before consuming admission callbacks, timeout and missing
   response; no cross-binding local imports or live-installation substitution.
9. Recorder supply for finalized candidates of each Record entry kind, changed
   candidates requiring new supply, erasure without deleted-content access,
   supply-failure envelopes and unresolved post-invocation intent. Blocking
   failures prevent dependent publication; notification failures preserve
   publication of their cause; invalid results never reach `after_result`.
   Returned and inspected heads agree without a head-notification hook.
10. Inspection resolves proof references to verified bytes; erased, lost,
    unavailable and corrupted content returns the specified failures, never
    unchecked bytes. Plug-in capture follows Hooks's operation-scoped service.
    Run erasure preserves captured bundle/configuration definitions; recorder
    reload after interruption verifies those definitions before supply for the
    final `erased` candidate.

## 11. Scope and implementation limits

The memory/API contract covers memory input capture, the store interface,
write timing, run-content custody and the published API boundary. Engine or
store implementation, reorganization algorithms, secure plug-ins, encryption,
signing, receipts, callback scheduling, crash-safe repair and a version-1.0
release remain outside its scope.

The proposed §4 policy uses read-only captured memory inputs, with ordinary
output proposals and operator-run reorganization only after the producing
family closes (§4). There is no default store; each root family captures one
fixed provider revision, including descendant inputs, without refreshing on
pause/retry/child start (§§2–3). Memory DATA declarations use the captured-data
`BINDS` source and private run-content extension; store and run-copy erasure
are independent (§§2, 5).

Selecting the new rail format requires an explicit authoring upgrade. Without
the discriminator, Phase 1a admission remains. The 0.x compatibility rule and
release manifest define actual API spelling (§§6–7); a 1.0 release requires
separate developer approval.

Runtime capture consistency, child inheritance, erasure effects, facade
signatures, version negotiation, consistency with related interfaces and the
§10 acceptance groups remain **unverified**.
