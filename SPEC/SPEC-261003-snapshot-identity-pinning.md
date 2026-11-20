# SPEC — Snapshot, identity and pinning

Adopted by the developer, Arek Starr LLC, 2026-10-03

SDK references name functions in
`trugs_tools.digest`, trugs-tools 2.2.0.

The following runner rules are not yet implemented. The boundary is: **a run never
changes its rail**.

## 1. Identity

The runner records these distinct identities:

| Field | Computation and meaning |
|---|---|
| `rail_id` | `trugs_tools.digest.content_address(document)` on the whole parsed rail document. This names the rail. |
| `rail_l1` | `trugs_tools.digest.digest(document, layer="L1")`, recorded beside `rail_id` for structural comparison. The SDK calls L1 its artifact identity; this field is explicitly L1, not SDK L0. |
| `rail_bytes_sha256` | `sha256:<hex>` over the captured rail bytes, including whitespace. This checks the exact snapshot file. |
| `snapshot_id` | `content_address(manifest)` as defined in §3, identifying the captured rail and file set. |

**Why L1 alone is insufficient.** SDK functions `_edge_set`, `structural_identity`
and `artifact_identity` reduce edges to sorted, deduplicated
`(from_id, to_id, relation)` triples. Edge properties do not reach L0 or L1.
The runner reads continuation `on` and gate `key`, `requires`, `type`
(`src/executable_trug/program.py:222–245`). Swapping the `on` labels on the letter example's continuations changes routing
without changing L0 or L1; `content_address` distinguishes the documents.
Gate properties `key`, `requires` and `type` likewise affect `content_address`
without affecting L0 or L1. Identity comparison does not establish admission
of an altered gate.

**The `_derived` namespace.** `digest` uses `_prepare`; `content_address` calls
`_strip_derived` too. The recursion drops a key named `_derived` at any depth:
root objects, nested objects and objects reached through arrays. The exclusion leaves L0, L1 and `content_address` unchanged for a change
to that member at any of those locations. `canonical_encoding` itself retains
the key. The runner therefore walks the parsed rail's root object, object values and
array elements, and refuses an object member named `_derived` wherever found,
including inside a declared child rail. It reports the JSON location. This chooses
whole-document refusal over a list of fields currently read: the rule remains
stable when a later step protocol reads another field. It concerns JSON member
names, not the same text inside a string, nor opaque dependency bytes.

The runner uses the SDK functions as published, including their content-reference
projection (`_project_content`); it does not implement a second canonicalizer or
resolve content references as file declarations. It reports parsing or SDK
canonicalization failures as admission failures, with the failing rail and reason.
It refuses duplicate JSON object member names, so identity and execution use one
unambiguous parsed document. SDK `verify(document, rail_l1, layer="L1")` checks the
recorded L1; recomputing `content_address` checks `rail_id`. These comparisons
supplement byte checks and do not replace them. Whitespace-only rail edits keep
`rail_id` but change the byte digest and hence the snapshot id.

## 2. Declaring the captured files

The runner recognizes programs as `ENDPOINT` nodes with `properties.path` and
`properties.digest`, and other definition files as `DATA` nodes with those same
properties. The digest remains a byte `sha256:<hex>`. A `DATA` declaration does not
invoke a program, need a gate, or implicitly supply input to a step. This reuses
`is_pinned` and `verify_installed_capabilities`
(`src/executable_trug/admission.py:74–80,131–172`). A gate still has its existing
meaning; `load_program` validates gated data as a TRUG
(`src/executable_trug/program.py:292–351`). An ungated `DATA` file can be text or
Python source.

The declaration obligation covers these definition categories: invoked programs;
programs they invoke by sibling path; imported local modules and package
initializers; prompt/contract text; static data and registry files; child rail
JSON. The runner copies declared paths, not an inferred Python import closure.
A rail author declares transitive local dependencies in that list too. The Python
interpreter, installed SDK and runner packages, and external worker command are
environment resources (§9); run inputs, state, tickets, receipts and other step
outputs live with the run. Those resources are not silently copied as definitions.

The following `DATA` additions close the file-declaration gaps in
`tests/test_frozen_graph.py:175–206`:

