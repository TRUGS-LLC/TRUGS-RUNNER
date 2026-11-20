# SPEC — State, child rails, fan-out and the step journal

Adopted by the developer, Arek Starr LLC, 2026-10-03

These are runner rules. The boundary is: **a run never changes its
rail**. The open runner follows its captured rail in ordinary operation. On a
failure it stops and reports the reason. It can resume from a readable recorded
position after a normal stop or crash, but does not promise automatic repair of
inconsistent records or partly completed work. Crash-safe recovery from failures
belongs to the secure runner. Each run uses its own snapshot; native children come
only from rails declared in that run's captured rail. Fan-out is capped, a refused
child leaves the parent unchanged before admission, and a step without a
safe-to-repeat declaration is never automatically invoked again. “Record” below
means `SPEC/SPEC-261003-run-record.md`; “Snapshot” means
`SPEC/SPEC-261003-snapshot-identity-pinning.md`. Their entry envelopes, positions,
identities, content references, failed attempts and snapshot bindings are used
unchanged. Family advancement uses the root lock as specified here. This document
supplies the semantics they assigned to State.

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| Root state contains initial values, without per-key schemas or merge declarations | `src/executable_trug/program.py:167–171`; `rail.py:194–215`. |
| A capability patch replaces named top-level values | `src/executable_trug/rail.py:393–427`; `{**state, **patch}` is a shallow merge. |
| Gates constrain proposed ids using pinned data | `rail.py:112–127,400–424`; initial non-null values are checked in `admission.py:495–529`. |
| Children are example-local, sequential role runs under `roles/` | `examples/development-orchestration/capabilities/orchestration_runtime.py:284–328,437–490`; the parent capability calls start/drive itself. The runner modules `rail.py`, `program.py` and `cli.py` contain no native child/fan-out operation. |
| An unresolved invocation halts and is not repeated | `rail.py:293–304`; `tests/test_faq_answer.py:357–414`. |
| A decision is selected by the driver through transition | `rail.py:283–286,444–507`; `src/executable_trug/cli.py:35–72`. |
| Refusing a substituted child changes the parent today | `tests/test_frozen_graph.py:121–135,138–167`; the `preserve-parent-state` strict xfail covers this behavior. |

The contract comprises state checks (§2), child admission/reuse and budget
rules (§§3–4), fan-out (§5), journal/continue (§§6–7), fault cases (§8), and
migration and interface boundaries (§§9–11). These rules have no implementation
tests yet.

## 2. State declarations, checks and atomic merge

Retain root `properties.state` as the initial-value map. Add
`properties.state_rules`, with exactly the same key set; a rule has `schema` and
`merge`. Missing rules are an admission error, rather than inferring types from
null or an empty list. For example:

```json
{
  "state": {"selected_id": null, "results": []},
  "state_rules": {
    "selected_id": {
      "schema": {"type": ["null", "string"]}, "merge": "replace"
    },
    "results": {"schema": {"type": "array"}, "merge": "append"}
  }
}
```

Use a deliberately small JSON Schema form, checked with the existing
`jsonschema` dependency and Draft 2020-12 semantics. Its keyword enumeration is
`type`, `enum`, `items`, `minItems`, `maxItems`. `type` is required and names a
JSON type or a nonempty list of distinct JSON types: null, boolean, integer,
number, string, array, object. `enum` is a nonempty array of scalar JSON values;
`items` is another schema in this form; array bounds are nonnegative integers.
An array-specific keyword requires `type: "array"`. Unknown keywords, references,
external schema retrieval and an incompatible bound pair fail admission. Scalar
enums use JSON Schema equality, including its distinction between Boolean and
number. Values use the existing JSON codec, including its Unicode policy.

Validate with an explicit work stack: validate the current value against the
local schema with `items` removed using Draft202012Validator, then enqueue array
elements with their item schema. Object schemas check type without descending
into arbitrary domain objects; domain structure stays with the step's existing
protocol validator. This avoids a new general schema language and preserves the
example's deep-JSON behavior. A full recursive schema dialect adds references, remote resources and
recursive validation that these state rules do not require. A bare inferred type would lose authored enums and array
item checks. This limited dialect does not provide full JSON Schema support.

The merge enumeration is:

| Rule | Meaning and reason |
|---|---|
| `replace` | Replace the whole named value. Omitted keys retain their values; null is a value, not deletion. Preserves today's shallow patch behavior, including whole-object workflow replacement. |
| `append` | Require `type: "array"`; concatenate the old array and the proposed array in order. Check proposed items, then check the resulting array including bounds. Useful for an ordered child-result batch without a custom reducer. |

