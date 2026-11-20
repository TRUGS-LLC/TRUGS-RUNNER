# Approve and record

This rail shows the generic form of a rail filing a decision: the TRUGS runner
records and checks a custom program draft, a person's exact acceptance, a bounded
return and a recording effect. It uses no model; a model's content does not choose
a route here. It does not show model evaluation, gateway tool calls, child rails
or fan-out. The open runner offers and records; it does not confine.

`draft` copies the supplied JSON string into its result and the rail's `text`
state. It is an application `Node`, declared in the same form as the library
nodes. Library `approve` binds that retained text and accepts only the JSON
string `"ACCEPT"`. Every other JSON value returns to `draft` once; the second
denial ends at `refused`. Acceptance on either visit proceeds to library worker
`record`, which binds the same state, appends the text plus a newline to
`content/evidence/ledger.txt` in the run directory, and ends at `recorded`.
Refusal never invokes `record` and leaves an existing or absent ledger unchanged.

The recording worker is specialized to its checked `recorded` receipt case.
There is no alternate receipt that continues: a failed endpoint or an unexpected
result stops through the runner's existing failure handling. The receipt is an
observation; inspect the ledger as well to confirm the effect. An interrupted
external effect is subject to the runner's ordinary recovery limits; retrying an
uncertain append can duplicate it. This rail adds no transaction mechanism.

From the repository root, regenerate the captured files with
`python3 patterns/approve-and-record/rail.py`. An optional directory argument
writes a separate copy. The page reads the two endpoint sources beside it and
uses `Rail.render` to write their exact bytes, `rail.trug.json` and `samples.json`.
It replaces those generated files in the selected directory. It does not run the
rail. The graph and captured endpoints alone suffice for execution.

Validate with `trug validate patterns/approve-and-record/rail.trug.json` and
`python3 -m executable_trug check patterns/approve-and-record/rail.trug.json`.
Run the samples with `python3 -m executable_trug test
patterns/approve-and-record/rail.trug.json --samples
patterns/approve-and-record/samples.json` (one command). The samples take every
declared gate case, stop at the person pause, and continue both directly and after
a denial. A stop has `expected_stop_reason` set to `person_input_required`.

For a retained run, put the text in an input JSON file and use the ordinary
`start` and `continue` commands. Save each returned `head` to a JSON file and pass
it as `--expected-head` to the next `continue`. At the person pause, save the
head before leaving the process; resume in a new process with that head and
`--person-input-file` containing `{"source":"person","value":"ACCEPT"}`.
Continue the recording step to the terminal. Read the run with `read_record`:
`draft`, `approve` and `record` observations retain `input_ref` and `output_ref`;
the recording `step_intent` precedes its observation. On two denials the record
ends at `refused`, with one return and no recording step.
