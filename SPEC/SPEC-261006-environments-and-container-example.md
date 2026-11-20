# SPEC — Environments and the container example

Adopted by the developer, Arek Starr LLC, 2026-10-06

These are runner rules. **A run never changes its rail.** “Snapshot”
means `SPEC/SPEC-261003-snapshot-identity-pinning.md`; “Record” means
`SPEC/SPEC-261003-run-record.md`. The specification
`SPEC/SPEC-261005-actions-gates-and-step-protocol.md` (Actions) defines action kinds,
command surfaces (§5), model selection and gateway call records (§7), and the
v2 record extension (§12). The environment contract complements Actions: Actions §5 includes `environment_requirement`, and
§7 refuses an unavailable `needs` environment under Environments. If a `needs` action's
declared environment or lifetime cannot be applied, the runner refuses under
D11. `prefers` permits a reported substitution; `host` reports `not_enforced`
because it has no runner confinement. Host identity checks below also apply.

## 1. Existing behavior and contract scope

| Existing behavior | Source |
|---|---|
| The current runner invokes a pinned capability as a host subprocess and reads from the installed root. | `src/executable_trug/rail.py:324–378`; `rail.py:171–175`. |
| Snapshot and per-action surfaces are specifications, not current runtime behavior. | Snapshot §§2–5; Actions §5; current request construction at `rail.py:324–340`. |
| The walking skeleton connects a worker to a local model through a host Unix-socket forwarder inside a container with no network route. | The walking skeleton uses a forwarder; it does not provide the full environment contract. |
| The skeleton does not pin its image by digest or declare environments in a rail. | `skeleton/worker/Dockerfile` and `skeleton/container.sh`. |

The environment contract in §§2–8 comprises: closed declarations and snapshot
binding; D11 refusal for an unavailable `needs` environment or lifetime and
visible `not_enforced` continuation for `prefers` and `host`; captured host
identity expectations, per-launch observations, mismatch refusal and `unpinned`
reporting, including host fallback; host/container launch;
gateway placement and call records; the example's scope; the format split; named
fault stops; and the Phase 1b boundary. These rules are not yet implemented.

## 2. Declaration and capture

Each action node declares `properties.command_surface.environment` as `host` or
the id of one container declaration in the captured rail (Actions §5), and declares
`properties.command_surface.environment_requirement` as `needs | prefers`. This
agrees with Actions §5's current closed `command_surface` list. `needs` means the runner
refuses the action unless it can launch in its declared environment; `prefers` permits the
explicit host fallback in §3. An action naming `host` uses `needs`: the runner
can launch it on the host subject to the identity checks below, but reports
confinement as `not_enforced`.
The rail document's root `environments` map (not an action property) has unique
ids and closed container entries. At admission, the runner reads each action
node's two `properties.command_surface` fields from the captured rail, then
resolves a non-`host` environment id against that same captured root map. It
rejects a missing, unknown or ambiguous id or a missing requirement. Each
container entry declares:

| Field | Declaration rule |
|---|---|
| `image` | Immutable image reference with digest; tags alone fail admission. |
| `mounts` | List of source ids from the action's declared `files` or selected run artifacts, destination paths, and `read_only` Boolean. No undeclared source or overlapping destination. |
| `network` | Defaults to `none` when omitted; an explicit allowlist of destinations and protocols is the alternative. An adapter unable to apply the resulting policy reports `not_enforced`; `needs` then refuses. |
| `variables` | Literal, non-secret name/value map for the process. No ambient inheritance. |
| `limits` | Optional positive CPU, memory and process-count ceilings; only declared ceilings must be applied. |
| `user` | Numeric non-root uid and gid. |
| `lifetime` | `step` or `instance`. |

