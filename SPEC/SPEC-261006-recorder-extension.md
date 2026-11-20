# SPEC — Recorder extension

Adopted by the developer, Arek Starr LLC, 2026-10-06

“Record” means `SPEC/SPEC-261003-run-record.md`; “Snapshot” means
`SPEC/SPEC-261003-snapshot-identity-pinning.md`; “State” means
`SPEC/SPEC-261003-state-children-journal.md`; “Actions” means
`SPEC/SPEC-261005-actions-gates-and-step-protocol.md`; “Environments” means
`SPEC/SPEC-261006-environments-and-container-example.md`; “Views” means
`SPEC/SPEC-261002-driver-and-agent-views.md`. Their core schemas, identities,
state rules and routing semantics remain in force. The recorder interface leaves plug-in policy unspecified.

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| The record reserves an extension namespace and keeps the core closed. | Record §3, lines 102–156, and §10, lines 549–563. |
| A position and its entry publish together; content publishes first. | Record §4, lines 219–235. |
| A caller receives a covering head tuple, with a local consistent-rewrite limit. | Record §5, lines 268–335. |
| Whole-run erasure includes extension content while retaining reference metadata. | Record §7, lines 384–492, particularly 449–454. |
| Events and refusals share one record; each entry links to the previous entry's covering digest and includes its extensions in its own digest. | `src/executable_trug/record.py:256–264,898–913`; `src/executable_trug/record_schema.py:149–155` (`entry_digest`). |
| Actions already uses another known namespace for replay evidence. | Actions §12, lines 543–605; recorder fields must coexist with that member. |

The recorder contract comprises naming/version/limits and structural validation
(§2), one-append publication and supply failure (§3), head exposure and evidence
placement (§4), erasure (§5), faults and future tests (§§6–7), and dependencies,
scope and limits (§§8–9). These mechanisms are not yet implemented.

## 2. Namespace, envelope and validation

The validation reasons in §§2, 4 and 5 are details under
`recorder_supply_failed`, class `invalid`, when rejecting supplied content.
Outside supply, explicit complete verification reports those reasons directly
(§6); continuation reports failures in the values it needs under Record §5.

The runner places the recorder's returned member at
`extensions["org.trugs.secure-runner"]`, the space reserved by Record §10.
It leaves core fields and other namespaces in place, including
`org.trugs.actions-gates-v2` under Actions §12. The recorder returns its member,
not a replacement entry or a replacement `extensions` object. The three plug-in
roles are ordinary `hook` plug-ins for control callbacks, at most one `recorder`
per run, and at most one `memory_provider` per run. The operator declares them
in configuration; they are pinned and their identities are recorded at start.
Hooks owns registration, selection, version checking, ordering and attachment
continuity across start/continue. Only the selected recorder supplies this
reserved namespace; competing contributions use `recorder_namespace_conflict`.
An unsupported hook API stops with `hook_api_unsupported`; an unsupported
recorder interface stops with `recorder_interface_unsupported`; Memory/API owns
`memory_provider_unsupported`. Interface support and the member's extension
version are separate checks. The supported recorder interface selector is
`recorder_api_version`, JSON integer `1`. For role `recorder`, Hooks's registration
binding carries that value in its `recorder_api_version` field. Memory/API's loader
receives it as the positional `api_version` argument in
`load_adapter("recorder", recorder_api_version, configuration)`.
Hooks checks support before loading or invoking the recorder; an unsupported value
stops with `recorder_interface_unsupported`. This selector is distinct from the
member's `version: 1` below; neither value implies support for the other.
Memory/API owns the published loading contract, including bundle format and adapter
entry point; the recorder contract defines no separate loader.

Version 1 is a closed object with exactly these required fields:

| Field | Shape and recording rule |
|---|---|
| `version` | Integer `1`, independent of `record_version` and `step_protocol_version`. |
| `metadata` | Object of plug-in-named scalar metadata fields. Values are null, Boolean, SDK-safe integer, or a UTF-8 string of at most 256 bytes. No float, array or nested object. |
| `content_refs` | Object of plug-in-named Record §3 content references, each with exactly `object_id`, `codec`, `byte_length`, `media_type`. Payload bytes stay in the run's content store. |
| `head_evidence` | Array of the closed evidence descriptors in §4. Empty means none supplied. |

