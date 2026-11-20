# faq-answer

One executable TRUG choosing from a second TRUG. A worker is asked which FAQ entry
answers a question; the rail admits its choice only if it names an entry in the FAQ
TRUG, and a deterministic oracle checks the admitted choice. There is no email, no
network and no model: the bundled worker decides by string comparison.

The graph has 10 nodes and 10 edges, the smallest found that shows one gated choice,
its refusal and the oracle. It is not proved minimal. Each of its 10 edges is required
by something the rail enforces — five continuations to cover the two nodes' outcome
alphabets exactly, two `TO` edges naming the capabilities, two `MAY` edges without which
the rail refuses to invoke them, and the gate. Of the nodes, the worker `faq_worker`
carries no edge and is kept only because every actor is a node (CONCEPTS clause 2),
and the `dispatch_failed` and `audit_unavailable` outcomes are kept so the capability
and oracle can report that they could not act rather than fail silently. Both
non-passing outcomes share one terminal, `failed` ("the run did not pass").

Nothing is sent; the admitted answer is committed to programme state, which is the
only act.

## The files

| path | role |
|---|---|
| `faq-answer.trug.json` | the executable TRUG — the control surface |
| `faq.trug.json` | the FAQ TRUG — data, pinned by digest, never executed |
| `capabilities/ask_worker.py` | shows the worker the question and each entry's id and question, and relays the id it names without checking it |
| `audit/oracle.py` | checks the committed answer against the same FAQ TRUG |
| `workers/deterministic_worker.py` | an agent stand-in; `--off-faq` and `--wrong` make it misbehave on purpose |

## The two TRUGs

The executable TRUG names the FAQ TRUG as a `DATA` node with a `path` and `digest`,
pinned by `python3 -m executable_trug pin` and verified at admission exactly as a
capability is. Editing `faq.trug.json` makes the executable TRUG inadmissible until
it is re-pinned.

One edge makes the choice a gated one:

```json
{"from_id": "choose_answer", "to_id": "faq", "relation": "SUBJECT_TO",
 "properties": {"key": "answer", "requires": "answer", "type": "RECORD"}}
```

When `choose_answer`'s capability proposes a value for the state key `answer`, the rail
admits it only if it is the id of a `RECORD` node in the FAQ TRUG that carries an
`answer` property. Otherwise the rail refuses the result: the answer is not committed,
the cursor does not move, a refusal is recorded, and the run halts there.

A gate fails closed. Admission refuses a `SUBJECT_TO` edge to `DATA` that is missing
its key or `requires`, names a key the root does not declare, carries a property a
gate does not read, or repeats a gate on the same key; it refuses any other edge that
ends at `DATA`, and a root that starts the key at a value the gate would not admit. At
run time, a node not gated on `answer` may not set it.

```text
choose_answer ──answer_proposed──> check_answer ──audit_passed──> passed
      │  (gated SUBJECT_TO faq)          ├────────audit_failed───> failed
      └──dispatch_failed──> failed       └──audit_unavailable────> failed
```

## Run it

From the repository root:

```sh
export PYTHONPATH=src
G=examples/faq-answer/faq-answer.trug.json
W="$PWD/examples/faq-answer/workers/deterministic_worker.py"

EXECUTABLE_TRUG_AGENT="python3 $W" \
  python3 -m executable_trug run $G --run-dir /tmp/faq-ok --word "How do I reset my password?"
```

The worker command uses an absolute path because capabilities run from the
captured snapshot directory. External workers are environment resources, separate
from the declared definition files.

The input is passed as `--word`, the rail's name for a run's input. Exits `0` at
`passed`, with `"answer": "reset_password"` in the programme state.

A worker naming an id that is not in the FAQ TRUG is refused by the rail:

```sh
EXECUTABLE_TRUG_AGENT="python3 $W --off-faq" \
  python3 -m executable_trug run $G --run-dir /tmp/faq-off --word "How do I reset my password?"
```

Exits `2`, halted at `choose_answer` with the answer unset and one refusal in
`/tmp/faq-off/record/entries/`. A worker naming a real entry that does not answer the
question passes the gate — it is in the FAQ — and the oracle fails the run:

```sh
EXECUTABLE_TRUG_AGENT="python3 $W --wrong" \
  python3 -m executable_trug run $G --run-dir /tmp/faq-wrong --word "How do I reset my password?"
```

Exits `21` at `failed`. The gate decides membership; the oracle decides completion.

## Limits

- A question that matches no entry ends at `failed`: the worker names nothing and the
  capability reports `dispatch_failed`. There is no "no answer" path yet, and a run
  that could not act is not told apart from a wrong one by its terminal — only by the
  outcome recorded in its events.
- A refused choice halts the run. Retrying the worker, or routing a refusal to a
  person, would need further nodes and is not built.
- The gate governs what the rail does with the worker's choice, not what the worker
  does. The worker runs as an ordinary process; anything it does before stating its
  choice has happened even when the choice is refused. Containing an untrusted worker
  is the job of the environment it runs in, such as a VM.
- The worker is shown the entries' ids and questions, not their answers, and it is
  not an agent. Nothing here measures a model.

## Stage 1 record backend

The public CLI and local operations capture every declared ENDPOINT and DATA
file before execution and uses the retained snapshot for every operation. An
installed edit does not change an existing run. A captured edit refuses the next
operation, records the failing check, and preserves the programme position.
State rules declare replacement semantics for the authored state keys.

Runs store ordered entries in `record/entries/` and private immutable
objects in `content/objects/`. `content/evidence/` is a writable workspace, not
an authoritative record: each completion captures a new manifest of its files.
Prompts and complete worker transcripts are captured as deletable run content;
nested stderr reaches the outer process diagnostics. Inspect through
`maintenance.inspect_record`, which verifies the chain and content separately.
The private request context supplies explicit evidence, ticket and run locations.
Worker commands remain external environment resources; a worker still proposes
CHOICE and never writes the run record. This does not activate the later
completion or versioned receipt contract.

Snapshots are retained by default. Removing one requires the offline procedure
in `SPEC/SPEC-261003-snapshot-identity-pinning.md` §3: stop users of the store,
identify all retained bindings, and remove only snapshots no retained run needs.
There is no automatic collector or live-definition fallback.