| Node id and path | Consumer | Test disposition |
|---|---|---|
| `contract_text`: `CONTRACT.trl` | `examples/letter-classification/capabilities/dispatch_agent.py:37,52` | `letter-prompt` becomes ordinary snapshot coverage. |
| `receipt_helper`: `result-programs/_receipt.py` | `examples/letter-classification/result-programs/record_r.py:12–14` and `record_not_r.py:12–14` | `receipt-helper` becomes ordinary snapshot coverage. |
| `capabilities_package`: `capabilities/__init__.py` | package import at `examples/development-orchestration/capabilities/orchestration_runtime.py:24–29` | `capabilities-package` becomes ordinary snapshot coverage. |

Each added node carries the existing CORE fields, belongs under `programme`, and
appears in that container's `contains`. The existing admission mechanism can pin these declarations; that capability
does not implement the snapshot rules.

The development example currently uses uninvoked `ENDPOINT` nodes
`role_runtime_source` and `role_registry` for this purpose
(`examples/development-orchestration/development-orchestration.trug.json:148–174,954–964`).
The conversion sets those nodes to `DATA` with `metric_level: "BASE_DATA"`
and removes their incoming `DEPENDS_ON` edges from `orchestration_runtime`.
It preserves their `parent_id`, membership in `programme.contains`, and pinned
`properties.path` and `properties.digest`. Keeping those edges would violate
`admission.py:440–445`: an edge ending at `DATA` must be a gate. Existing
`ENDPOINT` declarations remain captured even when no step invokes them.

The following command converts the example's uninvoked definitions to DATA
on a temporary copy and checks admission. Run it from the repository root
with the project's development environment on PATH.

```sh
PYTHONPATH=src python3 - <<'PYTHON'
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from executable_trug.program import load_program

with TemporaryDirectory(prefix="snapshot-conversion-", dir="/tmp") as tmp:
    root = Path(tmp) / "development-orchestration"
    shutil.copytree("examples/development-orchestration", root)
    graph = root / "development-orchestration.trug.json"
    document = json.loads(graph.read_text())
    targets = {"role_runtime_source", "role_registry"}
    for node in document["nodes"]:
        if node["id"] in targets:
            node.update(type="DATA", metric_level="BASE_DATA")
    document["edges"] = [e for e in document["edges"] if not
        (e["relation"] == "DEPENDS_ON" and e["to_id"] in targets)]
    graph.write_text(json.dumps(document))
    load_program(graph, root)
    print("load_program: PASS")
PYTHON
```

**Child declarations.** A parent uses a pinned `DATA` node with
`properties.usage: "child_rail"`, `path`, and byte `digest` for a child it may start.
`usage` is a proposed runner property, not a new CORE noun. Parent and child paths
use the same install root in this version. The runner parses that pinned child,
records its identities, and recursively collects its `ENDPOINT` paths, `DATA`
paths, and marked child rails. It resolves repeated rail paths once and refuses
cyclic child declarations with the cycle reported. It refuses conflicting pins for
one normalized file path. At admission, it validates the entry rail and the child
rails collected this way against the captured tree.

A child's presence through another descendant does not authorize the parent to
start it: the runner selects a child by a direct marked declaration in the
requesting rail's captured document. Thus the parent snapshot contains the child
rail and its dependencies before the parent starts. In the development example,
this means explicit declarations for `role-discussion.trug.json`,
`role-recommend.trug.json`, `role-propose.trug.json`, `role-feasibility.trug.json`,
`role-spec.trug.json`, `role-code.trug.json` and `role-audit.trug.json`.
The registry's own sha256 entries currently drive example-local checks
(`orchestration_runtime.py:101–136`); a registry entry alone is not this declaration.
Issue State defines child start, reuse, state and recording, using these captured
paths and identities rather than rediscovering installed rails.

## 3. Snapshot manifest, store and publication

The runner chooses the store at start from an explicit `snapshot_store` argument
(CLI spelling `--snapshot-store`), otherwise
`$XDG_DATA_HOME/executable-trug/snapshots`, otherwise
`$HOME/.local/share/executable-trug/snapshots`. It treats a relative XDG value as
unset and requires an explicit override to be absolute. It resolves and records
the absolute store path. Instances of the same user with the same configuration
share the store across worktrees and repositories. Continue uses the recorded
store, regardless of changed environment defaults. The store is private to that
user; network-filesystem coordination is outside this local-machine design.