Object deep-merge, arithmetic accumulation, deletion and set union are outside
this version. The runner builds a candidate state in memory, validates it, then
publishes its complete `state_ref` with the observation. A rejected patch applies
no portion of that candidate. Empty patches are valid; unknown keys and nonobject
patches are errors, including false, zero and null rather than silently treating
them as empty. A missing patch field means an empty patch.

Checks occur at these boundaries:

1. Rail admission validates rule syntax, key-set equality, initial values and
   existing gate declarations. Invalid start produces `failed_start`; it does
   not create an execution position.
2. Continue classifies the cursor from the captured rail's `runner_operation`
   marker, loaded through the start binding, before resolving state or
   descriptor content (§4). If the parent rail bytes are unavailable, it uses
   a snapshot-load or Record content error and stops without a commit or
   guessing the operation. For an ordinary node or a transition, it then checks recorded
   state before acting.
   Missing/corrupt content follows Record's errors; a well-formed value that
   violates its captured rule returns `state_invalid`, with a position-preserving
   parent `refusal` when the record is writable. A native child or fan-out request
   instead puts a state-rule failure in its separate attempt (§4). Neither path
   attempts to repair state.
3. Completion checks declared keys, gate writer authority, proposed values,
   merge operands and complete candidate values before publishing observation.
   It records a post-invocation `refusal` with reason `state_result_invalid`,
   links the resolved intent, clears that intent, retains prior state and pending
   observation, and sets halted position. Details contain key, schema location,
   failing value and diagnostics through `detail_ref`, not inline record values.
4. A native child join uses the same completion path. Replay uses the committed
   full state, rather than applying the patch a second time.

“Must be one of these ids” has two sources: a fixed authored string `enum`, or
existing `SUBJECT_TO` gates selecting ids from captured pinned DATA by `requires`
and optional `type`. Gates remain in force alongside the schema; the runner
intersects their checks. A gated key uses `replace`, with string or nullable-string
schema. Initial null may represent no selection, as today; a proposed gate value
must be a string in its captured choices. A step without that key's gate cannot
write it. Different gates on different steps keep their current per-step meaning;
initial non-null values satisfy the gates that constrain the key. Before each step, the runner compares the captured data files
with their recorded sha256 values under Snapshot §5. Native joins receive no special gate bypass.

## 3. Native child operation and identities

Choose a runner-native operation, with no capability-callable child API. An
ordinary capability can prepare child input in state; an authored later node
performs the child operation. This puts admission before the parent intent and
avoids recursive access to a parent's locked record from its subprocess.

The executing node retains its authored capability and permission edges. Its
ENDPOINT adds `properties.runner_operation`, with value `child` or `fan_out`,
and keeps a pinned `path` and byte `digest`. That file is a JSON operation
descriptor, captured as the ENDPOINT's definition. The runner interprets it,
rather than spawning it; `step_intent.capability` names that ENDPOINT and
`capability_bytes_sha256` names those descriptor bytes. Continue derives the
marker from the captured rail bytes identified by the existing `start.program`
binding; it adds no field to Record's closed `start` data. No invented
capability id, null byte digest or extra entry kind is needed.
Unsupported operation values or malformed descriptors fail admission. Actions owns
protocol encoding around this operation, not its admission ordering.

A child descriptor has `declaration_id`, `input_key`, `result_key`,
`success_outcome`, `failure_outcome`, `success_terminals`. These names resolve in
the parent state, parent routes and child terminal nodes at rail admission.
`input_key` selects the complete JSON child input; Actions transports that value.
`success_terminals` is an explicit nonempty list; a terminal outside that list is
a typed child failure. The result value is a JSON object containing `child_run_id`,
`child_head_digest`, `terminal`, `status` (success or failure), and the child's
resolved terminal state. The single-child operation writes this object to
`result_key` using `replace`. Its parent observation publishes `success_outcome`
when the child reaches a terminal in `success_terminals`, and `failure_outcome`
for any other terminal. This is the one-result
case of §5's fan-out rule. A following authored capability may interpret the
role response; the runner does not implement role-specific workflow logic.

The runner selects from the requesting rail's direct captured `DATA` declarations
with `usage: "child_rail"`: those declared ids form its complete child selection
set. It uses Snapshot §2/§4 bindings, including the shared snapshot id/store and
the selected child's relative rail path, rail id, L1 and byte digest. A descendant
reachable through another child is not a direct declaration. A file emitted by
a running step supplies neither a new declaration nor a new capture for that run.