Host identity expectations may be declared in the rail root's optional
`host_resources` map and in an action node's optional `properties.host_resources`
map, outside Actions's closed `command_surface`. Both maps have only these optional
fields: `interpreter_version`, `sdk_version`, `runner_version` and
`worker_command_digest`. Versions are exact strings; the worker digest is a
byte `sha256:<hex>` of the external worker command's executable file. The command
means the external worker selected by the adapter for this action, not its
arguments or a shell command string. Each action field overrides the matching
rail field; omission inherits the rail field, and omission at both levels means
no expected identity for that resource. Unknown fields or malformed values fail
admission. These declarations pin expected identities, not external resource
bytes; no interpreter, installed package or external worker is copied into the
snapshot. They apply to every host launch, including a `prefers` fallback.

No secret value is a rail variable. An operator-supplied gateway socket location
is an adapter binding, reported by name without disclosing private host paths in
a view. The root map, each action's environment and requirement, and image,
mounts, network, variables, limits, user and lifetime, plus both levels of
`host_resources` declarations, are part of the rail
content covered by Snapshot §1's `rail_id` and byte digest. Local mount
sources use the captured `ENDPOINT`/`DATA` declarations and Snapshot §§2–3's
manifest; run artifacts remain in the run folder. Start and every step resolve
from the captured rail and compare captured file names and sha256 values before
each step under Snapshot §5. The image digest and
operator-selected runtime binding are recorded with each resolved action; image
bytes and host runtime configuration are external environment resources, not
snapshot files. No live rail or image tag replaces the captured declaration.

## 3. Resolver and launch

Before an action, the runner resolves its captured surface, checks all declared
sources, selects the environment, and records `{action_id, declared_environment,
requirement, actual_environment, declared_lifetime, actual_lifetime,
enforcement_status, reason, image_digest}` in the
run log and driver view. `image_digest` is null for host. The agent view receives
only the action's declared inputs (Actions §§5, 8). The possible statuses are
`enforced` for an adapter that applied every declared container setting and
`not_enforced` for host execution or any unapplied declared control. The report
names each unapplied control. “Enforced” describes the adapter's applied settings,
not a security attestation.

As Actions §7 also specifies, a `needs` action is refused before
invocation if its declared environment or lifetime cannot be applied. A `prefers`
action may proceed with a reported host or lifetime substitution; `host` proceeds
with a `not_enforced` report because it has no runner confinement, subject to
the host identity checks below.

With no container runtime configured, the runner launches a `host` action on the
host and records `not_enforced: host has no runner confinement`. For a declared
container with `prefers`, it launches the action on the host and records
`not_enforced: container runtime unavailable`; with `needs`, it refuses before
invocation with `environment_unavailable`. A configured runtime that cannot
apply a named mount, network rule, limit or user has the same `prefers` fallback
or `needs` refusal, naming the failed control. The runner never quietly changes
the declared environment. The host fallback is visible before invocation and in
the run log. The operator can decline to continue after seeing that report.
If the declared image is absent, `prefers` falls back to host with
`not_enforced: declared image unavailable`, while `needs` refuses with
`image_unavailable`. Bytes that do not match the declared digest always stop
with `image_digest_mismatch`, regardless of requirement.

Before each host invocation, after selecting the actual environment and before
starting the action process, the runner observes the selected host interpreter's
version, the installed SDK and runner package versions used for that launch, and
the byte digest of the selected external worker command's executable file. It
records these four resources separately in the run log and driver view, with
`action_id`, attempt, effective expected identity (null when undeclared), observed
identity and comparison status. If no external worker is used, its observed
identity is `not_used`; a declared worker digest then mismatches. With no declared
identity, the resource's status is `unpinned`, alongside what was observed. A
matching declared identity is `matched`; a differing identity is `mismatch`.
The report contains resource names and identities, not private host paths,
command arguments or credential values. These diagnostics do not enter the
agent view.

A mismatch for any of these four resources refuses before invocation with
`host_resource_mismatch`, naming the resource and expected and observed identities.
This rule applies to `needs`, `prefers` and declared `host`, including a preferred
container's host fallback. If a required observation cannot be obtained, the
runner stops before invocation with `host_resource_identity_unavailable`, naming
the resource and diagnostic; it does not invent an identity. In the absence of
a mismatch or observation failure, `unpinned` resources permit launch and are
reported each time. Host identity status is separate from confinement:
`matched` does not change the host's `not_enforced` confinement report. These
observations neither confine the process nor guarantee resource stability after
the check. This identity policy is unverified as implemented behavior.

