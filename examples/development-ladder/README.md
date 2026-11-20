# Development ladder: six audits, feasibility and a person

This example shows six code-and-review pairs with a feasibility step after the first three rejections and establishes that six rejections reach a person whose exact input selects a declared exit.

Execution uses the engine's single v2 start/continue path. Run the commands below
in the [pinned offline checking environment](../../README.md#verify).

A person orders this fixed rail. A run uses the captured rail throughout. Two blocks of three
separate code/audit pairs carry the count. Code returns a prepared candidate;
audit runs all 18 unchanged ThreeToe checks. Only the gate's selected authored
edge moves the cursor. Acceptance leaves immediately. Three rejections reach
one deterministic feasibility action, then the second block. Six rejections reach
the person at `human`. There are no return edges or counters. Unexpected values or process
failures stop and report. Program actions are marked `safe_to_repeat: false`.

Run these commands from the repository root with its Python environment active
and `PYTHONPATH=src`. Each invocation does one operation and saves its head:

```sh
set -eu
LADDER_SCRATCH=$(mktemp -d "$(pwd)/ladder-demo.XXXXXX")
TMPDIR=$LADDER_SCRATCH
export TMPDIR
trap 'chmod -R u+w "$LADDER_SCRATCH"; rm -rf "$LADDER_SCRATCH"' EXIT
python examples/development-ladder/driver.py --run-dir "$LADDER_SCRATCH/ladder-demo" --snapshot-store "$LADDER_SCRATCH/ladder-store" --schedule first --head-file "$LADDER_SCRATCH/ladder-head.json"
python examples/development-ladder/driver.py --run-dir "$LADDER_SCRATCH/ladder-demo" --expected-head "$LADDER_SCRATCH/ladder-head.json" --head-file "$LADDER_SCRATCH/ladder-head.json"
python examples/development-ladder/driver.py --run-dir "$LADDER_SCRATCH/ladder-demo" --expected-head "$LADDER_SCRATCH/ladder-head.json" --head-file "$LADDER_SCRATCH/ladder-head.json"
python examples/development-ladder/verify.py --run-dir "$LADDER_SCRATCH/ladder-demo"
```

The first command starts at code1; the next reaches audit1; the third reaches
accepted. Other fixed schedule names are `later`, `human`,
`after-feasibility` and `sixth`. `after-feasibility` accepts at audit4, `sixth` accepts at audit6, and `human`
pauses at the person after both blocks. An invalid schedule name or too few entries stops and reports.
Continue manually with the saved current head until the terminal or person pause. An earlier
head is refused. The verifier uses only retained record/content and its captured
snapshot, never the live installation or mutable audit workspace. This explicit
verification checks the complete record and re-admits the snapshot; it is separate
from the runner’s per-step fingerprint comparison. It also confirms an unmatched
report’s recorded stop and reports the number of feasibility observations.

| Gate | Exits |
|---|---|
| code1-gate | ready → audit1; bad → invalid |
| audit1-gate | accepted → accepted; not_accepted → code2 |
| code2-gate | ready → audit2; bad → invalid |
| audit2-gate | accepted → accepted; not_accepted → code3 |
| code3-gate | ready → audit3; bad → invalid |
| audit3-gate | accepted → accepted; not_accepted → feasibility |
| feasibility-gate | done → code4; bad → invalid |
| code4-gate | ready → audit4; bad → invalid |
| audit4-gate | accepted → accepted; not_accepted → code5 |
| code5-gate | ready → audit5; bad → invalid |
| audit5-gate | accepted → accepted; not_accepted → code6 |
| code6-gate | ready → audit6; bad → invalid |
| audit6-gate | accepted → accepted; not_accepted → human |
| human-gate | exact JSON string DISCUSS → discussion_requested; exact JSON string STOP → stopped; every other JSON value → denied |

This rail offers six code/audit pairs, feasibility, a person action, and the exits in the table.
The builder is not among what the rail offers. A run executes from its own
captured snapshot. The engine validates it at creation and compares captured file
fingerprints before each step. The open
runner does not confine a program or a model to what the rail offers.

The thirteen program gates are deterministic; human-gate compares the person’s whole
input type-exactly. The rail funds thirteen program steps and one person step
(`max_steps: 14`). The captured
inner check deadline is 60 seconds. The existing engine process ceiling is 300
seconds, recorded in limits.json and checked against launch evidence. Programs
receive only explicit BINDS values and check pack/catalogue copies against their
captured raw sources at use. The passing candidate is unchanged ThreeToe;
wrong-title fails TT-01 and omit-next-player fails TT-11.

Original developer: Arek Starr LLC.
The bundled terminal-game fixtures are retained offline.
fixtures/manifest.json records original paths, byte lengths and computed digests.
Tests need neither that checkout nor git history.

The reporting wrapper replaces only a check process's first argument when it is
exactly `/usr/bin/python3`, using the interpreter running audit instead. All other
arguments and process options are preserved. The audit retains that interpreter's
executable and version, the launched commands and the number of substituted launches
as referenced evidence in record content, along with stdout and stderr; these
values route nothing. No installed `/usr/bin/python3` is required.

`cycle-data.json` carries only cycle constants, prepared identities and summary
tables. `reports.json` carries the passing report row and `failing-reports.json`
carries the two failing rows, so each case reads only its part of the table. Candidate
bytes and deep transport probes stay in
`candidates.json` and the candidate travelling from code to audit; fixture bytes
stay in `fixture-pack.json`. Code gates link every identity field to the result
and compare the whole result with its committed state slot. Audit checks the
candidate bytes against their digest before running them.

An audit gate checks that the complete routed report, including tested candidate
identity, ordered test ids, outcomes, summary and spec/check digests, is the captured
row for that candidate, with exactly the checked result fields. Its operands are the values the
audit program reports. Transcripts
and interpreter details are separate evidence that the verifier checks after the run.

Feasibility binds audit1, audit2 and audit3 separately. Its deterministic report
has two fields: `audits` holds those three whole reports; `findings` lists each
audit's candidate identity (including cycle) and failed test ids. Repeated defects
are visible as repeated candidate digests and failed test ids, with their cycles
preserved. The gate checks the exact fields at every constructed object, each whole
audit against its bound input and state slot, each finding against that audit's
identity and failures, and the whole report against `feasibility_report` in state.
It also checks each bound audit's captured cycle. This establishes the complete
report as determined by the three inputs; no runtime path or timing value routes.

Code4–6 receive that whole report in their retained inputs and compare it with
the committed feasibility slot. They also receive their immediate predecessor
audit, as code2–3 do. The prepared schedule still supplies their candidates.
Feasibility runs once, has one forward edge, and performs no repair or route
selection. The record-only verifier independently reconstructs its report and
checks it alongside the captured gate comparisons and retained audit evidence.

The person sees these explicit bindings once in the review packet:

| Field | Source |
|---|---|
| audit1 through audit6 | Each state slot `audit_i.report`: tested identity, ordered test ids and outcomes, summary and spec/check digests |
| candidate6 | State slot `candidate_6`: the last candidate’s bytes, identity and cycle |
| feasibility | State slot `feasibility_report.findings`: the first block’s candidate identities and failed tests |
| spec_sha256 | Captured fixture-pack’s `ThreeToe-plan.txt` identity |
| checks_sha256 | Captured fixture-pack’s `tests/test_threetoe.py` identity |

The report projections avoid repeating candidate bytes in each audit and avoid
copying feasibility’s embedded audits into the packet again. The complete audit
and feasibility results remain in the record. The pinned `human.json` supplies
the prompt, which identifies the spent blocks, and the response contract.
The pause also displays the captured gate cases and destinations.

No input leaves the run paused at `human`, with the same head and no person
intent or input recorded. Nothing submits an answer for the person. On a run
started with `--schedule human`, continue one invocation at a time until that
pause. This command displays the packet again without answering:

```sh
python examples/development-ladder/driver.py --run-dir "$LADDER_SCRATCH/ladder-demo" --expected-head "$LADDER_SCRATCH/ladder-head.json" --head-file "$LADDER_SCRATCH/ladder-head.json"
```

To request discussion, put the JSON string in a file and submit it explicitly:

```sh
printf '%s\n' '"DISCUSS"' > "$LADDER_SCRATCH/person-input.json"
python examples/development-ladder/driver.py --run-dir "$LADDER_SCRATCH/ladder-demo" --expected-head "$LADDER_SCRATCH/ladder-head.json" --head-file "$LADDER_SCRATCH/ladder-head.json" --person-input "$LADDER_SCRATCH/person-input.json"
```

`--person-input` names a file holding one JSON value and is used with a continue.
Exact `"DISCUSS"` reaches `discussion_requested`; exact `"STOP"` reaches `stopped`;
every other value reaches `denied`, including `"discuss"`, `"STOP "`, `true` and
`{"choice":"DISCUSS"}`. There is no trimming, case folding or field extraction.
`discussion_requested` is a terminal; this example adds no discussion step.
The other terminals are `accepted` and `invalid`; rung three has no `exhausted`.

The person’s recorded step retains the declared input, descriptor identity,
submission envelope and whole value, response, gate operands, selected case and
edge, and terminal. The explicit verifier reconstructs the displayed packet from
captured definitions and retained values, confirms six rejected audits and one
feasibility, and reports either the pause without input or the recorded input and
exit. The driver prints the person packet without the full programme-state copy.

`tools/build_rail.py` is a rail-development tool outside capture and runtime.
It only takes command-line arguments and emits a fixed rail using the pinning
API. Regeneration is a reviewed development change:

```sh
python examples/development-ladder/tools/build_rail.py --rung 3 --pairs-per-block 3
```

The builder also emits rung one with `--rung 1` and rung two with `--rung 2`.
Their last rejection reaches `exhausted`.
