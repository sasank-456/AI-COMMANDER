"""Tests for the unified IncidentEvent schema."""

from datetime import datetime

import pytest
from pydantic import ValidationError

from src.schema import IncidentEvent


def _base_kwargs(**overrides):
    kwargs = dict(
        timestamp=datetime(2026, 7, 4, 12, 0, 0),
        service="checkoutservice",
        signal_type="log",
        severity="warning",
        message="connection refused to paymentservice:50051",
        metric_value=None,
        incident_id="re3-ob-f1-checkout-1",
        ground_truth_root_cause="checkoutservice",
    )
    kwargs.update(overrides)
    return kwargs


def test_valid_event_passes_validation():
    event = IncidentEvent(**_base_kwargs())
    assert event.service == "checkoutservice"
    assert event.signal_type == "log"
    assert event.metric_value is None

    metric_event = IncidentEvent(
        **_base_kwargs(signal_type="metric", metric_value=98.7)
    )
    assert metric_event.metric_value == 98.7


def test_metric_event_without_metric_value_is_rejected():
    with pytest.raises(ValidationError, match="metric_value must be set"):
        IncidentEvent(**_base_kwargs(signal_type="metric", metric_value=None))


def test_non_metric_event_with_metric_value_is_rejected():
    with pytest.raises(ValidationError, match="metric_value must be None"):
        IncidentEvent(**_base_kwargs(signal_type="log", metric_value=3.14))


def test_invalid_severity_value_is_rejected():
    with pytest.raises(ValidationError, match="invalid severity"):
        IncidentEvent(**_base_kwargs(severity="catastrophic"))


def test_invalid_signal_type_is_rejected():
    with pytest.raises(ValidationError, match="invalid signal_type"):
        IncidentEvent(**_base_kwargs(signal_type="vibes"))


def test_empty_service_is_rejected():
    with pytest.raises(ValidationError, match="non-empty"):
        IncidentEvent(**_base_kwargs(service="  "))
