# SPEC — Actions, route gates and step protocol

Adopted by the developer, Arek Starr LLC, 2026-10-05

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| Observation programs report `outcome`; the rail checks that it is authored, while a decision receives an outcome from the driver. | `src/executable_trug/rail.py:283–286,332–340,393–506`; `src/executable_trug/cli.py:35–72`. |
| Today's request passes whole state and all route names; the two views specify a narrower input contract. | `src/executable_trug/rail.py:221–260,332–340`; `SPEC/SPEC-261002-driver-and-agent-views.md` §§3–5. |
| The record stores intent, observation and transition but no route-gate evaluation; its start reserves `step_protocol_version`. | `SPEC/SPEC-261003-run-record.md` §§2–3. |
| The journal charges intents and observation-free decision transitions, and continues a committed observation without reinvocation. | `SPEC/SPEC-261003-state-children-journal.md` §§4, 6–7. |
| Native child and capped fan-out already define typed parent outcomes. | `SPEC/SPEC-261003-state-children-journal.md` §§3, 5. |

The contract comprises declaration and gate rules (§§2–4), command surfaces
and person/model behavior (§§5–7), views and protocol (§§8–9), authoring and
fault cases (§§10–11), and migration and interface boundaries (§12). These
rules require implementation tests.

## 2. Action and route-gate declaration

Every nonterminal rail position is an **action** followed by exactly one **route
gate**. The action kinds are `tool` (invoked capability), `program` (invoked
program), `model` (runner model call), `agent_program` (an agent with its own tool
loop), `person` (a pause), `child` (native child rail), and `fan_out` (native capped
batch). A subgraph is a `child`; mapping over items is `fan_out`. The last two
retain the native descriptor and admission order of State §3–5. An action cannot
jump to another node; its completed output goes only to its gate. A terminal has
no action and no outgoing gate. Admission checks exactly one gate per action, one
authored route per possible passing result, and no route without a result.

Each action names one pinned `ENDPOINT` as its core record capability.
For `tool`, `program` and `agent_program`, this is the invoked capability or
program file; for `child` and `fan_out`, it is the existing native descriptor
under State §§3, 5. For `model` and `person`, it is a small, non-executable
JSON declaration file containing `action_id` and `action_kind`. These declaration
files are captured and pinned under Snapshot §§2–3 just like native descriptors;
the runner interprets them rather than launching them. A null `harness` does
not remove this requirement for any action kind. `step_intent.capability` and
`observation.capability` are that ENDPOINT's id, and the intent's
`capability_bytes_sha256` is the SHA-256 of its actual captured file bytes.
Admission refuses a missing file, a bad byte pin or a declaration id/kind mismatch;
no synthetic digest or null core capability value is permitted. The descriptor
identifies the action; its command surface still determines the supplied model,
harness and inputs.

Each action declares `properties.action_kind`, `properties.gate_id` and
`properties.command_surface` (§5). A `program` action may also declare
`properties.timeout_seconds` as a positive integer number of seconds; creation
refuses any other value. The open runner applies that limit when it launches the
program, or 300 seconds when the property is absent. When the limit passes, the
runner stops the step and reports as it does for a timed-out step; the existing
launch report's `timeout_seconds` records the applied limit. The property is rail
content, included in the rail's bytes and identity and pinned and captured with
it. The v1 execute path and v2 `tool` actions keep their 300-second limit.
A route gate is a captured declaration in the
rail, identified by `gate_id`; it declares a finite set of cases. A case contains
an outcome name, a predicate over named input fields, and one `ROUTES` or
`RETURNS_TO` edge bearing that outcome. The gate's predicate language is fixed by
the step protocol version: `equals` against a captured constant, `field_equals`
between two named fields, `in` a captured finite set, `present`, `schema_valid`
against a captured schema, and `all` of these. A field operand names its source
(`result`, pre-action state, accepted post-action state, bound input, person
input, or runner-observed evidence) and field path; unresolved operands refuse admission.
A single final `otherwise` case covers values not matched earlier;
admission permits it only where the preceding cases are disjoint. Child and
fan-out cases may read the runner-verified terminal/status and
the frozen slot results. Person cases use §6. Gate cases must be mutually
exclusive and exhaustive over admitted action outputs; if no case or several
cases match at run time, the gate stops with `gate_result_invalid`. Admission
checks static case shape, unique ids/outcomes/edges and known predicate forms;
it cannot prove arbitrary value coverage, so the runtime check remains binding.
There is no executable gate program in this version. A fixed interpreter for
small declared rules is simpler to capture and replay than another invoked
program with its own dependencies and failure journal. A later gate language
requires a new step protocol version, not a live interpreter substitution.

The gate receives exactly: the verified action result (§3), its pre-action state
and accepted post-action state, the bound input values it names, the available
route set computed under §8, and, for a person action, the submitted person
input, plus the retained runner-observed evidence named below. It returns one
authored route or a controlled stop reason. Its predicate
cannot call a model, tool or external service, read clock/random/network state,
or mutate state. The runner computes the route; action output is data, never an
edge command. After any gate result it checks the selected edge is still
available and authored before moving. Gate evaluation consumes no additional
work unit: the preceding intent already charges an action, as State §4 defines.
For a person action it replaces the former observation-free decision charge
with one intent charge; a transition after its observation costs no second unit.

A predicate may read only sources recoverable from these durable references in
that action's v2 extension (§12):

| Gate source | Durable reference |
|---|---|
| Action result, including verified child/fan-out result | `output_ref`, the accepted final response's `result`. |
| Pre-action state | `pre_state_ref`. |
| Accepted post-action state | `post_state_ref`. |
| Bound input, including selected captured data | `input_ref`, containing the exact resolved `BINDS` values. |
| Person input | `output_ref`, containing the exact submitted person value as that action's accepted `result`. |
| Runner-observed evidence | `runner_evidence_ref`, containing the observed values used by predicates, including return counts, discussion loop id and completed-round count, verified slot status/results, and independent check operands/results. |

