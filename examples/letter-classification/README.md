# Letter classification v2

This example shows a word classified one character at a time and establishes that complete receipts and passed step gates can still end in failed completion when the worker makes a permitted but wrong choice.

Execution uses the engine's single v2 start/continue path. Run the commands below
in the [pinned offline checking environment](../../README.md#verify).

The graph classifies a word one character at a time. Deterministic local programs
use closed v2 requests and final frames. BINDS supplies only word/index as needed;
advance_index receives only index, check_receipt only index, and the oracle only
word. Each accepted result is data; a captured finite gate selects the route.
The worker proposes CHOICE and receives only the contract, character, index and
target. It receives no identity, state outside that selection, evidence path or
oracle context. Result programs stay private application effects.

From the repository root, with the pinned test environment and PYTHONPATH=src:

```sh
python3 examples/letter-classification/driver.py --word Strawberry --run-dir ./letter-run --snapshot-store "$PWD/letter-store" --worker-command "python3 $PWD/examples/letter-classification/workers/deterministic_worker.py" --head-file ./letter-head.json
python3 examples/letter-classification/driver.py --run-dir ./letter-run --expected-head ./letter-head.json --head-file ./letter-head.json
```

The driver uses public start/continue and carries every returned head. The second
command is idempotent at terminal. An unconfigured worker pauses at decide_recovery;
no retry is selected automatically. Supply a JSON file containing
{"source":"person","value":"retry"} or {"source":"person","value":"give_up"}
with --person-input-file on a continuation using the exact saved head. All other
JSON values deny; models cannot submit person input. Three returns exhaust retry,
then the retry value takes the distinct limit route to halted. The ordinary character loop also
has an explicit bound and limit edge. Work is charged once per intent.

A correct worker exits 0. The --always-record-r worker has intact receipts but
fails correctness and exits 21. Missing or corrupt receipts pause for recovery;
preempted receipts fail oracle integrity. Oracle unavailable routes to halted.
The receipt checksum detects corruption, not forgery or process confinement.
This preserves today's receipt body and domain checks; the later completion and
versioned oracle/receipt contract remain deferred.

The explicit outer evidence workspace carries engine run and captured graph byte
identities. capabilities/protocol.py translates only bound task fields and that
context for local receipt programs. Tickets and evidence locations come directly
from the supplied workspace. The graph pins all imported helpers, contracts,
result programs and the person descriptor. Installed edits cannot alter a started
run; changed captured bytes refuse continuation. Every completion captures
workspace evidence as immutable content, separately from the writable workspace.

The worker command is an explicit adapter resource, retained in launch evidence;
no driver environment is inherited. Its environment contains only fixed Python
startup flags and its working directory is /; captured imports and ticket context
are withheld. Host controls are reported not_enforced.
The deterministic worker is an offline test stand-in, with no model/provider claim.
Historical v1 originals remain fixture material; they are never converted to v2.
