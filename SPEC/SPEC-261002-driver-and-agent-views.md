# SPEC — The driver view and the agent view

Adopted by the developer, Arek Starr LLC, 2026-10-02

The design sets two views, one per audience.

## 1. Three things that are easy to confuse

| Name | Who reads it | Today |
|---|---|---|
| **Driver view** | The software that moves the run | `surface()` (`src/executable_trug/rail.py:221`) |
| **Program request** | The program a step names (a capability) | The JSON `execute()` sends on standard input (`rail.py:332-340`) |
| **Agent view** | A model asked to make a choice | Built by each program for itself. The rail does not build it. |

A program may call a model, and it decides what the model is shown. For example,
`examples/faq-answer/capabilities/ask_worker.py` shows its worker the question, each FAQ entry's
id and question, and the instruction "Answer with exactly one line … `CHOICE: <the id …>`". The
outcomes `answer_proposed` and `dispatch_failed` are what that program reports to the rail. The
worker never sees them.

## 2. What exists today

**`surface()` returns:**

| Field | Source |
|---|---|
| `protocol_version` | constant |
| `run_id` | the run's state file |
| `phase` | the run's state file (running, or a terminal phase) |
| `cursor` | the current node id |
| `kind` | the node's `kind`: observation, decision or terminal |
| `operation` | the node's `operation`, such as DELEGATE |
| `capability` | the program the node names: `id`, `path`, `digest`; or null |
| `allowed_outcomes` | `admissible_outcomes()` (`rail.py:258`): the node's routes, minus a returning route whose `bound` is spent |
| `observed_outcome` | the outcome of the last execution, if not yet transitioned |
| `steps` | steps taken |
| `halt_reason`, `halt_node` | set when the rail halted the run |
| `intent` | the pending invocation, written before a program runs |
| `word` | the input supplied at start |
| `programme_state` | the run's whole state |

**The program request contains:** `run_id`, `graph_sha256`, `cursor`, `word`, the whole `state`,
`allowed_outcomes`, and `evidence_dir`. Its `allowed_outcomes` is `sorted(node.routes)`
(`rail.py:338`), not `admissible_outcomes()`. The two coincide for every program that can run
today. `admissible_outcomes()` withdraws a route only at a decision node, and `execute()` refuses
to run a program at a decision node. So this is a consistency rule for the future interface
(§5 item 3), not a defect in today's code.

**What a graph declares about inputs today.** No node declares which values it reads. The nearest
declarations are edges, and neither is a read declaration as written:
- `SUBJECT_TO` from a step to a data TRUG, with a `key` (faq-answer: `choose_answer` → `faq`, key
  `answer`). This gates the step's result. It does not say what the step reads.
- `BINDS` from a record to a step (development-orchestration: `project_request` → `route_input`,
  `review_packet` → `prepare_review`). It does not match what the program reads:
  `prepare_review` reads `state.workflow` and writes `state.review`
  (`examples/development-orchestration/capabilities/orchestration_runtime.py:481-489`).

## 3. The driver view

For the software that runs the rail.

| Field | Today's field |
|---|---|
| protocol and run identity | `protocol_version`, `run_id` |
| current step | `cursor`, `kind`, `operation` |
| its program | `capability` (id, path, digest) |
| routes still available at this run state | `allowed_outcomes` |
| run status | `phase`, `steps`, `observed_outcome` |
| halt reason | `halt_reason`, `halt_node` |
| pending intent | `intent`; only the driver sees it |
| input and state | `word`, `programme_state` (the whole state) |
| **unenforced controls** | *new.* The driver-view contract requires the open runner to name, in the run log, each declared control it does not enforce. The driver view shows the same list. Each entry gives the control as declared, the steps or capabilities it covers, and why it is not enforced (for example, no plug-in is installed for it). |

The driver view is today's `surface()` plus the unenforced-controls list. **It is not a complete
recovery interface:** today's `drive()` also reads the run's state file directly
(`src/executable_trug/cli.py:40`). The recovery interface requires the step journal; it is not yet implemented.

## 4. The agent view

What a model is shown when asked to make a choice. The rail builds it from the graph's
declarations, so filtering does not depend on each program getting it right.

| Part | Shown |
|---|---|
| the current step | id and operation |
| the step's program | **by id only**: no path, no digest |
| the choices | the routes still available at this run state, when the model's choice is a route; otherwise the response contract below |
| the task instructions and response contract | what the model must return, and in what form (for example, the FAQ worker's single `CHOICE:` line) |
| inputs | **only the values bound to the step** (§5 item 4), with any declared field selection |

**Not shown:** the pending intent, halt details, the run id, the step count, evidence locations,
other steps' programs, and the unenforced-controls list.

**What this promises, and what it does not.** The agent view limits what the model is *told*. It
does not limit what a process can *reach*: a model or worker running as an ordinary process can
still read whatever its environment allows. Containing a process is the job of scope by
environment (proposal §5a) and, for enforcement, the secure runner.

**Human decisions.** Some decision steps belong to a person, not a model (development-orchestration's
`owner_after_accept`, `owner_after_repair`, `owner_after_replan`). Presenting their choices in a view
does not authorize a model to make them. A graph should mark such steps as human decisions. The graph marker for a human decision is not yet implemented.

**At one step of each example**, assuming bindings declared as §5 item 4 specifies (none is
declared today):

| Example | Step | Who chooses | Agent view |
|---|---|---|---|
| faq-answer | `choose_answer` (observation, DELEGATE, program `ask_worker`) | the worker the program calls | step `choose_answer`; program `ask_worker`; inputs: the question (run input) and each FAQ entry's id and question (pinned data `faq`, two fields); response contract: one line `CHOICE: <id>`. This matches what `ask_worker.py` shows today. The routes `answer_proposed` and `dispatch_failed` are not shown; the program reports them. |
| letter-classification | `decide_recovery` (decision, HANDLE, `bound` 3) | today the `drive` loop (`cli.py:38-48`); a model if one were asked | step `decide_recovery`; no program; choices `retry` and `give_up`, or `give_up` alone once three retries are spent; inputs: none declared, so none shown. |
| development-orchestration | `owner_after_accept` (decision, HANDLE) | **a person** | not shown to a model. A person's view would show the choices `accept`, `request_repair`, `stop` and the review (state key `review`). |

## 5. View and binding rules

1. The driver view (§3) includes the unenforced-controls list and the content of each
   entry.
2. The agent view (§4) has the supply guarantees and limits stated there.
3. **One calculation for available routes.** The driver view, the program request and the agent
   view all use the routes still available at this run state, so a program or model is never offered
   a route the rail will refuse. The rail still checks every returned outcome itself.
4. **Declaring inputs with `BINDS`.** A step's inputs are the values bound to it by `BINDS` edges,
   with these rules:
   - each binding names its source (the run input, a state key, or a pinned data TRUG) and, where
     needed, the fields selected (for faq-answer: each entry's id and question, not the whole file);
   - a step with no bindings is shown no inputs, and an explicit empty binding says so; a missing
     or unresolvable binding refuses the step and never falls back to showing all state;
   - bindings are part of the graph, so they are fixed for the run: a run never changes its rail;
   - bindings decide the program request and the environment's mounts. They do not enforce file
     isolation on their own.

   Existing `BINDS` edges must match what each program actually reads before they are
   relied on (§2). Input selection uses `BINDS`, rather than a `reads` property on each step.
