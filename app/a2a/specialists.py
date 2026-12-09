# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Three real specialist A2A agents backed by governed MCP FHIR tools and shared validators.

1. SleepRecoveryAgent (`sleep-recovery-agent`):
   Sleep & activity anomaly checks and sleep-stage reviews over governed MCP.
2. CardioMedicationAgent (`cardio-medication-agent`):
   Heart & blood-pressure checks and medication adherence logs over governed MCP.
3. CarePlanCoachAgent (`care-plan-coach-agent`):
   Weekly plan validation (preserving user ticks) and two-phase stateful HITL
   approvals for goals and reminders using A2A `input-required` tasks.
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from ..health import analysis, care_plan
from ..mcp import client as mcp_client
from . import (
    CARDIO_MEDICATION_AGENT,
    CARE_PLAN_COACH_AGENT,
    SLEEP_RECOVERY_AGENT,
    SPECIALIST_LABELS,
)
from .protocol import (
    TERMINAL_STATES,
    A2AMessage,
    AgentCard,
    AgentSkill,
    Artifact,
    Task,
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
    agent_text_message,
    data_artifact,
    extract_data_part,
)

MAX_STORED_TASKS = 256


class A2ATaskError(Exception):
    """Structured JSON-RPC error raised by a specialist agent."""

    def __init__(self, code: int, message: str, *, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


@dataclass
class _StoredTask:
    task: Task
    pending_proposal: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class TaskStore:
    """Bounded in-memory A2A TaskStore tracking live task states and transition history."""

    def __init__(self, max_tasks: int = MAX_STORED_TASKS) -> None:
        self._max_tasks = max_tasks
        self._entries: OrderedDict[str, _StoredTask] = OrderedDict()

    def create(self, *, task_id: str | None, context_id: str | None, metadata: dict[str, Any]) -> _StoredTask:
        tid = task_id or f"task-{uuid.uuid4().hex[:12]}"
        cid = context_id or f"ctx-{uuid.uuid4().hex[:12]}"
        initial = TaskStatus(state="submitted")
        task = Task(id=tid, contextId=cid, status=initial, history=[initial], metadata=dict(metadata))
        entry = _StoredTask(task=task)
        self._entries[tid] = entry
        self._entries.move_to_end(tid)
        while len(self._entries) > self._max_tasks:
            self._entries.popitem(last=False)
        return entry

    def get_entry(self, task_id: str) -> _StoredTask | None:
        entry = self._entries.get(task_id)
        if entry is not None:
            self._entries.move_to_end(task_id)
        return entry

    def get(self, task_id: str) -> Task | None:
        entry = self.get_entry(task_id)
        return entry.task.model_copy(deep=True) if entry is not None else None

    def transition(
        self,
        entry: _StoredTask,
        state: TaskState,
        *,
        text: str | None = None,
        final: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> TaskStatusUpdateEvent:
        msg = (
            agent_text_message(text, task_id=entry.task.id, context_id=entry.task.contextId)
            if text is not None
            else None
        )
        status = TaskStatus(state=state, message=msg)
        entry.task.status = status
        entry.task.history.append(status)
        if state in TERMINAL_STATES:
            entry.pending_proposal = None
        return TaskStatusUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            status=status,
            final=final,
            metadata=metadata or {},
        )

    def add_artifact(self, entry: _StoredTask, artifact: Artifact) -> TaskArtifactUpdateEvent:
        entry.task.artifacts.append(artifact)
        return TaskArtifactUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            artifact=artifact,
            append=False,
            lastChunk=True,
        )

    def cancel(self, task_id: str) -> Task:
        entry = self.get_entry(task_id)
        if entry is None:
            raise A2ATaskError(-32001, f"A2A task {task_id!r} was not found.")
        if entry.task.status.state in TERMINAL_STATES:
            raise A2ATaskError(
                -32002,
                f"A2A task {task_id!r} is already in terminal state {entry.task.status.state!r} and cannot be canceled.",
            )
        self.transition(entry, "canceled", text="Canceled by orchestrator.", final=True)
        return entry.task.model_copy(deep=True)