A snapshot has this layout (the paths below `tree/` illustrate the letter rail):

```text
<store>/
  .tmp-<unique-writer>/          # unpublished candidate, same filesystem
  tci1-sha256-<manifest-hash>/
    manifest.json
    tree/
      letter-classification.trug.json
      CONTRACT.trl
      capabilities/read_character.py
      capabilities/dispatch_agent.py
      result-programs/record_r.py
      result-programs/_receipt.py
      ...                      # the remaining manifest entries, at declared paths
```

The manifest is a closed JSON object with these fields:

| Field | Contents |
|---|---|
| `format` | `executable-trug.snapshot.v1` |
| `identity_profile` | `trugs-tools/2.2.0:tci1:content_address+L1` |
| `entry_rail` | normalized install-relative path of the run's starting rail |
| `files` | array sorted by path; entries have exactly `path`, `sha256`, `size`, `executable` |
| `rails` | array sorted by path; entries have exactly `path`, `rail_id`, `rail_l1` |

`files` lists the entry rail, pinned program files, pinned data files, marked child
rails, and their recursively declared files as enumerated in §2. It contains one
entry per normalized path; a rail is also a file entry. `size` is a byte length;
`executable` is a Boolean copied from whether the source has an execute bit, used
to select the final file mode. `rails` lists the entry rail and marked descendants.
The runner derives that set from the captured declarations and checks exact set
agreement with the manifest. Directory entries are implied by file paths.
The manifest excludes itself, its id, timestamps, run ids and source absolute
paths. Those would create a cycle or make identical captures depend on the caller.

The runner writes `manifest.json` as precisely
`trugs_tools.digest.canonical_encoding(manifest)`, without a trailing newline,
and names the snapshot by `trugs_tools.digest.content_address(manifest)`. The
closed schema has no `_derived` field or content-reference objects. It compares
canonical manifest bytes as well as the id when checking an existing snapshot.
The source rail bytes are copied unchanged, not rewritten into canonical JSON.

The runner uses canonical relative POSIX paths: nonempty components, no leading
slash, `.` or `..` component, backslash or NUL. It refuses path collisions,
file/directory conflicts and filesystem aliases that cannot represent the declared
tree distinctly. The entry rail must also lie under the install root. It checks
containment after resolving source symlinks, consistent with
`admission.py:88–101`, then copies the resolved regular file's bytes into the
original declared relative location. It refuses non-regular source targets.

The tree consists of independent file copies. A symlink into the installation
would follow later changes; a symlink into a blob store would make
`Path(__file__).resolve()` locate the blob instead of siblings. A hard link to an
installed file shares its inode, so an in-place write would change the snapshot;
a hard link between snapshots would also couple their corruption. The runner
therefore creates fresh regular files, with link count one, and real directories.
Sibling lookup is used at `dispatch_agent.py:37`, `record_r.py:12` and
`orchestration_runtime.py:24–29` in the example paths cited in §2.

**Write protocol.** The runner performs these operations in order:

1. Read one opened entry-rail file into bytes once; parse that buffer. Allocate a
   uniquely named temporary directory inside the store. Capture declared files
   into `tree/`, hashing the actual copied bytes and comparing them with the rail
   pins. Read child documents from their captured bytes. A source edit during a
   copy yields either bytes matching the selected pin or a refused capture.
2. Derive the manifest from the captured files, compute identities, and run CORE
   validation, composition and admission on the captured entry and child rails.
   Resolve program and gated-data paths against `tree/`. A capture failure returns
   a start refusal and removes this writer's temporary directory where possible.
3. Write and flush the canonical manifest and file contents. Set directories to
   `0555`, non-executable files and the manifest to `0444`, and executable files
   to `0555`; flush file metadata and directory entries. Recheck the candidate.
4. Publish to the snapshot id with an atomic no-replace rename (on Linux,
   `renameat2` with `RENAME_NOREPLACE`). A plain directory rename can replace an
   existing empty directory; an existence check followed by rename is not used.
   If the filesystem does not support atomic no-replace rename, start refuses
   rather than falling back. Flush the store directory before reporting
   publication durable.