The runner captures these content objects before committing the observation;
the observation and transition retain the same references. Evidence from another
action is admitted only as a bound input captured in `input_ref`. No predicate
reads a live evidence file or an unrecorded observation. Gate evaluation uses
these references and the captured declaration; the available-route calculation
uses the retained counters. Missing required content stops with
`gate_replay_unavailable`, rather than obtaining new evidence.

This **route gate** chooses an edge. The existing `SUBJECT_TO` gate checks
membership of a proposed state value in pinned data. State §2 still applies
that value gate during atomic state validation, before an observation is
accepted. It does not choose an edge and is not replaced by a route gate.

## 3. Action output, gate input and route selection

An action returns a protocol response with `result` (JSON data), optional
`state_patch`, and evidence/diagnostics references (§9). The runner validates
the response and patch first. For a program that formerly returned `outcome`,
that word becomes result data under an authored response contract. A route gate
checks it against independent evidence or a declared finite mapping; merely
copying the program's requested route is not a gate. A tool/program that both
acts and reports a status may retain that status only when the gate checks
observable evidence or runner-verified response fields; otherwise authoring
splits the action from a later checking action. The gate uses the same accepted
result and state references that the record will retain, not a fresh process
read. An invalid response or patch is a post-invocation refusal; no observation
or route is committed.

For step protocol v2, `observation.outcome` means the accepted action result,
not the later route. It is `accepted` for `tool`, `program`, `model`,
`agent_program` and `person`. For `child` and `fan_out` it retains State §§3
and 5's typed `success_outcome` or `failure_outcome`, determined from verified
slots. The later `transition.outcome` is the gate case's route outcome and
`transition.selected` is `true` for `person` and `false` for `tool`, `program`,
`model`, `agent_program`, `child` and `fan_out`. For v2, only a `person` action
counts as a decision node for Record §3's boolean; having a route gate does not
make another action a decision node. A v2 `person` transition links its accepted
person observation in `observation_digest`, narrowing Record §3's null link
for an observation-free decision. The authored edge id is `selected_edge` in
the v2 extension. A gate halt leaves the observation and its outcome intact
without inventing a transition. Explicit complete verification checks the
recorded observation outcome against its action kind and, for native actions,
the slot result. During continuation, the runner reads the retained observation
and required operands and evaluates the gate under Record §5 without repeating
the action-result or historical payload checks.

The translations of existing node forms are explicit:

| Existing form | Action output | Deterministic gate input and route |
|---|---|---|
| Observation | Validated result and accepted state patch. | Gate tests captured predicates against the result, accepted state and bound data, then selects the unique authored edge. A capability-reported outcome is evidence to check, never an edge selection by itself. |
| Decision by a person | Person input supplied through `continue`. | §6 tests exact acceptance and otherwise selects the declared denial edge. Other person choices use an authored finite input-to-edge map. |
| Decision by a model | Model content only, under §4. | Gate tests a property independently of a route label. A model supplied route or outcome name is disobedience. |
| Native child | Child terminal, status, state and verified head from its recorded slot. | Gate maps membership in descriptor `success_terminals` to `success_outcome`; another terminal maps to `failure_outcome`. A halted child leaves parent intent pending. |
| Native fan-out | Frozen ordered slot results, including an empty batch or stopped prefix. | Gate maps all successful terminals, including the empty batch, to `success_outcome`; first typed failure maps to `failure_outcome`. A halted slot leaves parent intent pending. |

The native mappings retain State §§3 and 5. A person retry or abandon of a
halted run remains the State §7 human resolution: `continue` verifies the
head and permissible choice, then records a retry intent or root halt. It is
not a new rail edge. An invalid resolution stops with `resolution_invalid` and
does not advance.

## 4. Model output and checkable safety rules

A model response may contain task content and the fields declared by its
response contract. These rules apply to every model call, including one made
inside `agent_program`; the declared harness calls through the same gateway
and exposes each call and result to the runner for checks before another model
call or a successful route. An agent program's own status cannot substitute
for checking a model result. Its self-reported status cannot be a gate
discriminator; the gate uses runner-verified evidence or an independent
`field_equals` comparison of the model result under this section. The model
view and request omit route names, destination ids and the route alphabet.
The runner rejects response keys or structured
values declaring a route, destination, outcome, next step or control command,
even if the name happens to be authored; the reason is `model_route_disobedience`.
Free prose that happens to mention such a word is content, but a gate cannot
use that mention or a model-supplied discriminator to choose the edge. Where
model content is a proposed value, the gate checks it against captured state,
data or measured result independently of the model's assertion. A gate that
only checks JSON shape has not checked the proposed fact.

Admission enumerates graph paths, including returns, child entry/exit and model
calls within an agent program. For every joint from a model result to another
model call or success, it requires either a qualifying deterministic code check
of all model content that proceeds across that joint, or the person review rule
below. A code check qualifies only when its declared operands and predicate
establish the required property of that entire proceeding content against bound
captured data, pre-action state independent of that model call, or
runner-observed evidence. A `field_equals` comparison can qualify when it
covers the entire proceeding value; comparing one echoed field cannot verify
other content that proceeds. Admission traces every operand's source and the
content passed onward. Expected values must be independent of the model result
and must not have been written by the same action. Comparisons of two
model-controlled values, `equals` against a constant, `in`, `present`, shape-only
`schema_valid`, and constant true tests do not qualify merely by distinguishing
outputs.

