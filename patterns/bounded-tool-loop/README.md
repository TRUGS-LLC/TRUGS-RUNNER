# Bounded tool loop

This rail shows a deterministic program worker proposing a tool call or completion,
the TRUGS runner checking that proposal, and a declared return bound leading to a
person's choice. It does not show model content choosing a tool without a person,
model evaluation, gateway tool calling, child rails or fan-out. There is no model
call here. The open runner offers and records; it does not confine.

Instruct with `{"proposals":["act"],"text":"Café"}` to keep proposing calls.
Library worker `plan` selects the next proposal using `proposal_index` from the
recorded state, repeating the last proposal when the list runs out. It advances
that index through a declared state patch. Its gate checks a string result against
the captured singleton choices: `act` reaches the tool; `done` ends at `finished`;
any other value ends at `refused` without executing another tool. The index selects
scripted content; it is not the loop's return counter.

Library tool `act` uppercases the request's text. A string result takes `repeat`
back to `plan` while `runner_evidence.return_counts.act` is below two. The bound
counts return traversals: counts zero and one return; at count two the third tool
invocation takes `limit` to library person node `decide`. The record therefore
shows `plan, act, plan, act, plan, act, decide`. No person step runs before the
limit, and no tool step follows it. The person can submit exact `FINISH` to reach
`finished`, exact `END` to reach `ended`, or any other JSON value to reach `refused`.
These exits cannot restart or extend the loop. Neither a proposal nor extra request
fields can spend, reset or extend the runner's return count or the graph's bound.

With `{"proposals":["act","done"],"text":"Café"}`, one tool call returns and
the next worker result ends at `finished` before the bound, without a person step.
With `["done"]` there is no tool call. Missing or non-string text makes the tool
return null and its schema gate end at `refused`. A missing, empty or non-list
`proposals` field, or a non-object request, stops at `plan` with
`step_response_incomplete`. That malformed request requires a corrected new run.

All three nodes bind the whole run input as `request`; `plan` also binds the state
index as `index`. The worker declares a string result and its gate checks that
schema and choice membership; the tool gate checks its string schema and the
runner-observed count. The person retains the submitted JSON value exactly.
The endpoints are deterministic offline programs. A later demonstration can put
a real-model call inside a worker; this rail supplies no such call.

Regenerate from the repository root with
`python3 patterns/bounded-tool-loop/rail.py`. An optional directory argument writes
a separate copy. The page reads its two program sources and emits their exact
bytes, the person descriptor, pinned `rail.trug.json` and `samples.json`, replacing
generated files in that directory. Execution needs those generated files, without
the authoring page. Validate with
`trug validate patterns/bounded-tool-loop/rail.trug.json` and
`python3 -m executable_trug check patterns/bounded-tool-loop/rail.trug.json`.

Run all nine samples with `python3 -m executable_trug test
patterns/bounded-tool-loop/rail.trug.json --samples
patterns/bounded-tool-loop/samples.json` (one command). They take every worker,
tool and person gate case, all terminals, the person pause and continued exits,
early completion and a malformed-request stop.

For a retained pause, use `start` with `--input-file`, `--run-dir` and
`--snapshot-store`, then `continue` with its returned head saved as JSON and passed
to `--expected-head`. Continue until `pending_person` is returned at `decide`.
Retain that head and exit the client. A new `continue` process can submit
`--person-input` pointing to a JSON file such as
`{"source":"person","value":"FINISH"}` and reach the chosen terminal. A pause
has no person observation until submission. The continuation test exercises this
sequence without replaying any tool.

Use `read_record` to inspect each step's `input_ref`, `output_ref`, the tool's
`runner_evidence_ref`, selected edges and terminal. The tests read counts zero,
one and two from the tool observations, check the alternating intents and results,
then the person's intent and exact input, and exclude any further tool step.