Child layout is `children/<child-run-id>/`. Its `start.parent` is exactly
`{run_id, head_digest, declaration_id}`, where the head digest is the admitting
parent intent. Input and child plan are content of the parent's intent request;
child plan rows contain index, allocated UUID, declaration id, captured binding
and input. The UUID is allocated before intent and stored in that request; it is
never inferred from a directory listing. Child start has its own input content,
genesis and head. The root run's lock coordinates the entire family.

Reuse means resuming or reading the child assigned to that intent's slot. Read
the needed position and content, and compare its parent relation, captured
binding and input with that slot while holding the root lock. Do not re-verify
the whole chain or earlier payloads during reuse. A terminal child is read without execution; the result pins its observed
head. A running child continues its existing position under §7 when its
record is consistent. Different input, parent intent, declaration or binding
is a refused reuse in a separate attempt record. This version has no cross-intent or
cross-parent result cache. New authored visits allocate new children. Restricting
reuse to a recorded slot avoids inventing equivalence of arbitrary requests.

The open runner coordinates its native children. A step program can independently
launch another rail, invoke an external process or write elsewhere under its OS
permissions. Such work is outside native child admission, nesting and shared
budget; the open runner provides no confinement by default. Optional process
environments belong to Environments.

## 4. Admission before parent intent; budget and coordination

A node marked `runner_operation: child` or `fan_out` in the start-admitted,
captured rail is a native request before fallible state or descriptor resolution.
Continue first reads the captured parent rail bytes named by `start.program`,
loads them for use and derives the cursor's marker. If the parent rail cannot
be loaded, continue stops and reports why without committing, guessing whether
the request is native or invoking it. Before a step it compares the captured
file list and sha256 values under Snapshot §5; a changed, missing or added file
stops the run without a commit. Once the parent rail identifies a native
request, other child-related pre-admission failures follow the separate-attempt
rule below; they do not append a parent refusal.

Before serving a driver surface, the runner loads the captured parent rail to
identify the cursor. It performs no snapshot comparison or rail re-validation
for the view. If it cannot load the rail or use the required record content, it
stops and reports that cause.

A child operation follows this order:

1. Acquire the root run's lock, compare the supplied head with the current head,
   read the relevant recorded positions and classify the cursor from the captured
   parent rail. Before a step compare captured file names and sha256 values;
   resolve the state and descriptor content needed for the request.
   A child advances only within its parent's continue; a direct child continue reports
   `child_requires_parent`. The root lock remains held through that continue.
2. Before publishing a parent intent, resolve the plan in memory using the
   captured dependencies and check the direct declaration, captured child rail,
   state and input, descriptor, routes, result target, permissions, fan-out cap
   and remaining root budget. Check
   recorded child work in the family when computing budget usage. If a child
   record needed for this check cannot be read, stop and report why.
3. A child-related failed pre-admission check of a classified native request
   writes `failed_start` in `<runs>/attempts/<attempt-id>/`, outside the parent,
   as Record specifies.
   Its parent relation uses the current parent head and requested declaration
   id, or null if no id can be read. The attempt reports the failing check
   through `detail_ref`. Return its locator/head and reason. The parent head,
   entries, position, content and child directories remain unchanged. No child
   directory is made before admission. A failed attempt write reports the
   original reason and `record_write_failed`, `recorded: false`.
4. Successful preflight publishes request content and one parent `step_intent`.
   Its request freezes slot ids, bindings and inputs. Admission returns the new
   parent head; children start on a later continue. A later failure does not
   erase this committed intent.
5. Under the root lock, the later continue reads each frozen slot. It starts an
   unstarted child, or continues the same readable child record, in index order.
   It verifies the slot's parent relation, binding and input. An allocated
   directory with no genesis, an unreadable record or unusable required content
   stops the operation with a reason. It leaves incomplete directories in place
   for inspection. It does not create a replacement child or infer completion.
   A later child check failure reports a separate attempt while retaining the
   admitted parent intent and completed prefix.
6. Join readable completed child results in one parent observation and apply
   the validated state merge once. Transition follows separately.

