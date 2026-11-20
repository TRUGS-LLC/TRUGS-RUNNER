# SPEC — Run record

Adopted by the developer, Arek Starr LLC, 2026-10-03

SDK references mean
`trugs_tools.digest` in trugs-tools 2.2.0.

These runner rules are not yet implemented. The boundary is: **a run never changes its rail**. This specification
uses the identities and binding of
`SPEC/SPEC-261003-snapshot-identity-pinning.md` §1 and §4 without redefining them.

## 1. Existing record format and contract scope

| Existing behavior | Source |
|---|---|
| A run is one JSON document, replaced on commit | `src/executable_trug/rail.py:130–159`: temporary write, file flush/fsync, replace, directory fsync; `STATE_FILE` at :57 is `run.json`. |
| Input and state are inline; observations are overwritten | `rail.py:194–215,426–437,499–506`; §8 enumerates the fields. |
| Two separate chains use non-SDK hashing | `_digest` at `rail.py:75–77`, `_refuse` at :80–100 and transition at :489–500 use hashlib with sorted compact `json.dumps`. |
| Capability stderr is lost | `rail.py:369–437` captures stdout/stderr, parses stdout and stores the return code; it does not retain stderr. `examples/faq-answer/capabilities/ask_worker.py:62–96` also captures a nested worker's stderr without relaying it. |
| Evidence includes mutable files outside the JSON document | `examples/letter-classification/capabilities/dispatch_agent.py:60–63,96–100` writes tickets/transcripts; `result-programs/_receipt.py:34–66` writes receipts and preemption markers. |
| Child directories and reuse depend on the old record | `examples/development-orchestration/capabilities/orchestration_runtime.py:276–328` places role runs under `roles/`, tests `run.json` existence, then reads state and installation identities. |
| Consumers depend on the old shape | The inventory in §12 covers `run.json`, `STATE_FILE`, `read_state`, `commit_state`, `protocol_version`, and field accesses in tests and examples. |

The existing chains do not cover state or archived observations. A consistent
rewrite is undetectable locally, and nested worker diagnostics are lost.

The record contract comprises the format/entry/durability rules in
§2–§5, the diagnostics and erasure rules in §6–§7, the complete field disposition
in §8, compatibility and extension rules in §9–§10, fault cases in §11, and
consumer migration and interface boundaries in §12–§13. Implementation must
demonstrate the §11 cases; they have no implementation tests yet.

## 2. Format, files and versions

The runner allocates a new run directory without replacing an existing run. A
record is an ordered directory log, not a JSON-lines file:

```text
<run>/
  record/
    lock                         # stable inode for advisory flock
    entries/
      00000000000000000000.json   # genesis: start or failed_start
      00000000000000000001.json   # next committed entry
    staging/                     # unpublished entry files
  content/
    objects/<object-id>.blob     # immutable captured bytes, private to this run
    staging/                     # unpublished content objects
    evidence/                    # writable evidence workspace, including tickets
  children/<child-run-id>/        # separate run with this same layout
```

An attempt refused before a child is admitted uses a sibling directory
`<runs>/attempts/<attempt-id>/`, with its own `record/` and `content/`; it is not
placed inside the parent's record or content. The caller receives this locator.
The operator selects the runs directory; no global scan is used to find records.
`record/lock` and staging files are coordination material, not entries. There is
no authoritative mutable `head.json`, `run.json`, or current-state cache in v1.
Complete verification checks the contiguous entry sequence and derives its head.
Start and continue read the current head and compare the supplied head before
using the recorded position. Values loaded within a call are discarded after it.

The closed entry envelope has `format: "executable-trug.run-record"`,
`record_version: 1`, `identity_profile: "trugs-tools/2.2.0:tci1:byte-envelope-v1"`,
and the §3 fields. These constants recur in start, failed_start, step_intent,
observation, transition, refusal, halt, erasure_requested, erased,
and terminal entries. Content reference codecs are `json-utf8-v1`, `raw-bytes-v1` and
`evidence-manifest-v1` (the JSON manifest bytes defined in §7).

`record_version` is independent of today's `protocol_version: 1`
(`rail.py:56,195,233`). That old number jointly labels a state file and a surface;
it is not permission to parse that file as the new record. The new start records
`step_protocol_version` supplied by Actions. Actions owns surface/request/response version
numbers; a record-format change need not change them. The parser requires known
format, record version, identity profile and reference codec. Before invocation,
the runner also requires a supported step protocol.

An unknown value returns `unsupported_record_format`, with encountered format,
version/profile/codec, supported values, run locator and the last verifiable head
(if available). No append or step occurs in that unknown record. The CLI reports
the structured reason and exits nonzero; an API returns the same reason. It does
not reinterpret a higher version as v1. A known version with malformed fields is
`invalid_record_schema`, distinguished from an unknown version. §9 settles legacy
records explicitly.

## 3. Entry schema and state-bearing commits

A committed file contains `canonical_encoding(entry)` without trailing whitespace.
Explicit complete verification rejects duplicate JSON member names and
noncanonical file bytes. Start and continue parse the entries they need for use
without rechecking the whole record. Numbered entries and content objects are
regular files with no symlink traversal or shared hard links. Unexpected names in
`entries/` are malformed layout; unpublished files belong in `staging/`. Explicit
complete verification and erasure check these file kinds before reading or erasing
managed content; runtime reads follow §5. Deletion unlinks encountered links
without following them outside the selected content directory. The common fields
are:

| Field | Rule |
|---|---|
| `format`, `record_version`, `identity_profile` | §2 constants. |
| `run_id` | UUID allocated before admission; stable in this record. Failed attempts receive distinct ids. |
| `seq` | Integer starting at zero, incrementing by one, matching the filename. |
| `previous` | Prior entry's `digest`; null at seq zero. |
| `kind` | One of the enumerated kinds below. |
| `operation_id` | UUID for one caller operation; groups its entries without making a multi-entry transaction. |
| `at` | UTC RFC3339 timestamp recorded at creation; covered even when clocks repeat or go backwards. Sequence defines order. |
| `data` | Closed kind-specific object below. Required nullable fields are present as null. |
| `extensions` | Namespaced metadata object (§10), empty when unused. |
| `digest` | §5 computation on the entry with this field removed. |

An identifier is a run/operation/node/capability id or a controlled reason code;
metadata is a timestamp, counter, status, codec, size, binding or locator. Free
text from a worker, input value, state value, observed response or exception is
content, not metadata. A reference `ref` has exactly `object_id`, `codec`,
`byte_length`, `media_type`. `object_id` uses §5's content-object byte envelope.
The reference does not contain the content itself. Null references mean not
captured/not applicable, never an empty-content substitute.

A `position` object has exactly `cursor`, `phase`, `steps`, `returns`,
`invocations`, `pending_intent`, `pending_observation`, `state_ref`, `halt_reason`,
`halt_node`. Cursor/node keys and counters in `returns`/`invocations` are control
metadata; programme values are in `state_ref`. Pending links name entry digests;
the observation being committed is represented by `pending_observation: "self"`
in that entry and resolves to its digest during replay, avoiding a hash cycle.
Counters and sequence numbers are nonnegative SDK-safe integers; overflow
refuses before append. A position is a complete recorded control position, not a
patch algorithm. A record rooted in `failed_start` has no execution position:
only its `erasure_requested` and `erased` entries carry `position: null`.
Only a failed_start-rooted record may use a null position; position fields in a
start-rooted record contain the object defined above. Failed-start records admit
only terminal summaries and erasure request/completion entries after genesis;
start, step_intent, observation, transition, refusal and halt cannot follow that
genesis. Position-preservation, state-resolution and execution rules below apply
to start-rooted records; failed-start records remain never runnable, with no
cursor, phase, counters, pending links or state fabricated before, during or
after erasure. §8 defines their read result.
State determines permitted state schemas, merges and later resume actions.

