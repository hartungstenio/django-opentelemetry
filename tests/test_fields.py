from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError
from opentelemetry import trace

from django_opentelemetry.fields import TraceParent, TraceParentField

from .models import TracedModel

TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
SPAN_ID = "b7ad6b7169203331"

tracer = trace.get_tracer(__name__)


class TestTraceParent:
    def test_from_span_context(self) -> None:
        span_context = trace.SpanContext(
            trace_id=int(TRACE_ID, 16),
            span_id=int(SPAN_ID, 16),
            is_remote=False,
            trace_flags=trace.TraceFlags(trace.TraceFlags.SAMPLED),
        )

        assert TraceParent.from_span_context(span_context) == f"00-{TRACE_ID}-{SPAN_ID}-01"

    def test_span_context(self) -> None:
        span_context = TraceParent(f"00-{TRACE_ID}-{SPAN_ID}-01").span_context

        assert span_context.is_valid
        assert span_context.is_remote
        assert span_context.trace_id == int(TRACE_ID, 16)
        assert span_context.span_id == int(SPAN_ID, 16)
        assert span_context.trace_flags.sampled

    def test_properties(self) -> None:
        traceparent = TraceParent(f"00-{TRACE_ID}-{SPAN_ID}-00")

        assert traceparent.trace_id == TRACE_ID
        assert traceparent.span_id == SPAN_ID
        assert traceparent.sampled is False

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "not a traceparent",
            f"01-{TRACE_ID}-{SPAN_ID}-01",
            f"00-{TRACE_ID}-{SPAN_ID}",
            f"00-{'z' * 32}-{SPAN_ID}-01",
            f"00-{'0' * 32}-{SPAN_ID}-01",
        ],
    )
    def test_properties_of_invalid_value(self, value: str) -> None:
        traceparent = TraceParent(value)

        assert not traceparent.span_context.is_valid
        assert traceparent.trace_id == ""
        assert traceparent.span_id == ""
        assert traceparent.sampled is False


@pytest.mark.django_db
@pytest.mark.usefixtures("span_exporter")
class TestTraceParentField:
    def test_check_mutually_exclusive_options(self) -> None:
        field = TraceParentField(auto_current=True, auto_current_add=True)
        field.set_attributes_from_name("trace")
        field.model = TracedModel

        assert [error.id for error in field.check()] == ["django_opentelemetry.E001"]

    def test_deconstruct(self) -> None:
        _, path, args, kwargs = TraceParentField().deconstruct()

        assert path == "django_opentelemetry.fields.TraceParentField"
        assert args == []
        assert kwargs == {"max_length": 55}

    def test_deconstruct_auto_current(self) -> None:
        _, _, _, kwargs = TraceParentField(auto_current=True).deconstruct()

        assert kwargs == {"max_length": 55, "auto_current": True}

    def test_deconstruct_auto_current_add(self) -> None:
        _, _, _, kwargs = TraceParentField(auto_current_add=True).deconstruct()

        assert kwargs == {"max_length": 55, "auto_current_add": True}

    def test_validate_rejects_invalid_value(self) -> None:
        instance = TracedModel(manual_trace="not a traceparent")

        with pytest.raises(ValidationError) as excinfo:
            instance.full_clean()

        assert list(excinfo.value.error_dict) == ["manual_trace"]

    def test_validate_accepts_valid_and_blank_values(self) -> None:
        TracedModel(manual_trace=f"00-{TRACE_ID}-{SPAN_ID}-01").full_clean()
        TracedModel().full_clean()

    def test_pre_save_keeps_assigned_value_without_options(self) -> None:
        with tracer.start_as_current_span("create"):
            instance = TracedModel.objects.create(manual_trace=f"00-{TRACE_ID}-{SPAN_ID}-01")

        instance.refresh_from_db()
        assert instance.manual_trace == f"00-{TRACE_ID}-{SPAN_ID}-01"
        assert instance.manual_trace.trace_id == TRACE_ID

    def test_pre_save_stores_current_span_on_creation(self) -> None:
        with tracer.start_as_current_span("create") as span:
            instance = TracedModel.objects.create()

        expected = TraceParent.from_span_context(span.get_span_context())
        assert instance.created_trace == expected
        assert instance.updated_trace == expected
        assert instance.nullable_trace == expected
        assert instance.created_trace.sampled is True

    def test_pre_save_without_span_on_creation(self) -> None:
        instance = TracedModel.objects.create()

        assert instance.created_trace == ""
        assert instance.updated_trace == ""
        assert instance.nullable_trace is None

    def test_pre_save_stores_current_span_on_update_when_asked(self) -> None:
        with tracer.start_as_current_span("create") as created:
            instance = TracedModel.objects.create()

        with tracer.start_as_current_span("update") as updated:
            instance.save()

        instance.refresh_from_db()
        assert instance.created_trace == TraceParent.from_span_context(created.get_span_context())
        assert instance.updated_trace == TraceParent.from_span_context(updated.get_span_context())

    def test_pre_save_without_span_on_update_keeps_value(self) -> None:
        with tracer.start_as_current_span("create") as created:
            instance = TracedModel.objects.create()

        instance.save()

        instance.refresh_from_db()
        assert instance.updated_trace == TraceParent.from_span_context(created.get_span_context())

    def test_from_db_value(self) -> None:
        with tracer.start_as_current_span("create") as span:
            pk = TracedModel.objects.create().pk

        instance = TracedModel.objects.get(pk=pk)

        assert isinstance(instance.created_trace, TraceParent)
        assert instance.created_trace.trace_id == trace.format_trace_id(span.get_span_context().trace_id)
        assert instance.created_trace.span_id == trace.format_span_id(span.get_span_context().span_id)

    def test_trace_id_lookup(self) -> None:
        with tracer.start_as_current_span("create") as span:
            instance = TracedModel.objects.create()
        with tracer.start_as_current_span("other"):
            TracedModel.objects.create()
        TracedModel.objects.create()
        trace_id = trace.format_trace_id(span.get_span_context().trace_id)

        assert list(TracedModel.objects.filter(created_trace__trace_id=trace_id)) == [instance]
        assert list(TracedModel.objects.filter(created_trace__trace_id=trace_id.upper())) == [instance]
