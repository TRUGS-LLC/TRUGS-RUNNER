# Router

This rail shows a deterministic program worker proposing a route and the TRUGS
runner checking that proposal against captured choices before invoking the
declared tool. It does not show model content selecting a route: the worker's
proposal is a program result the gate checks. There is no model call, model
evaluation, gateway tool calling, child rail or fan-out. The open runner offers
and records; it does not confine.

Instruct the rail with a JSON object such as
`{"route":"uppercase","text":"Café"}`. Library worker `propose` returns the
supplied `route` value. Its gate requires a string matching one of the captured
singleton sets, `uppercase` or `reverse`. Each case reaches its own library
`tool` action and pinned endpoint: `uppercase` uppercases the text; `reverse`
reverses its Unicode code points. A string result ends at `routed`. Missing or
non-string text produces a null result, whose tool gate ends at `refused`.
Any undeclared proposal, including non-string values, ends at `refused` before
either tool is invoked. A missing route or non-object request makes the worker
exit without a final response; the runner records `step_response_incomplete`
at `propose`. That halt is a malformed request, not an undeclared route.

All three nodes bind the whole run input as `request`; the worker declares a
string output and each tool enforces its string output schema in its gate.
The proposal cannot supply a command or extend the route set. The deterministic
worker makes the checks reproducible offline. A later demonstration can use a
worker that calls a real model; that demonstration is separate from this rail.

From the repository root, regenerate with `python3 patterns/router/rail.py`.
An optional directory argument writes a separate copy. The page reads the three
endpoint sources beside it and writes their exact bytes, the pinned
`rail.trug.json` and `samples.json`. It replaces generated files in that directory.
The generated graph and endpoints suffice for execution without the page.

Validate with `trug validate patterns/router/rail.trug.json` and
`python3 -m executable_trug check patterns/router/rail.trug.json`. Execute the
six samples with `python3 -m executable_trug test patterns/router/rail.trug.json
--samples patterns/router/samples.json` (one command). They take every worker
and tool gate case, continue through both tools, and include the malformed-request
stop. There is no person pause. A halted malformed request is not resumable as a
valid request; start a new run with corrected input.

To retain and continue work across processes, use `start` with `--input-file`,
`--run-dir` and `--snapshot-store`. Save its returned `head` to a JSON file and
pass it as `--expected-head` to `continue`. After that proposal step, the cursor
is the selected tool and no tool intent exists yet. Exit the client, retain that
head, and use a new `continue` process with it to execute the tool and reach
`routed`. This is a client stop between steps, not a person pause or a halt.
The continuation test uses a valid sample to exercise this sequence.

Read the run with `read_record`: `propose` retains the request and proposal under
`input_ref` and `output_ref`. For a declared route the record then holds exactly
that tool's `step_intent` before its observation, its retained request and result,
the selected gate edges and terminal `routed`. For an undeclared proposal neither
tool has an intent or observation, and the terminal is `refused`.