| Kind | Required `data` fields and effect |
|---|---|
| `start` | `program`, `step_protocol_version`, `input_ref`, `position`, `parent` (null or §11 relation). Admitted snapshot binding and initial state are durable before invocation. Initial pending links are null. |
| `failed_start` | `attempted_operation`, `candidate` (known snapshot/rail ids and relative rail path, unknown components null), `parent`, `reason_code`, `detail_ref`. Genesis of a failed attempt; creates no runnable position and executes no step. |
| `step_intent` | `node`, `capability`, `capability_bytes_sha256`, `attempt`, `request_ref`, `position`. Position records the incremented invocation count and `pending_intent: "self"`; reader resolves that link as for observation. Durable before starting the process. |
| `observation` | `intent_digest`, `node`, `capability`, `outcome`, `response_ref`, `evidence_manifest_ref`, `diagnostics_ref`, `position`. Accepted observation, full resulting state reference and cleared intent become visible in this single append. Position points to this observation. |
| `transition` | `from`, `to`, `outcome`, `selected`, `observation_digest` (null for a decision), `position`. Commits destination, step count, returning counters and cleared observation together. Terminal destination sets phase terminal in this same entry. |
| `refusal` | `attempted_operation`, `node`, `reason_code`, `detail_ref`, `snapshot_check` (null or below), `intent_digest`, `position`. Permission refusal retains the prior position. The existing snapshot-check fields remain readable; pre-step file differences are reported without an entry. A refused post-invocation result atomically records halted position, clears its resolved intent and retains prior programme state/observation. |
| `halt` | `reason_code`, `node`, `detail_ref`, `intent_digest`, `position`. Records budget/unresolved-invocation/operator halt when not already carried atomically by a refusal. Unresolved invocation remains identifiable through `intent_digest`. |
| `erasure_requested` | `erasure_id`, `scope`, `through_seq`, `through_digest`, `position` (null only for failed_start-rooted records). §7 defines scope, retained failed-start status and the irreversible stop for unfinished work. |
| `erased` | `erasure_id`, `request_digest`, `scope`, `through_seq`, `through_digest`, `deletion_status: "completed"`, `position`. Copies the request position exactly, including null only for failed_start-rooted records. Acknowledges completed content deletion; leaves chain and execution status intact. |
| `terminal` | `cause_digest`, `node`, `status`, `detail_ref`. Summarizes a transition to terminal or a failed_start; no independent control-state mutation. |

The start `program` binding is exactly `snapshot_id`, `snapshot_store`, `rail_path`,
`rail_id`, `rail_l1`, `rail_bytes_sha256`, plus optional descriptive `name`.
`snapshot_store` is the absolute runtime locator required by snapshot §4; it is
not a machine-specific example in this specification. `rail_path` is relative to
snapshot `tree/`. `rail_id = content_address(rail_document)`;
`rail_l1 = digest(rail_document, layer="L1")`; `rail_bytes_sha256` hashes captured
bytes; `snapshot_id = content_address(manifest)`. Run-entry ids are not rail ids.
A failed capture does not fabricate this complete binding or fall back to live
installation paths. Start refusal recording is attempted even without a binding;
if allocating/writing its record fails, the caller gets the capture reason and
`record_write_failed`, with `recorded: false` and no durable head asserted.

The retained `snapshot_check` entry format contains `snapshot_id`, `rail_id`,
`check`, `relative_path`, `json_location`, `expected`, `observed`,
`missing_or_unreadable`; unavailable values are null. Existing refusal entries
keep their metadata and `detail_ref`, with operation and cursor in the common
fields and `node`. This format does not require a new refusal entry for a
captured-file difference. Under Snapshot §5 the runner reports the file and
difference to the caller, invokes no step and commits nothing, preserving head,
cursor, state and pending observation. Section 11 applies the same no-commit
rule to a captured child-file difference.

A terminal summary may be missing after a crash without making a terminal
transition runnable again. Likewise a refusal carrying halted position does not
need a second halt entry to take effect. Terminal summaries are supplementary
appends; crash recovery can report their absence but does not reinvoke a completed step to recreate them. Diagnostic
content is referenced by the completion entry itself (§6).

## 4. Local append protocol and durability

The supported storage boundary is a local Linux filesystem with `flock`, durable
file/directory `fsync`, and atomic no-replace rename (`renameat2`,
`RENAME_NOREPLACE`). Unsupported locking/publication reports
`unsupported_record_storage`; network filesystem coordination is outside v1.
The directory log chooses atomic publication of a complete file because a regular
file `write` with `O_APPEND` can be short or torn and does not implement a head
comparison. One published file is one logical atomic append.

1. A writer opens the stable `record/lock` inode and takes an exclusive flock.
   It never deletes/replaces that lock. Readers take a shared lock when deriving
   a runnable view. The writer holds its lock through validation, content
   publication, invocation if any, and the operation's appends. A subprocess
   does not inherit the lock descriptor. Parent and child use separate locks;
   a child does not acquire its parent's lock. No record API is called recursively
   on the same run from a capability. Acquiring the lock does not establish that
   an interrupted invocation's process or its descendants have exited. Neither
   an unresolved intent nor a halt resolving record state establishes process
   quiescence. Erasure and recovery that would delete or reuse run content refuse
   with `process_quiescence_unknown` while that quiescence is unknown. They may
   proceed only after explicit operator confirmation that the managed processes
   of the interrupted invocation, including descendants, have stopped. This
   process-lifetime prerequisite applies even after the runner's lock is released.
   A failed_start-rooted record has no invocation or managed step descendants,
   so this interrupted-invocation confirmation is inapplicable; its erasure and
   cleanup still require the lock and external-writer quiescence in §7.
2. Under the lock, read the current head and compare the caller's
   `expected_head` (the §5 head tuple, or null for a new record) to the actual
   head. An API call requires it; a CLI operation reads it before attempting the
   lock. A mismatch returns `stale_head`, expected and observed heads. It invokes
   no step and appends nothing to that run. The caller must explicitly reread
   before choosing another operation. The runner does not silently retry a stale
   invocation. Lock contention can wait; the later head comparison still applies.
3. Materialize input/request/state/response/diagnostic/evidence content required
   by the entry. Write to unique staging files, flush/fsync each, publish with
   no-replace rename, fsync `content/objects/`. When reusing an existing id, check
   its bytes and flush the directory before relying on it. An object is durable
   before an entry referencing it is published. Unreferenced objects after a
   crash are retained for inspection or run erasure, not treated as completed work.
4. Construct the entry with the currently locked head as `previous`. Compute its
   digest, write its complete canonical bytes to a unique `record/staging/` file,
   flush and fsync it, then atomically rename without replacement into the next
   numbered slot in `entries/`. Flush both staging and entries directories after
   the move. Directory creation is followed by parent-directory fsync, including
   the new run directory and its parent. No new entry overwrites a numbered slot.
5. After flush success, update this writer's in-memory expected head and return
   the head tuple in §5. For an operation with several appends, repeat steps
   3–5 with its newly committed head. Release flock after the operation stops.
   This serializes a run's invocation, not just its JSON writes; two continuations
   cannot both act on one old position.

Creation uses an exclusive directory allocation. An interrupted allocation with
no genesis is `incomplete_record`, not an invitation for a new start to reuse it.
A failed no-replace publication is an append failure requiring reread and
inspection; the runner does not overwrite the winner. Advisory locks coordinate
cooperating runner instances; same-user processes can bypass them. This is not
confinement.

A process killed before publication may leave a short file in staging. Readers
ignore staging as log material and report `unpublished_tail` in diagnostic
inspection. Cleanup takes the exclusive lock and applies the process-quiescence
prerequisite above before deleting or reusing run content; writer exit alone
is insufficient. Explicit complete verification reports a short/noncanonical numbered final file,
missing sequence slot, invalid digest or broken `previous` as `record_corrupt`,
with sequence, reason and last verified prefix head. During start and continue,
the runner reads the head, position, state and pending observation it needs,
without re-hashing all entries or payloads or re-validating earlier payloads.
If a required read cannot be used, it stops and reports why; it performs no
automatic repair. A deleted
whole suffix is detectable against a caller's saved head, not from a shorter
self-consistent record alone.

Write/flush/rename failure, including ENOSPC, returns `record_write_failed` with
stage and OS code. Before intent publication it runs no capability. After intent,
it leaves unresolved intent unless a completion append became durable. After
rename but before successful directory fsync it reports `durability_unknown`,
including the candidate sequence/digest, rather than success. On reopening, the
runner reads the visible head and required position and content under the lock,
and stops and reports if it cannot use them. It reports whether that candidate was
found; it never retries the capability because an acknowledgement was lost.
The original operation error need not be recordable on a full disk. Error returns
state `recorded: false` or `durability_unknown` accurately; a fabricated refusal
entry would conceal the storage failure.