For every case at a model result's gate, including a case that reads another
result field, admission rejects any predicate in which a model-supplied field,
label or value selects among continuing edges. A case may use a model field
only as the checked operand of a qualifying independent check; its pass/fail
result may select the corresponding authored pass or failure edge. A gate that
cannot check the proceeding content may have only the single continuation to
person review described below, or an authored `unverified` terminal. The person
must receive the model content to review, then supply fresh input through the
person action. For that model–person–model joint, the person's reviewed input,
as read by the person gate, is what proceeds to the next model; the earlier
model content does not proceed independently. this person's
action counts as the check D1 requires for that joint; no separate
deterministic check is required for the reviewed person input. A captured
person command may select reviewed content as part of that input, as with §6's
summary restart; the record links the command to the exact reviewed content,
rather than forwarding model content independently. This rule applies to model
calls inside `agent_program` too. If model content proceeds directly to another
model or success, without this person check, a qualifying deterministic code
check remains required; otherwise the gate ends at `unverified`. A
deterministic gate alone does not establish correctness. The runner records why
a joint is unverified. A model error inside an action can produce content, but
only the gate determines whether it advances.

For cycle admission, an `agent_program` whose command surface permits model
calls is model-bearing, whether or not a particular invocation makes a call.
Every graph cycle containing a `model`, `person` or model-bearing
`agent_program` action has a positive integer bound on its returning route.
Outside discussion, the rail declares `bound`; admission refuses an unbounded
cycle. For discussion, §6's declared or
default round limit supplies the bound; the round count, rather than the number
of return-edge traversals, determines when its return is spent. Each bounded
return has separate, mutually exclusive gate cases using its retained
runner-observed count: before the bound is spent, the return case selects its
authored return edge; when it is spent, the limit case selects a distinct
authored limit-exit edge. Both edges and destinations are fixed in the captured
rail. Missing limit cases or edges fail admission; `loop_limit_reached` applies
only to an invalid attempt to force a spent return outside gate selection. A
model cannot spend or reset the counter. Only the person's explicit command at
§6's summary pause starts a new discussion loop with a fresh round count; other
bounded returns keep their counts. Nested child cycles obey their own rail and
the family budget.

Each `agent_program` action also declares a finite positive integer
`properties.call_bound`, captured in the rail, limiting the combined number of
model attempts and person calls in one invocation. Admission refuses an absent
or invalid bound. The runner counts from the gateway's ordered call records,
not the program's counter: each provider attempt, including a fallback or failed
attempt, counts once; each person call counts once when its pause is opened,
regardless of whether input arrives. The gateway exposes person calls and their
review/input records as well as model calls. Before opening either kind of call,
the gateway records its request and the runner checks the next count. Only
opened calls count; a blocked request is recorded separately from that count.
If the next count would exceed the bound, the runner stops the invocation with
`agent_call_limit_reached`, without opening that call, accepting an action
observation or selecting a route. The stop retains the prior call records and
count. Counts start at zero for each new invocation intent and cannot reset
within that invocation. This call limit adds no family work charge; the
invocation's intent retains State §4's single charge. Graph return bounds and
discussion round limits still apply independently. A harness that cannot expose
and stop these calls before they open is refused at admission; internal loops
need no separate control-flow representation.

## 5. Command surface and capture

An action's `command_surface` declares these closed fields; omission of a
required field fails admission rather than importing the driver's defaults:

| Field | What the runner supplies |
|---|---|
| `model` | The action's named model, or the rail's `default_model`; `null` for an action without a model. |
| `harness` | One declared runner adapter or pinned agent-program harness id; `null` for no harness. |
| `environment` | `host` or a declared container id, with the enforcement report of §7. |
| `environment_requirement` | Required `needs` or `prefers`; `host` uses `needs`. §7 refuses an unavailable `needs` environment and reports permitted continuation as `not_enforced`. |
| `files` | Only declared captured file ids and selected writable run-artifact locations; definitions resolve inside the run snapshot. |
| `skills` | Only named, captured instruction bundles; empty list means none. |
| `instruction_files` | Only named, captured prompt/contract files; empty list means none. |
| `memory` | Only named memory inputs or an empty list; no implicit memory read or write. |
| `tools` | Only named tools exposed by that action's adapter; empty list means none. |
| `bindings` | `BINDS` edges selecting run input, a state key, or captured data fields as §8 defines, plus §6's recorded-value sources for summary and discussion restart. |

The runner constructs the request and launched process environment from those
declarations: no undeclared input field, tool handle, mounted captured file,
prompt, skill, memory value or driver environment variable is intentionally
supplied. It starts with an empty variable map plus declared values needed for
the adapter. This is a supply contract, not process confinement: a host process
can still access resources its OS identity permits. The runner reports controls
it cannot enforce. Local file, skill, instruction, harness, tool and action
descriptor definitions are declared as pinned `ENDPOINT` or `DATA` files
under Snapshot §2 and copied into its manifest. The surface itself is rail
content, included in `rail_id`, rail bytes and snapshot identity. Start validates and captures the definitions. Each start or continue call loads
the captured rail once for use. Before each step the runner compares captured
file names and sha256 values under Snapshot §5, and stops and reports a changed,
missing or added file without invoking a step or committing. Views and transitions
make no snapshot comparison. The runner uses the captured version throughout.

`BINDS` is the sole input selection rule. Each edge names one source and any
field selection. No bindings, including an explicit empty binding, means no
inputs. Missing or unresolvable bindings refuse the action with
`binding_unresolved`; the runner never supplies whole state as a fallback.
Existing bindings must match actual program reads before their
rails are admitted under this version. The same selected values feed the
program request, model view and declared mounts. Mount selection alone does
not enforce file isolation.

## 6. Person pause and discussion loop

A `person` action exposes its pending prompt and accepted response contract in
the driver view, then waits. No input means it remains pending without an
observation. The person submits input through `continue` with
the expected head; the runner records it as request/response content for a
person action, using §2's pinned declaration for its core capability fields,
and evaluates its gate. The acceptance gate passes only the
explicit declared acceptance token, with exact type and value. Every other
submitted value, including empty text, refusal text and an unknown choice,
matches denial. Before the return bound is spent, the denial-and-return case
takes its authored return edge. When the bound is spent, the distinct
denial-at-limit case takes its authored limit-exit edge. These cases use the
runner-observed count, are mutually exclusive, and never redirect either edge.
For a general person choice rather than acceptance, the rail declares a finite
input-to-edge map and an explicit denial edge. The pending prompt shows the
acceptance token and the currently available denial route. Thus every
non-acceptance takes a declared route; the limit exit must exist
for admission. For discussion person turns, the round-limit cases below apply
to acceptance and denial. A malformed transport envelope or stale
head is a request error, not a person's denial. No model can supply the
person's `continue` input.

