# TRUGS runner — control-surface specification

Adopted by the developer, Arek Starr LLC, 2026-08-31

**Status:** Specification. Describes what the system must be, not what any code
currently does. No implementation, adoption, deployment, security, or acceptance
claim is made here.

**Vocabulary basis:** the published TRUGS commons —
[TRUGS_LANGUAGE/SPEC_vocabulary.md](https://github.com/TRUGS-LLC/TRUGS/blob/main/TRUGS_LANGUAGE/SPEC_vocabulary.md),
[SPEC_grammar.md](https://github.com/TRUGS-LLC/TRUGS/blob/main/TRUGS_LANGUAGE/SPEC_grammar.md),
[TRUGS_PROTOCOL/CORE.md](https://github.com/TRUGS-LLC/TRUGS/blob/main/TRUGS_PROTOCOL/CORE.md).
This specification introduces **no new vocabulary**.

---

## 0. What an executable TRUG is

An executable TRUG is a **control surface**: it bounds what an actor's action can
effect. It is not a program that computes a result. The graph supplies the legal
execution space; a runtime supplies motion; deterministic code supplies every verdict.

The governing invariant, from which the clauses below follow:

> An actor's claim that work is complete never advances the programme. Only admitted
> evidence, accepted by the declared gate, can move the cursor onto an authored
> continuation.

---

## 1. Actors are nodes

Every actor that acts in a programme is a node — `PARTY`, `AGENT`, or `PRINCIPAL`.

Rationale: `SPEC_grammar §2.3` restricts modals (`SHALL`, `SHALL_NOT`, `MAY`) to Actor
subjects. A graph containing no Actor node cannot express an obligation or a
permission about any actor. A control surface whose purpose is bounding an actor
must contain that actor.

Permissions are graph-borne, not prose-borne. Which actor may invoke which capability
is expressed with modals and `GOVERNS` edges, and enforced by the rail. The graph names
the actor whose requests the rail serves; every capability invocation is that actor's,
and is refused unless a `SHALL` or `MAY` edge from it permits the capability. A
`SHALL_NOT` edge refuses explicitly and silence refuses too. A refused invocation
invokes nothing and changes no programme state, cursor or event; it is recorded as a
refusal.

## 2. Declared actions are verbs

A node's action is a TRL verb, carried per the compilation table in
`SPEC_grammar §3` (`VERB` → operation node, `properties.operation`).

The published vocabulary covers this system's actions, including `DELEGATE`
("hand off a stage to another agent to perform"), `VALIDATE`, `RECEIVE`, `EMIT`,
`APPEND`, `RETURN`, `HALT`, `ACCEPT`, `REJECT`, `RETRY`.

## 3. Capabilities are nodes, installed and pinned

The set of capabilities a programme may use is declared **in the graph**, as nodes.
The graph never carries an implementation.

- The host implements each capability by id. Capabilities are installed before a run.
- Admission verifies **presence** and **content identity** (digest) of every declared
  capability before the run starts. A missing or mismatched capability fails at
  admission, not mid-run.
- Closure runs both ways: the graph may not name a capability the host does not
  implement, and the host never exposes a capability the current node does not name.
- A capability's path is relative and resolves inside the install root. An absolute
  path, or one that leaves the root through `..` or a symbolic link, fails admission.

### 3.1 Pinned data, and choices gated against it

A graph may name data — typically a second TRUG — as a node, installed and pinned by
content identity exactly as a capability is, and never executed. A changed data TRUG
fails admission until it is re-pinned.

An observation node may be made **subject to** pinned data for one declared state key.
The gate declares what an admissible choice is — a property the chosen node must carry
and, optionally, its node type — and admission refuses a gate that declares nothing or
whose data holds no admissible node. A value the node's capability proposes for that
key must then be the id of an admissible node. The rail refuses any other value: the
proposal is discarded, nothing of the result is committed, the refusal is recorded,
and the run halts at the node. The worker proposes; the rail refuses or commits. The
gate is checked after the capability, and any worker it ran, has acted: it governs
what the rail does with the choice, not what the worker did in making it (clause 10).
The gate decides membership only; whether the admitted choice was the right one is
clause 6's question.

A gate fails closed. Admission refuses a gate that is incomplete or malformed — no key,
no required property, a key the root does not declare, a property a gate does not read,
a second gate on the same key from the same node — and refuses any other edge ending at
data, so nothing aimed at data is silently ignored. It also refuses a root that starts a
gated key at a value its gate would not admit. At run time, a gated key may be set only
by a node gated on it.

## 4. Gates admit evidence

A gate admits an artifact that is **causally downstream of the required act**. A
claim describing the act is not evidence of it.

A gate is a relation pattern rather than a node kind: an operation whose verb is
`VALIDATE`, which `BINDS` the `RECORD` or `INSTRUMENT` it admits, and `ROUTES` on the
outcome.

Local gates test **occurrence**, not completion. Completion is clause 6.

## 5. Outcome alphabets are complete and exactly covered

Each non-terminal node declares its complete outcome set. Its outgoing `ROUTES` edges
must cover exactly that set — no unrouted outcome, no routed outcome the node cannot
produce. Admission refuses otherwise.

This is what makes routing graph-authored. It is the mechanism by which clause 9 holds.

### 5.1 Observation nodes and decision nodes

A node is one of three kinds, declared in the graph. A **terminal** declares no
outcome and authors no continuation; the other two are:

- An **observation node**'s outcome is computed by the rail. The orchestrating actor
  relays it, and a relayed outcome that does not match the observation is refused.
- A **decision node**'s outcome is selected by the orchestrating actor from the node's
  authored alphabet. Any authored outcome is admitted; an unauthored one is refused.

The invariant holds across both: an actor may choose freely among authored
continuations, and may never assert an outcome the rail could have observed and did
not.

Discretion is therefore visible in the graph as a node. That is what makes it
measurable — a choice spread across edges has nothing to attach a rating to. A
decision node's completion is not testable locally; it is judged by the oracle of
clause 6, like any other wrong-but-legal outcome.

Where a **decision** node's alphabet includes a continuation returning to an earlier
node, the graph declares the bound and the rail enforces it. Once the bound is spent
the returning continuation leaves the node's admissible outcomes: the rail withdraws
the option, and the actor still selects from what remains. The rail never selects. A
bound entrusted to the actor it bounds is not a bound.

An **observation** node's returning continuation is the programme's own loop. Nothing
is chosen there, so it is bounded by the state it advances and by the programme step
budget rather than by a declared count.

## 6. Completion is decided by a deterministic oracle

The final verdict is produced by an installed deterministic test, not by an agent, and
it is a verdict on **completion**, not on correctness.

Rationale: an instrument must be more reliable than what it measures. A probabilistic
auditor yields a probabilistic verdict, relocating uncertainty rather than removing it.

Correctness is a judgment about intent. The only way to make something judge intent is
to give it judgment, which makes it another opinion and destroys the property that made
it an oracle. Completion — whether conditions stated in advance now hold — is decidable
without judgment, and is therefore the only question an instrument may be asked.

Consequences that are requirements, not preferences:

- The oracle is trusted code: digest-pinned per clause 3, and outside the run's
  writable domain.
- The oracle is **unreachable by the worker**. A worker able to invoke the oracle can
  read the answer, which invalidates every rate measured from the run. This
  implementation meets that only by disclosure — the worker is given no path to the
  oracle — not by isolation. Where the worker is untrusted, the requirement is met by
  containing it in its environment (clause 10), which this project does not provide.
- Integrity and completion are reported as separate checks. They fail for different
  reasons and must not be conflated.
- The conditions are stated in **one artifact**, and the worker is shown that same
  artifact. A requirement restated in prose for the worker and encoded separately for
  the oracle is two specifications that may disagree; when they do, an actor can do
  exactly what it was asked and still be marked as failing.

Corollary — a statement criterion: a node for which no deterministic test can be
written does not yet have its conditions stated precisely enough. That is a fact about
the specification, not about the node, and the remedy is to state them.

## 6.1 The oracle is held to the rail

The oracle is not a trusted judge standing outside the system. It is a node inside it,
subject to the same interlocking as every other node, and enforced by the same refusal.

- It returns one of the outcomes its node declares, and nothing else. It does not
  raise, does not exit silently, and does not run without a bound.
- The inability to evaluate is itself an authored outcome. There is no state in which
  the oracle returns nothing.
- Its work is bounded by construction. Enumerated conditions are finite; establishing a
  semantic property of an artifact the oracle did not author is not, which is the
  practical reason clause 6 admits only completion.
- A capability timeout is a backstop against a broken capability, never a design
  mechanism. A capability that relies on the timeout to stop is not held to the rail; it
  is being cut off by it, and the cursor it leaves behind is outside the alphabet.

This is what distinguishes an instrument from an opinion. An opinion may decline; an
instrument returns a reading, or reports that it could not take one.

## 7. The orchestrator proposes; it never commits

An orchestrating actor supplies motion: it asks the rail for the current surface,
invokes the declared capability, and requests a continuation. It makes a real judgment
— that the work is done, and which continuation to request — and that judgment is
adjudicated before it takes effect.

- The rail observes the outcome; the orchestrator relays it.
- The rail refuses a relayed outcome that does not match the observation, and any edge
  the graph does not author.
- Orchestrator failure is therefore a **liveness** failure, never a safety failure: an
  interrupted run stalls at a committed cursor. It cannot skip a node, fabricate a
  verdict, or produce a wrong result.
- State, cursor and event commit in one transaction so a stalled run is resumable from
  its committed cursor. Resuming relays an observation already committed rather than
  invoking its capability a second time.
- Invocation is two-phase. An intent naming the node, capability and attempt commits
  before the capability is invoked; the observation commits after it. An intent with no
  committed observation is ambiguous — the capability may or may not have acted — and
  is never invoked again automatically: the run halts at that node for a person.
- The step budget is checked before a capability is invoked as well as at the
  transition, so a run with no step left invokes nothing.

## 8. No two probabilistic components may be adjacent

Every probabilistic component fails into a deterministic catcher. Worker error becomes
a wrong-but-legal outcome caught by the oracle; orchestrator error becomes a refused
transition caught by the rail.

Where one model's output feeds another model's judgment with no deterministic check
between them, the chain is unsound at that joint.

## 9. The host holds implementations only

The host may hold the implementation of a capability. The host may not hold which
capabilities exist in a programme, which node exposes which, what outcomes each can
produce, or what follows an outcome.

**Acceptance test for this specification:**

> If changing the programme's behavior requires editing host code, the boundary is in
> the wrong place.

---

## Validation and the profile

`CORE.md` states that node `type` and edge `relation` are "Any string value … Not
validated by Core (Branch-specific)". CORE therefore cannot enforce clauses 1–3.

Enforcement is a **profile**, declared in `capabilities.profiles` — not a new branch
and not new words. The profile binds an executable TRUG to the published vocabulary
and the published composition tables (`SPEC_grammar §2.3` modals-on-Actors,
`§2.7` preposition compatibility), and adds the admission rules in clauses 3 and 5.

## 10. Commitment is bounded; reasoning is not

A control surface constrains consequential action, never private reasoning. An actor
inside a run may investigate, search, read, reason and generate alternatives without
limit. What it may not do is take an effect the current surface does not authorize.

Any host adapter enforcing a run must therefore refuse **effectful** actions that are
off-surface while leaving reading and reasoning untouched. A rail that also bounds
thinking is a straitjacket, and it would forfeit the judgment the actor is there to
supply.

The rail itself is not such an adapter. It constrains what the rail does — which
capability it invokes, at whose request, within what budget, and what it commits from a
result or a worker's choice. It does not constrain what a worker program does while it
runs: a worker is an ordinary process under the host's identity, launched by a
capability. A deployment that runs an untrusted worker must contain it in its
environment, such as a VM; a locked-down system is a separate layer this project does
not provide.

## Encoding

Decisions the profile enforces, so that a graph author has one legal way to say each
thing:

| Concern | Encoding |
|---|---|
| the capability a node invokes | a `TO` edge to an `ENDPOINT` node, per the published example `WRITE RESULT TO ENDPOINT output` |
| a node's action | `properties.operation`, a TRUG/L verb, per `SPEC_grammar §3` |
| the programme's initial state | `properties.state` on the root: the keys a capability may patch, with their starting values. It carries no input |
| a node's outcome alphabet | `properties.outcomes`, complete and exactly covered by its continuations |
| a continuation | a `ROUTES` edge, or a `RETURNS_TO` edge where it returns to an earlier node; both carry the outcome they follow in `properties.on` |
| a node's kind | `properties.kind`, one of observation, decision or terminal, per clause 5.1 |
| a capability's installed identity | `properties.path` and `properties.digest` (`sha256:<64 hex>`) on the `ENDPOINT` node |
| a bounded return | `properties.bound`, a positive integer on the node authoring the `RETURNS_TO` continuation, enforced by the rail |
| the actor the rail serves | `properties.actor` on the root, naming an Actor node |
| pinned data | a `DATA` node declaring `properties.path` and `properties.digest`, pinned and admitted as a capability is |
| a gated choice | a `SUBJECT_TO` edge from an observation node to pinned data, carrying the constrained state key in `properties.key`, the property an admissible node must carry in `properties.requires`, and optionally its node type in `properties.type` |
| permissions | at most one modal from one actor toward one target; conflicting modals fail admission |

An obligation or permission is carried as an edge whose `relation` is a modal
(`SHALL`, `SHALL_NOT`, `MAY`) originating at an Actor node, per `SPEC_grammar §3`
and the Actor-subject rule of `§2.3`.

`ROUTES` is constrained by `§2.7` to `Actor, Container -> Actor, Container`. Terminal
nodes must therefore carry an Actor or Container type to be routable, rather than an
Outcome type. Terminals are typed `STAGE`.

`EXIT` is the noun that fits a terminal exactly — "the point where data leaves a scope"
— but it is a Boundary, and no continuation relation may target a Boundary. That
tension is unresolved in the vocabulary and is recorded here rather than worked around.

**Known compliance gap.** `trug compliance` rule C2 treats every `STAGE` node as a
public code artifact and requires a matching Python symbol, which no runtime graph can
satisfy. See TRUGS-LLC/TRUGS-TOOLS#18. The terminals are not retyped to a Container
noun outside C2's set, because choosing a noun to satisfy a mis-scoped check would make
the graph less accurate than leaving the check failing.

## Invocation and adapters

The core is host-agnostic and knows nothing about how it was called. Invocation
surfaces are thin adapters over it.

An executable TRUG is not a skill. A skill loads instructions and relies on the model
complying; that is the failure this substrate exists to remove. Invoking an executable
TRUG means *enter this control surface — until it terminates, the legal moves are the
ones it authorizes*. The agent does not use the programme; the programme drives the
agent.

It follows that the invocation token is the least important part of an adapter. A
character cannot refuse. What makes an invocation an executable TRUG rather than a
skill is that something denies an off-surface action, so an adapter is built
enforcement first and sigil last.

## Out of scope

- **Self-modifying graphs.** An executable TRUG is immutable for the life of a run.
- Cryptographic custody and attribution.
- Production confinement, deployment, and crash-resume beyond clause 7.

## Open questions

- What constrains the input a run is invoked with. The graph carries an input schema
  node that `BINDS` the programme, but nothing yet reads it, and the rail deliberately
  holds no input policy of its own — an empty word is accepted rather than refused by
  host code, because refusing it would be the host deciding what the programme accepts.

- Whether measured per-node reliability becomes a declared node property, making
  composed reliability a computable property of the graph.
- Which nodes declare themselves replayable, so verification can recompute the
  deterministic majority and ledger-audit only the agent nodes.