5. If another writer already published that id, verify its canonical manifest,
   byte digests, paths, file kinds and read-only modes against the candidate.
   On a match, flush the store directory before treating the reused snapshot as
   durable: it may be visible after the winner's rename but before its flush.
   This flush also applies to a later start reusing a previously published id.
   Remove this writer's temporary tree, restoring owner-write permission on its
   own private tree before deletion. On a mismatch, refuse with the existing id
   and reason; leave the existing directory for inspection and clean only this
   writer's private tree with the same permission restoration. The loser never
   repairs the winner in place.

A process crash before rename leaves at most an unpublished `.tmp-<unique-writer>`
tree. Readers select snapshot-id directories, never temporary ones. A crash after
rename can leave an unused complete snapshot. A filesystem error while making
publication durable is a failed start, even if the directory is visible; a later
start must verify it. Recovery removes abandoned temporary trees only after the
writer is known to have exited; age alone is insufficient.

The runner launches Python step programs with bytecode writing disabled (`-B` and
`PYTHONDONTWRITEBYTECODE=1`, inherited by ordinary Python descendants). It uses
`tree/` as the definition root and working directory, removes live-install search
paths it would otherwise supply, and places run data outside the snapshot. It
compares the captured file list before each step, including added `__pycache__` files. Read-only
modes are an operating convention, not confinement against the same user or a
program changing permissions. The runner does not promise that a program cannot
change a file between checking and using it; optional isolation belongs to Environments.

**Retention.** The runner retains published snapshots by default and performs no
automatic eviction. An offline removal procedure may remove one only after store
users have stopped starts and continues, unfinished runs referencing it have
finished or been explicitly abandoned, and the operator responsible for the
completed run has released its retention requirement. That procedure must account for run directories
outside the store; a local directory scan alone is insufficient evidence. If the
references cannot be established, the procedure retains the snapshot. This
conservative policy needs neither an age-based collector nor a new run command.
Only after those retention conditions hold does the offline procedure restore
owner-write permission on the tree selected for deletion and remove it. A
published snapshot that is retained is never made writable.

## 4. Start and record fields

Start captures and admits the snapshot under §3, verifies the published copy, and
then durably records the binding before a step executes. A failed capture starts
no step. The runner does not fall back to an installed file when a snapshot is
missing or unreadable. Resume/continue uses the binding originally recorded.

The logical `program` binding contains `snapshot_id`, `snapshot_store` (absolute),
`rail_path` (relative to `tree/`), `rail_id`, `rail_l1`, and
`rail_bytes_sha256`. These are sufficient to locate the rail and compare its
manifest entry. Its `name` can remain descriptive. Original installation paths
may be recorded as provenance, but are not execution locations. Child bindings
must resolve to rail entries already in the parent's snapshot (§2); State chooses
how their run records refer to or retain that snapshot.

Today the binding is `program.path`, `program.install_root`,
`program.source_sha256` (`src/executable_trug/rail.py:197–202`), and compilation
stores `Program.source_sha256` (`program.py:110,349–351`). The design replaces the
path/root binding with the snapshot locator, and separates the old source digest
into canonical identity fields and the explicitly byte-valued field above.

Requests currently send `graph_sha256` (`rail.py:332–340`); tickets copy the
request (`examples/letter-classification/capabilities/dispatch_agent.py:60–63`);
receipts copy that field (`result-programs/_receipt.py:34–42`), checked by
`capabilities/check_receipt.py:47` and `audit/oracle.py:49` in that example.
The new semantic reference is `rail_id` together with `snapshot_id`; the runner
keeps `rail_l1` and `rail_bytes_sha256` in its binding. A TCI label is not placed
in a field named `graph_sha256`. Issue Actions defines the versioned request spelling;
1b defines the oracle/receipt envelope. Their migration must distinguish the new
reference from the old byte digest. Receipt digests and record chain digests
covering changed fields will consequently change; their algorithms and covering
log belong to Record and 1b. Legacy records require an explicit version/migration
decision there; the runner does not silently resume them against live files.

## 5. Fingerprint comparison before a step

When another passage in these specifications describes a check on the captured
rail or earlier record entries, it means explicit complete verification unless
it says the check happens at creation or is the fingerprint comparison before
a step; during start and continue, the runner makes only the checks stated in
this section.

