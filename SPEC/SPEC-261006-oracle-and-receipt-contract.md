# SPEC — Oracle and receipt contract

Adopted by the developer, Arek Starr LLC, 2026-10-06

“Snapshot” means `SPEC/SPEC-261003-snapshot-identity-pinning.md`; “Record”
means `SPEC/SPEC-261003-run-record.md`; “State” means
`SPEC/SPEC-261003-state-children-journal.md`; “Actions” means
`SPEC/SPEC-261005-actions-gates-and-step-protocol.md`; “Environments” means
`SPEC/SPEC-261006-environments-and-container-example.md`; “Views” means
`SPEC/SPEC-261002-driver-and-agent-views.md`. Their mechanisms apply except
for the explicit additions in §10. The deterministic completion boundary in
`SPEC/SPEC-260831-control-surface.md` §§6–6.1 is carried into this open
interface; its wording is not reproduced and its separate enforcement
requirements are not implemented here.

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| Programs write receipts into a writable evidence directory, binding a program and character position to a run and byte-only graph identity. | `examples/letter-classification/result-programs/_receipt.py:23–66`. |
| The letter step check checks run/graph/index/program and a body checksum; it accepts a wrong authorized classification. | `examples/letter-classification/capabilities/check_receipt.py:25–62`; `tests/test_end_to_end.py:45–93`. |
| The letter final check separately reports receipt integrity and classification mismatches. It reads live evidence files and does not itself verify the receipt body checksum. | `examples/letter-classification/audit/oracle.py:23–94`. |
| The FAQ final check compares committed answer membership and normalized question matching against a data TRUG, without receipt files. | `examples/faq-answer/audit/oracle.py:22–69`; `tests/test_faq_answer.py:138–153`. |
| Today's request supplies whole state and a live evidence directory; returned evidence is stored inline in a mutable observation. | `src/executable_trug/rail.py:330–340,426–437`. |
| The record design captures evidence manifests and response content, and distinguishes the final oracle from step checks. | Record §§3, 7; Actions §9 (`SPEC/SPEC-261005-actions-gates-and-step-protocol.md:478–501`). |

The contract comprises declaration, final placement and frozen inputs (§§2–3),
receipt format and verification (§4), verdicts, recording, views and terminal
meaning (§§5–6), the open promise (§7), interface dependencies and fault stops
(§§8–9), and migration, future tests and scope (§§10–11). The future interface
is not yet implemented.

## 2. Declare and capture the final check

The runner calls **oracle** only the run's final completion check. Checks of a
receipt or action result during work are **step checks** (Actions §9). Completion
means that the finite conditions declared before the run now hold. Where those
conditions include an exact expected answer, the oracle can detect an incorrect
answer; passing does not establish correctness beyond those conditions.

This contract applies only to a rail that declares a root `completion` check.
A rail without that declaration is admitted and completes exactly as Phase 1a
specifies. Declaring `completion` selects this contract's declaration and
final-success requirements below. Selection is independent of Memory/API's rail-format
discriminator: a rail without `rail_format_version` retains Phase 1a format
admission; declaring the new value selects Memory/API's new-format requirements and
does not by itself select this contract.

For a selected contract, the rail root's `completion` is a closed object:

| Field | Rule |
|---|---|
| `version` | Integer `1`, the oracle/receipt contract version, separate from step protocol and record versions. |
| `action_id` | One final `program` action invoking one pinned oracle ENDPOINT. |
| `criteria_id` | One pinned DATA declaration describing the finite completion conditions, input selections and receipt requirements. |
| `success_terminals` | Nonempty list of distinct terminal node ids denoting success. |
| `failure_terminal` | One terminal node id outside that list, denoting a completed failed check. |
| `receipt_contracts` | List of distinct pinned DATA ids defining §4 envelopes and domain payloads; an empty list is valid for a state/data-only check. |

The criteria artifact states the expected receipt subjects/cardinality, permitted
producer ids, the input/state fields and evidence selectors used, the integrity
tests and the completion tests. It is a versioned, locally pinned definition,
not a remotely retrieved condition. Its domain conditions are implemented by the
declared deterministic oracle program; this contract adds no predicate language.
The action's declared instruction/contract inputs show the applicable criteria
artifact to the worker as well. A hidden second statement of the task is not the
completion contract. An expected result computed independently from captured
input/data need not be disclosed as an answer to the worker.

Admission checks this enumeration: supported version; field types and unique
ids; resolvable criteria and receipt DATA pins; one `program` oracle action with
one ENDPOINT and Actions §§2, 5 command surface; terminal membership; and final
gate placement below. Within a selected contract, missing or malformed required
declarations stop with `oracle_definition_invalid`; an unknown contract version stops with
`unsupported_oracle_contract`. Snapshot capture and pin failures keep their
existing reasons. There is no implicit oracle selected by host convention.

The runner captures the oracle ENDPOINT, criteria DATA, receipt-contract DATA
and local imports/helpers declared under Snapshot §2. Rail `completion`, the
action's bindings, gate and command surface are rail content under Snapshot §1;
the files join Snapshot §3's manifest. No new identity algorithm is introduced.
Start records the existing snapshot binding (Snapshot §4, Record §3), and the
oracle intent records the captured program byte digest. Before invocation, the runner compares the captured file list and sha256 values
under Snapshot §5. It loads the captured rail without re-validating it and makes
no snapshot comparison before a transition. Re-pinning an
installation affects a new run, not the current run's oracle or conditions.