A plug-in-named key in `metadata` or `content_refs` matches
`[a-z_][a-z0-9_]{0,63}` (ASCII, at most 64 bytes); the two maps have disjoint key
sets. A name identifies a field within this namespace, not a core field.
Empty maps and an empty array are valid. The runner accepts new names within
these maps without assigning them policy meaning. Names such as `cursor` or
`_derived` are ordinary metadata keys here: they do not alter the core cursor
or disappear from Record §5's byte-envelope digest. Free-form exception text,
prompts, transcripts, action results, receipts and signature/anchor proof bytes
are content, supplied through references rather than scalar metadata. The
runner validates types and bounds; it cannot determine whether an otherwise
valid short string actually contains sensitive content. The plug-in chooses
which metadata it leaves permanently in the record.

The proposed limits are 64 combined keys across `metadata` and `content_refs`,
16 `head_evidence` descriptors, and 65,536 bytes for SDK canonical encoding of
the complete namespace member. These are design limits, not measurements.
The runner stops with `recorder_extension_too_large` on a count or byte-limit
excess. It does not truncate or drop recorder fields. Large payloads use the
existing content API and its storage failures; this interface adds no payload
byte cap or alternative content store.

Before append and during explicit complete verification of a version-1 member, the
runner checks this enumeration: exact envelope fields; required fields and JSON
types; version; map-key syntax and disjointness; scalar bounds; key/evidence
counts and encoded size; Record §3 reference shapes and §2 codecs; §4 descriptor
shapes and prior head links; duplicate JSON member names when parsing bytes; SDK
encoding; and Record §5's entry/content integrity checks. Referenced objects
publish through Record §4 before the entry. During start and continue, required
retained values are read under Record §5 without re-verifying earlier members or
payloads; erased references are handled by §5 below. New supplied content keeps
the checks above. The runner records metadata and proof content without
interpreting their policy or cryptographic meaning.

Scalar strings over 256 bytes use `recorder_extension_too_large`; scalar values
outside the enumerated types use `recorder_extension_invalid`.

Version 1 does not use a separate plug-in schema loader or a private policy
validator. A new envelope shape, scalar type, evidence shape or changed limit
requires a new extension version. An unknown positive integer version is
retained as uninterpreted metadata for inspection under Record §10 and its
existing encoding rules; continuation with an attached recorder stops with
`unsupported_recorder_extension`. A reader labels its envelope/content semantics
unverified rather than treating it as version 1. A missing, noninteger or nonpositive version
or malformed known version stops with `recorder_extension_invalid`. Unknown
namespaces retain Record §10's treatment. None of these cases makes an unknown
core record version readable; Record §2 still applies.

## 3. Supply before publication; one append

Hooks owns one bounded operation, `recorder_supply`, invoked after the control
callbacks have run and the append candidate is final: the core body is complete,
the proposed sequence and previous digest are known, and the entry digest has
not yet been computed. Input is that finalized core body, proposed sequence,
previous digest and other extensions. The core includes the run id, operation id
and entry kind. Output is the reserved `org.trugs.secure-runner` member or an
explicit no-contribution. The recorder contract defines the member's content rules. Referenced
content is captured before publication through the existing content API; the
operation supplies no direct entry writer or mutable control position.

Hooks owns callback order and bounds. Failure of a blocking callback (one that may
allow, refuse or stop) prevents its dependent publication. Failure of a
notification callback is recorded in the cause under Hooks's placement rules and
does not suppress publication of that cause. `recorder_supply` follows those
callbacks, including notifications for a cause to be recorded; its failure is
the explicit exception below. Memory-provider capture runs at start before the
admission callbacks that consume captured memory: Hooks owns placement, while Memory/API
owns capture request/result semantics and memory-specific failures.

The following table gives supply timing relative to control callbacks; none of
these callbacks is itself the recorder supply operation.