When a run is created, the runner validates the rail and captures its files as
specified in §§2–4. It loads the captured rail for use once within each start or
continue call. During the run it uses those declarations without validating the
rail again.

Before invoking each step, including the first and a resumed step, the runner
compares the captured file list and each file's sha256 with the manifest recorded
at creation. This comparison reads file names and bytes; it performs no rail
parsing or validation and no file-type, mode or link-count checks. It makes no
snapshot comparison before committing a transition or serving a view.

If a captured file changed, is missing or was added, the runner stops and reports
the affected relative path and how it differs, with the expected and observed
fingerprints when available or the missing/unreadable reason. It invokes no step
and commits nothing. The head, cursor, programme state and pending observation
remain unchanged. It uses the captured files; an installed-source edit does not
change this comparison, and the runner does not repair the snapshot from it.
A rail byte change, including whitespace, is a changed file even when its SDK
identity is unchanged.

Complete snapshot verification remains available as an explicit operation for
tools that request it. Creation validation and build-time pinning are unchanged.

## 6. Build-time pinning

`pin` remains a build-time operation on the installed rail. It computes byte
sha256 values for `ENDPOINT` declarations and `DATA` declarations with paths,
including marked child rails, and writes `properties.digest`. It writes no
snapshot and does not consult unfinished runs to decide whether to pin.
Descendant rails are pinned before their parents; a pin of a parent alone does
not rewrite a child. The run interface remains start and continue.

Today `pin_graph` uses in-place `write_text`
(`src/executable_trug/pin.py:27–54`). The specified writer serializes a complete
updated rail to a unique temporary regular file in the rail's directory, flushes
it, atomically replaces the rail pathname, and flushes the parent directory.
An unsuccessful pre-replace write leaves the old rail intact and cleans its own
temporary file when possible. A start opens and reads the rail once, so a race
with this writer selects the complete old document or the complete new one.

This is atomic rail publication, not a transaction over source dependencies.
If selected pins do not match the bytes being captured, start refuses and can be
retried after the build finishes. Simultaneous pin writers publish complete
versions, with the last replacement selecting the next start's candidate; merging
concurrent author edits is outside this operation. Re-pinning changed content
produces a new captured version for new runs. Re-pinning identical bytes may
reuse the same content address; an existing run retains its original binding.

## 7. Concurrency and fault acceptance cases

These snapshot fault and concurrency requirements have no implementation tests yet.

| Case | Expected runner behavior |
|---|---|
| Several instances run one rail while it is re-pinned | Existing runs continue using their captured bytes and identities. A new run captures the selected newly pinned version or reports a pin mismatch during a concurrent build. Distinct versions coexist; identical captures share the verified id. |
| Two instances write the same snapshot concurrently | Separate temporary trees; one atomic publication wins. The loser checks the published manifest and tree and uses it only on an exact match. Both runs retain independent run records. |
| Writer crashes mid-write | Readers ignore the temporary tree. Recovery cleans it after establishing writer exit. A completed publication left without a run remains a valid reusable snapshot after verification. |
| Snapshot changed after publication | Before the next step, compare captured file names and sha256 values. A changed, missing or added file stops the run with its path and difference, invokes no step and commits nothing. An unchanged snapshot proceeds, including after resume. Views and transitions make no snapshot comparison. |
| Declared file missing at start | Capture refuses with declaring rail, node and path; no step starts. Include a direct program, ungated data and a child dependency. |
| Step reads an undeclared file | The file is absent from the captured tree; a sibling lookup that requires it fails and the step's error is reported through the step protocol. The runner supplies no live-install fallback. An absolute-path or environment-based read outside the tree can still succeed; the open runner does not detect arbitrary reads. Declaration completeness is an author obligation, not a confinement guarantee. |
| Store unwritable or full | Start reports the failing allocation/write/flush/publication and runs no step. It cleans its own candidate when possible, preserves published snapshots, and permits retry after capacity/permissions are restored. Continuing a retained readable snapshot needs no new snapshot write; run-record write failures still stop progress. |
| Start races atomic `pin` | Start sees a complete old or new rail. Captured files must match that version's pins; otherwise it refuses. It never combines a later reopened rail with the earlier document's pins. |
| Existing id has a different manifest or damaged tree | Creation and explicit complete verification refuse the id with diagnostics, leaving inspection/removal to the offline procedure. During a run, required loads and the pre-step fingerprint comparison follow §5. |
| Removal races an active run or start | The removal procedure is inadmissible under §3's offline policy. If an external deletion nevertheless occurs, the next check reports the missing snapshot; the runner does not switch versions. |