## 5. Covering digest, SDK verification and limits

Define `B64` as padded standard base64 of bytes, with no line breaks. Define:

```text
byte_id(domain, bytes) = content_address({"domain": domain,
                                         "body_base64": B64(bytes)})
entry_body = entry with the top-level digest member removed
entry.digest = byte_id("executable-trug.run-entry.v1",
                       canonical_encoding(entry_body))
object_id = byte_id("executable-trug.run-content.v1", stored_bytes)
```

Both SDK functions here come from `trugs_tools.digest`. The SDK canonical encoder
provides the common encoding; `content_address` supplies the published TCI label
and digest computation. Passing a byte envelope avoids the SDK's recursive
`_derived` exclusion and `$content_address` projection inside record data and
extensions. Bare digesting of
arbitrary parsed content would lose distinctions. Base64 records bytes, including
non-UTF-8 content, without interpreting that content as a TRUG. The body itself
uses canonical JSON, so representational changes to a numbered file are also
rejected by the canonical-byte check. SDK canonicalization errors are typed
`record_encoding_failed`, before publication.

The covering digest is the final entry digest. Its recursive `previous` links
cover this enumeration: start binding and input reference; failed_start metadata
and detail reference; state references and control positions; intent/request references; archived observation/response and
evidence references; transitions; refusals; halt reasons; diagnostics references;
erasure requests/completions; terminal summaries; timestamps, counters, version
fields and extension metadata in these entries. Content coverage is by digest of
captured bytes, not by placing input/state/prompt text in the log. Uncaptured
external files and effects have no record digest. Evidence workspace changes
between captures are explicitly outside a previously acknowledged head.

For explicit complete record verification, the runner scans genesis through head,
checks filename/sequence, run id and version agreement, schemas and canonical
bytes, recomputes entry addresses, and compares `previous` to the recomputed
predecessor. It recomputes retained content's `object_id` and byte length when
reporting verified bytes. For erased content it reports the §7 erasure status
while checking the reference and chain. It reports chain integrity and content
availability separately. These whole-record checks are not part of runtime reads.

The record is not a TRUG. SDK `verify` compares a TRUG's identity; calling
`verify(entry, entry.digest)` would compare the wrong identity algorithm. This
specification reads “checking with the SDK's verify” and
“its checking uses the SDK's identity and verify” as follows: the runner applies
SDK `verify(rail_document, rail_l1, layer="L1")` when a run is created, alongside
the rail content-address check. During the run it compares captured file names and
sha256 values before each step, as Snapshot §5 specifies. Complete snapshot
verification remains available when a tool explicitly asks for it. Record entries
and content objects are identified with SDK `canonical_encoding` and
`content_address` as defined above. Explicit complete record verification
recomputes those identities and compares the retained head tuple below. Start and
continue read only the record data they need to proceed and stop and report if it
cannot be used; they do not verify the whole record or the payloads of earlier
steps. When another passage in these specifications describes a check on the
captured rail or earlier record entries, it means explicit complete verification
unless it says the check happens at creation or is the fingerprint comparison
before a step; during start and continue, the runner makes only the checks stated
in this section.

Start and continue compare the supplied head, read the recorded position and
resolve the input, state, pending links and gate operands needed to proceed.
They check the current step's input and result under its step protocol, check
state under State §2, and apply the captured gate to its required operands under
Actions §§2–4. They validate each new entry before publication. These checks
do not re-validate the captured rail or earlier payloads. The only captured-file
comparison during execution is the fingerprint comparison before a step in
Snapshot §5; transitions and views make no such comparison.

Start and continue report `chain_integrity: null` (Python `None`) because the
chain was not checked in that call; `true` means explicit complete verification passed.

Successful start, continue, inspection and erasure responses expose
the plain tuple `run_id`, `record_version`, `sequence`, `entry_digest`.
When an operation stops with a durable refusal, its error response exposes the
resulting head too. An operation that appended several entries returns its final
head and the committed sequence interval. The caller can retain that tuple
outside the run directory. For explicit complete verification, a supplied earlier head must match all tuple
fields of the verified prefix at its sequence; a missing prefix, shorter log or mismatch is
`covering_digest_mismatch`. A caller can additionally require exact latest-head
agreement of all tuple fields for compare-and-append (§4).

A change inconsistent with a head held elsewhere is detectable. A consistent
rewrite of entries, referenced content and the locally reported head is not detectable
from that rewritten record alone. Timestamps are recorded clock readings, not
trusted time. Returning heads gives callers something to retain; it supplies no
external anchor or signer. Anchoring and signing belong to the secure runner
through Phase 1b.

## 6. Step diagnostics without outcome changes

The runner captures capability stderr as bytes while draining the process pipes.
It stores a diagnostic JSON object containing `exit_code` (null if no completed
exit), `signal` (null when absent), `timed_out`, `timeout_seconds`, `failure_code`,
`failure_reason`, `stderr_base64`, `stderr_bytes_seen`, `stderr_bytes_kept`,
`stderr_truncated`, `capture_complete`, `failure_reason_bytes_seen`, `failure_reason_bytes_kept`,
`failure_reason_truncated`, `origin` and `intent_digest`. Free-form
failure reasons live in this content object. A signal is distinguished from an
ordinary exit status. Spawn failure and timeout retain the same intent identity.
A killed collector may have no diagnostic object; it reports missing capture,
not empty stderr as success.

V1 keeps the first 1 MiB of stderr and first 16 KiB UTF-8 bytes of failure-reason
text per invocation, marking their separate truncation flags and kept/seen
lengths. If text truncation splits a code point, the stored reason uses the
preceding complete code point. Raw stderr is base64 even when it is valid UTF-8;
a display may decode it with replacement, but that display is not stored identity.
The collector continues draining discarded stderr bytes to avoid pipe deadlock.
`stderr_bytes_seen` is bytes actually drained, not a promise about output never
received. Timeout uses the execution timeout supplied by the step protocol; this
specification does not change the timeout or the stdout outcome parser.

A diagnostic object is published before the observation, refusal or halt that
completes the invocation and references it. An observation uses `diagnostics_ref`;
a refusal or halt uses `detail_ref` directly or a detail object containing
`diagnostics_ref`. Diagnostic linkage and the completed position are published
in that same entry, preserving atomic accepted-observation/state/intent completion.
No separate diagnostic append is needed. If publication fails, §4's unresolved
intent or durability-unknown rules apply; an unreferenced diagnostic object alone
does not establish completion. A timeout/refused result retains its diagnostics
without fabricating an accepted observation.

Diagnostic capture does not replace an authored outcome, create a route, patch
programme state, or reinterpret an otherwise accepted response because its stderr
is nonempty or exit code nonzero. These outcome rules remain the step protocol's.
A storage failure stops progress as §4 specifies; it is not a new rail outcome.

Capturing the outer capability's stderr cannot recover bytes a nested worker
adapter already discarded. The FAQ `ask_worker.py` adapter must forward its
worker stderr and structured failure details to the capability's diagnostic
channel; Actions defines that transport and version. `origin` distinguishes capability
from relayed worker diagnostics; the open runner cannot verify that an adapter
reported a subprocess faithfully. The size rule applies to the combined relayed
stream for that invocation. Prompt/transcript registration belongs in the same
content store (§7). What driver/agent views show is Actions's decision.

## 7. Content custody and erasure

The runner stores the following run content outside the log: input bytes, complete
programme state documents, step requests, observed response payloads and proposed
patches, prompts, transcripts, diagnostic objects, exception detail, evidence
files, tickets and evidence manifests. JSON payloads use the existing stack-safe
JSON codec's UTF-8 byte encoding; their object digest is of those exact bytes.
This preserves deep JSON and large integers without imposing the SDK canonical
encoder's recursion/safe-integer restrictions on programme values. Semantic
validation remains State/Actions's. Log bodies are bounded metadata with SDK-encodable
values; a serialization failure stops the append instead of dropping a field.

