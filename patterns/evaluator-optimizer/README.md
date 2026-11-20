# Evaluator-optimizer

This rail shows a model draft reviewed by a person, the person's recorded
feedback bound into the next draft, and a three-round discussion ending in
acceptance or a summary and person pause. It does not show a model evaluating a
model, a model choosing a route, tool calls by the model, gateway tool calling,
child rails or fan-out. The TRUGS runner offers and records; it does not
confine.

Instruct with a task such as `"write a note"`. The page composes the library's
four discussion roles: model `draft`, person `evaluate`, model `summary` and
person `pause`. Each has a pinned endpoint and declared input and output.
`draft` binds the whole run input as `task` and the runner's recorded
`reviewed_input` as `review`. Initially `review` is an empty list. After a
denial it is the exact pair `{"person_input": <submitted value>, "content":
<draft>}`. The next draft therefore receives both the reviewed content and the
person's feedback through a recorded-source binding. The model supplies no
feedback state.

`evaluate` receives the recorded latest draft. Before round three, exact
`ACCEPT` ends at `accepted`; any other JSON value returns to `draft`. Each
submitted evaluation completes one round. On round three both acceptance and
denial go to `summary`, whose `rounds` input contains all three recorded review
pairs. The summary then reaches `pause`, with `completed_rounds` still three.
There is no fourth draft in that discussion. The output schema declares an
object with a `text` field; it is not an independent quality check on model
content.

At `pause`, exact `ACCEPT` ends at `accepted`, exact `DISCUSS` starts another
discussion, and any other JSON value ends at `ended`. A restart binds the
reviewed summary as `{"person_input": "DISCUSS", "content": <summary>}` into the
next draft and resets the completed-round count to zero. The restarted
discussion has the same three-round limit. A person can explicitly restart
again; the limit bounds each discussion, rather than the total number of
person-authorized restarts. Lowercase tokens, null and objects containing an
acceptance token are retained as submitted and do not count as exact acceptance.

The model steps use the native `model` action kind. Normal execution uses the
runner's existing gateway; `offline-model` is the exact stand-in name the rail
requests. To use a real provider, put that provider's exact model name on the
authored page and regenerate the rail. Gateway configuration alone cannot map
`offline-model` to another model. This folder supplies no provider
implementation or live-model demonstration.

For offline checks, `offline/stub-source.txt` is an exact capture of the base's
`tests/support/scripted_model.py`. `offline/scenarios.json` holds the standard
samples and their names; the `*-script.json` files capture model requests and
responses for nine scenarios. All offline files are pinned data on the model
nodes. Tests use the base `ScriptedModel` through its existing in-process
adapter seam: it checks the complete request against a captured row and replaces
the invocation token in the scripted response. No socket or live provider is
used. Records label these calls `scripted-local-test`, with a null gateway; this
evidence establishes the discussion behavior, not gateway transport or model
quality. The adapter records the requested and reported model, request, response
and the exact source and script identities.

`samples.json` uses the base's five-field sample format. It describes early
acceptance, structured feedback followed by acceptance, both dispositions at the
round limit, all three pause exits, restart with early acceptance, restart
through a second limit, exact-token refusals, and stops awaiting evaluation or
summary review. These paths take every gate case and both terminals. Every
model-backed sample needs the stand-in: the base sample format cannot select an
in-process model adapter or its scenario scripts. Consequently a bare CLI `test
--samples` command cannot execute these cases offline. Run them with `python3 -m
pytest -q tests/test_evaluator_optimizer.py` from a source environment with
`src` on `PYTHONPATH`. The tests consume the standard samples, select their
captured per-action scripts, drive only `start` and `continue`, and read every
run with `read_record`. They also poll and resume retained person stops without
replaying a model call, inspect all recorded inputs, outputs, model calls and
round counts, and compare selected edges with every route in the graph.

Regenerate from the repository root with `python3
patterns/evaluator-optimizer/rail.py`. An optional directory argument writes a
separate copy. The page reads its pinned offline data and emits their exact
bytes, all four endpoint descriptors, `rail.trug.json` and `samples.json`. It
replaces generated files in that directory. A run needs the generated files,
without the page. Check with `trug validate
patterns/evaluator-optimizer/rail.trug.json` and `python3 -m executable_trug
check patterns/evaluator-optimizer/rail.trug.json`. The tests generate two fresh
copies, compare all bytes, validate each graph with both tools, and run a
regenerated copy through feedback to acceptance.