## 8. Behavior and test migration

At the base, `program_of` reloads installed paths and compares source bytes
(`src/executable_trug/rail.py:163–177`); `load_program` checks installed pins.
The specified behavior continues on the snapshot after an installed definition
changes and refuses a changed snapshot. The following functions need explicit
migration.

| Existing test function | Future meaning |
|---|---|
| `tests/test_frozen_graph.py::test_changed_graph_refuses_every_public_operation` | Split installed-rail edits from captured-rail edits across letter, FAQ and development. Captured edits stop `execute` at the pre-step fingerprint comparison with a caller report and no commit; `surface` and `transition` make no comparison. Keep the whitespace probe; compare both SDK and byte identities. |
| `tests/test_frozen_graph.py::test_changed_pinned_dependency_refuses_before_invocation` | Split installed-file edits from snapshot-file edits. Cover the existing target list: FAQ data, FAQ worker capability, letter reader, letter result program, role registry and role runtime. Only the snapshot variant retains the no-subprocess expectation. |
| `tests/test_frozen_graph.py::test_changed_child_graph_is_refused_before_any_child_starts` | Installed child edits leave the captured child usable; snapshot child edits stop the run at the fingerprint comparison before the adapter or child runs, with no commit. Cover discussion, recommend, propose, feasibility, spec, code and audit. The `preserve-parent-state` strict xfail's record/state contract goes to Record/State. |
| `tests/test_frozen_graph.py::test_transitive_definition_change_must_be_refused_before_use` | Remove the strict-xfail marks for `letter-prompt`, `receipt-helper`, `capabilities-package`. Missing/mismatched declared files refuse start; installed edits after start use original snapshot bytes; snapshot edits refuse before use. Probe markers must distinguish original execution from changed-definition execution. |
| `tests/test_rail.py::test_a_capability_substituted_mid_run_is_refused` | Installed reader edits leave the run usable; changing the captured reader refuses. |
| `tests/test_rail.py::test_a_capability_returning_an_unauthored_outcome_is_refused` and `test_a_capability_may_not_set_an_undeclared_state_key` | Install and pin the malformed-response stubs before start. Do not overwrite a started run's identity to point at an edited installation. Preserve the outcome/state-key refusal assertions. |
| `tests/test_faq_answer.py::test_no_capability_runs_past_the_step_budget` (`:417–450`) | The injected oracle currently writes beside `__file__`, while the assertion checks the installed oracle directory; snapshot execution would target a read-only tree and check the wrong location. Move the marker into run evidence or another explicitly writable location outside the snapshot, and assert against that same location. Keep the budget-refusal, halt state, step count, observation, intent and invocation assertions. Add a permitted-invocation control that successfully writes and detects the marker, proving the marker mechanism works. |
| `tests/test_program.py::test_the_entry_and_budget_come_from_the_root` | Retain entry/budget assertions; replace the sole `source_sha256` format assertion with SDK rail identities plus a separately named byte digest. |
| `tests/test_development_orchestration.py::test_child_reuse_requires_the_exact_pinned_graph_identity` | With State, tamper the recorded snapshot/rail binding and check reuse refusal against the parent's captured declaration; stop treating installed path plus `source_sha256` as the binding. |
| `tests/test_end_to_end.py::test_the_oracle_separates_integrity_from_correctness`, `test_a_tampered_receipt_is_refused`, `test_the_oracle_reports_a_preempted_receipt` | Update request/receipt identity fixtures with Actions/1b; preserve their distinct integrity and correctness outcomes. |
| Baseline representation and case groups | Review and version the baseline by the case groups below; normalize store paths without erasing identity comparisons or broken chains. Add explicit installed-edit and snapshot-edit scenarios. |