The expected root head supplied to continue compares only root-record progress;
the root lock serializes all family advancement, including child-only progress
while the parent intent and root head stay unchanged. A forwarded child choice
or resolution identifies its child run and supplies the child's reported head
digest and position. Under the family lock, continue verifies the child's
current head and position and compares both with those supplied. A mismatch
returns `stale_head`, names the child, and appends nothing or invokes nothing.
A stale root head or unusable root record also appends nothing. Continue does
not re-verify the whole record. Record and Snapshot retain their storage and
pre-step comparison error rules; there is no additional repair protocol.

**Budget.** Preserve `position.steps` as Record's transition count. Count actual
work used by the root and all descendants against the root's captured
`max_steps`: each published step intent, including a repeated invocation, and
each decision transition without an observation uses one step. Observations,
refusals, halts and transitions after an observation add no step. A child also
obeys its own captured `max_steps`. Read the family records under the root lock
to count committed work before the next step. If the count cannot be verified,
stop and report why. If no step remains, report `step_budget_exceeded`; native
pre-admission refusal uses the separate attempt path. Unstarted slots and unused
child capacity cost nothing. No reservation or worst-case charge is made.

The root run's lock covers its descendants. Siblings run in slot order, and
nested work advances only through the chain of parent continues. A closed root
makes every descendant unrunnable, including descendants whose own record has
no closing entry. Inspection does not advance a descendant. Erasure follows
Record's existing rules; missing content blocks a pending join rather than
causing replacement execution.

## 5. Capped fan-out and join

A `fan_out` descriptor uses §3's fields and adds positive integer `cap`.
`input_key` names an array; item at zero-based index i is input for child slot i.
`result_key` names an array state key with `replace` or `append`. The selection
is one direct `declaration_id`, fixed in the captured descriptor. Resolve and
freeze the input array at intent publication. Item count exceeding cap refuses
before that publication using §4's separate attempt; no prefix starts. Empty
input admits an empty batch and uses no child steps.

Preflight checks the input items and the chosen declaration before publishing one
parent intent for the batch. Fan-out creates child run records, never graph nodes.
The admitting operation returns the parent intent/head; a subsequent continue
executes the children sequentially in input order under the root lock. Successful results join as an ordered
array of §3 result objects in one parent observation: replace writes the batch;
append adds the batch once to the previous array. No intermediate parent patch is
published. Child terminal heads from frozen slots bind the
completion's result objects.
If every input slot reaches a terminal in `success_terminals`, publish
`success_outcome`; an empty batch does so with an empty result array.

If a child reaches a typed failure terminal, stop starting later slots. Publish
the completed prefix, including that failure result, and `failure_outcome` in the
parent observation. Remaining slots are identified as unstarted in the response
content; no fabricated child terminal/state is supplied. A child halt or unresolved
invocation leaves the parent intent pending and continue reports the position
and available operator resolutions. A check failure at child start/reuse follows §4's attempt path,
retaining earlier child work and the admitted parent intent/head.
An operator-abandoned family does not join child results. A child with a typed
failure terminal joins through `failure_outcome` as above.
A failed join validation uses §2's post-invocation refusal and retains prior parent
state. Completed child effects are not undone. A later state-processing capability
can turn a typed failure into the example's authored workflow result.

## 6. Step journal and repetition

Record's `step_intent` says an invocation was about to act; an `observation` or
post-invocation `refusal` says it finished. An unresolved intent does not prove
completion. No second journal is introduced.

An executable node declares `properties.safe_to_repeat: true` or false;
omission means false. This authored assertion covers external effects and the
state patch. A consistent record with an interrupted ordinary invocation
resumes on continue. If its captured declaration is true, continue invokes it
again using the recorded request and original pre-invocation state, publishing
and counting a new intent. Another interruption follows the same rule on the
next continue, subject to remaining budget. A committed observation is never
invoked or merged again. Native child work instead reads its frozen slots and
continues the current child; it does not repeat the parent batch intent.

An unresolved step without the safe declaration stops with
`invocation_unresolved`. Continue reports its recorded position and waits for
an operator choice of `retry` or `abandon`. An explicit retry publishes a new
`step_intent` before invocation. Its `request_ref` content includes the same
invocation request, `operator_choice: "retry"`, and
`retry_of_intent_digest` linking the interrupted intent. This durable intent
records the choice and counts the new work before invocation. There is no
per-visit retry allowance. Invalid results, typed failures, snapshot
refusals and corrupt or missing content do not trigger automatic invocation.
Where Record already requires operator confirmation that interrupted processes
have stopped before reusing content, continue applies that requirement; this
contract adds no separate process rule.