Host and container launches start from an empty environment-variable map. The
runner adds only declared literal variables and necessary adapter variables
(such as the declared gateway socket location), and records the names of those
adapter additions. It does not pass the driver's environment or provider keys.
For container launch it resolves each declared read source to the immutable
snapshot or selected run artifact, mounts only that action's declared sources at
its declared destinations, and mounts that action's own writable workspace.
The instance-wide run folder, including other actions' files and the run record,
stays on the runner's side and is never mounted into an action container. Only
the specific run artifacts declared by the action are mounted alongside its
workspace. Before reusing a container for another action, the runner removes
the preceding action's workspace and artifact mounts and supplies the next
action's workspace and declared mounts. For a model-using action it also mounts
the gateway adapter socket directory described in §4. A source marked read-only
is mounted read-only. An input marked writable must be a selected run artifact,
never a snapshot definition. The runner supplies
no other intentional bind mounts. Host launch passes the same selected paths and request
fields, but the host OS may permit other reads and writes; its report remains
`not_enforced`. `BINDS` remains the sole request-input selector (Actions §5).

The runner offers both lifetimes. `step` creates an action container for that
step and stops it after the attempt. `instance` keeps a container for one runner
instance and stops it when the instance ends. The runner keeps a separate
reusable instance-lifetime container for each distinct set of image, declared
mounts, network, variables, limits, user and gateway socket-directory presence,
and uses the container matching the action. Different control sets do not by
themselves cause refusal. The runner refuses a `needs` action with
`environment_unavailable` only when it cannot supply that action's declared
environment or lifetime, naming what is unavailable. For a `prefers` action it
may use a fresh step container when it cannot supply the declared instance
lifetime, reporting the substitution before invocation and in the run log.
The action workspace and gateway socket directory are adapter resources, not
rail file mounts; workspace and artifact selection still follow the preceding
paragraph. The runner does not promise crash-safe cleanup; a launch or
cleanup failure stops and reports.

**Compatibility with Actions §§5, 7.** Actions requires the
`environment_requirement` field, D11 refusal when a `needs` environment or
lifetime cannot be supplied, and reported continuation for permitted `prefers`
substitutions and `host` launches. Host launches also require the identity
checks above; a lack of confinement alone does not refuse a host action.

## 4. Gateway process and key placement

For stage 3 host `model` actions the gateway is a separately started operator
process. The runner receives an explicit operator control-socket locator. After
a durable intent it registers run, action, attempt and intent identity; the
gateway binds a fresh attempt socket and derives call attribution from that
endpoint. The binding ends and its socket is removed when the attempt ends,
including stops. Provider keys and the existing Codex login stay in the gateway's
private configuration custody; their paths and values are omitted from rails,
snapshots, requests, records and views. The container mount, reuse and launch
paragraphs describe environment behavior that is not yet implemented.

Configuration and wire codecs are separate from process execution, socket
lifecycle and provider execution.
The operator configuration is a closed UTF-8 JSON object with required
`gateway_protocol_version: 1`, absolute `runtime_dir` and `control_socket` paths
(the control socket is immediately inside the runtime directory), and `models`.
Optional `call_timeout_seconds` defaults to 300, is positive and at most
1,000,000,000 seconds. Optional `limits` has exactly positive integer
`frame_bytes`, `capture_bytes` and `diagnostic_bytes`; defaults are 8 MiB,
4 MiB and 4096 bytes, with ceilings of 64 MiB, 48 MiB and 64 KiB respectively.
Configuration input is at most 1 MiB, with at most 256 exact model identifiers.