## 3. Last gate and frozen oracle inputs

The oracle is the last action before success. Its route gate has accepted cases
of two kinds: `result.status` equal to `passed` leads directly to one declared
success terminal; equal to `failed` leads directly to `failure_terminal`.
If several success terminals are declared, captured cases may distinguish them
using bound data independent of a model result, while preserving the `passed`
condition and Actions §2's unique-case rule. Admission enumerates the entry
and continuation edges, including return edges: each success terminal's incoming
edge must be an oracle-gate passing edge; the oracle has no return edge or
continuation to more work. An entry terminal cannot denote success. Failure
terminals reached before the oracle are permitted and report no final verdict.
The runner therefore never infers success from a worker's status or from merely
reaching the last work action. Only its gate selects an edge (Actions §§2–4).

The oracle request uses the existing v2 `input`, invocation token and response
contract fields. It receives only these declared sources, frozen in the intent:

| Source | Durable input |
|---|---|
| Run identity | Selected `run_id`, `rail_id`, `snapshot_id`, and the recorded pre-oracle head tuple. These are runner context, not producer assertions. |
| Original run input | Declared fields resolved from Record's `start.input_ref`. |
| Accepted state | Declared fields of the pre-oracle `position.state_ref`. |
| Completion and receipt definitions | Captured criteria/receipt DATA and any declared captured reference data. |
| Evidence | Selected committed observation manifests and objects, identified by observation digest, intent digest, invocation token, relative path and Record content reference. |
| Declared history | Selected request/response or child-result references read from the recorded prefix under Record §5; a child result retains State §§3–5's run/head binding. |

This extends Actions §5's `BINDS` source set only for runner context and final
oracle record-artifact reads (§10). A source names its producing action and
selection: one named observation or all committed visits through the frozen
head, in record sequence order. Selecting the last visit must be explicit.
Missing/unresolvable sources stop with `binding_unresolved`. An explicit empty
evidence selection supplies an empty set. No binding supplies nothing; it never
means whole state, the whole record, or an implicit evidence-directory scan.

The runner captures this resolved selection in the intent's `request_ref` and
Actions §12's `input_ref`. Object references use Record §3's four-field format
and Record §5's byte identity. A program adapter may materialize selected objects
as files, preserving their manifest-relative names in a separate read-only
input tree; that tree is not the writable evidence workspace. Manifest-relative
paths retain their source-observation association rather than flattening distinct
visits over one filename. A receipt written after the selected capture or a later
workspace edit cannot change this invocation's inputs. The runner verifies
referenced bytes before supplying them. Oracle inspection of an uncommitted
workspace file does not satisfy a declared evidence condition.

The oracle reads the frozen selection and captured definitions, runs finite
deterministic tests and returns §5 data. It has no model, memory-write or external
service tool in its command surface; time, randomness and live network responses
are not completion operands. It returns no state patch (an omitted or empty
patch is accepted) and produces no replacement receipt for the work it checks.
Its own diagnostic/evidence output is captured normally. Its finite algorithm
and declared step timeout bound invocation; timeout is a fault, not a verdict.
Environment resources, enforcement reports and limitations follow Environments
§§2–3. Host reachability still depends on OS permissions (§7).

## 4. Program receipts and evidence custody

A receipt is program-written evidence about one subject of an invocation.
The version-1 envelope is a closed UTF-8 JSON object; duplicate member names
are invalid. Its field enumeration is:

| Field | Meaning |
|---|---|
| `format` | `executable-trug.receipt`. |
| `receipt_version` | Integer `1`. |
| `contract_id` | A declared receipt-contract DATA id. |
| `run_id`, `rail_id`, `snapshot_id` | The current run and its captured semantic rail/snapshot identities, exactly named; no TCI label in `graph_sha256`. |
| `invocation_token` | The token of the enclosing program action's durable intent, copied from its request. |
| `producer_id` | The declared program id, either the enclosing action's ENDPOINT or a captured nested program permitted by its receipt contract. |
| `subject` | Domain JSON identifying what was handled, such as a character index; shape and uniqueness are defined by the pinned receipt contract. |
| `payload` | Domain JSON, such as the character and selected classification program; its shape is defined by the same contract. |
| `evidence_paths` | List of distinct relative workspace paths for supporting files; empty is valid. Paths must resolve within the same captured evidence manifest as this receipt. |

Receipt-producing program bindings may select runner context `run_id`, `rail_id`
and `snapshot_id` into `input` (§10); the existing invocation token supplies
attempt identity. These fields go to the program, not implicitly to a model's
agent view. Nested programs inherit the enclosing invocation's context through
the declared harness; a receipt does not invent a separate runner intent for a
nested executable. The runner checks permitted producer declarations, but a
program id in JSON alone does not authenticate who wrote it.

