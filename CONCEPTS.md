# Concepts

Reference for someone building their own executable TRUG. To *use* one, the
[README](README.md) is enough.

## The problem it addresses

An agent fails in two unrelated ways.

**Off-manifold** — it invents a step, skips one, calls something undeclared, or simply
asserts it is finished. This failure is unbounded and unenumerable, which is what
makes a free-running agent hard to engineer around.

**Wrong-but-legal** — it takes an admissible action that happens to be incorrect.

A control surface eliminates the first *structurally*. Afterwards the entire residual
failure space is the graph's own outcome alphabet: finite, typed, and countable. The
gate does not make a model more accurate; it makes a model's errors have a schema.

Accuracy is a separate lever, and it belongs to task difficulty and to the
deterministic oracle that checks the run.

## What makes a graph an executable TRUG

Each of these is enforced rather than requested.

**1 — It is a control surface.** The graph bounds action. It does not compute.

**2 — Actors are nodes.** Every actor that acts is a `PARTY`, `AGENT` or `PRINCIPAL`
in the graph. Modals attach only to Actor subjects, so a graph with no actor in it
cannot express an obligation about one. Permissions are graph-borne, not prose-borne:
`orchestrator SHALL_NOT record_r` is an edge the runtime enforces, not a line in a
prompt the model may ignore. The graph names the actor the rail serves, and the rail
refuses that actor any capability no `SHALL` or `MAY` edge grants it.

**3 — Actions are verbs from the published vocabulary.** A node's action is a TRUG/L
verb — `DELEGATE`, `VALIDATE`, `RECEIVE`, `EMIT`, `RETURN`, `HALT`. No new vocabulary
is introduced anywhere in this project; node types are TRUGS nouns and edge relations
are TRUGS prepositions or modals, read from the toolchain's own language TRUG.

**4 — Capabilities are declared, installed, and pinned.** The graph names the
capabilities a programme may use, as nodes. It never carries an implementation.
Each is resolved and content-pinned before a run starts, so a missing or substituted
capability fails at admission rather than part way through. Editing a capability
invalidates its pin and the graph is inadmissible until re-pinned.
Data a worker's choice is gated against — a second TRUG, such as an FAQ — is pinned
the same way and never executed, and the rail refuses a proposed choice that names no
node in it.

**5 — Gates admit evidence, not claims.** Evidence must be causally downstream of the
required act. A description of the act is not evidence of it.

**6 — Outcome alphabets are complete and exactly covered.** Each node declares every
outcome it can produce, and its continuations cover exactly that set — none unrouted,
none routed that the node cannot produce, none routed twice.

**7 — Completion is decided by a deterministic oracle.** The instrument must be more
reliable than what it measures. An agent auditing an agent yields a probabilistic
verdict — it relocates uncertainty rather than removing it. The oracle is exact,
free to run, replayable, and kept from the worker whose output it judges. In this
project it is kept from the worker by not being named to it — the worker is given no
path — and not by isolation; see *What it deliberately does not bound*.

Note what it is *not* asked. The oracle never decides whether work is **correct**.
Correctness is a judgment about intent, and the only way to make something judge intent
is to give it judgment — which makes it another opinion, and destroys the property that
made it an oracle. It decides **completion**: whether conditions someone stated in
advance now hold. Completion is decidable; correctness is not.

This is a constraint on the author, not a weakness in the instrument. It moves the
burden to stating the specifics well, and it is why an unwritable oracle is a useful
signal: if you cannot write one, the conditions have not been stated precisely enough
yet. Whether they were the *right* conditions stays a human question, where it belongs.

Say the conditions once, in one artifact, and let the worker see the same artifact the
oracle runs. A requirement restated in prose for the worker and encoded separately for
the oracle is two specifications that can disagree — and when they do, an agent can do
exactly what it was asked and still be marked wrong.

**7a — Two kinds of completion condition, and only one may be asked.** Conditions
divide by whether checking them requires running the artifact under judgment.

- Checkable **without running it**: its content, its shape, what it caused to be
  recorded, what changed on disk.
- Checkable **only by running it**: what it computes, what it returns, how it behaves.

An oracle may only be asked the first kind. An artifact that must be run to be judged
authors every input to the verdict — what it returns, what type that value is, what its
methods do when called, what the environment looks like while it runs, and what is on
disk between the measurement and the report. That is not a defect in an implementation;
it is what running arbitrary code means.

So the boundary is not deterministic versus probabilistic. Both kinds can be checked by
exact, replayable code. The boundary is whether the thing being judged gets a vote.

Where a task's completion genuinely requires running what the agent produced, the honest
ceiling on any verdict is *this artifact, in this environment, on this call, produced
these values*. That is a real claim and sometimes a useful one. It is not the claim "the
work is complete", and a programme reporting the second while measuring the first is
wrong in a way its own evidence will not reveal.

The letter-classification oracle is on the safe side by construction: it reads receipts
and compares them against a stated rule, and executes nothing the agent authored. See
the discussion of what an oracle may be asked
for an example that was retired because it could not be moved to that side.

**7b — The oracle is held to the deterministic rail.** It is not a trusted judge
standing outside the system; it is a node inside it. The graph gives it a finite
alphabet, and it returns one of those words or nothing else — it does not raise, does
not fall silent, and does not run without a bound. Even "I could not evaluate the stated
conditions" is a word the graph authored. That is what distinguishes an instrument from
an opinion: an opinion may decline, while an instrument returns a reading or reports
that it could not take one.

Two consequences worth stating. A capability timeout is a backstop for a broken
capability, not a design mechanism — anything relying on it to stop is not held to the
rail, it is being cut off by it. And bounded work is what makes the guarantee reachable
at all, which is the practical reason completion is the only question worth asking:
enumerated conditions are finite by construction, while establishing a semantic property
of an artifact you did not write has no natural bound.

**8 — Every actor proposes; only the rail commits.** It makes a real judgment — that
the work is done, and which continuation to request — and the rail adjudicates that
judgment before it takes effect. A wrong judgment is refused, not obeyed. A worker is the same:
it states a choice, and the rail performs the act that choice names, so the evidence is
written by something the worker is never given a path to. Orchestrator
failure is therefore a *liveness* failure and never a safety failure: a run can stall
at a committed cursor, but it cannot skip a node, fabricate a verdict, or produce a
wrong result.

**9 — The host holds implementations only.** It may implement a capability. It may not
hold which capabilities exist, which node exposes which, what outcomes each can
produce, or what follows one. The acceptance test is a single sentence:

> If changing the programme's behavior requires editing host code, the boundary is in
> the wrong place.

And one rule that governs composition: **no two probabilistic components may be
adjacent.** Every one fails into a deterministic catcher. Where one model's output
feeds another model's judgment with nothing checking in between, the chain is unsound
at that joint.

## What it deliberately does not bound

A control surface constrains consequential action, never private reasoning. An actor
inside a run may investigate, search, read and reason without limit. What it may not
do is take an effect the current surface does not authorize. Reasoning unbounded,
commitment bounded — a rail that also bounds thinking forfeits the judgment the actor
is there to supply.

Nor does the rail bound what a worker *program* does. It bounds what the rail does
with a worker's choice: the gate, the refusals, the pinned capabilities it will run,
and the oracle. A worker is an ordinary process running under the host's identity; it
is kept from the oracle and the evidence only by never being given a path to them. A
refused choice is never acted on by the rail, but anything the worker did before
stating it has already happened. Containing an untrusted worker is the job of the
environment it runs in — a VM, for example — and a fully locked-down system is a
different layer. An executable TRUG is a step up from instructions a model may ignore;
it is not a sandbox.
