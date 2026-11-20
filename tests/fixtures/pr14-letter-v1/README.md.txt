# letter-classification

Classify each character of a word as R or not-R. The classification is trivial on
purpose — the subject under test is the control surface, not the task.

Use this as the shape for a new example.

## The files

| path | role |
|---|---|
| `letter-classification.trug.json` | the control surface — every node type a TRUGS noun, every relation a preposition or modal |
| `CONTRACT.trl` | the worker's contract, in TRUG/L |
| `capabilities/` | the programs the rail invokes |
| `result-programs/` | the programs a worker's choice names — run by `dispatch_agent`, never by the worker, which is handed no path |
| `audit/` | the oracle, kept out of what a worker is shown |
| `workers/deterministic_worker.py` | an agent stand-in, so the programme can be exercised without provider quota |

A worker states `CHOICE: record_r` or `CHOICE: record_not_r` and runs nothing. It is
handed the character and no path, and needs no tool permissions — `claude -p` with no
flags is a sufficient worker.

## The cycle

```text
receive_character ──character_received──> dispatch_worker ──worker_returned──> check_execution
        │                                        │                                    │
        │                                  dispatch_failed              program_ran ──┴── program_missing
        │                                        │                          │                  │
        │                                        └──────> decide_recovery <─┼──────────────────┘
        │                                                   │        │      │
        │                                          retry ───┘        └── give_up ──> halted
        │                                            (bounded, back to dispatch)     
        │                                                                            
        │                                              advance_character ──advanced──┐
        │                                                                            │
        └──input_exhausted──> run_oracle ──audit_passed──> passed                    │
                                   ├──────audit_failed───> failed                    │
                                   └──audit_unavailable──> halted                    │
                                                                                     │
             receive_character <──────────────────────────────────────────────────────┘
```

`decide_recovery` is the only **decision** node: its outcome is selected by the
orchestrating actor rather than computed by the rail. Every other non-terminal node
is an **observation** node whose capability returns the outcome. The retry is bounded
in the graph and counted by the rail; once spent, the rail withdraws it from the
admissible set and the actor selects from what remains.

## Adding an example

1. Author the graph with TRUGS nouns as node types and prepositions or modals as
   relations. `trug validate` it.
2. Give every non-terminal node a complete `outcomes` list and exactly one
   continuation per outcome.
3. Give every observation node a `TO` edge to an `ENDPOINT` it invokes. If the rail
   would have to compute an outcome itself, a capability is missing.
4. Install the capabilities inside the graph's install root, then
   `python3 -m executable_trug pin <graph>`. A path that is absolute or leaves the
   root is refused.
5. Name the actor that drives the run in the root's `actor` property, and give it a
   `MAY` edge to every capability a node invokes. The rail refuses any other
   invocation.
6. Write a deterministic oracle. If you cannot write one, the conditions have not
   been stated precisely enough yet.
7. Hand a worker no path. It states a choice and something the rail invokes acts
   on it; `tests/test_end_to_end.py` asserts that the dispatched prompt discloses no
   path.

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

The declared DATA closure includes `CONTRACT.trl` and the imported
`result-programs/_receipt.py`. Result programs retain the existing receipt body
algorithm and exclusive creation. Their ticket is passed by environment and is
never disclosed in the prompt. Workspace receipt checks and oracle correctness
checks remain distinct from immutable-object digest verification.