Programs write receipts and supporting evidence as ordinary regular files in
their supplied writable workspace. Receipt names and domain payloads are
contract-defined. The runner captures that workspace after the invocation,
before observation or refusal publication, using Record §7. The manifest lists
the sorted relative paths, immutable content references and executable bits.
The observation's `evidence_manifest_ref` covers the capture; on refused work,
the refusal's `detail_ref` carries the manifest reference and diagnostics.
Unstable files, symlinks and special files stop capture with
`evidence_capture_failed`. No program-supplied content id substitutes for the
runner's captured bytes. A filename reuse on a later visit produces a later
manifest, not an overwrite of the earlier object.

There is no required receipt self-checksum: Record §5 identifies the exact
receipt bytes and the manifest binds their location. A domain payload may
include a checksum if its pinned contract requires one. Such a checksum tests
body consistency, not authorship. This avoids a second general hashing format.

The final oracle verifies receipts against this enumeration:

1. Captured bytes are available and match the manifest object reference; the
   runner checks this storage integrity before invocation.
2. JSON/envelope/version/contract and domain subject/payload shape match the
   captured contract; malformed receipt content is an integrity failure.
3. Run, rail, snapshot and invocation bindings match runner-supplied context and
   the source observation's intent request, and the producer id is permitted.
4. The subject set has the declared cardinality: missing, duplicate and extra
   subjects are distinguished, and supporting paths resolve in that capture.
5. Domain integrity conditions, such as a preemption marker or required body
   checksum, pass independently of the completion comparison.
6. The declared completion conditions hold against input, accepted state and
   captured reference data. This is the separate answer check.

The criteria specify whether an interrupted attempt's evidence is relevant.
The default oracle selection covers accepted observations only; workspace bytes
from an unresolved intent are not a completed act. A failed step may retain
evidence for diagnosis without making it an accepted observation. A later
explicit retry has its own token; its receipt cannot stand for the earlier
attempt. Content erasure follows Record §7 and does not erase a recorded verdict
status; it makes rechecking erased payloads unavailable.

## 5. Verdict data and integrity versus completion

The oracle returns this closed object in the v2 final response's `result`:

| Field | Type and meaning |
|---|---|
| `oracle_contract_version` | Integer `1`. |
| `status` | `passed`, `failed` or `unavailable`. |
| `reason_code` | `conditions_met`, `receipt_integrity_failed`, `completion_conditions_failed`, `integrity_and_completion_failed`, or `oracle_unavailable`. |
| `reason` | Nonempty explanatory string, stored as response content, not inline log metadata. |
| `integrity` | Check object defined below. |
| `completion` | Check object defined below. |

A check object has exactly `status` (`passed`, `failed`, `not_checked`) and
`findings`, an array of nonempty explanatory strings. Passed has no findings;
failed and not_checked each explain why in at least one finding. Completion may
be not_checked when failed integrity makes comparison meaningless. `unavailable`
means the oracle could not evaluate, not that a tested condition failed.

The runner validates these combinations before accepting a verdict:

| Combination | Verdict and reason |
|---|---|
| Both checks passed, including a valid empty receipt requirement | `passed`, `conditions_met`. |
| Integrity failed; completion passed or not_checked | `failed`, `receipt_integrity_failed`. |
| Integrity passed; completion failed | `failed`, `completion_conditions_failed`. |
| Both checks failed | `failed`, `integrity_and_completion_failed`. |
| Inability to finish evaluation; at least one check not_checked | `unavailable`, `oracle_unavailable`; completed subchecks may be retained. |

Other combinations, unknown fields/status/reason, duplicate keys or a nonempty
state patch stop with `oracle_response_invalid`; they do not produce a passing
observation. A well-formed receipt with a wrong answer gives integrity `passed`,
completion `failed`. A malformed receipt gives integrity `failed`; it does not
become an answer mismatch merely because it cannot be read. A missing captured
object or mismatching object bytes is instead a runner storage fault under
Record §§5, 7, and may prevent any oracle verdict. The driver distinguishes
record/content integrity, receipt integrity and completion status.

## 6. Record, gate and driver view

The open namespace `extensions.org.trugs.oracle-receipt-v1` retains a small
verdict summary so content erasure need not erase its check statuses. Its closed
member has exactly `version` (integer `1`), `action_id`, `status`, `reason_code`,
`integrity_status` and `completion_status`, using §5's values. It is required on
an accepted oracle observation, its terminal transition and optional terminal
summary, and on a refusal carrying a valid `unavailable` verdict. Those entries
copy the same validated summary; other entry kinds and errors with no valid
verdict omit it. No free text or domain payload is stored in this member.
New-entry validation and explicit complete verification check action membership,
§5 combinations, agreement with retained response content when available, and
equality across observation/transition links. Missing or inconsistent required
metadata is `invalid_record_schema` in those checks. During start and continue,
the runner reads the retained summary and required gate or view values under
Record §5 without re-validating earlier responses.
Record §10 supplies its existing extension envelope and covering digest; this
open namespace is separate from Recorder's reserved secure-runner member.

For an accepted `passed` or `failed` verdict, the runner stores the full response in Record §3's
`observation.response_ref`; the core observation outcome is `accepted` under
Actions §3, not the verdict's status or a requested route. It preserves the
oracle intent link, response, selected evidence, diagnostics and unchanged state
in that observation. The v2 `output_ref` references that same result;
`runner_evidence_ref` retains the runner's validation of the verdict and its
source bindings. The gate uses those recorded values, and Actions §12's
transition retains matched case, route outcome and selected edge. It never
reads a freshly rerun oracle to select the route.

