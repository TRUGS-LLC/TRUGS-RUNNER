# development-orchestration

This example shows seven independently runnable development roles composed into one fixture lifecycle and establishes that even an ACCEPT result from its audit role leads to a person’s decision rather than automatic acceptance.

Execution uses the engine's single v2 start/continue path. Run the commands below
in the [pinned offline checking environment](../../README.md#verify).

This package runs seven development roles independently and composes those exact
role TRUGs into one development lifecycle:

```text
discussion? → recommend? → propose → feasibility → spec → code → audit → human
```

`discussion` and `recommend` are optional. `propose` is the first structured
development input. There is no `brief`, no separate plan audit, and no automatic
acceptance. The code role evaluates buildability at the point of use; the audit
role checks the resulting candidate; the graph then pauses for a human.

This is a runnable, provider-neutral fixture. It does not call a model. The fixture
role implementation exists to prove the protocol, graph composition, routing, and
failure behavior without provider quota.

## What is independently runnable

Each role is its own admitted executable TRUG:

| role | standalone graph | completed result |
|---|---|---|
| `discussion` | `role-discussion.trug.json` | facts, inferences, preferences, and open questions remain distinguishable |
| `recommend` | `role-recommend.trug.json` | one ranked recommendation, confidence, strongest alternative, and next action |
| `propose` | `role-propose.trug.json` | objective, scope, reuse, exclusions, assumptions, and success description |
| `feasibility` | `role-feasibility.trug.json` | every declared surface is `EXISTS`, `ABSENT`, or `UNKNOWN` |
| `spec` | `role-spec.trug.json` | checkable propositions; structure only is validated here |
| `code` | `role-code.trug.json` | a buildability result and, only when buildable, inert candidate changes |
| `audit` | `role-audit.trug.json` | `ACCEPT`, `REPAIR_REQUIRED`, or `REPLAN_REQUIRED` |

All seven consume the same closed request envelope and return the same closed
response envelope. The task-domain envelope remains
`executable-trug.role.v1`; its enclosing step transport is v2, with an invocation
token, structured result, optional state patch and final frame. The envelope schemas are in `schemas/`; the runtime additionally
closes and validates each role's distinct `input` and `result` payload. A role
subcommand runs the role graph; the composed graph starts the same graph with the
same request. Each graph pins its expected role, and there is no orchestration-only
copy of role behavior.

### Explicit prior responses

A context item declares a prior role response only with `kind: "role_response"`.
Its `value` is a closed object with exactly `role` and `response`: `role` declares
which prior role the item supplies, and `response` carries that role's complete
public response envelope. During request admission, before handler lookup or
semantic use, the runtime validates every declared response through the same
closed response validator used at the direct public boundary. The wrapper role
must equal the embedded response role, and the envelope, status, issues,
limitations, and role-specific result must all be valid. A malformed declaration
reaches the graph's typed `invalid_request` terminal even when that declaration is
irrelevant to the receiving role.

After admission, only a valid `completed` target-role response contributes result
semantics. A valid non-completed target contributes none, and a valid response for
another role remains non-semantic. The latest declaration for the target role
takes precedence without falling back to an older completed result.

`kind: "json"` remains arbitrary caller context within the common Unicode policy.
Its contents are never inferred to be a response from field names, field counts,
or protocol-looking values. The declaration is trust-local context only: it does
not establish origin, authentication, authorship, or custody.

### Unicode policy and canonical identities

The protocol operates on decoded JSON. Every object member name and every string
value in a request or response must contain only Unicode scalar values. A decoded
surrogate code point in `U+D800..U+DFFF`—whether lone or adjacent to another
surrogate—is rejected before canonical byte measurement and before a declared
response is validated. At the public role graph this is a typed `invalid_request`,
never a raw encoding or rail exception. The same recursive schema rule covers
closed envelopes, role-specific payloads, unknown keys, and nested `kind: "json"`
values. The repository's Draft 2020-12 validator evaluates that recursive Unicode
reference with the runtime's explicit work stack; all other schema references use
the standard validator. Generic schema processors can still interpret the portable
recursive definition directly.

Valid BMP and non-BMP scalars, combining sequences, and literal backslash-`u` text
remain valid. A JSON escape pair that the decoder resolves to one non-BMP scalar is
therefore valid; a decoded surrogate code unit is not. No Unicode normalization is
performed. Canonical identities are SHA-256 over UTF-8 canonical JSON with sorted
keys, so distinct admitted code-point sequences and literal escape text remain
distinct. A document rejected by this Unicode policy has no canonical identity.

Deep JSON traversals in decoding, Unicode inspection, canonical serialization,
JSON copying, rail state transport, and CLI normalization use explicit work
stacks. There is no protocol nesting limit, and correctness does not depend on
Python's ambient recursion limit. The existing one-MiB canonical request and
response byte ceilings bound admitted size without inventing a depth rejection:
deeply nested valid scalar JSON remains usable, while a surrogate at any depth
reaches `invalid_request` (or `response_invalid` at the direct response boundary).

## Run one role

Start in the repository root:

```sh
export PYTHONPATH=src:examples/development-orchestration
RUN_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/development-orchestration.XXXXXX")

python3 -m development_orchestration roles
python3 -m development_orchestration role discussion \
  --input examples/development-orchestration/fixtures/requests/discussion.json \
  --run-dir "$RUN_ROOT/discussion"
```

Replace `discussion` with any of the seven role names and use the matching request
under `fixtures/requests/`. The output is the complete role response; nothing is
read from a prior conversation.

## Run the composed lifecycle

Without an owner disposition, the graph stops at its decision cursor and the CLI
returns exit `3`:

```sh
python3 -m development_orchestration orchestrate \
  --input examples/development-orchestration/fixtures/project-valid.json \
  --run-dir "$RUN_ROOT/composed"
```

For the deterministic passing fixture, a human may supply the final decision at
invocation or resume the paused run later. This resumes the run above:

```sh
python3 -m development_orchestration orchestrate \
  --input examples/development-orchestration/fixtures/project-valid.json \
  --run-dir "$RUN_ROOT/composed" \
  --owner-decision accept
```

The audit's `ACCEPT` response routes to an owner decision node. It never selects
that node's outcome. `--owner-decision accept` is the explicit human input that
moves the cursor to `accepted`.

## The code buildability gate

The code role produces exactly one of these buildability values before proposing
candidate bytes:

```text
BUILDABLE
CONTRADICTORY_SPECIFICATIONS
UNMEASURABLE_SPECIFICATION
IMPOSSIBLE_UNDER_FROZEN_INPUTS_OR_ENVIRONMENT
UNAVAILABLE_AUTHORITY_OR_CAPABILITY
```

The four refusal fixtures are under `fixtures/buildability/`. A non-buildable
result contains no changes and routes to human replan disposition. This is not a
pre-code plan audit: the code role performs the check it needs before coding.

## How composition works

The development commands use step protocol v2 and the public start/continue API.
Programs receive only BINDS-selected input and emit accepted results and state
patches; captured gates select routes. Person actions retain exact submitted
choices as observations. Only recommend receives discussion in prior context;
other prior results are selected into role-specific inputs where used. Start captures the
parent, all seven directly declared role rails, the registry, local runtime
sources and package initializer. Each state key has an authored shallow schema
and replaces its whole value; domain validation still checks requests, responses,
workflow and review packets.

The composed capability starts ordinary independent runs in
`RUN_DIR/roles/<number>-<role>`, outside the parent's content store. They have
`parent: null` and their own record, lock, snapshot and head. Role definitions come
from the parent's captured tree. Reuse verifies the role's own snapshot, the
selected role identities and exact request, then returns its verified head with
the response evidence. The adapter takes the subrun lock. The driver supplies an explicit application
locator in structured run input, and BINDS selects it for the application adapter.
Each action receives the values selected by its declared bindings.
Before each later role or review uses previous responses, it rechecks every
trace projection against the original subrun input, binding, response and exact
head. A stale projection refuses rather than adopting a newer head.

The example selects `RUN_DIR/../store` for the parent and adapter subrun snapshots.
The resolved store is retained in each binding. Editing installed definitions after start leaves captured runs
usable; editing captured definitions refuses before execution. Python launches
retain the installed runner/SDK dependency while selecting local modules from
captured definitions and disabling bytecode writes.

The CLI forwards each returned head and reports the parent head when it pauses
or finishes. An unresolved parent invocation stops for an explicit caller decision.
If the adapter is explicitly called again with the same request, a matching
terminal independent subrun can supply its response without another role
invocation. Erasing a parent's content does not erase the role subruns or shared
snapshots; erasing a subrun leaves its parent and siblings intact. Maintenance
requires explicit process and external-writer quiescence confirmations.

`tools/build_graphs.py` deterministically renders the seven child graphs, their
content-addressed registry, and the parent graph. `tools/build_fixtures.py` renders
the standalone requests and the buildability fixtures.

## Scope

The seven roles return deterministic fixture responses and inert candidate file
content. The example composes independent application runs; native child and
fan-out coordination remain later-stage work. The open runner executes each run
from its captured snapshot and stops with a reason when a check fails.

Each standalone program action declares a 30-second limit. Each composed program
action declares 300 seconds to cover the role's three steps and the adapter's
checks. The role request's output-byte limit remains part of its domain protocol.

The CLI passes canonical JSON text through explicit v2 bindings and submits the
person's exact disposition: `accept`, `repair`, `replan` or `stop`. Gates map
`repair` and `replan` to the existing `request_repair` and `request_replan` routes. Local content digests identify the files used by a
run. Real model transport, repository writes and deployment belong to separate
work.