Objects are private per run: no shared content hard links or global deduplication.
`content/evidence/` contains writable paths passed to example programs and an
explicit tickets subdirectory. Moving evidence changes today's implicit
`Path(evidence_dir).parent` assumptions; §12 lists consumers. The runner captures
regular evidence files after an invocation, before its observation/refusal
publication, and records a manifest reference. Manifest content lists relative
path, object reference and executable bit, sorted by path; names may themselves
reveal input, so the manifest is content rather than log metadata. Captures copy
bytes and compare size/content again to detect concurrent mutation; unstable
files report `evidence_capture_failed` and stop completion. Symlinks and special
files are refused as evidence inputs. A later evidence edit produces a later
manifest; it never overwrites an object. A crash before capture leaves workspace
files as uncommitted evidence. Background writers outside the runner's control
are not continuously monitored.

The log retains the §3 identifiers, digests and metadata. It does not promise that
metadata is anonymous: rail/node identifiers, time, counters, locators and content
digests can still disclose information. Low-entropy content may be guessed from
its digest. Deleting content is not deletion of those retained values.

The open runner deletes content and
does not encrypt it with a per-run key in this version. There is no runner key to
destroy. Adding key generation, storage, recovery and destruction would add a
security mechanism whose guarantees depend on operator backups and external
copies. D4's per-run-key destruction is not implemented; the open runner's
guarantee is limited to content deletion.
Phase 1b can specify encrypted custody for the secure runner. Unlinking files is
not secure physical-media erasure and cannot remove operator backups, process
memory, model-service copies or exported transcripts.

Erasure is a record-maintenance operation, not a rail-editing tool or an authored
continuation. The execution interface remains start and continue. The runner:

1. Takes the run lock, checks the expected head, and requires an intact known
   record. It waits for the current runner operation and its managed processes,
   including descendants, to finish. After interruption, lock acquisition and
   unresolved intent do not establish their exit: while quiescence is unknown,
   it refuses before deletion or content reuse with `process_quiescence_unknown`.
   It proceeds only after the explicit operator confirmation required by §4.
   Operator-controlled external writers must also be quiescent for a completed
   deletion report. Retrying a pending erasure applies this same prerequisite.
   For a failed_start-rooted record (including a refused-child attempt), no step
   ran and no managed invocation needs process-quiescence confirmation. The lock
   and external-writer quiescence still apply, including after interrupted
   erasure; interruption of deletion alone does not create a step invocation.
2. Appends `erasure_requested`. `scope` is exactly
   `{"run_id": "<this-run>", "content": "entire-run-store"}`. `through_seq` and
   `through_digest` identify the preceding head: replay through it enumerates
   these content references: `start.input_ref`; `failed_start.detail_ref`;
   `step_intent.request_ref`; observation `response_ref`, `evidence_manifest_ref`
   and `diagnostics_ref`; refusal, halt and terminal `detail_ref`; and
   `position.state_ref` in start, step_intent, observation, transition, refusal,
   halt, erasure_requested and erased when their position is non-null. It also
   includes content references in §10 extensions on start, failed_start,
   step_intent, observation, transition, refusal, halt, erasure_requested, erased
   and terminal entries, and references inside content objects (including
   evidence manifests and detail objects containing diagnostics references).
   A failed-start record can hold failed_start/terminal detail references and
   extension references on failed_start, terminal, erasure_requested and erased,
   including references within their content objects; it has no state reference.
   The scope also includes unreferenced objects, staging and
   evidence workspace bytes. This is whole-run content erasure, not selective
   object erasure. For a failed_start-rooted record the request carries
   `position: null` and retains failed-start status without creating execution
   state. For a completed start-rooted run it copies the terminal position.
   For an unfinished running/halted start-rooted run it records
   `phase: "halted"`, `halt_reason: "content_erasure"`, retained cursor and
   `halt_node`, preserving old reference metadata but marking execution permanently
   closed. No later continue can resolve this stop into renewed execution.
3. Deletes `content/objects`, `content/staging`, and `content/evidence` contents,
   flushes the affected directories and their parents, and records deletion
   failures to the caller. The erasure request already prohibits future step
   writes to that content store. It does not delete `record/` or `children/`.
4. Appends `erased`, naming the request, scope and prior head, after deletion and
   flush succeed. A completed run retains terminal status. A stopped unfinished
   run stays closed for content erasure. A failed_start-rooted record carries
   `position: null` in `erased` and remains failed-start, never runnable; its
   genesis and any terminal summary are retained. Retrying erasure resumes the
   same request idempotently and never treats an absent file as proof that the entire deletion
   previously completed.

A crash between deletion and `erased` leaves `erasure_pending`: absence within the
requested scope is authorized but completion is unconfirmed. Retry finishes
remaining deletions and appends `erased`. For a failed_start-rooted record this
retry uses the same request and null position, applies step 1's quiescence rule,
and preserves failed-start status through pending and completed deletion.
An absent object with no covering request is `content_lost`; an absent object under completed erasure is `content_erased`.
A present object under a completed erasure is `erasure_inconsistent`, reported for
inspection, not silently served. The checker can validate the chain after erasure
because it hashes references, not the missing content; it cannot recheck erased
payload bytes. An erasure metadata append requires no new content object.

Children have separate content scope and require their own erasure requests.
Erasing a parent does not erase a child; a child's pending execution and parent
coordination remain State's. The snapshot store holds definitions, not run content.
This operation leaves the snapshot binding and shared definition store intact;
snapshot retention follows the snapshot specification, not run erasure.

## 8. Disposition of today's run.json fields

The inventory below covers start's keys at `rail.py:194–215` and fields later
introduced at :103–111,346–352,426–437,489–506. The position-based mappings
below apply to start-rooted records. A failed_start-rooted record materializes
failed-start status and no execution position (`position: null` in the read
result), with content availability reported separately; it never resolves a
state reference or pending link, including during or after erasure.

| Existing field | New location/derivation |
|---|---|
| `protocol_version` | Explicit record format/version plus independently versioned step protocol (§2); no numeric alias. |
| `run_id` | Common entry field; UUID remains stable. |
| `program.name` | Optional descriptive start binding metadata. |
| `program.path`, `program.install_root` | Replaced for execution by `snapshot_store`, `snapshot_id`, `rail_path`; no live-install resume. |
| `program.source_sha256` | `rail_bytes_sha256`, separately from `rail_id` and `rail_l1`; snapshot manifest identifies captured dependencies. |
| `word` | `start.input_ref` pointing to input content. Actions owns generalized bindings. |
| `state` | Initial `start.position.state_ref`, then complete post-observation state refs; State owns state validation/merge. |
| `cursor`, `phase`, `steps` | Latest position on start/step_intent/observation/transition/refusal/halt/erasure_requested/erased. |
| `returns` | Latest position's node-to-return-count metadata. |
| `observation` | Pending observation link in position; archive in observation entry with response/evidence refs. Null after transition. |
| Observation `node`, `outcome`, `capability`, `digest`, `exit_code`, `evidence`, `at` | Observation metadata, explicitly named capability byte digest from its linked intent, diagnostic object exit code referenced by the observation, response/evidence content, common timestamp. Old capability `digest` is not an entry digest. |
| `events` | Derived sequence-filtered transition entries, not a separate chain. Old `seq`, `from`, `outcome`, `to`, `selected`, `at`, `previous`, `digest` map to transition/common fields; global seq includes non-transition entries. |
| `refusals` | Derived refusal entries. Old `seq`, `node`, `reason`, `at`, `previous`, `digest` map to common fields, controlled reason code and detail content. Old extra `actor`, `capability`, `key`, `data`, `proposed`, `intent` are detail content/intent link; values are not copied inline. |
| `intent` | Pending step_intent digest; its old `node`, `capability`, `digest`, `attempt`, `at` become intent metadata, named capability byte digest and common timestamp. |
| `invocations` | Latest position's node-to-attempt-count metadata, committed with step_intent. |
| `started_at` | Start entry `at`; failed attempt uses failed_start `at`. |
| `halt_reason`, `halt_node` | Latest position's controlled code/node, with detail content in the cause entry. |

For a start-rooted record, start and continue read the latest position and resolve
the state and pending links needed for the operation. They stop and report an
unusable read. Explicit complete verification also checks the log and earlier
payloads. It does not rerun capabilities or recompute programme patches during
record replay. Complete verification checks that position changes match their entry kinds: terminal/erased cannot
change position; ordinary pre-invocation refusal copies it; accepted observation
clears intent and retains cursor; transition clears observation. State semantics,
safe retries and operator resolution are State's. A terminal read is idempotent and
need not append a refusal just for returning its existing position.