A discussion loop alternates declared model use and person actions through their
gates and has authored exits. the rail declares a positive
integer `discussion_limit` in rounds; when it declares none, the limit is 12
rounds. One round is one model turn and one person turn. Model use is either a
`model` action or a declared `agent_program` calling through the gateway; §13
specifies the caller. A discussion model turn produces content
for the person to review. Its gate passes that content to the person pause as
its single continuation after protocol checks; model content cannot choose an
exit. The person reviews it and submits input. Only that input, read by the
person gate, chooses a declared exit or the bounded return and proceeds toward
the next model. Model content forwarded independently still needs §4's
qualifying deterministic check or ends `unverified`.

The runner counts a completed round when its person observation is accepted,
including an acceptance or denial. Before the limit, the gate may select the
authored exit or return according to person input. At the limit, no return to
another discussion turn is available: the gate's acceptance-at-limit and
denial-at-limit cases preserve the person's acceptance or denial and both lead
to a `model` action that writes a detailed summary of the discussion, then to a
`person` pause. Admission requires this summary-and-pause path. The summary is
outside the round count and uses declared bindings to the recorded person
inputs and the discussion content those inputs select after review. Raw model
turns are not passed independently to the summary model. For this path and the
summary restart, `BINDS` may select these recorded values as run-artifact data;
this extends Views §5's source list for these two discussion paths only. The
resolved values are captured in the summary or restarted model's `input_ref`.
Its gate has only the continuation to person review after protocol checks; it
cannot send unchecked summary content directly to a model or success. The
driver view shows the limit, completed rounds and available route.

At that pause the person may explicitly call discussion again through its
captured input-to-edge map. This starts a new discussion loop with the summary
as its bound input, in the same run, with a fresh round count and the same
captured limit. The person reviews the summary before this command; the gate
records that person's input and the reviewed summary it selects, meeting §4's
person-check rule. The pause also has declared acceptance and denial exits;
non-acceptance follows its declared denial mapping, which includes the explicit
discussion command. No model starts or resets a discussion loop. The discussion
turns, summary action and person actions remain within the run's family step
budget; a new loop does not replenish it. If the budget cannot admit the summary
or pause action, the runner stops with the existing budget reason rather than
promising completion of that path.

## 7. Model selection, gateway and environments

On the open runner, a `program` action may itself run an agent or call a model,
for example a dispatcher that starts a coding agent and returns its sealed result.
The runner launches it as any program, applies its declared time limit (or the
300-second default), records what it returned, and routes through its gate on
that result. The runner makes no model call itself, and its record says nothing
about calls it did not make. The model-output and gateway rules in §§4 and 7
apply to runner `model` actions built in stage 3. `agent_program` remains refused
at admission. Ordinary `program` actions keep their own launch/result contract;
their internal calls are outside the runner's model-call record.

The rail declares `default_model`; each model-using action may override it and
may declare a fallback list. The resolved requested model and declared
fallbacks are shown with that action's available route in the driver view.
The gateway attempts only the resolved requested model. Declared fallback lists
are retained and shown as inactive in stage 3. Requested-model unavailability
stops with `model_unavailable`, including after partial output; there is no
automatic fallback. A reported model different from the attempted model stops
`model_identity_mismatch` with no accepted model observation. An unreported
model is null with explicit absence evidence, never inferred from configuration
or model text; absence alone is not a mismatch. Reported token fields are
retained individually and absent values are not estimated. The record stores
each attempt's action id, requested model, attempted model, provider-reported
model, reported token fields, request/response content references and provider
status; `fallback_cause` is null.

The cursor calls a small model gateway for `model` actions. The gateway holds
provider keys outside the model request and records the call fields above. An
`agent_program` uses its declared harness; its model and person calls pass
through that gateway and obey §4's per-invocation call bound. The runner admits
the harness only if it exposes every call, response and intervening
deterministic check or person review with the same operand provenance and
person input as §4, and permits the runner to stop
a call before it opens at the captured call bound. An opaque call or check
cannot establish model adjacency or success and refuses admission. The
cursor calls the discussion model (§13).

A command-line harness may implement one external model call. The stage 3
Sol provider invokes one `codex exec` in a fresh empty folder with a read-only
sandbox, using this argv array from PLAN-261017 §5:

```text
<absolute-codex> exec --model <requested-model> --sandbox read-only --cd <fresh-empty-folder> --skip-git-repo-check --ephemeral --ignore-user-config --ignore-rules --output-schema <schema-file-outside-folder> --color never --json -
```

It supplies only the selected task, sends the retained UTF-8 prompt on stdin,
and generates a closed output schema with required `result`, optional
`state_patch` and the captured result contract where present. It retains the
final answer and harness event/usage/status evidence. Execution content states
`observation_scope: external-codex-exec` and `internal_model_calls: unobserved`;
reported usage has harness-reported scope. The gateway observes Codex's internal
steps as one outside call. `agent_program` remains refused at admission.

The gateway deadline, stopped-call evidence and metadata absence rules are
those in PLAN-261017 §§2, 4–5: a positive configured call timeout (default
300 seconds) covers spawn through complete capture. Expiry or cancellation
sends TERM to the managed process group, allows a fixed 2-second collection
grace, then sends KILL if still running, waits and drains available output.
The record retains actual signals, exit status and partial captures; missing
model identity and usage stay absent. Executable bytes and version are checked
at each launch after preparation. The child environment is explicitly built
from the configured login home and required runtime values. Login paths and
values stay in gateway configuration custody.

The stage 3 local testing provider sends one nonstreaming chat-completion
request to the operator-configured local vLLM OpenAI-compatible endpoint. It
records exact credential-free request and response bytes, provider `model`,
reported usage components and status when supplied, with absent fields explicit.
The gateway applies the same deadline, identity comparison and stopped-call
evidence rules.

