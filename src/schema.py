"""Unified event schema for AI Incident Commander.

Every telemetry record — log line, metric sample, trace span, alert —
is normalized into a single IncidentEvent shape before anything
downstream (embedding, ranking, eval) touches it. Validation is strict:
records that do not fit are rejected with a reason, never coerced.
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, field_validator, model_validator

from src.config import VALID_SEVERITIES, VALID_SIGNAL_TYPES


class IncidentEvent(BaseModel):
    timestamp: datetime
    service: str
    signal_type: str  # one of: "log", "metric", "trace_span", "alert"
    severity: str  # one of: "info", "warning", "critical"
    message: str
    metric_value: Optional[float] = None  # populated only if signal_type == "metric"
    incident_id: str
    ground_truth_root_cause: Optional[str] = None  # populated only for labeled incidents

    @field_validator("signal_type")
    @classmethod
    def signal_type_must_be_valid(cls, v: str) -> str:
        if v not in VALID_SIGNAL_TYPES:
            raise ValueError(
                f"invalid signal_type {v!r}; must be one of {VALID_SIGNAL_TYPES}"
            )
        return v

    @field_validator("severity")
    @classmethod
    def severity_must_be_valid(cls, v: str) -> str:
        if v not in VALID_SEVERITIES:
            raise ValueError(
                f"invalid severity {v!r}; must be one of {VALID_SEVERITIES}"
            )
        return v

    @field_validator("service", "incident_id")
    @classmethod
    def must_be_non_empty(cls, v: str, info) -> str:
        if not v or not v.strip():
            raise ValueError(f"{info.field_name} must be a non-empty string")
        return v

    @model_validator(mode="after")
    def metric_value_consistent_with_signal_type(self) -> "IncidentEvent":
        if self.signal_type == "metric" and self.metric_value is None:
            raise ValueError("metric_value must be set when signal_type == 'metric'")
        if self.signal_type != "metric" and self.metric_value is not None:
            raise ValueError(
                "metric_value must be None when signal_type != 'metric' "
                f"(got signal_type={self.signal_type!r}, metric_value={self.metric_value!r})"
            )
        return self