## 7. Continue and operator resolution

The run interface offers start and continue. Continue takes the expected root
head. It compares that head with the current head and reads the positions,
state and pending observations needed for the requested action, without
re-verifying whole records or earlier payloads. It stops and reports unusable
reads, and reports the current position, reason for a stop, and
accepted resolutions. The driver uses this report to resume from the committed
cursor or observation. An observation without a transition is transitioned
without reinvoking its step or applying its patch twice. A decision reports its
authored choices; a supplied choice advances through the root lock. Actions owns
transport and presentation.

An operator may choose `retry` for an unresolved unsafe invocation or `abandon`
for a stopped or pending family through continue. Retry needs a readable recorded
request, the expected root head, required Record prerequisites and remaining
budget. The choice is durable only when the new `step_intent` is durable; an
interruption after the operator chooses retry but before that publication leaves
the run at its previous unresolved intent, and continue asks for the choice
again. A safe interrupted step needs no operator retry choice. If a later
interruption leaves the recorded retry intent unresolved, continue applies the
same unsafe-step rule to that intent and reports its position.

Abandon is one operator resolution through continue. With a readable root position
and matching expected root head, it appends one `halt: operator_abandoned` entry
to the root record, naming the reason and optional operator note. This entry
closes the whole family: root and every descendant, terminal or unfinished. No
child entry, cascade marker or completion pass is required. In particular, an
allocated child directory with no genesis, an unreadable child record or an
unreadable fan-out prefix can be left in place; the operator can abandon the
family through the readable root. If the required root reads cannot be used,
continue stops and reports that cause without re-verifying the whole record. A
closed root never advances a descendant and is returned idempotently by continue.
Snapshot retention treats the family as closed by this root entry, while
incomplete directories remain for inspection under Snapshot's existing retention
rules.

Continue reports the recorded root head and position, relevant child slots and
positions and heads when readable, budget used and remaining, the stop reason, and only
the resolutions it currently accepts. It does not define a separate recovery
action vocabulary. A child is advanced only through its parent's continue;
forwarded child choices and resolutions use the root operation and lock and
carry the reported child head and position for the §4 comparison. When a
child record is inconsistent, continue reports that location and reason and
offers root-family abandon if the root is readable.
Before serving that driver report as a surface, load the captured rail and read
the required record content under §4. Report an unusable load without a snapshot
comparison or a commit.

## 8. Fault and concurrency acceptance cases

These fault and concurrency cases have no implementation tests yet.

| Case | Expected behavior |
|---|---|
| Missing state rule, invalid initial value or merge declaration | Failed start; no runnable position. |
| Invalid multikey patch or append beyond bound | Atomic post-invocation refusal; previous state retained. |
| Captured gate rejects a proposed id | Post-invocation refusal; no transition. |
| Child declaration, descriptor, input, cap or budget check fails before parent intent | Separate failed attempt; parent head, entries, position and content unchanged; no child directory. A changed, missing or added captured file instead stops the pre-step fingerprint comparison with a caller report and no commit. |
| Driver surface at a native child, fan-out or ordinary cursor | Load the captured rail and required record content without a snapshot comparison. An unusable load stops with a caller report and no commit. |
| Transition uses a captured child rail or dependency | Make no snapshot comparison before the transition. Before the next step, a changed, missing or added captured file stops with a caller report and no commit. |
| Captured parent rail cannot be loaded before native classification | Stop and report why without guessing native status, invoking or committing. A changed, missing or added captured file stops the pre-step fingerprint comparison under Snapshot §5. |
| Parent intent commits, then child start fails | Keep the parent intent and report the failing check; do not turn it into a typed terminal. |
| Allocated child directory has no genesis | Stop with its location and reason; leave it for inspection. A readable root can be abandoned with one root entry. |
| Child record or partial fan-out cannot be read back | Stop with the affected slot and reason; do not replace or complete it by inference. A readable root can be abandoned. |
| Consistent child record after a crash | Continue the same slot and recorded position; completed observations are not invoked or merged again. |
| Single child reaches a listed success terminal or another terminal | One parent observation uses the corresponding success or failure outcome and recorded child result. |
| Later fan-out child reaches a typed failure terminal | Join the completed prefix once, report remaining slots unstarted, and take the authored failure outcome. |
| Interrupted safe ordinary step | Continue invokes again from its recorded request, counts the new intent, and stops if budget is exhausted. |
| Interrupted unsafe ordinary step | Stop with `invocation_unresolved`; wait for operator retry or family abandon through continue. |
| Interruption after retry choice but before its new intent is durable | Keep the previous unresolved intent and position; continue asks the operator for a retry choice again. |
| Result validation fails or budget exhausts | Report the durable halt; do not invoke on repeated inspection. An operator can abandon the family. |
| Root family abandoned while descendants are unfinished or unreadable | One root halt closes all descendants to execution; leave child records and incomplete directories in place. |
| Two callers continue the same family | Root lock serializes them. A changed root head returns `stale_head`; child-only progress can leave it unchanged, so a forwarded child choice also compares the child head and position under the lock. A stale comparison appends nothing and invokes nothing. |
| Child choice forwarded during parent continue | Compare the supplied child head and position with the current child head and position read under the root lock; on mismatch return `stale_head` naming the child and do not advance. |
| Direct child continue | Report `child_requires_parent`; do not append. |
| Snapshot changes between parent admission and child start | Report the later failure and keep the admitted parent intent; do not start that child. |
| Child slot has wrong input, binding or parent relation | Stop with a separate attempt; keep admitted parent intent and do not replace the child. |
| Root record or required content is unreadable | Stop and report why; do not infer a runnable position. |