## 9. Legacy compatibility

The runner refuses today's `run.json` with `protocol_version: 1` as
`legacy_record_requires_original_runner`, reporting the path, found version and
absence of an authenticated snapshot binding. It leaves the legacy bytes intact,
runs no step and writes no new-format entry into that directory. When both
`run.json` and `record/` are present it reports `ambiguous_record_layout`; it does
not guess which is authoritative. A separate historical inspector may display a
legacy file as unverified, but that does not enable continue.

V1 has no migration command. The old document lacks archived observations,
intermediate state and captured definitions; migration cannot reconstruct them
honestly from live files. To run under the new format the operator explicitly
starts a new run with a new id from an admitted snapshot. It does not represent
that new start as continuation or a history-preserving conversion. This settles
record compatibility/migration delegated by snapshot §4.

## 10. Secure-runner extension space

`extensions` is a JSON object keyed by namespace, with
`org.trugs.secure-runner` reserved for Phase 1b. A namespace's value is metadata
with its own version, identifiers and content references; prompts/transcripts and
other payload bytes remain in the content store. The open runner records and
digests the supplied member without interpreting its policy meaning. A supplied
extension cannot replace the common run id, kind, version, position or digest.
It undergoes the same JSON canonicalization and byte-envelope hashing, including
members named `_derived`, so a changed extension changes the entry id. Unknown
namespaces are retained; an unknown core record version is still refused.
Extension metadata may reference an earlier head; it cannot put a signature of
the entry's own digest inside that entry without a cycle. Phase 1b chooses hook
order, failures, field definitions, anchoring and signatures. This reservation
neither defines those hooks nor provides their security guarantees.

## 11. Fault and concurrency acceptance cases

These fault and concurrency cases have no implementation tests yet.

| Case | Expected runner behavior |
|---|---|
| Two writers continue one head | One holds flock through invocation and completion. The other compares after acquiring it and gets stale_head if the first appended. It neither executes nor adds a stale refusal to the target log. Distinct runs sharing a snapshot have distinct locks/logs. |
| Crash after intent, before observation | Durable intent remains unresolved, even if diagnostics/workspace evidence exist. Next execution attempt halts with invocation_unresolved and does not automatically repeat the capability. State may later define explicitly safe retry/resolution. |
| Runner killed while its capability keeps running, then erasure requested | Acquiring the released flock does not prove process exit. Refuse erasure and recovery that deletes or reuses content with process_quiescence_unknown; leave content intact until the operator explicitly confirms that the interrupted invocation's managed processes and descendants have stopped. Then apply §7, including its expected-head check. |
| Diagnostic capture followed by completion publication failure | The object is published before its observation/refusal/halt reference. Without durable completion, retain unresolved intent or report durability_unknown (§4); do not infer completion from the object or reinvoke merely to restore diagnostics. |
| Crash after observation, before transition | State/observation/cleared intent are one committed entry; continue can use that observation without reinvocation. |
| Crash before terminal summary | Transition's terminal phase or failed_start still closes execution; missing summary does not reopen it. |
| Torn final entry or numbering gap | Staging tail is unpublished; explicit complete verification reports a malformed numbered tail or gap as record_corrupt with the last verified prefix. Runtime reads stop and report when a needed entry cannot be used. No automatic truncation or repair. |
| Content missing | A needed runtime object that is missing stops progress and is reported under §5; runtime reads do not scan unrelated earlier payloads. Explicit complete verification reports content_lost without erasure, erasure_pending for incomplete erasure, or content_erased for completed erasure; the chain can verify without erased payloads. Erasure keeps unfinished execution closed. |
| Covering digest mismatch | Explicit complete verification rejects altered entry/reference/time/extension, inconsistent predecessor, content-byte mismatch, or a prefix inconsistent with a supplied external head tuple. Start and continue compare the supplied current head and read only needed values under §5. A wholly rewritten self-consistent record/head remains the stated limit. |
| Unknown format/version/profile/codec | Structured unsupported_record_format, no mutation, no invocation; unknown step protocol refuses execution separately. |
| Disk full or failed flush | Before intent: no invocation. After intent: unresolved unless completion became durable. After publication with failed directory fsync: durability_unknown, candidate head reported; no automatic reinvocation. |
| Crash during erasure | Durable request closes unfinished execution; retry deletion and append erased. Never label unexplained lost content as erased. |
| Failed-start erasure completes | Exercise a failed_start genesis with detail content, an optional terminal detail object and extension content, including a refused-child attempt. Request and completion carry position: null; delete the whole attempt content store and flush before erased. Retain failed-start status, genesis, summary and reference metadata; no execution state or step is created. Apply §7's lock and external-writer quiescence; managed-step confirmation is inapplicable because no step ran. The separate parent's head, entries, position and content remain unchanged. |
| Failed-start erasure interrupted and retried | Interrupt after erasure_requested, during deletion and after deletion before erased. Report erasure_pending; retry the same request under §7's head/lock and applicable quiescence rules, finish deletion/flush and append erased with position: null. Retain failed-start, never-runnable status throughout; no fabricated halt or terminal execution position. |
| Captured file changed, missing or added | Report its path and difference to the caller; retain head/state/cursor/observation, invoke no step and commit nothing. |
| Failed start | Distinct failed_start genesis, candidate identities when available, no fabricated program binding. Allocation failure is caller-visible even without a record. |
| Parent and successful child | Child has its own genesis/head/content/lock. Its start parent relation is `{run_id, head_digest, declaration_id}` identifying the parent's admitted intent/head and direct pinned child declaration. The child's program binds the parent's captured snapshot id/store and the child's rail_path/rail identities. Parent completion content may reference `{child_run_id, child_head_digest}`; it does not fold future child appends implicitly into its own head. |
| Refused child before admission/reuse | Refusal goes to a separate attempt record outside the parent, with parent run id/head and declaration id as relation metadata. Parent head, entries and position remain unchanged for this failed child request. Re-admission check evidence still has the §3 representation in that attempt record. The caller gets its head/locator. |
| Child already acted then returns typed failure | Child records its own work. The parent may record the observed typed failure according to State; this is not a refusal before admission. No cross-run atomic transaction is asserted. |

The strict `preserve-parent-state` xfail at
`tests/test_frozen_graph.py:116–171` currently detects parent `run.json` changes
after a substituted child is refused by the adapter. The future record assertion
compares parent head and numbered entries before/after a refused child request,
and checks the separate attempt record. It is not satisfied by appending a
parent refusal while preserving just programme values. State must provide a child
admission and journal protocol satisfying these invariants, including coordination
for child admission/reuse. This specification does not choose the ordering of
child checks and parent intent publication or permit rollback of a durable intent.
A changed, missing or added captured file stops the pre-step fingerprint
comparison and is reported to the caller without a commit, under Snapshot §5.
Other child-admission failures retain the separate-attempt rule above.

## 12. Consumer and test migration

In this migration inventory, `R`
means read the verified materialized position and resolved content instead of a
mutable JSON document; retain the test's route/state/outcome assertions. `W`
means replace direct state-file mutation with a test record builder producing a
valid prefix, or inject a malformed prefix when testing corruption. The builder
is test machinery, not a public edit-run interface. `C` means verify the unified
entry chain and returned head tuple rather than separate event/refusal chains.
`E` means resolve captured evidence/content instead of assuming files beside
`run.json`. `S` means use snapshot §8's installed-edit versus snapshot-edit cases.
The named functions below explicitly identify direct and indirect record users.

### 12.1. `tests/test_rail.py`