Each `models` entry has exactly `provider_id` and `settings`. The finite provider
registry contains `sol` and `local-vllm`. Sol settings have exactly absolute
`executable`, `expected_version`, `executable_sha256` (a byte SHA-256 identity)
and `login_home` (absolute, or null for known absence). Local settings have
`base_url`, exact `served_model` and optional `credential` (string or null).
The base URL uses HTTP or HTTPS at a loopback IP literal or `localhost`, with
no userinfo, query or fragment. The served model equals the registry key.
Resolution uses exact identifiers; an absent identifier reports
`model_unavailable`. Settings remain gateway configuration. The public identity
projection has only `requested_model` and `provider_id`. Configuration diagnostics
are fixed codes, with no configuration values. Decoding checks declarations;
provider launch later checks the named resources and credentials.

Gateway wire version 1 is independent of step protocol 2 and record version 1.
Each frame has a four-byte unsigned network-order payload length followed by
that many UTF-8 JSON bytes. Zero and over-limit lengths stop before the decoder
accumulates the body. Objects have unique members and finite JSON numbers.
Every message has exactly `gateway_protocol_version: 1`, `kind` and its fields
below. Missing, unknown, malformed, incomplete or unsupported messages stop
with a fixed codec reason; the decoder retains up to `diagnostic_bytes` of the
failing frame, the consumed byte count and truncation flag for the client to
publish as evidence. Received bytes stay separate from printable diagnostics.
A failed decoder ends that connection's decoding; no format guessing follows.