Fixtures `pinned_graph` and `working_graph` in `tests/conftest.py:28–101` currently
materialize `ENDPOINT` nodes only. They must install the newly declared `DATA`
files too; admission should not be relaxed to retain incomplete fixtures.
Pre-start substituted-file admission tests retain their refusal meaning
(`tests/test_admission.py:69`, `tests/test_faq_answer.py:166`).

**Parity groups.** `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt` (`cases`) enumerates these groups;
its `exercise` function at `:369–599` supplies their scenarios. The checked-in
records are `tests/baseline/*.json`.

| Group | Expected migration |
|---|---|
| `letter-correct-*`; letter `wrong`, `unconfigured`, `missing-receipt`, `tampered-receipt`, `preempted-receipt` | Snapshot locator and rail references replace installation/byte-only fields in records, requests, tickets and receipts. Preserve outcomes and receipt-integrity distinctions; recompute dependent digests. |
| Letter `resume-cursor`, `resume-observed`, `resume-terminal`, `resume-absent`, `unresolved` | Resume uses the recorded snapshot. Preserve absent-run and unresolved-invocation behavior while Record/State settle the record/journal form. |
| Letter `budget`, `forbidden`, `no-permission`, `bad-outcome`, `undeclared-state`, `oracle-unavailable` | Pre-start mutations still define the test candidate. Preserve budget, permission, outcome, state-key and oracle behavior with snapshot bindings. |
| `faq-correct-*`; FAQ `wrong`, `off-faq`, `unknown`, `non-string`, `missing-property`, `wrong-type`, `ungated-patch`, `budget`, `unresolved`, `oracle-unavailable` | Capture the pinned FAQ data and programs. Preserve gate/oracle outcomes; migrate identities and record paths. |
| `faq-malformed-*` | Preserve the admission refusal for the variants enumerated in `MALFORMED_GATES` (`tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt`); adjust only location/diagnostic representation where snapshot capture changes it. |
| `development-wrong-role-*`, `development-invalid-response-*`, `development-role-*`, `development-unicode-*`, `development-buildability-*` | Preserve role protocol outcomes; use captured role rails and migrate child bindings with State. The role and fixture enumerations are in `cases()`. |
| Development `pause-resume`, `accept`, `repair`, `stop`, `illegal-owner`, `skip-exploration`, `replan`, `child-failure`, `invalid-project`, `invalid-request`, `invalid-payload`, `audit-refused`, `audit-wrong` | Preserve authored workflow choices and typed failures; migrate parent/child snapshot references and record digests with Record/State. |

The existing parity scenarios do **not** substitute an installed definition after
start: `Recorder.mutate` changes definitions before starting, while post-start
changes in `exercise` affect run state or receipts. Thus the frozen-graph tests
carry the direct behavioral reversal; the current parity baseline primarily
changes identity/path representation. New parity scenarios must demonstrate that
reversal rather than relabeling an unrelated failure as a snapshot test.

## 9. Interface boundaries and limits

| Owner | Work left there |
|---|---|
| Record | Append-only run record, covering digest, failed-start/refusal representation, record compatibility and migration. |
| State | State, child start/reuse and records, capped fan-out, journal/resume; the `preserve-parent-state` child-refusal strict xfail. |
| Actions | Driver/agent views, input bindings, step request/response protocol, diagnostics; versioned use of the rail/snapshot reference. |
| Environments | Environment specification, interpreter/SDK/runner packages and worker command, optional isolation, container-per-instance example. |
| Phase 1b | Hook points and order, hook failures, recorder additions, oracle/receipt contract, memory interface, published API boundary. |

The rail is named by `content_address` of the whole parsed document, with L1
alongside for structural comparison and byte sha256 for snapshot checks (§1).
L1 alone loses routing/gate properties and cannot name the runner's behavior
adequately. Changing the SDK's L0/L1 rules is outside this specification.
Whole-document `_derived` refusal is the admission rule.

Non-invoked definitions and marked child rails use `DATA` declarations and
recursive capture under one install root, with the undeclared-read limitation
in §§2 and 7. A registry remains data, not a hidden declaration language.
The store is shared per user, with an explicit override, retain-by-default and
offline-only removal (§3). Automatic collection and cross-machine stores
require a separate design.

**Implementation limits.** Snapshot publication, crash durability, concurrent
writers, the retention procedure and field migration are unverified as
implemented behavior.