| Function at base line | Disposition |
|---|---|
| `test_a_run_begins_at_the_entry_the_graph_declares` (:24) | R; retain the named behavior through verified content/position reads. |
| `test_the_surface_offers_only_the_capability_at_the_cursor` (:36) | R; retain the named behavior through verified content/position reads. |
| `test_a_transition_requires_an_observation_first` (:50) | R; retain the named behavior through verified content/position reads. |
| `test_an_observation_node_admits_only_what_was_observed` (:59) | R; retain the named behavior through verified content/position reads. |
| `test_an_unauthored_outcome_is_refused` (:72) | R; retain the named behavior through verified content/position reads. |
| `test_a_decision_node_is_selected_not_executed` (:82) | R, W; use a valid test prefix for injected state; retain typed outcome assertions. |
| `test_a_spent_bound_withdraws_the_returning_outcome` (:97) | R, W; use a valid test prefix for injected state; retain typed outcome assertions. |
| `test_a_capability_returning_an_unauthored_outcome_is_refused` (:117) | R, S; install malformed stub before start, assert refused-result entry and preserved programme state; never rewrite program binding. |
| `test_a_capability_may_not_set_an_undeclared_state_key` (:146) | R, S; install malformed stub before start, assert refused-result entry and preserved programme state; never rewrite program binding. |
| `test_a_capability_substituted_mid_run_is_refused` (:175) | S; installed edits leave snapshot usable, captured edits stop before the next step, report the file and commit nothing. |
| `test_each_step_records_one_chained_event` (:186) | C; one transition per selected route, but global sequence/previous links include intents, observations and refusals; diagnostic objects are referenced by completion entries. |
| `test_a_terminal_cursor_refuses_further_work` (:204) | R, W; use a valid test prefix for injected state; retain typed outcome assertions. |
| `test_a_shall_not_invocation_is_refused_and_takes_no_effect` (:275) | R, C, E; unchanged programme position and no evidence effects, new refusal linked to global head. |
| `test_an_invocation_no_modal_permits_is_refused` (:314) | R, C, E; same permission refusal and unchanged position; compare global refusal entry. |
| `test_a_permitted_invocation_runs` (:333) | R, E; marker captured in evidence manifest, no refusal-kind entry. |
| `test_the_step_budget_halts_the_run` (:345) | R, C; budget halt is durable; transition count remains distinct from global entry count. |

### 12.2. `tests/test_resume.py`

| Function at base line | Disposition |
|---|---|
| `test_a_stalled_run_resumes_from_its_committed_cursor` (:69) | R, C, E; retain committed prefix and observation; count transitions, not total entries; no repeated invocation. |
| `test_resume_needs_an_existing_run` (:105) | Absent remains absent; legacy and incomplete layouts get separate §9/§4 errors. |
| `test_resuming_a_finished_run_changes_nothing` (:114) | R, C; terminal read returns the same head and position without an append. |

### 12.3. `tests/test_end_to_end.py`

| Function at base line | Disposition |
|---|---|
| `test_a_correct_run_reaches_passed` (:33) | R, E; resolve input/state and captured receipts while retaining terminal/correctness assertions. |
| `test_the_local_gate_admits_a_wrong_but_authorized_program` (:45) | R, C, E; retain correctness versus permitted-execution distinction. |
| `test_the_oracle_separates_integrity_from_correctness` (:69) | R, E; preserve separate oracle results; use snapshot/rail reference under Actions and Phase 1b. |
| `test_an_unconfigured_agent_routes_to_the_decision_node` (:96) | R; retain the named behavior through verified content/position reads. |
| `test_the_same_graph_runs_any_word` (:113) | R; retain the named behavior through verified content/position reads. |
| `test_the_worker_is_not_handed_the_oracle_or_the_evidence` (:122) | E; retain prompt disclosure test and register captured prompt as deletable content; view transport remains Actions. |
| `test_a_tampered_receipt_is_refused` (:157) | R, E; preserve receipt check on mutated workspace fixture, additionally detect immutable-object corruption by content digest; Phase 1b owns receipt encoding. |
| `test_the_oracle_reports_a_preempted_receipt` (:193) | R, E; capture marker in a new evidence version, retain preemption outcome; Phase 1b owns receipt envelope. |

### 12.4. `tests/test_faq_answer.py`