Receipt validation uses a small JSON evidence object retained through Record
§§3, 5, 7's existing content custody, referenced as
`receipt_validation_ref`. The runner prepares it after a receipt step check or
oracle evaluation and before the callbacks that consume that result. Its field
enumeration is:

| Field | Meaning |
|---|---|
| `version` | Integer `1`. |
| `intent_digest` | The durable intent of the checking invocation. |
| `response_ref` | The captured checking response, or null when none is available. |
| `sources` | List of source objects, each with `intent_digest`, `evidence_manifest_ref` and `producer_evidence`. Each producer-evidence item has its manifest-relative `path` and captured `content_ref`; the source intent and manifest bind those bytes to their producing attempt. Empty lists represent an explicit empty selection, not an implicit workspace read. |
| `findings` | Object with `integrity`, `completion` and `runner_validation` arrays of explanatory strings. The first two copy the available check findings from §5 or the declared receipt step check; the third retains runner validation findings, including an invalid or unavailable result. An empty array asserts no findings, not a passing check. |

For the final oracle, sources are the frozen selected producer evidence from
§3; for a receipt step check, they are the checked attempt's captured evidence.
Producer-evidence references include the examined receipt and supporting
objects; they do not authenticate the named producer. Missing source bytes or
references are reported in `runner_validation`, never invented or replaced by
live workspace reads. This object records available validation evidence and
provenance, not certification. The accepted observation's
`runner_evidence_ref` content links `receipt_validation_ref` alongside its
existing verdict-validation and source-binding evidence.

Before observation publication, a refusal or halt must carry the available
response, diagnostics, findings and source references in its existing
`detail_ref` content, including `receipt_validation_ref` when prepared. This
applies when `after_result` rejects a valid `passed` or `failed` verdict as well
as to invalid or unavailable results. These references are available to the
relevant §8 callbacks before publication and to recorder supply on the final
candidate. Successful cause publication retains them without accepting the
rejected observation or advancing its gate. If preparation or publication
fails, report the original cause and the content/recording failure under Record
§§4, 7 or §8's recorder exception; do not assert durable retention of the
unpublished evidence. No new entry kind is introduced.

The success or failure terminal position is committed in that transition
(Record §3). A `terminal` summary uses its existing `cause_digest`, `node`,
`status` and `detail_ref`: `status` is `success` for §3's passed transition and
`failure` for its failed transition; detail content links the oracle observation
digest and response reference. The observation/transition is sufficient if the
supplementary summary is absent. A halted oracle has no fabricated terminal.
An early failure terminal has `failure` status and no oracle response reference.

A valid `unavailable` response is retained with its diagnostics in a
post-invocation refusal's `detail_ref`, reason `oracle_unavailable`. Successful
refusal publication resolves the returned intent, retains pre-oracle state/cursor
and halts without an
accepted oracle observation or transition. This is a controlled inability to
evaluate. A process exception, timeout or invalid transport may yield no verdict;
§9 reports those reasons without inventing `failed` or `passed`.