The gateway follows these protocol and record obligations. Its process,
key placement and environment setup belong to Environments because they depend on how
host and container actions are launched. No key is part of the captured rail.

Each action declares `environment: host` or a container id and the required
`environment_requirement: needs | prefers` (§5). The runner applies the
declared environment when its adapter can supply it. Under Environments §§1–3, if a
declared environment or lifetime cannot be applied, a `needs` action is refused
before invocation with the applicable Environments reason. A `prefers` action may
proceed with the reported host or lifetime substitution. A `host` action
proceeds on the host with `not_enforced` because the runner supplies no host
confinement. The runner reports each unapplied control, action id, declared
environment and requirement, actual environment and reason in the driver view
and run record; permitted continuation never hides a substitution. The agent
view does not expose that diagnostic. Environments defines environment resolution and
the container-per-instance example.

## 8. Driver view and agent view

The driver view retains Views §3's protocol/run identity, cursor/kind/operation,
capability identity, phase/steps/observation, halt reason, pending intent, whole
input and state, and unenforced-controls entries. It adds current action kind and
gate id, each currently available route's destination, model selection and
declared environment and requirement, enforcement status, pending person
prompt/input contract, and recorded head and resolution options from State §7. The
driver sees gate evaluation status and reason when stopped. It uses the one
available route calculation below; it never fabricates a route for an unavailable
model or exhausted loop.

The driver view shows retained model-call provenance, provider, attempt,
requested/attempted/reported identity, explicit metadata absence, token fields,
status/stop reason and call/response/diagnostic references, alongside the current
head. A declared fallback list is marked inactive. The agent view remains the
selected task and response contract, with no call summary, keys, login data,
run identity, intent or gateway binding.

The agent view retains Views §4's step id/operation, program id only, task
instructions/response contract and only bound input values. It excludes run id,
intent, halt details, step count, evidence locations, paths/digests, other
programs and unenforced controls. This contract narrows Views §4's conditional
route-choice presentation: a model action is never shown route names or
destinations, because §4 prohibits model routing. A person sees a separate
pause presentation, not an agent view. Where an agent program needs tool
names, it sees only the names declared on its command surface. The view
limits supplied information, not OS reachability.

The runner calculates available routes **once per recorded head and position**:
start with that gate's authored routes and apply the captured cases and
runner-observed return count. Before a return bound is spent, include its
authored return edge and exclude its distinct limit-exit edge; once spent,
exclude the return edge and include the limit-exit edge. Apply other
declaration and admission constraints to the remaining routes. For
non-discussion bounds the acceptance edge remains available at either count.
For a pending discussion person turn, use the count that accepting that
observation will produce (the recorded count plus one); retain that completed
count in its observation's `runner_evidence_ref`. Thus the final round's person
view already shows the acceptance-at-limit and denial-at-limit edges to the
summary, and the gate uses the same count after input. At the limit only those
summary edges are available; the summary's following person pause exposes its
declared choices under §6. Budget is checked before admitting the next work
intent, including a person's input intent. An accepted observation may always
take its available gate route even when the remaining work budget is zero; its
transition consumes no further work unit. The driver view, program request
where a nonmodel program needs outcome information, and person presentation all
use this same result. The model view receives only its response contract. The
runner checks the calculation again at gate evaluation under the current head.
`BINDS` has the source, selection, empty and refusal meaning of Views §5
item 4, as §5 above spells out, with §6's recorded-value source extension
for summary and discussion restart. This extends the Views contract.

## 9. Step protocol v2

`step_protocol_version: 2` identifies this request, response and view contract
in the `start` entry of Record §3. It is independent of `record_version: 1`.
The runner reads the recorded version before invocation; unsupported versions
stop with `unsupported_step_protocol`, never guessed conversion. A new
incompatible wire shape, streaming semantics or gate predicate language gets
a new step protocol version. Legacy v1 runs follow Record §9 and cannot be
continued as v2.

The v2 request is a closed JSON object: `step_protocol_version`, action id and
kind, `input` from `BINDS`, declared surface ids and environment, accepted
pre-action state fields selected by bindings, response contract, evidence
workspace reference, and an invocation token tied to the durable intent. It
omits whole state unless bound field by field. It omits route names for models.
The v2 response is a closed final object: version, invocation token,
`result`, optional `state_patch`, and declared evidence references. Unknown
control fields and malformed frames stop with `step_response_invalid`. The
runner accepts state only through State §2 validation, then records the final
response and observation under Record §3. Child/fan-out use the same logical
request/response shape but their result is constructed from verified slots.

Streaming consists of ordered `content` chunks, `diagnostic` chunks and one
`final` response frame. Each frame carries the version, invocation token and
monotone sequence; chunks are captured as content/diagnostics and may be shown
as provisional output. Only a valid final frame can produce an accepted
observation. Chunks and the final frame never name or commit a route, change
state or advance the cursor. A stream ending without a valid final frame stops
with `step_response_incomplete`; an action may already have acted, so the
intent remains governed by the journal's unresolved-invocation rule.
The response's `result` is structured JSON, not a one-shot string convention.
Per-action deterministic validation is called a **step check**; **oracle** means
only the final completion check. Step checks can reject or verify an action
result, while the route gate alone selects its next edge.

## 10. Authoring and run commands

The authoring CLI offers `create`, `check`, `run` and `test` for a rail. `create`
builds a local draft declaration with explicit actions, gates, bindings and
surfaces. `check` validates graph/schema, captured file pins, gate case coverage,
model adjacency, loop bounds, child/fan-out declarations and protocol version,
without starting a run. `run` starts a checked rail and then drives it through
the same start/continue interface; `test` runs declared sample inputs and
expected routes/stop reasons on isolated run records. These are authoring
wrappers, not additional run operations. The run API and execution CLI expose
only `start` and `continue`; neither offers a rail-editing operation. A halted
run is resolved by `continue` with its expected head and an offered resolution
(`retry` or `abandon` under State §7, or person input at a pause), never by
changing the captured rail.