## 9. Meaning changes and migration inventory

Record §12 and Snapshot §8 remain the inventory of record/identity migrations.
The additions below identify semantic changes beyond those migrations. Existing
functions named here are not new tests. Future tests must cover §8 separately.

| Existing tests / fixtures | Additional meaning for State |
|---|---|
| `tests/test_program.py::test_the_entry_and_budget_come_from_the_root` | Assert compiled state_rules and actual family-work budget semantics as well as existing entry/identity behavior. |
| `tests/test_graph.py::test_the_graph_is_admissible_against_its_installed_capabilities` | Add state-rule and native descriptor admission meaning while retaining installed-capability checks. |
| `tests/test_admission.py::test_a_conforming_graph_reports_no_violation` | Its conforming graph includes state_rules; add native descriptor admission cases without changing modal/gate checks. |
| `tests/test_program.py::test_a_node_names_at_most_one_capability` | Keep one capability per executing node; add native descriptor variant retaining a pinned ENDPOINT. |
| `tests/test_development_orchestration.py::test_all_role_and_parent_graphs_are_admitted` | Generated graphs carry state_rules and captured native descriptors; admission checks their targets and caps. |
| `tests/test_rail.py::test_a_capability_may_not_set_an_undeclared_state_key` | Add schema and atomic multikey-patch variants; unknown-key refusal remains. |
| `tests/test_rail.py::test_the_step_budget_halts_the_run` | Count actual root and descendant intents and decisions, including retries; steps still counts transitions. |
| `tests/test_faq_answer.py::test_a_crash_between_invocation_and_commit_is_never_repeated` | Keep default-unsafe branch; add repeated safe invocation after interruption and budget exhaustion. Apply Record prerequisites. |
| `tests/test_faq_answer.py::test_no_capability_runs_past_the_step_budget` | Check actual family work before invocation, including unresolved intents; add idempotent continue and root-family abandon at a budget halt; keep writable marker control from Snapshot §8. |
| `tests/test_resume.py::_stall`, `test_a_stalled_run_resumes_from_its_committed_cursor` (`at-cursor`, `observed`) | Migrate the helper's start, execute and transition calls to returned heads and continue, with runtime reads under Record §5. `at-cursor` has a runnable `dispatch_worker` head with no observation; `observed` has the later observation head with its intent already counted. Continue from each exact head: the cursor variant invokes once and charges one new ordinary intent, while the observed variant transitions from the committed observation, charges no new work for that transition and never invokes `dispatch_worker` again. Both finish at `passed` with the same committed transition count and actual work count as their uninterrupted counterpart, and return their own recorded terminal heads; no repeated receipt-producing invocation occurs. Preserve the receipt and event-order assertions using the record view. |
| `tests/test_faq_answer.py::test_a_non_string_proposal_is_refused`, `test_a_node_without_the_required_property_is_refused`, `test_a_gated_key_cannot_be_set_by_an_ungated_node`, `test_a_refused_choice_is_never_acted_on_by_the_rail` | Assert schema/gate intersection and atomic post-invocation refusal; schema failure may now precede the old gate diagnostic. |
| `tests/test_frozen_graph.py::test_changed_child_graph_is_refused_before_any_child_starts` | Captured edit: inspect the caller report for the path and difference, assert no invocation or commit, compare parent's unchanged head, entries, position and content before/after, assert no child directory, remove preserve-parent-state strict xfail. Replace today's failed parent observation and transition assertions. Installed edit: captured child remains usable. |
| `tests/test_development_orchestration.py::test_child_reuse_requires_the_exact_pinned_graph_identity` | Reuse the same recorded intent slot, compare input and parent relation as well as binding; cross-intent reuse becomes refusal. Test admission returning its parent head before a later child failure. |
| `tests/test_development_orchestration.py::test_composition_returns_the_same_responses_as_standalone_role_graphs` | Compare role responses after native child result processing, with explicit terminal heads and actual family work counts. |
| `tests/test_development_orchestration.py::test_composed_deep_valid_scalar_project_keeps_the_existing_lifecycle` | Keep the deep scalar, role order and terminal assertions; update its asserted transition step count for the static prepare/native/consume nodes, and assert actual family work count through continue, including child work. |
| `tests/test_development_orchestration.py::test_composed_role_failure_exposes_the_exact_child_error`, `test_composed_public_terminal_preserves_every_typed_child_failure` | Native typed child failure is processed into child_failure by an authored step; a pre-admission refusal is not that workflow outcome. |
| `tests/test_development_orchestration.py::test_composed_run_pauses_for_a_human_after_audit_accept`, `test_explicit_human_acceptance_is_the_only_selected_transition`, `test_paused_composed_run_resumes_with_later_human_disposition`, `test_composed_buildability_failure_skips_audit_and_awaits_replan`, `test_exploration_can_be_skipped_without_changing_later_role_order` | Preserve decision/outcome/role order assertions, account for static prepare/native/consume nodes and their work charges; route selection still belongs to driver. Forward the reported root head and child position with child choices, including when a child loop revisits a decision. |
| `tests/test_development_orchestration.py::test_composed_capability_returns_json_for_deep_surrogates` | Direct capability test remains JSON validation, with no child-start responsibility; native execution gets separate integration coverage. |
| `tests/conftest.py::graph_document`, `pinned_graph`, `working_graph`, `STUBS`; `tests/test_frozen_graph.py::install`, `prepare`, `invoke`, `preserve_state`, `ParentStateChanged` | Supply state_rules and native descriptor fixtures; before/after refusal snapshots encompass parent content as well as entries. Stub ENDPOINT handling distinguishes descriptor JSON from executable programs. |
| `tests/test_development_orchestration.py::_seed_child_failure`; `examples/development-orchestration/capabilities/orchestration_runtime.py::_child_state` | Seed a child assigned to a real pending parent slot, not an arbitrary reusable role directory. Replace `_child_state`'s direct `read_state` of a role directory with the coordinator's recorded child result and head, read for use under Record §5. |
| `tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt`, `Recorder`, `cases`, `exercise` | Include separate attempts, child slots, actual family work and retry choices; normalize ids while preserving parent-intent/head relationships. |