| `kind` | Required fields in addition to version and kind |
|---|---|
| `register` | `run_id`, `action_id`, positive integer `attempt`, `intent_digest` (Record's `tci1-sha256-…` entry address), `invocation_token`. |
| `registered` | `gateway_instance_id`, `binding_id`, absolute `attempt_socket`, `binding` (exactly the five registration fields). |
| `call` | `requested_model`, `task` (the exact agent-view task object). Run/action/attempt attribution comes from the registered endpoint. |
| `completion` | `gateway_instance_id`, `binding_id`, `provider_id`, `requested_model`, `attempted_model`, `reported_model`, `status`, `provider_status`, `token_usage`, `invocation_may_have_begun`, `capture_complete`, `captures`, `reason_code`. |
| `close` | `gateway_instance_id`, `binding_id`, `cause`: `completed`, `refused`, `timed_out`, `cancelled` or `control_lost`. |
| `closed` | `gateway_instance_id`, `binding_id`, Boolean `socket_removed`; false reports incomplete cleanup. |
| `error` | `gateway_instance_id`, `binding_id`, `provider_id`, `reason_code`, `phase`, Boolean `invocation_may_have_begun`. Instance and binding are both null before a confirmed binding. |

Identifiers are nonempty UTF-8 strings, at most 4096 bytes, with no NUL.
Completion `attempted_model` equals `requested_model`; reported identity is a
string or null. `provider_id` is a registry identifier or null when selection
is absent. `status` is `ok`, `unavailable`, `failed`, `timed_out`, `cancelled`,
`interrupted` or `gateway_unreachable`. `provider_status` is an integer, a
nonempty bounded string or null. `token_usage` is null or an object with only
individually reported nonnegative integer `input`, `output`, `total` members;
missing components stay absent. Invocation and capture-completeness flags are
Booleans. `captures` has exactly `provider_request`, `raw_response`,
`provider_capture`, `final_response` and `execution`, each canonical base64 or
null. An empty encoded string means received empty bytes, distinct from null.
Each capture and their decoded total fit `capture_bytes`; encoded size is
checked before base64 allocation. The frame limit bounds their entire envelope.
These byte captures are transient transport; the runner later publishes content
references. Provider capture and execution bytes hold the metadata described in
PLAN-261017 §4. An `ok` completion requires a selected provider, possible
invocation, complete capture, raw and final response bytes and null reason;
other statuses require a stop reason and may retain partial captures.

Stop reasons are `gateway_unreachable`, `gateway_key_missing`,
`model_unavailable`, `model_identity_mismatch`, `model_call_failed`,
`step_response_incomplete`, `step_response_invalid` or
`model_route_disobedience`. Error phases are `configuration`, `registration`,
`connect`, `dispatch`, `capture`, `completion`, `closure`. No free-form diagnostic
or configuration dump is a wire error field. Before dispatch, known invocation
state is false; after dispatch or uncertain loss it is true. The client stops
and retains available captures on protocol or transport failure, without an
automatic retry. Every attempt registers afresh; completion is cross-checked
against the retained intent. The gateway closes and removes the endpoint on
completion, refusal, timeout, cancellation or control-session loss, and the
runner requests closure in its finally path. The configured deadline bounds
spawn/connect through complete capture. Cleanup failure is reported with the
available evidence. Requested-model unavailability stops `model_unavailable`;
fallback declarations stay inactive and `fallback_cause` stays null.

Stage 3 supplies Sol through one `codex exec` per external call and the
operator's local vLLM endpoint. The gateway chooses the provider configured for
the exact requested model. Hosted pay-per-use providers and action-container
networking follow under a later decision. Gateway configuration is separate
from rail configuration.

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

The gateway records each attempted call's action id, requested and attempted
model, provider-reported model, reported tokens, request/response digests,
status and fallback cause, and hands the record to Actions §12's `model_calls_ref`
content. It records unavailable fields as absent rather than inventing counts.
A `model` action uses the cursor's adapter.

The following container design remains later environment work:

At container launch, the runner
mounts one dedicated gateway adapter socket directory into that container;
this is the adapter resource allowed by §3, not a rail file mount. For each
attempt, the runner places a distinct socket in that mounted directory, makes
only that attempt's socket location available to its action, and removes the
socket when the attempt ends. The runner runs only one model-using attempt at a
time in a reused instance container, so no other active attempt socket is in
that container's directory. This also works for later attempts in an existing
instance container without adding a mount.

## 5. Recommended instance container example

The documented example starts one outer container for one runner instance. It
mounts the captured rail tree read-only, mounts that instance's run folder
writable for the runner itself, and gives the runner a private Unix socket to
the host gateway. The whole run folder is mounted only for the runner; action
containers receive their own workspaces and declared artifact mounts under §3. It
uses an image pinned by digest, `network: none`, an ordinary numeric user,
read-only root filesystem, dropped capabilities, no new privileges and explicit
resource limits. The skeleton's `container.sh`, `net/forwarder.py`, `net/up.sh`
and `worker/Dockerfile` provide container and forwarding components. Snapshot
binding, image digest pinning, call recording and cleanup reports are not yet
implemented in that example.

The outer container separates that runner instance's writable run folder from
other instance folders and limits its direct network route under the configured
container runtime. It does not prove that a model call is recorded, constrain a
host action, protect against the operator or runtime, or enforce each inner
action's file surface merely because the whole rail tree is mounted. Per-action
selection and `needs` handling in §§2–3 still apply inside the example. The
example is recommended documentation; the open runner does not require it or
confine by default.

## 6. Existing control-surface format split

`SPEC/SPEC-260831-control-surface.md` remains unchanged. Its future open-format
successor belongs in `SPEC/` of the open engine. A separate interlock-and-recorder specification covers enforcement and
recorder guarantees outside the open format. The split maps the existing sections as follows:

| Existing sections | Destination and boundary |
|---|---|
| §§0–3, including §3.1 | Open format: rail shape, actors, operations, pinned definitions and data declarations. |
| §§4–5.1 | Open format for gate and outcome syntax; private specification for any additional enforcement or recorder obligations described there. |
| §§6–6.1 | Open format for deterministic completion and oracle declaration; private specification for oracle isolation, interlock and recorder guarantees. |
| §§7–8 | Open format for transition, intent and adjacency rules; private specification for guarantees beyond the open runner's stop-and-report behavior. |
| §9, “Validation and the profile”, “Encoding” | Open format for host-independent declarations, vocabulary checks and encodings; private specification for host control beyond open-runner admission. |
| §10, bounded commitment | Open format for declared action surfaces and the open runner's refusal of off-surface runner-mediated effects; private specification for host-adapter refusal of other off-surface effects. Reading and reasoning remain unrestricted by either action surface. |
| §10, “Invocation and adapters”, “Out of scope”, “Open questions” | Open format for the boundary and public adapter contract; private specification for effect control, secure adapters and recorder behavior. Open questions remain questions until separately decided. |

The open successor states what a rail encodes and what the open runner checks;
it does not acquire private enforcement guarantees by copying a sentence from
the existing document.

## 7. Faults and stop reasons

| Fault | Runner behavior and stop reason |
|---|---|
| Declared image absent | Before invocation, a `prefers` action falls back to host with a visible and logged `not_enforced` report; a `needs` action refuses with `image_unavailable`, naming image reference and action. No tag substitution. |
| Image bytes do not match the declared digest | Stop `image_digest_mismatch` before invocation for either requirement, naming image reference and action. |
| Container runtime absent or cannot apply a declared control or lifetime for an action with `needs` | Refuse before invocation with `environment_unavailable`, naming the unavailable control or lifetime under D11. |
| Host interpreter, installed SDK/runner package or external worker identity differs from its effective declaration | Refuse before invocation with `host_resource_mismatch` for `needs`, `prefers` and `host`, including host fallback; record the resource and expected and observed identities. |
| Required host resource identity observation fails | Stop before invocation with `host_resource_identity_unavailable`, naming the resource and diagnostic. |
| Gateway absent, unreachable or failing before or during a model call | Stop `gateway_unreachable`; retain request/call evidence, phase, safe diagnostics and whether invocation may have begun. No silent retry. |
| Required provider key or Codex login missing at the gateway | Stop `gateway_key_missing`, naming provider and safe reason only, with known invocation state. |
| Requested model unavailable | Stop `model_unavailable`, retaining requested/attempted identity, provider when known and available response/status evidence. No automatic fallback. |
| Provider spawn/call failure, timeout, cancellation or signal | Stop `model_call_failed` with available response and execution diagnostics and provider status when reported. |
| Incomplete or invalid final model output | Stop `step_response_incomplete` or `step_response_invalid`, retaining raw response, normalized response if formed, diagnostics and available call references. |
| Declared mount source missing or changed | Refuse with `mount_unavailable` or Snapshot §5's snapshot mismatch reason before invocation; no live-file fallback. |
| Declared environment or lifetime reports `not_enforced` | As Actions §7 also specifies, refuse a `needs` action under D11 when its declared container environment or lifetime cannot be applied; with `prefers` or declared `host`, show and log `not_enforced` for permitted continuation under §3; any host launch must also pass its host identity checks. A host action's lack of confinement does not mean its declared host environment was unavailable. |
| Launch, container exit or cleanup fails | Stop `environment_launch_failed` or `environment_cleanup_failed`, retaining diagnostics under Record §6. |

Every model-call refusal or halt retains available call references, including
gateway faults and protocol refusals. A dropped connection establishes no
absence of provider work; retry follows existing journal rules.

After a stopped attempt the runner records the reason and follows Record and Actions's
intent/observation rules, except that a pre-step captured-file difference is
reported to the caller without a commit under Snapshot §5. A failed connection
does not prove whether a remote call happened. Continuation or retry follows the
declared safe-to-repeat rule; the runner does not automatically repeat an
ambiguous call.

## 8. Scope and limits

Phase 1b defines secure-runner allow/refuse/stop hooks, enforcement and
attestation of applied settings, recorder additions, and failure behavior across
those hooks. The open environment contract does not implement secure-runner behavior,
credential provisioning protocol, production network policy, container runtime
choice or a production boundary for the skeleton. Implementation tests later exercise declaration admission, host and
container resolution, both lifetimes, missing image/digest/runtime/mount/key,
gateway failure, model call records and visible `not_enforced` reports, plus
rail/action host identity expectations, observations on each host launch and
fallback, mismatch refusal, failed observations and `unpinned` reporting. Such
tests cannot change these meanings without developer approval.

The explicit D11 declaration is `environment_requirement: needs | prefers`;
`host` always reports `not_enforced`. A preferred container may fall back to
the host when the runtime cannot apply every declared control. Each distinct
control set uses a separate reusable instance container with each action's
own workspace and declared artifact mounts (§3). The recommended outer
container holds the runner's captured rail tree and whole run folder.
