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
"""Agent2Agent (A2A) specialist sub-agents, JSON-RPC 2.0 + SSE server, and client.

Connects three specialist A2A agents behind Health Companion's single AG-UI
host orchestrator (on both ADK and Google Antigravity SDK backends):

  sleep-recovery-agent       Sleep & activity domain checks + sleep-stage reviews
  cardio-medication-agent    Heart & blood-pressure checks + medication adherence
  care-plan-coach-agent      Weekly plan composition + stateful HITL approvals
                             (A2A `input-required` bridged to AG-UI `interrupt`)
"""

from __future__ import annotations

A2A_PROTOCOL_VERSION = "0.3.0"
A2A_HANDOFF_EVENT = "a2a.handoff"

A2A_MODES = ("embedded", "http", "off")
DEFAULT_A2A_MODE = "embedded"

SLEEP_RECOVERY_AGENT = "sleep-recovery-agent"
CARDIO_MEDICATION_AGENT = "cardio-medication-agent"
CARE_PLAN_COACH_AGENT = "care-plan-coach-agent"

SPECIALIST_IDS = (
    SLEEP_RECOVERY_AGENT,
    CARDIO_MEDICATION_AGENT,
    CARE_PLAN_COACH_AGENT,
)

SPECIALIST_LABELS: dict[str, str] = {
    SLEEP_RECOVERY_AGENT: "Sleep & Recovery",
    CARDIO_MEDICATION_AGENT: "Cardio & Medication",
    CARE_PLAN_COACH_AGENT: "Care-Plan & Approval Coach",
}

DOMAIN_ROUTES: dict[str, tuple[str, str]] = {
    "sleep": (SLEEP_RECOVERY_AGENT, "check_sleep_domain"),
    "activity": (SLEEP_RECOVERY_AGENT, "check_activity_domain"),
    "heart": (CARDIO_MEDICATION_AGENT, "check_heart_domain"),
    "blood_pressure": (CARDIO_MEDICATION_AGENT, "check_blood_pressure_domain"),
}