Payload/schema fixtures enumerated in Record §12.7 retain their domain meaning.
Deep-value tests enumerated in Record §12.6 retain stack independence: state rules
for workflow/response objects stay shallow and domain validators keep their
current duties. Pure role validation is not replaced with the state schema subset.

**Baseline groups with additional semantics** (case enumeration:
`tests/fixtures/pr18-v1-tests/test_parity_baseline.py.txt` (`cases`)):

- Letter `budget`, `unresolved`, `undeclared-state`; FAQ `budget`, `unresolved`,
  `non-string`, `ungated-patch`: derived budget, unsafe default and schema/gate
  refusal checks. Add new explicit safe-retry, append, cap and partial-fan-out
  cases rather than silently changing an existing scenario into one.
- Development `pause-resume`, `accept`, `repair`, `stop`, `illegal-owner`,
  `skip-exploration`, `replan`, `child-failure`, `invalid-project`,
  `invalid-request`, `invalid-payload`, `audit-refused`, `audit-wrong`: native
  child sequence and actual work counts where execution reaches a child; early input errors
  still reach their typed outcome before child admission.
- Letter `correct-*`, `wrong`, `unconfigured`, `missing-receipt`,
  `tampered-receipt`, `preempted-receipt`, `resume-cursor`, `resume-observed`,
  `resume-terminal`, `resume-absent`, `forbidden`, `no-permission`, `bad-outcome`,
  `oracle-unavailable`; FAQ `correct-*`, `wrong`, `off-faq`, `unknown`,
  `missing-property`, `wrong-type`, `oracle-unavailable`, `malformed-*`;
  Development `wrong-role-*`, `invalid-response-*`, `role-*`, `unicode-*`,
  `buildability-*`: add valid state declarations and derived work reporting,
  preserving their existing domain outcomes. Wildcard expansions are the inputs,
  roles, MALFORMED_GATES and buildability fixtures enumerated in Record §12.7.