## 11. Fault cases and stop reasons

| Case | Runner result |
|---|---|
| Accepted output fails a route gate, including no or multiple matching cases | `gate_result_invalid`; halt retaining the accepted observation and state, no edge selected. |
| Gate missing or malformed at start | `gate_definition_invalid`; no action starts. During the run a changed captured rail stops the next step at Snapshot §5's fingerprint comparison, without a commit. |
| Gate interpreter fails while evaluating accepted observation | `gate_evaluation_failed`; halt with retained observation, no edge selected or action repeated. |
| Requested model unavailable | `model_unavailable`; halt with model-call evidence, no route. |
| Gateway absent, unreachable or failing before or during a call | `gateway_unreachable`; retain request/call evidence, phase, safe diagnostics and whether invocation may have begun. No silent retry. |
| Required provider key or Codex login absent | `gateway_key_missing`; retain provider identifier, safe reason and known invocation state. |
| Provider spawn/call failure, timeout, cancellation or signal | `model_call_failed`; retain available response and execution diagnostics and provider status when reported. |
| An agent-program invocation attempts a model or person call beyond its captured `call_bound` | `agent_call_limit_reached`; stop before opening the call, retain call evidence, no accepted action observation or route. |
| Provider reports a model other than the one attempted for that call, including another declared fallback | `model_identity_mismatch`; halt, no accepted model observation. |
| Person submits anything other than exact acceptance | Declared denial route, including §6's denial-at-limit path to the summary; this is a valid gate result, with the authored route outcome recorded by the transition. |
| Discussion round limit reached | Gate takes the applicable authored acceptance-at-limit or denial-at-limit edge to the summary; the model writes a detailed summary, then the run pauses for the person under §6, subject to the remaining step budget. An attempt to force the spent return outside gate selection stops with `loop_limit_reached`. |
| Declared environment or lifetime cannot be applied | `needs` refuses before invocation with Environments's applicable reason; `prefers` may proceed with a visible `not_enforced` report. `host` proceeds with `not_enforced`. |
| Model output declares a route or control command | `model_route_disobedience`; post-invocation refusal, no edge. |
| Missing final stream frame or malformed response | `step_response_incomplete` or `step_response_invalid`; retain raw response, normalized response if formed, diagnostics and available call references; no observation or edge. |
| Crash after accepted observation, before gate route | `continue` reads the retained observation, required operands and captured gate, evaluates it, and commits the transition without invoking the action or merging state again. If replay inputs are unavailable, it stops and reports `gate_replay_unavailable`. |

Gate evaluation and selected route are one recorded transition, not a separate
side effect. A crash after the transition append returns that committed route;
an incomplete append follows Record §4's prefix/error rules. A gate failure
keeps accepted observation and state while halting at the gate. The open runner
does not promise repair when record or content consistency cannot be checked.

## 12. Contract extensions, tests and scope

| Existing section | Addition or narrowing |
|---|---|
| Snapshot §1 | Gate and surface declarations are rail content covered by existing rail and byte identities; no new identity algorithm. |
| Snapshot §§2–3 | §2's action descriptors and local surface definitions join the declared captured-file set and manifest; no live definition supplies a run. |
| Snapshot §5 | Before each step the runner compares captured file names and sha256 values. A changed gate or surface stops the step and is reported without a commit. |
| Record §2 | `record_version: 1` and its entry kinds remain; `start.step_protocol_version` becomes 2 for new runs. |
| Record §3 | Core `capability` on intents and observations names §2's pinned ENDPOINT for the action kind, including `model` and `person`; intent `capability_bytes_sha256` hashes the actual captured file bytes, even with a null harness. Neither field is nullable. A required `extensions.org.trugs.actions-gates-v2` member on each v2 intent, observation, transition and gate-related, call-limit or model-call refusal/halt holds gate evidence under the closed v2 member schema below. The observation's core `outcome` has the §3 meaning; the transition's core `outcome` equals the member's `route_outcome`. Core `selected` is `true` for `person` and `false` for `tool`, `program`, `model`, `agent_program`, `child` and `fan_out`; only `person` is a v2 decision node under §3. Its `observation_digest` links its accepted person observation rather than using the legacy decision null; the authored edge id is the member's `selected_edge`. A gate halt retains the accepted observation/state and records its reason without a transition; this narrows the general post-invocation refusal placement after observation. Missing or inconsistent v2 evidence is `invalid_record_schema` during new-entry validation or explicit complete verification; runtime reads follow Record §5. |
| Record §§5, 10–11 | New entries and explicit complete verification validate the known v2 namespace as below; runtime reads follow Record §5, while Record §10 retains other unknown namespaces uninterpreted. Its content references are covered by the existing digest. Call attempts and environment reports are referenced content in matching intent/completion extensions; gateway call content and its nested references follow the schema below, with runtime reads under Record §5. A crash after observation uses retained input without reinvocation. |
| State §2 | An accepted patch still commits with the observation; a later route-gate failure retains it. `SUBJECT_TO` remains a value check. |
| State §§3, 5 | Child and fan-out terminal/status mappings become deterministic route-gate cases; slot, cap, prefix and join behavior remains as specified there. |
| State §4 | Gate evaluation costs no separate work unit; a person action's intent replaces the old decision-transition charge. |
| State §§6–7 | `continue` applies the gate to an accepted pending observation without repeating the action; human retry/abandon remains the existing resolution. |
| State §9 | Driver route selection is narrowed to forwarding person input; only the gate selects the edge. |
| Control Surface §4 | For v2 route gates, §2's captured predicate declaration and authored case edges replace the `VALIDATE`/`BINDS` relation-pattern gate encoding; that encoding is not additionally required. Evidence must still be causally downstream of the required act. `BINDS` remains the action input-selection rule in §§5, 8, and `SUBJECT_TO` remains State §2's value check. |
| Control Surface §5.1 | Its rule that a decision actor selects an authored outcome and the rail never selects is deliberately replaced for v2 actions: the actor supplies input, and the route gate selects the authored edge. |
| Control Surface §7 | Budget admission occurs before the next work intent, including person input. An accepted observation may take its available gate route with zero work budget remaining; this narrows the transition-time budget check, since that transition adds no work charge. |
| Control Surface §8 | The person-review rule permits §4's person review for a model–person–model joint, including calls inside agent programs; only the reviewed person input proceeds. Direct model–model and model–success joints still require a qualifying deterministic check or end `unverified`. |
| Views §3 | Add route model/environment, gate, pause and recorded-head information to the driver view. The driver view shows retained model-call provenance, provider, attempt, requested/attempted/reported identity, explicit metadata absence, token fields, status/stop reason and call/response/diagnostic references, alongside the current head. A declared fallback list is marked inactive. The agent view remains the selected task and response contract, with no call summary, keys, login data, run identity, intent or gateway binding. |
| Views §§4–5 | Remove model route-choice presentation, use one available-route calculation where routes are presented, and apply `BINDS` selection as §§5, 8 state, with §6's explicit recorded-value source extension for summary and discussion restart. |

