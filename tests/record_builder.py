# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Test-only real byte objects and canonical prefixes; never an installed edit API."""

from uuid import uuid4

from executable_trug.content import content_reference, json_bytes
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import clone
from executable_trug.record import head_of, resolved_position
from executable_trug.record_schema import FORMAT, PROFILE, canonical_bytes, entry_digest


# AGENT developer SHALL DEFINE RECORD record_builder.
class RecordBuilder:
    def __init__(self, run):
        self.run = run
        self.run_id = str(uuid4())
        self.operation_id = str(uuid4())
        self.entries = []
        for path in (
            "record/entries",
            "record/staging",
            "content/objects",
            "content/staging",
            "content/evidence",
        ):
            (run / path).mkdir(parents=True, exist_ok=True)
        (run / "record/lock").touch()

    def object(self, value, raw=False):
        source = value if raw else json_bytes(value)
        ref = content_reference(
            source,
            "raw-bytes-v1" if raw else "json-utf8-v1",
            "application/octet-stream" if raw else "application/json",
        )
        (self.run / "content/objects" / (ref["object_id"] + ".blob")).write_bytes(
            source
        )
        return ref

    def append(self, kind, data, extensions=None):
        entry = {
            "format": FORMAT,
            "record_version": 1,
            "identity_profile": PROFILE,
            "run_id": self.run_id,
            "seq": len(self.entries),
            "previous": self.entries[-1]["digest"] if self.entries else None,
            "kind": kind,
            "operation_id": self.operation_id,
            "at": "2026-10-07T00:00:00Z",
            "data": data,
            "extensions": extensions or {},
        }
        entry["digest"] = entry_digest(entry)
        self.entries.append(entry)
        self.write(entry)
        return entry

    def write(self, entry):
        (self.run / "record/entries" / f"{entry['seq']:020d}.json").write_bytes(
            canonical_bytes(entry)
        )

    @property
    def position(self):
        for entry in reversed(self.entries):
            if "position" in entry["data"]:
                return resolved_position(entry)
        return None

    @property
    def head(self):
        return head_of(self.entries[-1])

    def start(self, value=None, state=None, failed=False):
        if failed:
            return self.append(
                "failed_start",
                {
                    "attempted_operation": "start",
                    "candidate": {
                        "snapshot_id": None,
                        "rail_id": None,
                        "rail_path": None,
                    },
                    "parent": None,
                    "reason_code": "snapshot_missing",
                    "detail_ref": self.object({"exception": "missing"}),
                },
            )
        identity = self.object(b"definition", raw=True)["object_id"]
        return self.append(
            "start",
            {
                "program": {
                    "snapshot_id": identity,
                    "snapshot_store": "/store",
                    "rail_path": "rail.json",
                    "rail_id": identity,
                    "rail_l1": identity,
                    "rail_bytes_sha256": bytes_sha256(b"definition"),
                },
                "step_protocol_version": 1,
                "input_ref": self.object(value),
                "position": {
                    "cursor": "node",
                    "phase": "running",
                    "steps": 0,
                    "returns": {},
                    "invocations": {},
                    "pending_intent": None,
                    "pending_observation": None,
                    "state_ref": self.object({} if state is None else state),
                    "halt_reason": None,
                    "halt_node": None,
                },
                "parent": None,
            },
        )

    def intent(self):
        pos = self.position
        pos["invocations"][pos["cursor"]] = pos["invocations"].get(pos["cursor"], 0) + 1
        pos["pending_intent"] = "self"
        return self.append(
            "step_intent",
            {
                "node": pos["cursor"],
                "capability": "cap",
                "capability_bytes_sha256": bytes_sha256(b"capability"),
                "attempt": pos["invocations"][pos["cursor"]],
                "request_ref": self.object({"request": 1}),
                "position": pos,
            },
        )

    def observation(self):
        pos = self.position
        intent = pos["pending_intent"]
        pos.update(
            pending_intent=None,
            pending_observation="self",
            state_ref=self.object({"value": 2}),
        )
        return self.append(
            "observation",
            {
                "intent_digest": intent,
                "node": pos["cursor"],
                "capability": "cap",
                "outcome": "ok",
                "response_ref": self.object({"outcome": "ok"}),
                "evidence_manifest_ref": None,
                "diagnostics_ref": self.object(b"\xff\x00", raw=True),
                "position": pos,
            },
        )

    def transition(self, terminal=False):
        pos = self.position
        observation = pos["pending_observation"]
        before = pos["cursor"]
        pos.update(
            cursor="end" if terminal else "next",
            phase="terminal" if terminal else "running",
            steps=pos["steps"] + 1,
            pending_observation=None,
        )
        return self.append(
            "transition",
            {
                "from": before,
                "to": pos["cursor"],
                "outcome": "ok",
                "selected": observation is None,
                "observation_digest": observation,
                "position": pos,
            },
        )

    def start_v2(self, published, value=None):
        """Real captured v2 binding, without enabling the production cursor."""
        program = published.programs["rail.json"]
        entry = self.start(value, dict(program.initial_state))
        entry["data"]["step_protocol_version"] = 2
        entry["data"]["program"] = {
            "snapshot_id": published.snapshot_id,
            "snapshot_store": str(published.snapshot_store),
            "rail_path": "rail.json",
            "rail_id": program.rail_id,
            "rail_l1": program.rail_l1,
            "rail_bytes_sha256": program.rail_bytes_sha256,
        }
        entry["data"]["position"]["cursor"] = program.entry
        entry["digest"] = entry_digest(entry)
        self.write(entry)
        self.v2_program = program
        return entry

    def intent_v2(self, person_input=None):
        from executable_trug.actions_record import FIELDS, NAMESPACE, PREDICATE_VERSION
        from executable_trug.bindings import select_inputs

        prior = self.position
        node = self.v2_program.nodes[prior["cursor"]]
        action = node.action
        selected = select_inputs(action, None, dict(self.v2_program.initial_state))
        member = dict.fromkeys(FIELDS)
        member.update(
            gate_id=action.gate_id,
            rail_id=self.v2_program.rail_id,
            snapshot_id=self.entries[0]["data"]["program"]["snapshot_id"],
            predicate_version=PREDICATE_VERSION,
            input_ref=self.object(selected),
            pre_state_ref=prior["state_ref"],
        )
        request = {
            "step_protocol_version": 2,
            "action_id": node.id,
            "action_kind": action.kind,
            "input": selected,
            "surface": dict(action.command_surface),
            "environment": action.command_surface["environment"],
            "pre_state": dict(self.v2_program.initial_state),
            "response_contract": None,
            "evidence_workspace_ref": {
                "evidence_dir": "/evidence",
                "tickets_dir": "/tickets",
            },
            "invocation_token": str(uuid4()),
        }
        if action.kind == "person":
            request = {
                "invocation_request": request,
                "person_submission": {"source": "person", "value": person_input},
            }
        elif action.kind == "model":
            from executable_trug.views import action_presentations

            request = {
                "invocation_request": request,
                "model_request": action_presentations(
                    self.v2_program,
                    node,
                    prior,
                    None,
                    dict(self.v2_program.initial_state),
                )["agent"],
            }
        prior["invocations"][node.id] = prior["invocations"].get(node.id, 0) + 1
        prior["pending_intent"] = "self"
        return self.append(
            "step_intent",
            {
                "node": node.id,
                "capability": action.endpoint,
                "capability_bytes_sha256": self.v2_program.capabilities[
                    action.endpoint
                ].digest,
                "attempt": prior["invocations"][node.id],
                "request_ref": self.object(request),
                "position": prior,
            },
            {NAMESPACE: member},
        )

    def observation_v2(self, result=None, optional=False):
        from executable_trug.actions_record import NAMESPACE, invocation_request
        from executable_trug.content import decode_content

        intent = self.entries[-1]
        member = clone(intent["extensions"][NAMESPACE])
        prior = self.position
        request_ref = intent["data"]["request_ref"]
        content = decode_content(
            (
                self.run / "content/objects" / (request_ref["object_id"] + ".blob")
            ).read_bytes(),
            request_ref["codec"],
        )
        request = invocation_request(content)
        response = {
            "step_protocol_version": 2,
            "invocation_token": request["invocation_token"],
            "result": result,
            "evidence_refs": {},
        }
        member.update(
            post_state_ref=prior["state_ref"],
            output_ref=self.object(result),
            runner_evidence_ref=self.object({"return_counts": {prior["cursor"]: 0}}),
        )
        kind = self.v2_program.nodes[prior["cursor"]].action.kind
        if optional or kind == "model":
            member["environment_ref"] = self.object({"status": "not_enforced"})
        if kind == "model":
            from executable_trug.json_codec import loads

            action = self.v2_program.nodes[prior["cursor"]].action
            namespace = {}
            exec(  # noqa: S102 — captured local test stub, only in the test builder
                compile(
                    action.definitions["stub-source"], "captured-test-stub", "exec"
                ),
                namespace,
            )
            reply = namespace["ScriptedModel"]()(
                action.command_surface["model"],
                content["model_request"],
                request["invocation_token"],
                action,
            )
            assert loads(reply["raw"].decode()) == response
            adapter = reply["adapter"]
            for label in ("source", "script"):
                adapter[label + "_ref"] = self.object(
                    action.definitions[adapter[label]], raw=True
                )
            member["model_calls_ref"] = self.object(
                {
                    "provenance": "scripted-local-test",
                    "gateway": None,
                    "calls": [
                        {
                            "action_id": prior["cursor"],
                            "intent_digest": intent["digest"],
                            "requested_model": action.command_surface["model"],
                            "attempted_model": action.command_surface["model"],
                            "reported_model": reply["reported_model"],
                            "status": reply["status"],
                            "token_usage": reply["token_usage"],
                            "fallback_cause": None,
                            "request_ref": self.object(content["model_request"]),
                            "raw_response_ref": self.object(reply["raw"], raw=True),
                            "transport": reply["transport"],
                            "adapter": adapter,
                            "final_response_ref": self.object(response),
                        }
                    ],
                    "checks": {
                        field: member[field]
                        for field in (
                            "input_ref",
                            "pre_state_ref",
                            "post_state_ref",
                            "output_ref",
                        )
                    },
                }
            )
        prior.update(pending_intent=None, pending_observation="self")
        return self.append(
            "observation",
            {
                "intent_digest": intent["digest"],
                "node": prior["cursor"],
                "capability": intent["data"]["capability"],
                "outcome": "accepted",
                "response_ref": self.object(response),
                "evidence_manifest_ref": None,
                "diagnostics_ref": None,
                "position": prior,
            },
            {NAMESPACE: member},
        )

    def transition_v2(self):
        from executable_trug.actions_record import NAMESPACE

        observation = self.entries[-1]
        member = clone(observation["extensions"][NAMESPACE])
        prior = self.position
        node = self.v2_program.nodes[prior["cursor"]]
        case = node.action.gate["cases"][0]
        from executable_trug.program import available_routes

        outcomes = available_routes(node, prior)
        member.update(
            available_routes=sorted(
                c["edge"] for c in node.action.gate["cases"] if c["outcome"] in outcomes
            ),
            matched_case=case["id"],
            route_outcome=case["outcome"],
            selected_edge=case["edge"],
        )
        prior.update(
            cursor=node.routes[case["outcome"]],
            steps=prior["steps"] + 1,
            pending_observation=None,
            phase="terminal",
        )
        return self.append(
            "transition",
            {
                "from": node.id,
                "to": prior["cursor"],
                "outcome": case["outcome"],
                "selected": node.action.kind == "person",
                "observation_digest": observation["digest"],
                "position": prior,
            },
            {NAMESPACE: member},
        )

    def refusal(self):
        return self.append(
            "refusal",
            {
                "attempted_operation": "surface",
                "node": self.position["cursor"],
                "reason_code": "snapshot_invalid",
                "detail_ref": self.object({"message": "unreadable definition"}),
                "snapshot_check": {
                    "snapshot_id": self.entries[0]["data"]["program"]["snapshot_id"],
                    "rail_id": self.entries[0]["data"]["program"]["rail_id"],
                    "check": "file_bytes",
                    "relative_path": "rail.json",
                    "json_location": None,
                    "expected": bytes_sha256(b"definition"),
                    "observed": None,
                    "missing_or_unreadable": "missing",
                },
                "intent_digest": None,
                "position": self.position,
            },
        )

    def halt(self):
        pos = self.position
        pos.update(
            phase="halted", halt_reason="invocation_unresolved", halt_node=pos["cursor"]
        )
        return self.append(
            "halt",
            {
                "reason_code": "invocation_unresolved",
                "node": pos["cursor"],
                "detail_ref": None,
                "intent_digest": pos["pending_intent"],
                "position": pos,
            },
        )

    def terminal(self):
        cause = next(
            e
            for e in reversed(self.entries)
            if e["kind"] in {"failed_start", "transition"}
        )
        return self.append(
            "terminal",
            {
                "cause_digest": cause["digest"],
                "node": None if self.position is None else self.position["cursor"],
                "status": "failed_start" if self.position is None else "terminal",
                "detail_ref": None,
            },
        )

    def erase(self, complete=True):
        pos = self.position
        if pos is not None and pos["phase"] != "terminal":
            pos.update(
                phase="halted", halt_reason="content_erasure", halt_node=pos["cursor"]
            )
        data = {
            "erasure_id": str(uuid4()),
            "scope": {"run_id": self.run_id, "content": "entire-run-store"},
            "through_seq": self.head["sequence"],
            "through_digest": self.head["entry_digest"],
            "position": pos,
        }
        request = self.append("erasure_requested", data)
        for path in (self.run / "content/objects").iterdir():
            path.unlink()
        if complete:
            self.append(
                "erased",
                clone(data)
                | {"request_digest": request["digest"], "deletion_status": "completed"},
            )


