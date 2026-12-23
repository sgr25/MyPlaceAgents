"""Pydantic contracts from specs/SPEC.md."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CityCode = Literal["ETH", "ATH", "LON"]
RoomType = Literal["single", "double"]
ActionType = Literal["propose", "veto", "revise", "approve", "escalate"]
RelaxKey = Literal["budget", "passport", "abroad_only", "everyone_travels"]
AgentName = Literal["travel_agent", "budget", "itinerary", "compliance"]
ViolationCode = Literal[
    "DESTINATION",
    "ABROAD_ONLY",
    "EVERYONE_TRAVELS",
    "PASSPORT",
    "DOCUMENTS",
    "TRANSPORT",
    "LODGING",
    "GROUNDING",
    "ACTIVITY_CLOSED",
    "ACTIVITY_HOURS",
    "ACTIVITY_DURATION",
    "STEPS",
    "DIETARY",
    "TIMING",
    "OVERLAP",
    "BUDGET_GROUP",
    "BUDGET_PERSONAL",
    "SOFT_WISH",
    "DUPLICATE_SAME_DAY",
    "EMPTY_DAY",
    "REPEAT_ACTIVITY",
    "QUIET_NIGHTLIFE",
    "SEMANTIC",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TransportBooking(StrictModel):
    transport_id: str
    date: str
    traveler_ids: list[str]


class RoomAssignment(StrictModel):
    room_type: RoomType
    traveler_ids: list[str]


class LodgingBooking(StrictModel):
    hotel_id: str
    check_in: str
    check_out: str
    rooms: list[RoomAssignment]


class DocumentBooking(StrictModel):
    doc_id: str
    traveler_ids: list[str]


class ActivityItem(StrictModel):
    activity_id: str
    start: str
    end: str
    traveler_ids: list[str]


class DaySchedule(StrictModel):
    date: str
    items: list[ActivityItem]


class TradeoffItem(StrictModel):
    traveler_id: Optional[str] = None
    issue: str
    decision: str
    reason: str


class BudgetSummary(StrictModel):
    total: int
    by_category: dict[str, int]


class LogisticsProposal(StrictModel):
    destination: CityCode
    traveler_ids: list[str]
    transport: list[TransportBooking]
    lodging: list[LodgingBooking]
    lodging_tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    summary_he: str


class ItineraryProposal(StrictModel):
    days: list[DaySchedule]
    tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    summary_he: str


class ViolationDetail(StrictModel):
    code: ViolationCode
    severity: Literal["HARD_VETO", "QUALITY_REVISE", "WARNING"]
    target_agent: Literal["budget", "itinerary"]
    message_he: str
    offending_ids: list[str] = Field(default_factory=list)


class AuditDecision(StrictModel):
    agent: Literal["budget", "compliance"]
    decision: Literal["approve", "revise", "veto"]
    summary_he: str
    violations: list[ViolationDetail] = Field(default_factory=list)


class TravelAgentNarrative(StrictModel):
    violated_constraints: list[str] = Field(default_factory=list)
    question_for_human: Optional[str] = None
    tradeoffs_summary_he: str


class AlternativePlan(StrictModel):
    relaxes: list[RelaxKey] = Field(min_length=1)
    destination: CityCode
    traveler_ids: list[str]
    transport: list[TransportBooking]
    lodging: list[LodgingBooking]
    days: list[DaySchedule]
    documents: list[DocumentBooking]
    tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    budget: BudgetSummary


class TripPlanOutput(BaseModel):
    scenario_id: str
    status: Literal["feasible", "infeasible"]
    destination: Optional[CityCode] = None
    traveler_ids: Optional[list[str]] = None
    transport: Optional[list[TransportBooking]] = None
    lodging: Optional[list[LodgingBooking]] = None
    days: Optional[list[DaySchedule]] = None
    documents: Optional[list[DocumentBooking]] = None
    tradeoffs: Optional[list[TradeoffItem]] = None
    budget: Optional[BudgetSummary] = None
    violated_constraints: Optional[list[str]] = None
    question_for_human: Optional[str] = None
    alternatives: Optional[list[AlternativePlan]] = None


class TraceEvent(StrictModel):
    step: int = Field(ge=1)
    agent: AgentName
    action: ActionType
    summary: str = Field(min_length=1)
    round: int = Field(ge=1, le=3)


class TripDates(StrictModel):
    start_date: str
    end_date: str
    origin: str
    note: Optional[str] = None


class Traveler(StrictModel):
    id: str
    name: str
    passport_expires: str
    max_steps: Optional[int] = None
    dietary: Optional[str] = None
    personal_budget_ils: Optional[int] = None
    wishes: list[str] = Field(default_factory=list)
    notes: Optional[str] = None


class Scenario(StrictModel):
    scenario_id: str
    title: str
    story: str
    today: str
    trip: TripDates
    group_budget_ils: int
    abroad_only: bool
    currency: str
    destinations_allowed: list[CityCode]
    travelers: list[Traveler]


class PlanDraft(StrictModel):
    destination: CityCode
    traveler_ids: list[str]
    transport: list[TransportBooking]
    lodging: list[LodgingBooking]
    days: list[DaySchedule]
    documents: list[DocumentBooking]
    tradeoffs: list[TradeoffItem] = Field(default_factory=list)


class DestinationFeasibility(StrictModel):
    destination: CityCode
    feasible: bool
    blockers: list[ViolationDetail] = Field(default_factory=list)
    min_cost_ils: Optional[int] = None


class BudgetReport(StrictModel):
    total: int
    by_category: dict[str, int]
    per_traveler: dict[str, int]
    remaining_group_ils: int
    remaining_per_traveler_ils: dict[str, Optional[int]]
    violations: list[ViolationDetail] = Field(default_factory=list)


class TimeWindow(StrictModel):
    start_date_earliest_min: int
    end_date_latest_min: int


class ComplianceReport(StrictModel):
    hard_violations: list[ViolationDetail] = Field(default_factory=list)
    quality_notes: list[ViolationDetail] = Field(default_factory=list)
    soft_warnings: list[ViolationDetail] = Field(default_factory=list)
    traveler_windows: dict[str, TimeWindow] = Field(default_factory=dict)