| Finalized candidate | Timing before `recorder_supply` |
|---|---|
| `start` or `failed_start` | Admission callbacks and the core admission result are complete. |
| `step_intent` | Before-step callbacks are complete; invocation has not begun. |
| `observation` | Runner response/state validation and `after_result` for a valid result are complete. |
| `refusal` | Refusal notifications are complete. Invalid action results reach refusal or halt notification points, never `after_result`. A nonhalting refusal retains its position; a child admission refusal instead uses a separate `failed_start` attempt. |
| `transition` | The deterministic gate has selected the authored route and transition callbacks are complete; the cursor has not been published. |
| `halt` | Halt notifications are complete. An already halting `refusal` needs no duplicate halt. |
| `erasure_requested`, `erased`, `terminal` | The maintenance or summary core body is complete. Supply for `erased` does not need deleted content (§5); no new control hook point is introduced. |

This is the complete entry-kind coverage for an attached recorder: `start`,
`failed_start`, `step_intent`, `observation`, `transition`, `refusal`, `halt`,
`erasure_requested`, `erased`, `terminal`. Supply is required for each attempted
append, with the erasure restrictions in §5. A valid empty version-1 member
satisfies supply. With no recorder, there is no supply call or reserved member.
A do-nothing recorder returns explicit no-contribution; the runner retains the
other `extensions` unchanged and makes no extra append. These cases have the
same core results. Silence, exception, malformed output and expiry of Hooks's callback bound are not no-contribution.

For a supplied member the runner performs this order under the existing Record
§4 lock, or State §4 family coordination where applicable:

1. Finish control callbacks, finalize the candidate core effect, and invoke
   `recorder_supply` for that candidate. It uses the gate-selected route from
   Actions §§2–3; recorder metadata does not select an edge or patch state.
   Only gates route; a model never routes.
2. Capture recorder content and validate the returned member. Copy it into the
   candidate, so a subsequent mutation of the plug-in's returned object cannot
   change bytes awaiting publication. If the candidate changes (core body,
   proposed sequence, previous digest or other extensions), discard that supply
   and request `recorder_supply` again for the new final candidate. Recorder
   fields are never moved between candidates, including a replacement refusal,
   halt or failed attempt.
3. Compute the single entry digest through Record §5 and publish the complete
   canonical entry through Record §4. The candidate's position, core evidence
   references, and recorder member become visible in that one append.
4. After successful flush, return the resulting Record §5 head. Inspection
   exposes that same verified tuple; 1b adds no head-notification hook.

The runner never publishes a move and later attaches its describing recorder
fields. A later entry may record evidence about an earlier head (§4), but cannot
complete missing recorder fields of that earlier move. No entry overwrite,
extra annotation entry kind, rollback or second recorder append is introduced.
For a nonhalting refusal, successful supply records the refusal without changing
its retained position. A refused child request writes only its separate attempt;
recorder capture happens in that attempt's content store, not the parent's.

Recorder supply failure is an explicit exception to Hooks's general callback
failure rules. The runner stops and returns `recorder_supply_failed` with the
entry kind, underlying class (`crashed`, `timed out`, `missing response` or
`invalid`), `recorded: false`, the original cause and the last verified head
(null when none exists). Validation failure is class `invalid` and retains the
specific §6 reason, including `recorder_extension_invalid` or
`recorder_namespace_conflict`, as detail. Ordinary hook failures retain Hooks's
`hook_*` reasons and placement rules. Storage/publication failures retain the
Record reasons listed in §6. The pending candidate is unpublished; earlier
durable entries remain intact.
Before an intent is durable, no action starts. After invocation and before its
completion append, the durable intent stays unresolved on supply failure. After
an observation but before transition, the accepted observation/state stays
committed and the cursor does not move. Before genesis, there is no runnable start. No success or durable
refusal is reported for the failed candidate. The caller gets `recorded: false`
for that candidate and the last verified head (null before genesis), plus the
original cause, including a refusal/halt cause if supply failed while recording
it. Arbitrary exception details follow Record §6's content treatment, not inline
metadata.

