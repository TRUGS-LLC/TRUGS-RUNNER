# Author a rail

The TRUGS runner reads graph JSON. `trugs_runner.author.Rail` writes that JSON
and its captured files from a list of `Node` objects and a map from each
`(action, outcome)` to its destination. `Rail.write(directory, samples=...)`
creates a fresh directory containing `rail.json`, `samples.json`, and every
endpoint and data file. It refuses to overwrite an existing directory.
`Rail.render(samples)` returns the same relative filenames and bytes in memory.
No generated file contains an output directory or a timestamp.

`tests/fixtures/node-library/page.py` is a complete short page. Its committed
`generated/` directory is the expected output. After generating a rail, use
`python3 -m executable_trug check rail.json` and `trug validate rail.json`, then
use the existing `start` and `continue` commands. The builder is used only while
authoring; a run needs only the generated JSON and captured definitions.

## Declare a node

Library factories and application nodes produce the same `Node` object:

- `id` and `action_kind` identify the single action.
- `endpoint` is a `File(id, path, content)` holding exact bytes. The builder
  writes the file and puts its SHA-256 pin in the graph.
- `inputs` is a tuple of `Binding(name, source, path)` objects. Sources are
  `run_input`, `state`, `data` (with `definition` naming a captured file), or
  `recorded` inside the declared discussion (with the engine's `selector`).
- `output` is the result's JSON schema. It is documentation in `result_schema`
  on the generated action. A gate's `schema_valid` predicate enforces a schema;
  the declaration alone adds no runtime validation.
- `cases` is a tuple of `Case(outcome, predicate, returning=False)` declarations
  using the engine's existing predicate language. A returning case writes a
  `RETURNS_TO` edge; the action's existing `bound` controls its traversals.
- `files`, `surface` and `properties` carry captured data, command-surface
  selections and existing action properties. A writable run output is a
  `run_artifact` entry in `surface["files"]`.

A custom node supplies these same fields with its own endpoint and gate; it
can sit beside any library node. The builder does not infer dependencies or
copy imports. Declare each dependency file explicitly.

## Library factories

`worker` takes an endpoint, declared inputs and output schema, and finite
`choices`. A schema-valid result's selected `path` must be a member of a
captured singleton choice set. Each choice is an outcome; everything else is
`refused`. A proposal is content checked by the gate.

`tool` takes an endpoint, inputs and output schema. It yields `valid` or
`invalid`. With a positive `bound` it yields `repeat` on a returning edge until
that many returns, then `limit`; a schema-invalid result yields `invalid`.
The bound counts return traversals, so a bound of two permits three tool
invocations. The endpoint itself implements the tool's work.

`approve` supplies a pinned person declaration. It accepts only the exact
`token` (default `ACCEPT`). `denials` counts person refusals including the last
one: with two, `deny` returns once and the next denial takes `limit`. Exact
acceptance can proceed on either visit. `output=True` admits every JSON person
value, including denial values. The gate determines what proceeds.

`choose` supplies a pinned person declaration and maps outcome names to exact
JSON values through `choices`. An unmatched input takes `refused`. Both person
factories declare a prompt and use the engine's ordinary pause and submission.

The four discussion factories declare the runner's existing discussion form.
Each returns one `Node`, with explicit `inputs` and an `output` result schema;
the model factories take that schema and the person factories use `True` to
admit every submitted JSON value. Each endpoint is a captured JSON descriptor.
Model actions name the requested `model` and use the runner's model gateway.
The factories declare these gates and binding selectors:

| Factory | Required recorded input selector | Gate outcomes |
|---|---|---|
| `discussion_model` | `reviewed_input` | `review` to the evaluating person |
| `discussion_person` | `latest_result` | `accept`, `deny`, `accept_limit`, `deny_limit` |
| `discussion_summary` | `reviewed_rounds` | `review` to the summary pause |
| `discussion_pause` | `latest_result` | `accept`, `restart`, `refuse` |

The draft may also bind run input or captured data. `reviewed_input` starts as
an empty list and then holds the person's exact input paired with the reviewed
content. After `restart` it holds the person's discussion command paired with
the reviewed summary. The summary receives the recorded reviewed pairs. No
model-written state supplies an independent feedback channel.

Set `Rail.discussion` to the four action ids under `model`, `person`, `summary`
and `pause`, the restart edge id under `restart`, and the exact `acceptance`
token and discussion `command`. The builder names an edge
`<action>-route-<outcome>`. Set `discussion_limit` to the same positive round
limit supplied to `discussion_person`; use the same token on both person
nodes, and the same command on the pause and discussion declaration. Before
the limit, `accept` exits and `deny` returns to the draft. At the limit both
person dispositions lead to summary, then pause. The pause's `restart` returns
to the draft; its other outcomes lead to terminals. The runner validates this
closed form, transports recorded values and counts rounds. All four roles
must be declared together, including when testing one role's interface.
`tests/fixtures/node-library/discussion_page.py` shows the smallest complete
form with captured model stand-in data for offline tests.

The planned pattern uses of the library nodes are:

| Factory | Pattern rail |
|---|---|
| `worker` | router, bounded-tool-loop, approve-and-record's recording step |
| `tool` | router, bounded-tool-loop |
| `approve` | approve-and-record |
| `choose` | bounded-tool-loop |
| `discussion_model` | evaluator-optimizer |
| `discussion_person` | evaluator-optimizer |
| `discussion_summary` | evaluator-optimizer |
| `discussion_pause` | evaluator-optimizer |

State and state rules belong to the rail. Library nodes do not maintain hidden
counters or pass results through an independent cache. The open runner offers
and records; it does not confine.