| Function at base line | Disposition |
|---|---|
| `test_a_correct_worker_passes_for_every_entry` (:85) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_choice_outside_the_faq_trug_is_refused` (:97) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_wrong_choice_inside_the_faq_trug_is_caught_by_the_oracle` (:138) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_question_the_faq_does_not_hold_does_not_pass` (:155) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_non_string_proposal_is_refused` (:229) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_node_without_the_required_property_is_refused` (:269) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_refused_choice_is_never_acted_on_by_the_rail` (:321) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_a_crash_between_invocation_and_commit_is_never_repeated` (:357) | R, W, C; inject crash at observation publication, not commit_state; retained intent produces unresolved halt without reinvocation. |
| `test_no_capability_runs_past_the_step_budget` (:417) | R, E; retain steps/intent/invocations/observation checks; put invocation marker in writable run evidence with a successful control, per snapshot §8. |
| `test_a_keyless_gate_cannot_let_an_off_faq_choice_through` (:553) | Assert failed_start record and no runnable position/capability; absence of run.json is no longer an admission assertion. |
| `test_a_gated_key_cannot_be_set_by_an_ungated_node` (:569) | R; retain the named behavior through verified content/position reads. |

### 12.5. `tests/test_frozen_graph.py`

| Function at base line | Disposition |
|---|---|
| `test_changed_graph_refuses_every_public_operation` (:68) | S, C; compare installed versus captured edits; before a step, a captured-file difference is reported to the caller without altering the record or programme position. Views and transitions make no snapshot comparison. |
| `test_changed_pinned_dependency_refuses_before_invocation` (:96) | S, C; preserve no-invocation assertion on captured changes; assert the caller report names the path and difference, with no commit and unchanged parent head, entries and position. |
| `test_changed_child_graph_is_refused_before_any_child_starts` (:138) | S; for a captured-child file difference, assert the caller report names the path and difference, with no invocation or commit and unchanged parent head, entries and position, with State state treatment. Other child admission failures retain the §11 separate-attempt rule. |
| `test_transitive_definition_change_must_be_refused_before_use` (:211) | S, C; snapshot §2 declarations remove missing-coverage xfails; captured-file differences stop the pre-step comparison and are reported without a commit, installed edits retain captured behavior. |

### 12.6. `tests/test_development_orchestration.py`

| Function at base line | Disposition |
|---|---|
| `test_every_role_runs_independently` (:392) | R; retain the named behavior through verified content/position reads. |
| `test_each_role_graph_refuses_another_roles_request` (:415) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_rejects_noncompleted_discussion_with_dormant_result` (:439) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_rejects_missing_prior_response_fields` (:467) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_rejects_compound_malformed_latest_declarations` (:513) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_rejects_malformed_response_declarations` (:535) | R; retain the named behavior through verified content/position reads. |
| `test_every_role_graph_rejects_a_malformed_declared_response` (:558) | R; retain the named behavior through verified content/position reads. |
| `test_audited_nonconsuming_declaration_shapes_fail_during_admission` (:599) | R; retain the named behavior through verified content/position reads. |
| `test_every_role_graph_binds_wrapper_role_to_embedded_response_role` (:617) | R; retain the named behavior through verified content/position reads. |
| `test_nonsemantic_declarations_validate_every_roles_typed_result` (:640) | R; retain the named behavior through verified content/position reads. |
| `test_irrelevant_declarations_reject_every_shared_malformed_class` (:672) | R; retain the named behavior through verified content/position reads. |
| `test_unhashable_typed_value_still_reaches_invalid_request` (:711) | R; retain the named behavior through verified content/position reads. |
| `test_valid_irrelevant_declarations_remain_nonsemantic` (:732) | R; retain the named behavior through verified content/position reads. |
| `test_malformed_older_target_declaration_cannot_hide_behind_valid_latest` (:772) | R; retain the named behavior through verified content/position reads. |
| `test_unicode_policy_covers_every_receiving_graph_and_wrapper_role` (:806) | R; retain the named behavior through verified content/position reads. |
| `test_kind_json_rejects_surrogates_in_keys_values_and_nesting` (:836) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_surrogate_declaration_cannot_hide_at_first_middle_or_latest_position` (:865) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_generated_unicode_fixtures_preserve_valid_scalar_json` (:891) | R; retain the named behavior through verified content/position reads. |
| `test_every_pinned_role_graph_admits_deep_valid_json_independent_of_recursion_limit` (:1035) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_every_pinned_role_graph_types_deep_surrogate_keys_and_values` (:1052) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_deep_declared_response_is_admitted_without_recursive_descent` (:1062) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_deep_declared_response_surrogates_reach_invalid_request` (:1078) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_code_graph_and_role_cli_carry_a_deep_response_end_to_end` (:1122) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_pinned_role_graph_types_a_deep_surrogate_response` (:1152) | R, W; use a valid test prefix for injected state; retain typed outcome assertions. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_core_cli_surfaces_deep_role_state_without_recursive_encoding` (:1165) | R; retain the named behavior through verified content/position reads. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_role_cli_normalizes_deep_json_without_recursive_stdlib_calls` (:1198) | R applies only to the valid branch, with deep input/state stored as exact content bytes. The invalid branch remains pre-start CLI validation without record-read migration. Retain both branches' Unicode and stack-safety assertions. |
| `test_composed_capability_returns_json_for_deep_surrogates` (:1255) | Preserve protocol response, evidence-path handling, Unicode and stack-safety assertions. Direct capability invocation creates no run record; no record-read migration. |
| `test_composed_rail_transitions_deep_surrogates_to_a_terminal` (:1279) | R, C; filter transition/refusal entries, retaining outcome and state assertions. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_composed_public_cli_types_surrogates_without_runtime_failure` (:1311) | R, C; filter transition/refusal entries, retaining outcome and state assertions. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_composed_deep_valid_scalar_project_keeps_the_existing_lifecycle` (:1341) | R, C; filter transition/refusal entries, retaining outcome and state assertions. Store deep input/state as exact content bytes; retain Unicode and stack-safety assertions. |
| `test_recommend_context_rejects_malformed_prior_responses` (:1376) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_ignores_valid_noncompleted_discussion_result` (:1409) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_does_not_resurrect_an_older_completed_response` (:1433) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_does_not_skip_a_latest_malformed_response` (:1459) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_uses_only_valid_completed_discussion_facts` (:1477) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_preserves_arbitrary_nonresponse_json` (:1510) | R; retain the named behavior through verified content/position reads. |
| `test_recommend_context_never_reinterprets_generic_domain_objects` (:1564) | R; retain the named behavior through verified content/position reads. |
| `test_composed_run_pauses_for_a_human_after_audit_accept` (:1579) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_explicit_human_acceptance_is_the_only_selected_transition` (:1599) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_paused_composed_run_resumes_with_later_human_disposition` (:1623) | R; retain the named behavior through verified content/position reads. |
| `test_composition_returns_the_same_responses_as_standalone_role_graphs` (:1661) | R; retain the named behavior through verified content/position reads. |
| `test_child_reuse_requires_the_exact_pinned_graph_identity` (:1691) | R, W, S; tamper a child binding in a corruption fixture; compare against parent captured declaration, not live paths/source_sha256. |
| `test_code_reports_each_buildability_failure_without_changes` (:1718) | R; retain the named behavior through verified content/position reads. |
| `test_buildable_code_returns_only_inert_candidate_data` (:1756) | R; retain the named behavior through verified content/position reads. |
| `test_composed_buildability_failure_skips_audit_and_awaits_replan` (:1781) | R; retain the named behavior through verified content/position reads. |
| `test_noncompleted_status_rejects_every_roles_completed_result_at_graph_boundary` (:1856) | R, W; use a valid test prefix for injected state; retain typed outcome assertions. |
| `test_audit_finding_buckets_are_pairwise_disjoint_at_graph_boundary` (:1885) | R, W; use a valid test prefix for injected state; retain typed outcome assertions. |
| `test_malformed_standalone_request_returns_typed_error_without_traceback` (:1914) | Pre-start CLI validation case: retain typed error and no-traceback assertions; no record-read migration. |
| `test_invalid_role_payload_preserves_the_typed_graph_terminal` (:1937) | R; retain the named behavior through verified content/position reads. |
| `test_composed_role_failure_exposes_the_exact_child_error` (:1966) | R, C; filter transition/refusal entries, retaining outcome and state assertions. |
| `test_composed_public_terminal_preserves_every_typed_child_failure` (:1999) | R, W, C; seed child prefix via builder, retain exact typed error and terminal behavior; distinct from pre-admission refusal. |
| `test_audit_refuses_when_independence_is_not_asserted` (:2021) | R; retain the named behavior through verified content/position reads. |
| `test_audit_finds_a_candidate_mismatch` (:2079) | R; retain the named behavior through verified content/position reads. |
| `test_exploration_can_be_skipped_without_changing_later_role_order` (:2134) | R; retain the named behavior through verified content/position reads. |

### 12.7. Fixtures, helpers, parity and other code

| Fixture/helper | Disposition |
|---|---|
| `tests/conftest.py:24–101`: `graph_document`, `pinned_graph`, `working_graph`, `STUBS`, `_HARNESS` | Preserve authored entry/state/outcome fixtures, install declared snapshot DATA files, create real new-format starts; stubs still return protocol responses whose payloads become content. No stub writes a record directly. |
| `tests/test_rail.py`: `_start`, `_repin`, `_set_permission`, `MARKING`, `_refused_without_effect` | Start fixture returns head; mutations happen before snapshot capture; marker uses writable evidence; refusal helper compares programme position separately from new chain entries. |
| `tests/test_resume.py`: `_environment`, `_cli`, `_uninterrupted_steps`, `_stall` | CLI wrappers consume new heads; count transitions; stall at intent/observation boundaries without rewriting a current-state file. |
| `tests/test_end_to_end.py::_run`; `tests/test_faq_answer.py::_run`, `_copy`, `_worker_script`, `_count`, `COUNTING_WORKER` | Materialize verified state/content, copy definitions before start, preserve external invocation counters; move evidence assumptions to the content workspace. |
| `tests/test_faq_answer.py::crash_on_observation` nested fixture | Replace monkeypatch of commit_state with crash before observation entry publication. |
| `tests/test_frozen_graph.py::install`, `prepare`, `invoke`; `preserve_state` parameter and `ParentStateChanged` | Prepare snapshots and new records; installed/captured mutations are separate cases; parent preservation means head/entries unchanged for the child case. |
| `tests/test_development_orchestration.py::_response_graph_terminal` | W: inject response through a valid test prefix/content object instead of overwriting state. |
| `tests/test_development_orchestration.py::_request_graph_terminal`, `_assert_unicode_invalid_request` | R: retain graph terminal/state results using content references, including surrogate failures. |
| `tests/test_development_orchestration.py::_seed_child_failure` | W: build a typed terminal child prefix at its own run id, bind it to parent snapshot and declaration. |
| `tests/test_development_orchestration.py::_run`, `_command`, `_environment`, imported `_run_parent` | Read new CLI materializations and head fields; preserve authored parent/role choices. |
| `tests/test_development_orchestration.py::_deep_context_request`, `_deep_code_request`, `_deep_code_response`, `_nested_json`, `_nested_leaf`, `_composed_project`, `_composed_route_request`, `_ambient_recursion_limit` | Preserve deep content fixtures; encoding into object bytes avoids running SDK recursive canonicalization on programme JSON. |
| `tests/test_program.py::test_the_entry_and_budget_come_from_the_root` (:31) | Keep compilation checks; replace source_sha256 format assertion with snapshot §1 identity fields and separate byte digest. |
| `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt`, `Recorder.command`, `core`, `start`, `development` | Capture CLI result plus ordered entries, content availability, evidence manifests and child/attempt records; do not decode arbitrary blobs as text. |
| `Recorder.oracle` (:202) | Use record existence/verified position, resolve input/state/evidence, and pass snapshot/rail reference per Actions/1b. |
| `Recorder.normalised` (:230), nested `norm`, module `digest` (:114), `decode` (:120) | Validate original entry chain, content bytes and head before normalization; normalize run ids/times/runtime locators, then rebuild byte-envelope ids, references and head tuples in dependency order. Retain deliberate corruption as corruption. Receipt hashing remains separate until 1b. |
| `Recorder.mutate`, `cases`, `exercise`, `CASES` in `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt` | Keep pre-start definition mutation; replace post-start JSON edits with W prefixes/crash injection. Version golden representation explicitly. Do not regenerate silently or equate new entry counts with old event counts. |

Other fixtures supplying request/response dictionaries in the development module
remain payload fixtures: `_reidentify_request`, `_declared_response`,
`_valid_role_response`, `_declaration`, `_set_role_specific_string`,
`_surrogate_declaration`. Their values become content when a graph test uses them;
their role-schema meaning is unchanged. Pure admission, schema, vocabulary and
JSON-codec tests that never create/read a run retain their existing meaning.

The baseline groups at `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt` (`cases`) become:

| Group | Disposition |
|---|---|
| Letter `correct-` with empty word, R, rrr, Strawberry, Blueberry; `wrong`, `unconfigured`, `missing-receipt`, `tampered-receipt`, `preempted-receipt` | R, C, E: version record/content/receipt references; preserve outcome and integrity/correctness distinctions. |
| Letter `resume-cursor`, `resume-observed`, `resume-terminal`, `resume-absent`, `unresolved` | R, W, C: new prefixes and pending intent links; preserve no repeated action and terminal idempotence. |
| Letter `budget`, `forbidden`, `no-permission`, `bad-outcome`, `undeclared-state`, `oracle-unavailable` | R, C: durable refusal/halt with referenced diagnostic content; invalid worker responses stay refused. |
| FAQ `correct-` for reset_password, opening_hours, refund_policy, contact_support; `wrong`, `off-faq`, `unknown`, `non-string`, `missing-property`, `wrong-type`, `ungated-patch`, `budget`, `unresolved`, `oracle-unavailable` | R, W, C: content-backed state and archived observations, retaining gate/oracle results and unresolved-intent behavior. |
| FAQ `malformed-` for keyless, empty-key, no-requires, undeclared-key, misspelt-property, no-properties, properties-not-an-object, empty-type, second-gate-on-the-key, other-edge-to-data, gate-not-to-data, initial-value-not-admitted (`MALFORMED_GATES`, :57–70) | Failed-start record replaces absence of run.json; no invocation or admitted binding. |
| Development `wrong-role-`, `invalid-response-`, `role-`, `unicode-`, for discussion, recommend, propose, feasibility, spec, code, audit | R, C: independent role records/content, preserved typed protocol results. |
| Development `buildability-` for the fixtures enumerated immediately below | R, C: preserve buildability outcomes, encode candidate/check documents as content. |
| Development `pause-resume`, `accept`, `repair`, `stop`, `illegal-owner`, `skip-exploration`, `replan`, `child-failure`, `invalid-project`, `invalid-request`, `invalid-payload`, `audit-refused`, `audit-wrong` | R, W, C: separate child records and head references, preserve authored human decisions and typed failures; pre-admission refusal uses §11 attempt record. |

The buildability fixtures are `contradictory-specifications.json`,
`impossible-frozen-environment.json`, `unavailable-authority.json`,
`unavailable-capability.json`, and `unmeasurable-specification.json` under
`examples/development-orchestration/fixtures/buildability/`.

| Runtime/example module | New meaning |
|---|---|
| `src/executable_trug/rail.py` | `commit_state` is replaced by compare-and-append; explicit inspection materializes verified position/content, while start and continue read needed values under §5; `start`, `execute`, `transition`, `_refuse`, `_halt`, `surface`, `program_of`, `admissible_outcomes` use the §2–§8 record/binding while keeping the semantics defined by their respective contracts. `STATE_FILE` is not the existence test; `PROTOCOL_VERSION` splits into record and step/view versions. |
| `src/executable_trug/cli.py` | `drive` uses the materialized state and head; CLI error/success paths expose heads and distinguish absence, legacy, corruption and unknown version. Actions owns command/view spelling. |
| `examples/development-orchestration/capabilities/orchestration_runtime.py` | `_child_state`, `run_child_role`, `_parent_rail_main` replace run.json probing, roles path construction, installed-identity comparison and evidence-parent inference with explicit child/run locators and captured declarations. Workflow state, requests, responses, traces, review and child error details are content. `prepare_review` still checks its evidence under State/1b. |
| `examples/development-orchestration/development_orchestration/cli.py` | `_run_role`, `_run_parent` use R; compare input content and recorded snapshot identity on reuse. Event output derives transitions, not global entry count; Actions owns public representation. |
| `examples/development-orchestration/capabilities/role_runtime.py` | Requests, returned state/response/error and evidence become referenced payloads. Protocol validation remains here; no new direct record writer. |
| `examples/letter-classification/capabilities/read_character.py`, `advance_index.py` | Continue receiving resolved input/state through the step protocol; emitted evidence/patches become content and observation references. |
| `examples/letter-classification/capabilities/dispatch_agent.py` | Tickets, prompts and transcript use explicit content/evidence workspace paths. Stop deriving tickets from evidence's parent directory. Register prompt/transcript capture and relay nested diagnostics without changing CHOICE handling. |
| `examples/letter-classification/capabilities/check_receipt.py`, `audit/oracle.py` | Resolve evidence workspace/captured files as appropriate; rail/snapshot reference replaces graph_sha256 with Actions/1b. Keep receipt-integrity and correctness checks distinct from record verification. |
| `examples/letter-classification/result-programs/_receipt.py`, `record_r.py`, `record_not_r.py` | Receipt/ticket/preemption paths stay in content custody; registering captured files does not redesign receipt authority or schema, which belongs to 1b. |
| `examples/faq-answer/capabilities/ask_worker.py` | Read resolved input/state; retain prompt/transcript in content, forward worker diagnostics (§6). Its current CHOICE/outcome rules are unchanged here. |
| `examples/faq-answer/audit/oracle.py` | Resolve run input/state for checking; returned evidence is content. Snapshot FAQ definitions remain separate. |
| Letter and FAQ `workers/deterministic_worker.py` | Indirect input users through prompts; preserve CHOICE semantics. Prompt copies owned by the runner use content storage. |

Example entry-point wrappers `development_orchestration/__main__.py`, package
initializers, `schema_validation.py`, and build tools `tools/build_graphs.py` and
`tools/build_fixtures.py` do not become record writers. Authored state/request
fixtures still feed their existing validators. Graph generation needs snapshot
DATA/child declarations as assigned to Snapshot/State; it does not invent a second
record schema. Example READMEs and `tests/baseline/*.json` must describe the new
paths/version when implementation lands.

## 13. Interface boundaries and limits

| Owner | Boundary |
|---|---|
| Snapshot, snapshot specification | Rail identity, snapshot manifest/publication, pinning, the fingerprint comparison before each step and explicit complete verification. The record defines failed-start/refusal representation, covering digest and legacy-record compatibility. |
| State | State schemas/merge, children and reuse, capped fan-out, journal, safe retry, resolution and resume. The record defines atomic recorded positions, a separate child-attempt record and the unchanged-parent invariant. State must provide a child admission and journal protocol satisfying those invariants; sequencing remains its dependency to resolve. |
| Actions | Driver/agent views, input bindings, versioned step protocol, safety rules, authoring commands and diagnostic transport/display. The record defines diagnostics storage/limits without choosing outcome rules or view presentation. |
| Environments | Environment declarations, interpreter/SDK/runner and worker environment, optional isolation and container example. No default confinement is introduced. |
| Phase 1b | Hook points/order/failure behavior, secure recorder field design, external anchoring/signing, oracle and receipt contract, memory interface and published API boundary. |

The directory log uses flock across a runner operation, explicit stale-head
refusal and no automatic repair of a corrupt published tail (§4). It is an
append-only record despite using separate entry files rather than JSONL.
After interruption, explicit operator process-quiescence confirmation is
required before erasure or recovery can delete or reuse content (§4/§7).

SDK verify checks the rail at creation and explicit complete verification
(Snapshot §§1 and 5); SDK canonical_encoding and content_address identify
record entries/content via byte envelopes. Callers retain a plain head tuple,
with the stated consistent-rewrite limit. The record itself is not a TRUG;
a separate TRUG checkpoint would add no integrity beyond comparing the head.

Content deletion uses no open-runner per-run encryption (§7). Metadata remains,
and erasing unfinished-run content permanently stops execution. Per-run-key
custody would require a separate mechanism. Legacy records are refused rather
than migrated (§9); missing history cannot be reconstructed from the old file
or current installation.

The separate child-attempt record (§11) supplies refusal evidence while leaving
the parent unchanged. State defines child admission and journal sequencing.
Stderr/failure-reason capture follows §6's limits; the completing
observation/refusal/halt directly references diagnostics, and nested adapters
must relay diagnostics and register prompts/transcripts with Actions.

## 14. Implementation limits

Atomic record publication, power-loss persistence, process-concurrent
continuation, operator-confirmed process quiescence, disk-full recovery,
nested-diagnostic transport, erasure completion, legacy refusal and consumer
migration are unverified as implemented behavior. They are specified in
§2–§13 and require implementation and fault injection.