The runner does not recursively ask the failing recorder to record its own supply
failure or bypass it to append an unannotated move. The caller-visible stop can
therefore have no new halt entry. Subsequent continue checks attachment
consistency through Hooks and uses State §§6–7's recorded position and permitted
resolutions under Record §5; it neither disables the recorder silently nor retries
an action merely to recreate recorder fields. Automatic crash-safe recovery is
outside this design. Record §4's existing
visible-publication/flush-error reporting remains in force; the recorder does not
reopen or trim the record.

## 4. Heads, signatures and external anchors without a cycle

The runner exposes the existing Record §5 tuple, exactly `run_id`,
`record_version`, `sequence`, `entry_digest`, after durable publication and on
verified inspection. Error responses expose a durable refusal head where one
exists, or identify the last verified prefix and failed candidate as Record
§§4–5 require. A recorder anchors the head returned after each operation or
exposed by verified inspection through Memory/API's published API. There is no separate
head-notification hook in 1b. The runner does not create another head hash, trust
timestamp or anchor service.

An external supervisor uses Memory/API's published inspection read for the run to
obtain committed entries, including their extension members and content
references, the latest verified head and erasure status. It discovers recorder
data in each entry's `extensions["org.trugs.secure-runner"]`, reads the member's
metadata, `content_refs` and `head_evidence`, and follows each descriptor's
`proof_ref` through the verified content read in Memory/API's published inspection
API. Given a run locator and content reference, that read checks the bytes
against the reference's digest and returns them, or reports `content_erased`,
`content_lost` or `content_unavailable`. Record §§3–5's reference and
byte-integrity checks apply; proof authenticity is not established by this read.
After erasure, the committed members, descriptors,
head tuples and reference metadata remain discoverable and readable, but erased
proof or other content bytes are unavailable with §5's erasure statuses.
Together with the head returned after each operation, these inspection and
content reads are the whole external-supervision interface: no notification
stream or separate head-notification hook is offered. Latest-head evidence kept
externally is not discovered or served by these reads; the supervisor must retain
and retrieve it outside the run and compare its named head with the returned or
inspected verified tuple under Record §5. Run erasure does not delete that
external copy, and the open runner provides no custody or availability guarantee
for it.

A `head_evidence` descriptor has exactly:

| Field | Structural meaning |
|---|---|
| `kind` | `signature` or `external_anchor`. |
| `head` | The four-field Record §5 tuple. For in-entry evidence it names an earlier verified prefix of this same run. |
| `format` | Plug-in format label matching `[a-z][a-z0-9._-]{0,63}`; the runner retains it without selecting a signing or anchoring algorithm. |
| `proof_ref` | One Record §3 content reference to the supplied proof bytes in this run's content store. |

On an in-entry descriptor, the runner checks tuple shape, UUID/run agreement,
record version, entry-digest syntax under Record §5, and nonnegative SDK-safe
sequence strictly below the candidate
sequence, and exact tuple equality to the recorded head at that sequence. Validating a
new descriptor reads the earlier head it names; it does not verify the whole
prefix again. Explicit complete verification also checks that prefix under
Record §5. Genesis has no
earlier head, so its `head_evidence` is empty. A later observation, transition,
refusal, halt or terminal may carry evidence for the head that preceded it;
this evidence describes that earlier prefix, not the entry carrying it.
The runner checks the reference and captured bytes using Record §§3–5; it does
not parse the proof as a signature or as an external service's receipt.

To sign or anchor the latest head, the caller first receives its published tuple,
then produces evidence outside that entry. It may keep the evidence outside
the run record, or supply it for a later legitimate existing entry through §3.
The runner does not fabricate a transition or terminal summary merely to store
an anchor. With no later entry, the evidence stays external. External evidence
can name the current head; the earlier-sequence rule applies only when inserting
it into the record. An external consumer decides its proof format and retention;
the open runner offers no external evidence custody guarantee.