The driver view adds `oracle` with `action_id`, `contract_version`, execution
status (`not_run`, `pending`, `evaluated`, `unavailable`, `error`), verdict status
(null or §5's status), reason code, integrity/completion check statuses,
observation digest (null if absent), and response/detail content reference.
It also shows the terminal status or halt reason separately. Explanatory text
is resolved from available content; erased text is reported as `content_erased`,
not reconstructed. The view derives these values from the captured declaration
and recorded entries read for use under Record §5, including a failed
invocation's retained detail. A passed
oracle observation with no transition is `evaluated`, while the run is still
running or halted: a verdict is not an acknowledgement of terminal success.
The agent view receives no new oracle diagnostics, evidence locations or record
access (Views §4, Actions §8).

Continue after an accepted observation evaluates the captured gate without
reinvocation or state merge (Actions §11, State §§6–7). An unresolved oracle
intent follows State's safe-to-repeat declaration and operator resolutions;
receipts on disk alone do not resolve it. A terminal read returns its existing
result without repeating the oracle. An unsupported format or unusable required
record/content read stops under Record §5, rather than manufacturing a historical
verdict; continuation does not scan or verify all earlier entries and payloads.

## 7. Open-runner promise and its limits

The open runner promises this enumeration in ordinary operation: select the
declared captured oracle; supply the frozen declared inputs; invoke it through
the normal intent protocol; validate and record its response; expose verdict
and check statuses to the driver; and let the captured gate alone determine
terminal success. On §9's failures it stops and says why. No plug-in is needed
to obtain these behaviors.

The limits are also explicit: receipt shape and content hashes do not prove
that a named program performed an external act; the runner does not certify
receipts as proof; a deterministic test need not correctly implement its stated
conditions; passing cannot establish unstated intent; the open runner supplies
no continuous monitoring of workspace or host reads; a host process may reach
the oracle despite its absence from an agent view; and a locally consistent
rewrite is not detectable without an independently retained head (Record §5).
Declaration checks do not prove absence of hidden nondeterministic program reads.
Automatic crash-safe recovery is outside this promise.

Certification of receipts as proof belongs to a secure-runner plug-in through
the hook and recorder interfaces (§8). A recorder field or a producer's own
checksum does not change the open runner's result into certification. This
specification defines no certification policy or secure-runner implementation.

## 8. Named hook and recorder dependencies

The dependency points below connect this contract to
`SPEC/SPEC-261006-hook-interface.md` (Hooks),
`SPEC/SPEC-261006-recorder-extension.md` (Recorder), and
`SPEC/SPEC-261006-memory-interface-and-api-boundary.md` (Memory/API).
Consistency with these interfaces remains **unverified**. This contract
uses their mechanisms without defining callback signatures or ordering.

The plug-in roles are ordinary `hook` plug-ins (control callbacks), at most one
`recorder` per run, and at most one `memory_provider` per run. Operator
configuration declares these roles; selected plug-ins are pinned and their
identities recorded at start. Hooks owns registration, selection, version checking
and ordering. The loading contract (bundle format and adapter entry point)
belongs to Memory/API's published-API boundary and is referenced by Hooks. Unsupported
interfaces stop with `hook_api_unsupported`, `recorder_interface_unsupported`
(Recorder), or `memory_provider_unsupported` (Memory/API), according to role.

The memory provider's capture runs at start, before admission callbacks that
consume captured memory. Memory/API owns capture request/result semantics and
memory-specific failure reasons; Hooks owns placement. Capture does not add
undeclared memory operands to the oracle's frozen selection in §3.

The named interfaces supplied to those contracts are **oracle evaluation input**
(§3's frozen selection), **oracle verdict** (§5's validated result and §6's
references), and **receipt validation** (§4's captured-envelope checks and
§6's `receipt_validation_ref` with findings and source provenance). Hooks's
`after_result`, `at_gate`, `on_transition`, `on_refusal` and `on_halt` receive
the available reference through their existing content views/resolver as
applicable to that cause; invalid results still never reach `after_result`.

| Interface point | Oracle/receipt use; related contract defines the mechanism |
|---|---|
| Hooks `admit_rail` | Receives the captured oracle/criteria/receipt declarations as part of verified rail admission. |
| Hooks `before_step` | Applies to the final oracle as to an ordinary program action, with its resolved intent/input context before intent publication. |
| Hooks `after_result` | Receives an accepted `passed`/`failed` oracle result and captured references before observation publication. Controlled unavailability and invalid results instead use refusal/halt notifications. A plug-in response is not an oracle verdict. |
| Hooks `at_gate`, `on_transition` | Receive the accepted oracle observation/operands before gate evaluation and the computed terminal move before transition publication, respectively. |
| Hooks `on_refusal` | Receives a recorded refusal with its existing placement. A pre-step snapshot-file difference is reported without a commit under Snapshot §5; it creates no refusal entry to notify. If the notification fails, record the hook failure in the refusal's cause under Hooks's placement rules, preserving its determined position. A position-preserving refusal remains position-preserving; an already halted refusal remains halted. Notification failure never creates a halt. The oracle's own halt or failure route comes from §§5–6. |
| Hooks `on_halt` | Receives the applicable §9 reason and available verdict/diagnostic references. Notification failure is recorded in the same cause, retaining the original reason. |
| Hooks `on_terminal` | Receives the already durable terminal transition before its supplementary summary. Notification failure cannot undo that terminal position. |
| Hooks `recorder_supply`; Recorder content rules | Adds the reserved member to the finalized append candidate under the operation below; its fields and the core entry publish together. |
| Recorder reserved extension | Uses `extensions.org.trugs.secure-runner` under Record §10; the oracle/receipt contract neither assigns that member's fields nor interprets their policy meaning. |
| Record §5 published head | A recorder anchors the head returned after each operation and exposed by inspection; there is no separate head-notification hook in 1b. |
| Memory/API published API boundary | Exposes the declaration/version, receipt envelope and verdict/view semantics specified here, and owns the plug-in loading contract; stability and export mechanics remain Memory/API's work. |

Hooks owns callback ordering, allow/refuse/stop and ordinary hook-failure reasons.
The oracle consumes no callbacks as evidence unless their committed references
are explicitly bound. Hook refusal/stop cannot manufacture a passed verdict or
success transition. Failure of a blocking callback (one that may allow, refuse
or stop) prevents the dependent publication. Failure of a notification callback
is recorded in the cause under Hooks's placement rules and does not suppress
publication of the cause it notifies about. For example, an unavailable oracle
followed by an `on_halt` exception retains `oracle_unavailable` and the hook
failure in the cause when recording succeeds. A notification failure after a
durable terminal move preserves that move and any committed verdict.

With a recorder selected, Hooks invokes one bounded `recorder_supply` operation
after all control callbacks have run and the append candidate is final: the
core body is complete, the proposed sequence and previous digest are known,
and the entry digest is not yet computed. This applies to every append of the
Record entry kinds: `start`, `failed_start`, `step_intent`, `observation`,
`transition`, `refusal`, `halt`, `terminal`, `erasure_requested`, and `erased`.
Supply for `erased` must not need deleted content. Input is the finalized
candidate core body, proposed sequence, previous digest and other extensions;
output is the reserved `org.trugs.secure-runner` member or explicit
no-contribution. The existing content resolver makes §6's available response
and `receipt_validation_ref`, including findings and source references,
readable from the candidate's `runner_evidence_ref` or `detail_ref`; supply
does not need a committed observation for a refused result. Erased content is
reported as unavailable under Record §7. Recorder fields are never moved
between candidates; if a candidate changes, supply is requested again for the
new candidate.

Recorder supply failure is an exception to ordinary hook-failure rules: the
candidate is not published; the operation stops and returns
`recorder_supply_failed` with the underlying class (`crashed`, `timed out`,
`missing response`, or `invalid`), `recorded: false`, the original cause and the
last verified head. After an invocation the intent stays unresolved. The runner
never appends an unannotated entry instead. Recorder owns the validation reasons
`recorder_extension_invalid` and `recorder_namespace_conflict`. Record §4 still
determines whether an otherwise valid append became durable; failed publication
does not acknowledge a successful cursor move. These dependencies leave the
verdict schema, predicates and accepted state as defined in §§3–6.

## 9. Fault cases and stop reasons

The following enumeration specifies future cases, not measured implementation.
Where a result is a failure terminal rather than a halt, that is stated explicitly.

| Case | Result and reason |
|---|---|
| No root `completion` declaration | This contract is not selected; admission and completion follow Phase 1a, with no missing-declaration failure from this contract. |
| Contract selected by root `completion`, but required oracle declaration, criteria selection or receipt contract is missing/malformed, or success bypasses its final check | Stop before work with `oracle_definition_invalid`; failed start when encountered at admission. |
| Unknown oracle/receipt contract version declared by the rail | `unsupported_oracle_contract`; no invocation. An unsupported version inside a captured receipt instead fails receipt integrity. |
| Selected plug-in interface unsupported | `hook_api_unsupported` (Hooks), `recorder_interface_unsupported` (Recorder), or `memory_provider_unsupported` (Memory/API); stop according to role. |
| Oracle program, criteria, helper or reference data fails capture or pre-step fingerprint comparison | At creation, Snapshot's capture refusal applies. Before a step, a changed, missing or added captured file is reported by path; the runner invokes no step and commits nothing. |
| Oracle binding cannot resolve | `binding_unresolved`; no oracle invocation. |
| Evidence capture finds unstable bytes, a symlink or special file | `evidence_capture_failed`; no accepted completion; retain intent/diagnostics as Record permits. |
| Required captured object missing, erased, or byte-invalid | Record's `content_lost`, `erasure_pending`, `content_erased` or `covering_digest_mismatch`, as applicable; no substitute workspace read. |
| Captured receipt is malformed, bound elsewhere, missing, duplicated, extra, names an unpermitted producer, has a missing supporting path or fails a declared checksum/preemption test | Oracle `failed` with `receipt_integrity_failed`, or `integrity_and_completion_failed` if both checks failed; gate reaches failure terminal. A step check may detect it earlier under its declared contract. |
| Well-formed bound receipt/state proposes a wrong answer under the declared conditions | Oracle `failed`, `completion_conditions_failed`; gate reaches failure terminal with integrity passed. |
| Oracle reports that it cannot evaluate | `oracle_unavailable`; retained response/detail, halted at oracle, no accepted observation or terminal success. |
| Oracle cannot spawn, raises/exits without a valid final response, or exceeds its step timeout | `oracle_execution_failed`, `step_response_incomplete` or `oracle_timeout`, respectively; diagnostics and intent linkage retained, no verdict invented. Spawn failure resolves a known unstarted attempt; ambiguous interrupted execution follows State §§6–7. |
| Oracle response transport malformed or token/version mismatched | `step_response_invalid`; post-invocation refusal, no observation/transition. |
| Oracle result schema inconsistent, unknown verdict, or nonempty state patch | `oracle_response_invalid`; post-invocation refusal, prior state retained, no observation/transition. |
| Oracle gate has no unique matching route or cannot evaluate | Actions' `gate_result_invalid` or `gate_evaluation_failed`; halt retaining the accepted observation, no edge. |
| No family work budget remains before oracle intent | `step_budget_exceeded`; no invocation. An accepted observation's transition charges no new work (Actions §8). |
| Blocking callback refuses or stops | Hooks's `hook_refused` or `hook_stopped`, with its placement semantics; no blocked success move. |
| Ordinary hook callback raises, omits its response, times out or returns invalid content/contributions | Hooks's `hook_crashed`, `hook_response_missing`, `hook_timed_out`, `hook_return_invalid`, `hook_content_unavailable` or `hook_extension_invalid`, respectively; a blocking failure prevents dependent publication; a notification failure is recorded in the cause under Hooks's placement rules and does not suppress its publication. |
| Required hook consumption of verdict/receipt references cannot resolve | Hooks's `hook_dependency_unavailable`, naming oracle verdict or receipt validation; no invented data. |
| Recorder supply crashes, times out, omits its response or returns invalid content | `recorder_supply_failed` with underlying class (`crashed`, `timed out`, `missing response`, `invalid`), `recorded: false`, original cause and last verified head; candidate unpublished, post-invocation intent unresolved, no unannotated substitute. Recorder owns `recorder_extension_invalid` and `recorder_namespace_conflict` validation reasons. |
| Refusal/halt notification fails before cause publication | Record the original cause and hook failure under Hooks's placement rules: `on_refusal` failure preserves the refusal's determined position and never creates a halt; an already halted refusal remains halted. `on_halt` failure remains in the same cause. Notification failure does not suppress cause publication; recorder supply failure still leaves that candidate unpublished. |
| Terminal notification fails after durable transition | Hooks's notification-failure report; preserve the committed verdict, head and terminal position. No rollback or reinvocation; no separate recorder head-notification hook exists. |
| Record write/flush fails after an oracle response or proposed terminal transition | `record_write_failed` or `durability_unknown` under Record §4; do not report a durable verdict/move that was not acknowledged. |
| Crash after oracle intent, before completion | `invocation_unresolved` for default-unsafe oracle; safe repeat or explicit operator retry follows State §§6–7 with frozen inputs and a newly counted intent. |
| Crash after oracle observation, before terminal transition | Continue uses retained verdict and captured gate, no oracle rerun; absent replay inputs stop `gate_replay_unavailable`. |
| Concurrent continue uses stale head | `stale_head`; no append or invocation. Distinct runs retain distinct identity/receipt bindings even with one snapshot. |

Inspection never treats an error as a passing verdict. If the runner cannot
record a fault, it returns the original fault and storage reason with
`recorded: false` or Record's durability report. It does not promise automatic
repair of inconsistent evidence or partly published results.

## 10. Contract additions and example mapping

The additions and example mappings below apply when §2's contract is selected.

| Existing contract | Bounded addition |
|---|---|
| Snapshot §§1–5 | Root completion declarations and criteria/receipt DATA use existing identity/capture and pre-step fingerprint comparison; replace receipt `graph_sha256` with separately named semantic identities. |
| Record §§3, 5, 7 | Store verdict as response/detail content and receipt bytes through evidence manifests; §6's referenced receipt-validation object links findings to source intents and producer evidence, including on pre-publication refusal/halt. Terminal detail links the oracle observation. Existing core entry kinds and closed fields are unchanged. |
| Record §10 | §6's known open namespace retains verdict/check metadata; Recorder's recorder additions remain in the separate reserved namespace. No secure recorder field is added here. |
| Actions §§2–3, 9, 12 | Mark one final program via root `completion`; constrain its accepted result and last route gate under §§3, 5. Controlled `unavailable` resolves as a refusal, while accepted `passed`/`failed` retain v2 core outcome `accepted`. No new wire envelope field or gate predicate is introduced. |
| Actions §5; Views §5 | Add explicit `BINDS` sources for receipt-producer runner identity context and final-oracle context/committed record artifacts as §3 enumerates. These sources fill existing `input` and durable `input_ref`; they do not grant model record access or add a fallback read. |
| Actions §8; Views §3 | Add §6's oracle driver report, preserving the separate agent view. |
| State §§3–5 | For a native child that declares `completion`, descriptor `success_terminals` must be a subset of the child's declared completion success terminals; membership alone cannot turn a child failure or unchecked exit into success. A child without `completion` follows Phase 1a's success rules. Its terminal/head result and separate record remain unchanged. |
| State §§6–7 | Use the existing journal, repeat declaration, resolutions and committed-observation replay for the oracle. |
| Environments §§2–3 | Launch oracle in its declared environment with existing enforcement and host-resource reports. No default isolation is added. |
| Control Surface §§6–6.1 | Open final-check declaration, finite deterministic verdict and distinct integrity/completion reporting are specified here; private enforcement remains outside this file. |

**Letter mapping.** `_receipt.py:34–42`'s `run_id` remains; byte-only
`graph_sha256` becomes `rail_id` plus `snapshot_id`; index becomes `subject`;
character and program become domain `payload`. The producer id names the
captured result program, permitted by the enclosing dispatch invocation's
receipt contract. `_receipt.py:44–66`'s exclusive file and preemption marker
remain domain evidence, captured in manifests, without being certified acts.
The per-character receipt check becomes a step check over a selected capture.
The final contract requires exactly one subject for each input character, no
extra subject, matching character data, permitted producer, matching invocation
context and no captured preemption marker. Completion compares the recorded
classification with the input's case-insensitive R condition. Empty input
requires zero receipts and still invokes the final oracle. The old helper's
checksum may be validated by a legacy domain adapter; new envelopes need only
captured-byte integrity. The final oracle must recheck receipt integrity rather
than assuming the earlier step check covered later evidence.

**FAQ mapping.** `audit/oracle.py:26–36`'s question and accepted answer become
explicit input/state bindings; its FAQ definition becomes captured DATA.
`audit/oracle.py:43–56` maps answer membership to integrity and normalized
question matching to completion. Its `completion` check is the answer-correctness
test for this finite dataset. It declares no receipt requirement; the accepted
answer's response/state references are its evidence. An unknown question cannot
pass. The existing early `dispatch_failed` terminal has no final verdict; an
external diagnostic oracle probe is not part of that run's completion history.

For both examples, `audit_passed` and `audit_failed` cease to be program-selected
routes: adapters return structured `passed`/`failed` verdict data and captured
gates choose the edges. `audit_unavailable` becomes the controlled halt
`oracle_unavailable`. This intentionally changes the existing unavailable
terminal behavior. Record §9's legacy refusal applies; there is no silent
conversion of old receipts or historical observations into this contract.

## 11. Meaning changes, tests and scope

Future implementation
must follow this explicit inventory for rails selecting §2's contract rather
than silently regenerate baselines:

| Existing test or group | New meaning |
|---|---|
| `tests/test_end_to_end.py::test_a_correct_run_reaches_passed`, `test_the_same_graph_runs_any_word` | Assert final accepted verdict and terminal transition, captured receipt bindings/manifests, including zero receipts for empty input. |
| `test_the_local_gate_admits_a_wrong_but_authorized_program`, `test_the_oracle_separates_integrity_from_correctness` in that module | Retain wrong-but-well-formed distinction; inspect structured integrity/completion statuses and recorded verdict rather than only a live standalone probe. |
| `test_a_tampered_receipt_is_refused` in that module | Split workspace damage before capture (step/receipt integrity failure), workspace edit after capture (earlier verdict input unchanged), and immutable-object corruption (Record integrity fault). |
| `test_the_oracle_reports_a_preempted_receipt` in that module | Capture marker before the selected observation; final integrity fails. A marker added only after a completed capture does not change that captured check. |
| `test_the_worker_is_not_handed_the_oracle_or_the_evidence` in that module | Preserve the agent-view disclosure test; a program's receipt context is not automatically forwarded to its model. This does not assert OS isolation. |
| `tests/test_faq_answer.py::test_a_correct_worker_passes_for_every_entry`, `test_a_wrong_choice_inside_the_faq_trug_is_caught_by_the_oracle` | Preserve the exact dataset check with captured data/input/state and separate verdict/terminal status. |
| `test_a_choice_outside_the_faq_trug_is_refused`, `test_a_question_the_faq_does_not_hold_does_not_pass` in that module | Retain step refusal/early failure; standalone probes cannot create a final recorded verdict for a stopped run. |
| `test_no_capability_runs_past_the_step_budget` in that module | Oracle intent is ordinary counted work; no budget means no invocation. Keep Snapshot §8's writable-marker control. |
| `tests/test_resume.py::test_resuming_a_finished_run_changes_nothing` | Same terminal head, no oracle reinvocation or new receipt capture. |
| Parity letter `correct-*`, `wrong`, `missing-receipt`, `tampered-receipt`, `preempted-receipt`; FAQ `correct-*`, `wrong`, `unknown`; both `oracle-unavailable` (`tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt`) | Version receipt/verdict representation, preserve integrity/completion distinctions and change unavailable from a terminal route to the named halt. Wildcards denote inputs enumerated in `cases()` there. |
| `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt` (`Recorder.oracle`), `Recorder.normalised` | Inspect captured verdicts and verify original object/entry references before normalization; a live diagnostic probe is separate evidence. No new receipt checksum is silently normalized as the old algorithm. |

Additional acceptance cases are enumerated here: a rail without `completion`
retains Phase 1a admission and completion; selecting the new rail format alone
does not select this contract; a rail without `rail_format_version` retains Phase 1a format
admission; for a rail declaring `completion`, admission rejects a missing
required oracle and each success bypass; identical frozen inputs give the same
verdict and route; criteria/program edits in the installation leave the run unchanged
while captured edits refuse; malformed verdict and forbidden patch stop; missing,
duplicate, extra and cross-run/snapshot/invocation receipts fail integrity;
reusing a filename across visits preserves separate captures; an incorrect
payload with valid integrity fails completion; missing/corrupt/erased input
objects stop; oracle exception, timeout and controlled unavailability stay
distinct; crash at intent/observation/transition boundaries follows §9; a
passed observation followed by hook stop remains short of success; rejection
by `after_result` retains the available response, validation findings and source
references in the refusal/halt detail, readable by notifications and recorder
supply without an accepted observation; failed publication reports the recording
failure without asserting durable evidence retention; recorder
supply failure leaves the candidate unpublished and a post-invocation intent
unresolved; refusal/halt notification failure retains the original cause,
determined position and hook failure when publication succeeds, and refusal
notification failure never creates a halt; native child success requires its final
check when that child declares `completion`; and a terminal view distinguishes
retained verdict metadata from erased explanation content.

The exit comparison exercises these same interfaces once without a
plug-in and once with a do-nothing plug-in, comparing supplied inputs, verdict,
accepted state and terminal/stop result. Newly allocated ids and timestamps are
compared by binding, not literal equality. Hooks owns the hook prototype; Recorder owns
recorder additions. That experiment and the future cases above have not been run. Consistency
with the related interface contracts is unverified.

Engine code, hook signatures/order,
recorder field design, memory reads/writes/reorganization, API export/version
policy, secure-runner certification, isolation implementation and automatic
crash-safe recovery are outside the oracle/receipt contract.

## 12. Contract limits

The final check uses §2's required program action and explicit success terminals,
including §10's native-child success check and last-gate placement. Receipts use
§4's versioned envelope and manifest-based byte identity with no mandatory
self-checksum, enclosing-invocation context for nested writers, and explicit
subject/cardinality conditions. A failed verdict leads to a failure terminal;
an unavailable oracle halts. Receipt integrity and completion are separate
(§§5–6).

The explicit context/record-artifact bindings in §3 extend the input-source
set while preserving the closed v2 wire envelope and frozen manifest reads.
The future oracle/receipt contract has no implementation tests yet.