For `step_protocol_version: 2`, the v2 namespace member is a closed object with
required `gate_id`, `rail_id`, `snapshot_id`, `predicate_version`, `input_ref`,
`pre_state_ref`, `post_state_ref`, `output_ref`, `available_routes`,
`matched_case`, `route_outcome`, `selected_edge`, `model_calls_ref`,
`environment_ref`, and `runner_evidence_ref`. Id/version fields are captured
metadata; each `*_ref` is null or a Record §3 content reference with exactly its
four required fields. `available_routes` is a list of unique authored edge ids or
null before gate evaluation. `matched_case`, `route_outcome` and `selected_edge`
are authored ids or null before selection or on gate halt. The intent records
known identity and input/pre-state references; observation adds output/post-state
and required runner-evidence references; transition records the evaluated routes,
matched case and selection. Fields not yet applicable are present as null. A
gate-related, call-limit or model-call refusal or halt carries the evidence available at that
point, with no fabricated selection.

Explicit complete verification of a v2 record checks field types, references, identity against the captured start binding,
gate/case/edge membership, stage-specific nulls, and agreement with core
observation/transition fields. It also checks core capability ids against §2's
captured ENDPOINT binding, intent byte digests against the captured files,
descriptor id/kind for `model` and `person`, and observation capability equality
with its intent; null core capability values or intent byte digests are rejected.
These are complete verification checks, not prerequisites for replay or
continuation during a run. Start and continue read the recorded head, position,
state, pending observation and values needed for the current action or gate, and
stop and report an unusable read under Record §5. Continuing a retained
observation resolves the required gate operands and evaluates the captured gate
without rechecking the captured files or historical payloads. The runner still
validates each new entry's known namespace and core fields before publication, and
keeps the current input, result and state checks and model checks in §§2–4 and 9.
Record's closed core `data` schema is unchanged.

The referenced `model_calls_ref` content lists calls in order, their gateway provenance, response references and
any intervening check's operands and sources, including any person review and the
exact person input and reviewed content references. For an agent-program
invocation these ordered gateway records include model attempts and opened person
calls, linked to that invocation's intent, plus a blocked next call on a
call-limit stop. Explicit complete verification derives the combined count from
those records, checks it against the captured `call_bound`, and rejects an opened
call above the bound or an intra-invocation reset. During an invocation, the
runner still counts calls and checks the bound before opening the next call under
§4.

Record version 1 and step protocol 2 remain. Gateway call content uses schema
version 1 and `model-gateway` provenance, with gateway binding metadata, ordered
calls and check operand references. Its closed fields, nullable absence rules
and per-field sources are specified below. Existing stage 2 scripted/unconfigured
content keeps its historical schema. Intents carry known evidence with no
fabricated call; model completion/refusal/halt retains available call content,
including gateway and response faults. Complete verification reads both variants
and their nested content references; runtime reads follow Record §5.

Retain the stage 2 evidence shape and verifier for existing
`unconfigured`/`scripted-local-test` records. New gateway content has exactly
`schema_version: 1`, `provenance: "model-gateway"`, `gateway`, `calls`, `checks`.
`gateway` holds wire version, gateway instance id, binding id, run id, action id,
attempt number and intent digest. These are safe metadata, derived from the
registered socket binding. `calls` is an ordered list. Stage 3 produces its
single attempt record even when dispatch stops before a provider opens.
Before registration, instance/binding identifiers are null; run/action/attempt
and intent are the runner's known registration request, with invocation state
explicitly false and no claim of gateway-confirmed attribution. A lost
registration acknowledgement retains uncertainty rather than inventing a
confirmed binding.
`checks` retains the existing input/pre-state/post-state/output references;
intervening checks and reviewed person input retain Actions §§4, 6, 12's
existing operand/source and reviewed-content links in the surrounding action
records. Add no invented check or person call inside a provider invocation.

Every call has the following required fields; nullable fields are present as
null. Unknown optional provider metrics stay in captured provider metadata,
not improvised first-class counters.