Thus a signature over entry n is not contained in entry n's hash input. Moving
it into entry n+1 covers its bytes and the referenced n tuple with n+1's digest;
it does not make that signature cover n+1. A signature over n+1 again remains
outside n+1 or appears later. A current/future/self head reference in an entry
stops with `recorder_head_reference_invalid`; there is no `self` shortcut for
signature or anchor evidence. Core pending-intent/observation `self` markers
retain their different Record §3 meaning.

Structural and byte-integrity checks report no signature authenticity, signer
identity, signing authority, trusted time, external-anchor acceptance, chain of
custody or attestation of action effects. These seven properties are outside
the open runner's verification. A well-shaped descriptor with invalid proof
bytes can pass the open runner's structural check; that must not be presented
as a verified signature. Record §5's local consistent-rewrite limit remains.

## 5. Deletable content and erased entries

The runner handles these recorder payload categories as run content: receipt
bytes, prompts/transcripts, exception details, signature proofs and anchor proofs.
They use `content_refs` or descriptor `proof_ref`, publish before their entry,
and are included in Record §7's whole-run deletion along with content referenced
inside their objects. Inline §2 metadata, descriptors, format labels and head
and content-reference tuples remain in the entry and its covering digest.
Metadata remains potentially identifying after erasure; this design adds no
anonymity or physical-media deletion guarantee.

On `erasure_requested` and `erased`, the supplied member has `content_refs: {}`
and `head_evidence: []`. Scalar metadata is permitted. A recorder must not create
new content during these two supply calls; an attempted capture or a nonempty
reference/evidence collection stops with `recorder_erasure_content_forbidden`.
Plug-in bindings are definitions, not run content. At start, Hooks captures each
bound plug-in's bundle bytes and configuration bytes into the snapshot store
beside the rail's definitions and references them by digest from the start entry.
Record §7 run erasure never deletes them; their retention follows Snapshot.
After erasure, including after an interruption, the runner reloads and verifies
the recorder from those captured definitions through Memory/API's loading contract,
without deleted run content. It then requests `recorder_supply` for the final
`erased` candidate using its finalized core body and retained metadata under §3.
This keeps erasure metadata appends independent of new payload storage, as
Record §7 requires. This erasure-safe binding is not an automatic-recovery
guarantee.

If supply for the request fails, deletion does not begin. If supply for
completion fails after deletion, the request remains durable and
completion remains unconfirmed: report `erasure_pending` and the supply reason,
not completed erasure. Retry follows Record §7 without reopening execution.

References in earlier entries remain unchanged. Inspection verifies their
reference shapes and entry chain and reports `content_erased` after completed
erasure; it cannot verify the deleted proof bytes. Pending erasure reports
`erasure_pending`; unexplained missing content reports `content_lost`; unexpected
retained objects under completed erasure report `erasure_inconsistent`, as Record
§7 specifies. An erased signature reference is not evidence that a signature
was verified before deletion. Failed-start erasure retains null position and
never creates a runnable state. Parent erasure does not erase child stores or
an external copy of an anchor/proof; each retains Record §7's separate scope.

## 6. Enumerated fault cases and stop reasons

These fault cases have no implementation tests yet.
For pre-publication faults below, the runner applies §3's stage-specific retained
position and caller-visible stop, with no failed-candidate append. A reason
rejecting supplied content is detail under `recorder_supply_failed`, class
`invalid`; explicit complete verification reports it directly outside supply.
Continuation checks required reads under Record §5, not every earlier member.
Interface incompatibility is checked before supply. Record storage/publication
reasons remain separate, including the visible-publication case below.