# AGENT developer SHALL IMPLEMENT FUNCTION candidate_transition_prefix.
def candidate_transition_prefix(run, head, outcome):
    """Publish an authored valid prefix for execute tests before PR10 routes exist."""
    from executable_trug import runner
    from executable_trug.record import OperationWriter

    with OperationWriter(run, head) as writer:
        view = writer.view
        program = runner.readmit_binding(view.entries[0]["data"]["program"])
        position = clone(view.position)
        node = program.nodes[position["cursor"]]
        assert outcome in node.routes
        observation = position["pending_observation"]
        if not node.is_decision():
            assert observation is not None
            assert (
                next(e for e in view.entries if e["digest"] == observation)["data"][
                    "outcome"
                ]
                == outcome
            )
        target = node.routes[outcome]
        position.update(
            cursor=target,
            steps=position["steps"] + 1,
            pending_observation=None,
            phase="terminal" if program.nodes[target].is_terminal() else "running",
        )
        if outcome in node.returning:
            position["returns"][node.id] = position["returns"].get(node.id, 0) + 1
        writer.append(
            "transition",
            {
                "from": node.id,
                "to": target,
                "outcome": outcome,
                "selected": node.is_decision(),
                "observation_digest": observation,
                "position": position,
            },
        )
        return writer.head