| Call field | Source and storage |
|---|---|
| `action_id`, `intent_digest`, `attempt` | Gateway socket binding, cross-checked against core intent node/attempt/digest. Stored in `model_calls_ref` content. |
| `provider_id` | Registry-selected provider, null if registration/discovery failed before selection. Same content. |
| `requested_model`, `attempted_model` | Captured resolved model and the exact identifier submitted (equal in stage 3). Same content; no fallback rewriting. |
| `reported_model` | Explicit provider/harness metadata, null when unreported. Model-generated answer text and the configured request are never sources. |
| `token_usage` | Null if absent; otherwise only reported nonnegative `input`, `output`, `total` counts. Retain reported extra metrics in provider metadata. Missing components remain absent; do not calculate total or estimate tokens. |
| `status`, `provider_status`, `fallback_cause` | Gateway normalized `ok`, `unavailable`, `failed`, `timed_out`, `cancelled`, `interrupted` or `gateway_unreachable`; raw provider status/code when reported, otherwise null; fallback cause always null. |
| `request_ref` | Exact agent-view task JSON captured by the runner before dispatch. Its Record §3 object id identifies bytes; no inline prompt in entries. |
| `provider_request_ref` | Exact credential-free prompt/body sent by the adapter, null if not formed. Captures schema/task wrapping separately from the agent request. |
| `raw_response_ref` | Raw model answer bytes, null if no bytes arrived; an actual received empty response has a real empty-byte object. |
| `provider_capture_ref` | JSON content holding references to safe JSONL/HTTP captures, provider metadata, stderr and diagnostics; null if no capture arrived. Free-form output stays in these objects. |
| `transport`, `final_response_ref` | `final` for these gateway providers; reference to normalized closed v2 response when valid, otherwise null. Stage 2's historical `frames` still reads as before. |
| `execution_ref` | Content with timeout, elapsed duration, spawn/exit/signal/cancellation, capture completeness, truncation/seen/kept sizes and `invocation_may_have_begun`. Unknown values are null. Includes the external-call observation limit below. |

Content references always have exactly Record §3's `object_id`, `codec`,
`byte_length`, `media_type`. Request/response content digests are these byte
object identities; providers' request/response byte hashes, where useful for
comparison, are computed from retained bytes, never substituted for references.
The runner publishes all returned objects into its private per-run store before
publishing the call content and completing entry. Gateway-local paths are not
durable evidence. It resolves nested refs for explicit verification and erasure.

The intent extension records known input/pre-state/identity evidence and
`model_calls_ref: null` before a call exists. Observation adds output/post-state,
runner evidence and the completed `model_calls_ref`; transition retains those
references and gate evaluation. Every model-call refusal or halt, including
`gateway_*` and `step_response_*`, has the same available call content in its
v2 member and a detail reference with diagnostics. These evidence requirements apply to all call-related stop reasons.
A pre-dispatch unavailable gateway still records the attempt request and known
identity, with absent response/capture fields. A storage failure may leave only
the durable intent; report that limitation with the last known head.

If the provider reports a model, compare it exactly with `attempted_model`.
Different strings stop with `model_identity_mismatch`, even when the reported
string appears in the captured fallback list. Absent identity is recorded as
null with `reported_model_absent` in execution evidence; it is not rewritten to
the requested value and does not itself assert a mismatch. Successful
transport with absent identity establishes a call with unreported identity,
not provider identity confirmation. The live report flags that absence.

Complete verification checks both evidence variants, bindings, model selection,
reference contents, normalized-response derivation and links to the accepted
observation, checks and gate. Runtime reads stay within Record §5 and validate
new call evidence/current response before publication. Replaying an accepted
observation reads retained values and chooses the captured gate route without
registering a socket, calling a provider or remerging state.

`runner_evidence_ref` retains §2's predicate evidence, including discussion
counters and loop identity; explicit complete verification checks counts and
person-command resets against preceding entries. During a run, the runner reads
the retained counters and loop identity needed for the current view, action or
gate and applies §6's round and restart rules. A new loop's id is the digest of
the person transition that starts it; the first loop uses the run's start-entry
digest. Completed-round counts start at zero for each loop. The summary pause does
not increment that count. The captured declaration and recorded entries determine
these values; a model response never supplies them.

Every operand must resolve through §2's source-to-reference table before gate evaluation. The runner
validates the call/check content against §4 before another model call or a
successful route; an absent required call or check stops progress.

Every model-call refusal or halt retains available call references, including
gateway faults and protocol refusals. An absent or failing gateway stops
`gateway_unreachable` with request/call evidence, phase and whether invocation
may have begun. A missing key or Codex login stops `gateway_key_missing`, naming
provider and safe reason only. An unavailable requested model stops
`model_unavailable`. Provider spawn/call failure, timeout, cancellation or signal
stops `model_call_failed` with available response and execution diagnostics.
Incomplete or invalid final output retains `step_response_incomplete` or
`step_response_invalid`. A dropped connection establishes no absence of provider
work; retry follows existing journal rules.

Future implementation tests at least: equal input gives equal gate route and
recorded replay evidence; capability-reported status checked independently;
captured core capability ids and byte digests for each action kind, including
`person`, `model` and null harnesses; model route disobedience; nontrivial versus
shape-only check across model-model and model-success joints, plus the
reviewed-person joint; model-bearing agent-program graph cycles and per-invocation combined call bounds
(including failed/fallback attempts and person calls), call-limit stops without
reset, and replay count checks; return bound, default/declared discussion rounds,
summary pause, same-run person-command restart and budget accounting; person
acceptance, denial and stale head; empty and partial fan-out; crash after
observation but before gate transition; changed captured gate; requested model
unavailable; provider model mismatch, including a provider reporting an
unattempted declared fallback; streaming final and incomplete streams;
identical available-route calculation across surfaces; missing `BINDS`;
recoverable operands for each §2 source; and refused `needs` versus reported
`prefers`/`host` environment behavior. These cases extend the migration lists
in Record §12 and State §9.

Environments specifies the environment resolver, host/container process launch, the
container-per-instance example and gateway process/key placement. Phase 1b
specifies allow/refuse/stop hooks and signed decisions at a person's pause.
Neither adds a rail-editing run operation.

## 13. Model and person rules

Discussion uses a declared limit or 12 rounds by default, a detailed summary
and person pause, and a person-commanded new loop in the same run within its
step budget (§6).

1. **Fallback policy:** Requested-model unavailability stops with
   `model_unavailable`, including after partial output, with no substitution.
2. **Acceptance record:** Person input and gate result remain in the run record.
3. **Memory writes:** Declarations belong to the memory interface contract.
4. **Discussion model caller:** The cursor calls the discussion model through
   the gateway.