| Case | Stop reason and result |
|---|---|
| Unsupported recorder interface | `recorder_interface_unsupported`; no recorder operation or dependent execution/append. |
| Competing contributions to the reserved namespace | `recorder_namespace_conflict` under `recorder_supply_failed`, class `invalid`; no candidate publication. |
| Recorder raises or loses its connection, exceeds the supply bound, omits a response, or returns invalid output | `recorder_supply_failed`, with class `crashed`, `timed out`, `missing response` or `invalid`, respectively; `recorded: false`, original cause and last verified head; no publication, implicit no-contribution or recursion. |
| Missing field/version, wrong type, duplicate key, invalid field name, overlapping map keys, extra envelope/descriptor field or invalid reference shape | `recorder_extension_invalid`; no truncation or core-field replacement. |
| Unknown positive extension version on supply or attached-recorder continuation | `unsupported_recorder_extension`; no execution/append; inspection retains uninterpreted bytes. |
| Combined key count, evidence count, scalar string length or encoded member size exceeds §2 | `recorder_extension_too_large`; no dropped fields. |
| SDK encoding fails for otherwise supplied metadata | `record_encoding_failed` (Record §5); candidate unpublished. |
| Candidate changes after supply | Discard the supplied member and request supply again for the new final candidate; never publish stale fields or move them to another candidate. Failure of the fresh supply uses `recorder_supply_failed`. |
| Evidence head is malformed, another run, mismatched prefix, current, future or self | `recorder_head_reference_invalid`; no evidence-bearing candidate publication. |
| Content capture/publication, entry write, rename or pre-publication flush fails | `record_write_failed` for storage failure, `covering_digest_mismatch` for captured-byte mismatch, or `unsupported_record_format` for an unknown content codec; stop before candidate publication, retaining earlier intents/observations. |
| Entry is visible but directory flush fails | `durability_unknown` (Record §4), candidate identity reported; no success asserted and no automatic reinvocation. |
| Continue has a stale head or unusable required record read | `stale_head` or the required-read error under Record §5; no supply-driven append or step. Complete record-corruption checks remain explicit verification. |
| Erasure supply requests content or returns references/evidence | `recorder_erasure_content_forbidden`; request failure precedes deletion; completion failure leaves `erasure_pending`. |
| Required retained recorder content is missing or altered | Explicit complete verification reports `content_lost` for missing bytes or `covering_digest_mismatch` for altered bytes; no use as verified evidence. Runtime reads stop on unusable required content under Record §5 without re-hashing earlier payloads. Erasure uses §5's statuses. |
| Ordinary blocking callback or cause-notification callback fails | Hooks's `hook_*` reasons apply. Blocking failure prevents dependent publication; notification failure is recorded in the notified cause without suppressing its publication. The final cause candidate still requires recorder supply. |

On recording a pre-existing refusal or halt, the error reports that original
controlled cause alongside the recorder/storage reason. Record/storage error
reporting takes precedence over any assertion that a failure entry was durable.
No private signing failure classification or proof-validation stop is added:
cryptographic validation belongs to the external evidence consumer.

## 7. Tests whose meaning changes and new cases

Record §12 remains the migration inventory. The recorder adds these requirements
to existing test meanings:

| Existing test/source | Future additional assertion |
|---|---|
| `tests/test_rail.py:186`, `test_each_step_records_one_chained_event` | Inspect the unified transition entry: its position and supplied recorder fields appear together, and mutating either breaks its digest. There is no later recorder append. |
| `tests/test_rail.py:275`, `test_a_shall_not_invocation_is_refused_and_takes_no_effect` | Successful refusal supply records its metadata while preserving the pre-invocation position; supply failure returns both reasons and invokes nothing. |
| `tests/test_resume.py:114`, `test_resuming_a_finished_run_changes_nothing` | Inspection returns the existing head without fetching a fresh signature or appending an anchor. |
| `tests/test_end_to_end.py:69,157,193`, integrity/completion, tampered-receipt and preempted-receipt tests | Keep the oracle/receipt semantics assigned to Oracle separate from recorder byte/structure checks; an opaque signature descriptor establishes neither integrity of external custody nor completion. |
| `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt`, `Recorder.oracle`, `Recorder.normalised` | Check original extension bytes and prior-head references before normalization. Rebuild dependent head references in normalized fixtures; do not treat normalized proof bytes as a verified signature. Preserve domain outcomes. |