async def _read_governed_data(
    tool_name: str,
    arguments: dict[str, Any],
    local_fn: Callable[[], dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Queries the active MCP server (default) or local analysis (--data-source local)."""
    if mcp_client.active_data_source() == "local":
        return local_fn(), None
    mcp_res = await mcp_client.ensure_client().call_tool(tool_name, arguments)
    return mcp_res.data, mcp_res.provenance


class SpecialistAgent:
    """Base A2A specialist agent with Agent Card discovery and streaming task lifecycle."""

    agent_id: ClassVar[str]
    display_name: ClassVar[str]
    description: ClassVar[str]
    skills: ClassVar[tuple[AgentSkill, ...]]

    def __init__(self) -> None:
        self.tasks = TaskStore()

    def card(self, base_url: str) -> AgentCard:
        clean = base_url.rstrip("/")
        return AgentCard(
            agentId=self.agent_id,
            name=self.display_name,
            description=self.description,
            url=f"{clean}/a2a/{self.agent_id}",
            skills=list(self.skills),
            metadata={"syntheticOnly": True, "nonMedicalDemo": True},
        )

    def get_task(self, task_id: str) -> Task | None:
        return self.tasks.get(task_id)

    def cancel_task(self, task_id: str) -> Task:
        return self.tasks.cancel(task_id)

    async def stream_message(
        self,
        message: A2AMessage,
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        raise NotImplementedError

    async def send_message(self, message: A2AMessage) -> Task:
        task_id: str | None = None
        async for event in self.stream_message(message):
            task_id = event.taskId
        if task_id is None:
            raise A2ATaskError(-32603, "Specialist stream closed without producing a task.")
        task = self.get_task(task_id)
        if task is None:
            raise A2ATaskError(-32603, f"Task {task_id!r} disappeared from TaskStore.")
        return task


class SleepRecoveryAgent(SpecialistAgent):
    """Specialist A2A agent covering sleep stages, sleep anomalies, and daily activity."""

    agent_id = SLEEP_RECOVERY_AGENT
    display_name = SPECIALIST_LABELS[SLEEP_RECOVERY_AGENT]
    description = (
        "Analyzes synthetic sleep stages, multi-night sleep deficits, and step/activity trends "
        "through governed FHIR MCP tools."
    )
    skills: ClassVar[tuple[AgentSkill, ...]] = (
        AgentSkill(
            id="check_sleep_domain",
            name="Sleep domain check",
            description="Scans recent sleep nights against baseline and emits structured findings.",
            tags=["sleep", "wearable", "fhir-mcp"],
        ),
        AgentSkill(
            id="check_activity_domain",
            name="Activity domain check",
            description="Scans recent daily step and active-minute patterns against baseline.",
            tags=["activity", "steps", "fhir-mcp"],
        ),
        AgentSkill(
            id="sleep_nights_review",
            name="Night-by-night sleep review",
            description="Retrieves recent sleep stages, bedtimes, and wake times via governed MCP.",
            tags=["sleep", "stages", "fhir-mcp"],
        ),
    )

    async def stream_message(
        self, message: A2AMessage
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        payload = extract_data_part(message)
        skill = str(payload.get("skill") or "")
        args = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
        if skill not in {s.id for s in self.skills}:
            raise A2ATaskError(-32602, f"{self.agent_id} does not support skill {skill!r}.")

        entry = self.tasks.create(
            task_id=message.taskId,
            context_id=message.contextId,
            metadata={"agentId": self.agent_id, "skill": skill},
        )
        yield TaskStatusUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            status=entry.task.status,
            final=False,
        )

        if skill in ("check_sleep_domain", "check_activity_domain"):
            domain = "sleep" if skill == "check_sleep_domain" else "activity"
            days = int(args.get("days", 30))
            yield self.tasks.transition(
                entry,
                "working",
                text=f"Querying governed synthetic FHIR data for {domain} ({days} days).",
            )
            data, provenance = await _read_governed_data(
                "check_health_domain",
                {"domain": domain, "days": days},
                lambda: analysis.check_domain(domain, days),
            )
        else:
            days = int(args.get("days", 7))
            yield self.tasks.transition(
                entry,
                "working",
                text=f"Reading night-by-night synthetic sleep stages ({days} nights).",
            )
            data, provenance = await _read_governed_data(
                "get_sleep_nights",
                {"days": days},
                lambda: analysis.sleep_nights(days),
            )

        yield self.tasks.add_artifact(entry, data_artifact("result", data, description=f"Result of {skill}"))
        if provenance is not None:
            yield self.tasks.add_artifact(
                entry,
                data_artifact("mcp_provenance", provenance, description="Underlying MCP FHIR provenance"),
            )
        yield self.tasks.transition(entry, "completed", text=f"Completed {skill}.", final=True)


class CardioMedicationAgent(SpecialistAgent):
    """Specialist A2A agent covering heart rate, HRV, blood pressure, and medication logs."""

    agent_id = CARDIO_MEDICATION_AGENT
    display_name = SPECIALIST_LABELS[CARDIO_MEDICATION_AGENT]
    description = (
        "Analyzes synthetic heart rate, HRV, home blood pressure trends, and medication adherence "
        "through governed FHIR MCP tools. Never diagnoses or advises on doses."
    )
    skills: ClassVar[tuple[AgentSkill, ...]] = (
        AgentSkill(
            id="check_heart_domain",
            name="Heart domain check",
            description="Scans resting heart rate and HRV against usual levels.",
            tags=["heart", "hrv", "fhir-mcp"],
        ),
        AgentSkill(
            id="check_blood_pressure_domain",
            name="Blood pressure domain check",
            description="Scans home systolic and diastolic readings against usual levels.",
            tags=["blood-pressure", "fhir-mcp"],
        ),
        AgentSkill(
            id="medication_adherence_review",
            name="Medication adherence log",
            description="Retrieves recorded taken and missed doses from synthetic FHIR MedicationStatement rows.",
            tags=["medication", "adherence", "fhir-mcp"],
        ),
    )

    async def stream_message(
        self, message: A2AMessage
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        payload = extract_data_part(message)
        skill = str(payload.get("skill") or "")
        args = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
        if skill not in {s.id for s in self.skills}:
            raise A2ATaskError(-32602, f"{self.agent_id} does not support skill {skill!r}.")

        entry = self.tasks.create(
            task_id=message.taskId,
            context_id=message.contextId,
            metadata={"agentId": self.agent_id, "skill": skill},
        )
        yield TaskStatusUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            status=entry.task.status,
            final=False,
        )

        if skill in ("check_heart_domain", "check_blood_pressure_domain"):
            domain = "heart" if skill == "check_heart_domain" else "blood_pressure"
            days = int(args.get("days", 30))
            yield self.tasks.transition(
                entry,
                "working",
                text=f"Querying governed synthetic FHIR data for {domain.replace('_', ' ')} ({days} days).",
            )
            data, provenance = await _read_governed_data(
                "check_health_domain",
                {"domain": domain, "days": days},
                lambda: analysis.check_domain(domain, days),
            )
        else:
            days = int(args.get("days", 28))
            yield self.tasks.transition(
                entry,
                "working",
                text=f"Reading synthetic FHIR MedicationStatement log ({days} days).",
            )
            data, provenance = await _read_governed_data(
                "get_medication_log",
                {"days": days},
                lambda: analysis.medication_log(days),
            )

        yield self.tasks.add_artifact(entry, data_artifact("result", data, description=f"Result of {skill}"))
        if provenance is not None:
            yield self.tasks.add_artifact(
                entry,
                data_artifact("mcp_provenance", provenance, description="Underlying MCP FHIR provenance"),
            )
        yield self.tasks.transition(entry, "completed", text=f"Completed {skill}.", final=True)


class CarePlanCoachAgent(SpecialistAgent):
    """Specialist A2A agent handling weekly plan validation and stateful HITL approval tasks."""

    agent_id = CARE_PLAN_COACH_AGENT
    display_name = SPECIALIST_LABELS[CARE_PLAN_COACH_AGENT]
    description = (
        "Validates next-week care plans (preserving user ticks) and executes two-phase A2A "
        "input-required approval workflows for goal updates and reminders."
    )
    skills: ClassVar[tuple[AgentSkill, ...]] = (
        AgentSkill(
            id="compose_week_plan",
            name="Compose weekly plan",
            description="Validates plan actions and preserves every user tick across revisions.",
            tags=["plan", "shared-state"],
        ),
        AgentSkill(
            id="propose_goal_change",
            name="Goal change with human approval",
            description="Validates a goal change, pauses in A2A input-required, and applies the approved edit.",
            tags=["goals", "hitl", "input-required"],
        ),
        AgentSkill(
            id="propose_reminder",
            name="Reminder creation with human approval",
            description="Validates a reminder, pauses in A2A input-required, and saves after approval.",
            tags=["reminders", "hitl", "input-required"],
        ),
    )

    async def stream_message(
        self, message: A2AMessage
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        payload = extract_data_part(message)
        skill = str(payload.get("skill") or "")
        action = str(payload.get("action") or "execute")
        args = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
        if skill not in {s.id for s in self.skills}:
            raise A2ATaskError(-32602, f"{self.agent_id} does not support skill {skill!r}.")

        if skill == "compose_week_plan":
            async for event in self._handle_week_plan(message, args):
                yield event
            return

        if action == "resolve":
            async for event in self._handle_resolve(message, skill, args):
                yield event
            return

        if action == "apply_direct":
            async for event in self._handle_apply_direct(message, skill, args):
                yield event
            return

        async for event in self._handle_propose(message, skill, args):
            yield event

    async def _handle_week_plan(
        self, message: A2AMessage, args: dict[str, Any]
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        entry = self.tasks.create(
            task_id=message.taskId,
            context_id=message.contextId,
            metadata={"agentId": self.agent_id, "skill": "compose_week_plan"},
        )
        yield TaskStatusUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            status=entry.task.status,
            final=False,
        )
        yield self.tasks.transition(entry, "working", text="Validating weekly plan items and carrying over user ticks.")
        raw_items = args.get("items") if isinstance(args.get("items"), list) else []
        previous = args.get("previous_plan")
        plan, result = care_plan.build_week_plan(raw_items, previous)
        yield self.tasks.add_artifact(
            entry,
            data_artifact("plan_outcome", {"plan": plan, "result": result}, description="Validated weekly plan"),
        )
        final_state: TaskState = "completed" if plan is not None else "failed"
        yield self.tasks.transition(entry, final_state, text="Weekly plan processed.", final=True)

    async def _handle_propose(
        self, message: A2AMessage, skill: str, args: dict[str, Any]
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        entry = self.tasks.create(
            task_id=message.taskId,
            context_id=message.contextId,
            metadata={"agentId": self.agent_id, "skill": skill},
        )
        yield TaskStatusUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            status=entry.task.status,
            final=False,
        )
        state = args.get("state")
        if skill == "propose_goal_change":
            goal = str(args.get("goal", ""))
            target = args.get("target")
            yield self.tasks.transition(entry, "working", text=f"Checking bounds for {goal} target.")
            status, data = care_plan.prepare_goal_proposal(goal, target, state)
            proposal_args = {"goal": goal, "target": target}
        else:
            title = str(args.get("title", ""))
            time_str = str(args.get("time", ""))
            days = str(args.get("days", ""))
            yield self.tasks.transition(entry, "working", text="Validating proposed reminder schedule.")
            status, data = care_plan.prepare_reminder_proposal(title, time_str, days, state)
            proposal_args = {"title": title, "time": time_str, "days": days}

        if status != "propose":
            yield self.tasks.add_artifact(
                entry,
                data_artifact("proposal_result", {"status": status, "data": data}),
            )
            final_state: TaskState = "failed" if status == "error" else "completed"
            yield self.tasks.transition(entry, final_state, text="No approval required.", final=True)
            return

        entry.pending_proposal = {"skill": skill, "arguments": proposal_args, "hint": data["hint"]}
        yield self.tasks.add_artifact(
            entry,
            data_artifact(
                "approval_proposal",
                {"status": "propose", "hint": data["hint"], "payload": data["payload"]},
                description="Structured human-in-the-loop proposal awaiting confirmation",
            ),
        )
        yield self.tasks.transition(
            entry,
            "input-required",
            text=data["hint"],
            final=True,
            metadata={"requiresHumanConfirmation": True, "proposalKind": data["payload"]["kind"]},
        )

    async def _handle_resolve(
        self, message: A2AMessage, skill: str, args: dict[str, Any]
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        if not message.taskId:
            raise A2ATaskError(-32602, "Resolving an A2A approval task requires taskId.")
        entry = self.tasks.get_entry(message.taskId)
        if entry is None:
            raise A2ATaskError(-32001, f"A2A task {message.taskId!r} was not found.")
        if entry.task.status.state != "input-required":
            raise A2ATaskError(
                -32002,
                f"A2A task {message.taskId!r} is in state {entry.task.status.state!r}, not 'input-required'.",
            )
        if message.contextId and message.contextId != entry.task.contextId:
            raise A2ATaskError(-32602, "A2A contextId mismatch when resuming approval task.")

        yield self.tasks.transition(entry, "working", text="Re-validating human approval decision.")
        proposal_args = (entry.pending_proposal or {}).get("arguments", {})
        confirmed = bool(args.get("confirmed"))
        edited = args.get("edited_payload")
        latest_state = args.get("state")

        if skill == "propose_goal_change":
            goal = str(args.get("goal", proposal_args.get("goal", "")))
            target = args.get("target", proposal_args.get("target"))
            new_goals, result = care_plan.apply_goal_decision(
                goal, target, latest_state, confirmed=confirmed, edited_payload=edited
            )
            state_patch = {"goals": new_goals} if new_goals is not None else None
        else:
            title = str(args.get("title", proposal_args.get("title", "")))
            time_str = str(args.get("time", proposal_args.get("time", "")))
            days = str(args.get("days", proposal_args.get("days", "")))
            new_reminders, result = care_plan.apply_reminder_decision(
                title, time_str, days, latest_state, confirmed=confirmed, edited_payload=edited
            )
            state_patch = {"reminders": new_reminders} if new_reminders is not None else None

        yield self.tasks.add_artifact(
            entry,
            data_artifact("approval_outcome", {"state_patch": state_patch, "result": result}),
        )
        final_state = _decision_state(result)
        yield self.tasks.transition(entry, final_state, text=f"Decision recorded: {result.get('status')}.", final=True)

    async def _handle_apply_direct(
        self, message: A2AMessage, skill: str, args: dict[str, Any]
    ) -> AsyncIterator[TaskStatusUpdateEvent | TaskArtifactUpdateEvent]:
        """Handles direct confirmation application when no prior input-required taskId was parked."""
        entry = self.tasks.create(
            task_id=message.taskId,
            context_id=message.contextId,
            metadata={"agentId": self.agent_id, "skill": skill, "directResume": True},
        )
        yield TaskStatusUpdateEvent(
            taskId=entry.task.id,
            contextId=entry.task.contextId,
            status=entry.task.status,
            final=False,
        )
        yield self.tasks.transition(entry, "working", text="Validating human approval decision.")
        confirmed = bool(args.get("confirmed"))
        edited = args.get("edited_payload")
        latest_state = args.get("state")
        if skill == "propose_goal_change":
            new_goals, result = care_plan.apply_goal_decision(
                str(args.get("goal", "")),
                args.get("target"),
                latest_state,
                confirmed=confirmed,
                edited_payload=edited,
            )
            state_patch = {"goals": new_goals} if new_goals is not None else None
        else:
            new_reminders, result = care_plan.apply_reminder_decision(
                str(args.get("title", "")),
                str(args.get("time", "")),
                str(args.get("days", "")),
                latest_state,
                confirmed=confirmed,
                edited_payload=edited,
            )
            state_patch = {"reminders": new_reminders} if new_reminders is not None else None

        yield self.tasks.add_artifact(
            entry,
            data_artifact("approval_outcome", {"state_patch": state_patch, "result": result}),
        )
        yield self.tasks.transition(
            entry, _decision_state(result), text=f"Decision recorded: {result.get('status')}.", final=True
        )


def _decision_state(result: dict[str, Any]) -> TaskState:
    status = result.get("status")
    if status == "declined":
        return "canceled"
    if status == "error":
        return "failed"
    return "completed"


def build_specialists() -> dict[str, SpecialistAgent]:
    """Creates a fresh registry of the three specialist A2A agents."""
    agents: list[SpecialistAgent] = [
        SleepRecoveryAgent(),
        CardioMedicationAgent(),
        CarePlanCoachAgent(),
    ]
    return {agent.agent_id: agent for agent in agents}