**Code and example modules requiring more than record/path migration:**

| Module | Future responsibility |
|---|---|
| `src/executable_trug/program.py`, `admission.py` | Compile/check state_rules, safe_to_repeat, native descriptors, direct child targets, join target types and caps. Preserve gates with captured data. |
| `src/executable_trug/rail.py`, `cli.py` | Atomic validated merges, native coordinator under the root lock, actual family work count, safe repetition and continue resolution. Forwarded child actions use the root head and reported child position. No capability recursion into parent record API. |
| `examples/development-orchestration/tools/build_graphs.py` | Generate static prepare/native-child/consume steps for discussion, recommend, propose, feasibility, spec, code, audit; declare their descriptors and child DATA; assign state_rules and budgets covering actual role work. This is build-time authoring, not runtime node insertion. |
| `examples/development-orchestration/capabilities/orchestration_runtime.py` | Split run_child_role into request preparation and result consumption; remove start/drive, roles-directory construction and independent child identity discovery. _parent_rail_main serves authored prepare/consume nodes; consume validates role response, updates workflow, and preserves typed child_failure. prepare_review consumes captured results; its role-specific checks remain. |
| `examples/development-orchestration/development_orchestration/cli.py` | Migrate `_run_parent` to start's returned head and continue for parent and child progress, updating its reported transition step count and actual family work count for static nodes and child work; forward child decisions and resolutions with the reported child head and position under the root lock. Migrate `_run_role` and the `role` CLI path from `start`/`drive`/`read_state` to start's returned head, continue with each returned head, and the final record view; keep standalone roles as independent top-level runs with their existing request/response and exit-code contract. |
| `examples/development-orchestration/capabilities/role_runtime.py` | Keep role request/response validation and typed failures; declare compatible shallow state rules through graph generation, without acquiring parent locks. |
| `examples/letter-classification/capabilities/advance_index.py`, `read_character.py`; `examples/faq-answer/capabilities/ask_worker.py` | Existing patches use replace; no append conversion for whole-value responses. Their authored rails gain state_rules. |

`examples/development-orchestration/tools/build_fixtures.py` continues to generate
payloads; fixture generation must reference the regenerated graphs/identities.
Example READMEs explain native nesting, actual family work counting and continue resolution.
The letter and FAQ rail JSON and the generated parent/role rail JSON require
state_rules; record compatibility remains Record §9. No automatic old-run
conversion or guessed schema migration is introduced here.

## 10. Implementation limits

The schema subset, native descriptors, actual family budget counting,
admission-return boundary, child record admission, root-family abandon and §8
fault/concurrency behavior are unverified as implemented behavior.

## 11. Interface boundaries

| Owner | Boundary |
|---|---|
| Record | Record envelope/kinds, covering digest, atomic publication, diagnostics custody, erasure and record compatibility. State uses those entries and positions without a parallel log. |
| Snapshot | Captured declaration closure, rail/snapshot identity, the fingerprint comparison before each step, explicit complete verification and build-time pinning. |
| Actions | Driver/agent views, inputs/BINDS, step protocol transport, shared route calculation, safety rules including bounds on loops containing model or person steps, and planned-pause presentation. State's finite budget does not settle that loop rule. Continue reports position and accepted resolutions through the driver view. |
| Environments | Environment requirements, interpreter/packages, gateways and recommended container-per-instance example. |
| Phase 1b | Hook points/order/failures, recorder additions, memory, oracle/receipt contracts and published API boundary. |
| Secure runner | Automatic crash-safe recovery and policy for unresolved work beyond the open runner's stop/report and operator resolution. |

State uses the limited JSON Schema form and replace/append, with domain object
validation in the step protocol (§2). Native descriptor operations use static
prepare/consume steps, same-intent child reuse and capped fan-out (§§3–5).
Root-lock family coordination, actual-work budget, safe-step repetition,
operator retry for unsafe interruptions and one-entry family abandon follow
§§4–7. Forwarded child choices and resolutions compare the child head and
position under the family lock (§4). Automatic crash-safe recovery belongs to
the secure runner.