New tests exercise this enumeration: each §3 entry kind with a valid member;
coexistence with Actions' namespace and unknown namespaces; new scalar names
retained without policy interpretation; `_derived` changes covered by the byte
envelope; each §6 fault; exact limits and one beyond each; no plug-in versus
explicit do-nothing with equal results and no extra entry; transition supply
failure after accepted observation; completion supply failure after intent;
child-refusal attempt with unchanged parent head/entries/position/content;
same-head concurrent continuations using Record/State locks; copy isolation of
returned objects; fresh supply after any candidate change with no fields moved
between candidates; invalid action results using refusal/halt notifications;
blocking failure versus notification failure placement; registration and loading
with `recorder_api_version` equal to integer `1`, distinct from member
`version: 1`, and unsupported interface before supply; each supply failure class
and preserved original cause;
valid earlier-head evidence and latest-head external evidence;
discovery of committed members, descriptors and proof references through
inspection, retained proof reads and unavailable erased proofs, with externally
retained latest-head evidence outside those reads;
well-shaped invalid cryptographic proof accepted only as unverified bytes;
erasure of payload and proof content with retained metadata/chain; failed-start
erasure with null position; interrupted completion supply after deletion,
reloading and verifying the same recorder from captured bundle/configuration
definitions without deleted content or new content capture;
and a crash before publication versus after publication with no later rewrite.

The walking-skeleton comparison is the future exit check through Hooks.
The walking-skeleton prototype has not been run for this interface. Timing,
power-loss persistence, concurrent callbacks and
cryptographic consumer behavior remain unverified implementation behavior.

## 8. Interface dependencies and scope

| Owner | Named interface dependency; boundary |
|---|---|
| Hooks | Registration and selection of the three roles, version checking, ordering, pinned start identities and attachment continuity, with bundle/configuration definitions captured in the snapshot store and referenced by digest at start (§5); bounded `recorder_supply` after the final candidate; explicit no-contribution; ordinary callback failures and the recorder-failure exception. §3 fixes supply timing and §6 owns recorder validation reasons. No head-notification hook is required. |
| Oracle | Oracle verdict and receipt content capture. Its receipt is stored as referenced content here; its schema, verdict, binding and validation are defined there. |
| Memory/API | Published loading contract (bundle format and adapter entry point), inspection read of committed entries with extension members and content references, latest verified head and erasure status, including its verified content read given a run locator and content reference: digest-checked bytes or `content_erased`, `content_lost`, `content_unavailable` (§4). It publishes or references Hooks's operation-scoped capture service, and loads/verifies the recorder from captured definitions for erasure supply (§5). Memory capture request/result semantics, memory-specific failures, read/write/reorganizer behavior and public compatibility belong there; Hooks places start capture before admission callbacks. Recorder append introduces no memory write or reorganizer. |
| Secure runner's private note | Signing scheme, key custody, external anchoring service/protocol, proof verification, effect attestation and automatic crash-safe recovery. This document defines only their open plug-in interface. |

Snapshot §§1, 4–5 supplies captured identity and pre-step fingerprint comparison; State §§4, 6–7
supplies family coordination and resume. Actions §§2–3, 12 supplies deterministic
route selection and its existing evidence member. Environments §§3–4 supplies
launch/gateway reporting, without turning those reports into attestation.
Views §§3–4, as narrowed by Actions §8, still defines the driver and agent
information boundary; extension presence supplies no extra model input.
`SPEC/SPEC-260831-control-surface.md` §§6, 7 and Invocation and adapters remains
background to these contracts.

The exclusions are engine code, secure-runner implementation, a signing scheme,
custody enforcement, anchor verification, memory semantics, oracle/receipt
redesign, new core fields/kinds, new rail operations, deployment and publication.
Consistency with these named interface requirements is unverified.

## 9. Limits

The version-1 envelope uses scalar metadata maps, reference maps and §2's
bounds, with payloads kept in deletable content. An attached recorder must
supply each append or explicitly return no contribution. Failure to annotate
a failure entry stops with a caller-visible reason, without a fabricated halt
(§3).

Earlier-head descriptors and externally retained latest-head evidence receive
structural checks only; there is no separate anchor append kind (§4). Erasure
entries are metadata-only. Proof bytes are deletable; reference metadata
remains, and completion supply failure leaves erasure pending (§5).

The interface, bounds, callbacks, fault behavior and erasure integration are
unverified as runtime behavior.
