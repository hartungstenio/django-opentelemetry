"""Model fields that store trace context."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Generic, TypeVar

from django.core import checks
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.lookups import StartsWith
from django.utils.translation import gettext_lazy as _
from opentelemetry import trace

from ._compat import override

if TYPE_CHECKING:
    from collections.abc import Sequence

    from django.db.backends.base.base import BaseDatabaseWrapper
    from django.db.models.expressions import Expression
    from django.db.models.sql.compiler import SQLCompiler

_VERSION = "00"
_TRACE_ID_LENGTH = 32
_SPAN_ID_LENGTH = 16
_TRACE_FLAGS_LENGTH = 2
_MAX_LENGTH = len(_VERSION) + _TRACE_ID_LENGTH + _SPAN_ID_LENGTH + _TRACE_FLAGS_LENGTH + 3


class TraceParent(str):
    """A span context in the W3C ``traceparent`` format: ``00-<trace id>-<span id>-<trace flags>``.

    It is a string, with the parts of the span context as properties. Any other string, such as
    the empty one a field holds when nothing was traced, is the invalid span context.
    """

    __slots__: tuple[str, ...] = ()

    @classmethod
    def from_span_context(cls, span_context: trace.SpanContext) -> TraceParent:
        """Return ``span_context`` in the ``traceparent`` format."""
        return cls(
            f"{_VERSION}-{trace.format_trace_id(span_context.trace_id)}"
            f"-{trace.format_span_id(span_context.span_id)}-{span_context.trace_flags:02x}",
        )

    @property
    def span_context(self) -> trace.SpanContext:
        """The span context, as the remote one it is for whoever reads it back."""
        version, _, rest = self.partition("-")
        trace_id, _, rest = rest.partition("-")
        span_id, _, trace_flags = rest.partition("-")

        if (
            version != _VERSION
            or len(trace_id) != _TRACE_ID_LENGTH
            or len(span_id) != _SPAN_ID_LENGTH
            or len(trace_flags) != _TRACE_FLAGS_LENGTH
        ):
            return trace.INVALID_SPAN_CONTEXT

        try:
            return trace.SpanContext(
                trace_id=int(trace_id, 16),
                span_id=int(span_id, 16),
                is_remote=True,
                trace_flags=trace.TraceFlags(int(trace_flags, 16)),
            )
        except ValueError:
            return trace.INVALID_SPAN_CONTEXT

    @property
    def trace_id(self) -> str:
        """The trace ID, as 32 hexadecimal characters, or the empty string when there is no trace."""
        span_context = self.span_context
        return trace.format_trace_id(span_context.trace_id) if span_context.is_valid else ""

    @property
    def span_id(self) -> str:
        """The span ID, as 16 hexadecimal characters, or the empty string when there is no span."""
        span_context = self.span_context
        return trace.format_span_id(span_context.span_id) if span_context.is_valid else ""

    @property
    def sampled(self) -> bool:
        """Whether the trace was sampled, and so can be expected to have been exported."""
        span_context = self.span_context
        return span_context.is_valid and span_context.trace_flags.sampled


_ST_contra = TypeVar("_ST_contra", contravariant=True)
_GT_co = TypeVar("_GT_co", covariant=True)

if TYPE_CHECKING:
    _Lookup = models.Lookup[str]

    # Typed as a plain field, and not as the ``CharField`` it is: the types below are read by the
    # django-stubs plugin, which makes them optional for a nullable field, and the ones
    # ``CharField`` declares cannot be narrowed.
    class _CharField(models.Field[_ST_contra, _GT_co]):
        _pyi_private_set_type: str
        _pyi_private_get_type: TraceParent
else:
    _Lookup = models.Lookup

    # Django fields are only generic for type checkers.
    class _CharField(models.CharField, Generic[_ST_contra, _GT_co]):
        pass


def validate_traceparent(value: str) -> None:
    """Raise a ``ValidationError`` when ``value`` is not a valid ``traceparent``."""
    if not TraceParent(value).span_context.is_valid:
        raise ValidationError(
            _("Enter a valid traceparent, such as 00-<trace id>-<span id>-<trace flags>."),
            code="invalid",
        )


class TraceParentField(_CharField[_ST_contra, _GT_co]):
    """Store a span context, in the W3C ``traceparent`` format.

    The value is a :class:`TraceParent`. Assign one, or a string in the format, to store a
    context of your choice, such as the one a request arrived with.

    The field can also store the context of the span that is current when the instance is
    saved, with options that work as ``auto_now`` and ``auto_now_add`` do for dates:

    - ``auto_current_add=True`` stores it when the instance is created.
    - ``auto_current=True`` stores it on every save.

    Either option makes the field blank and not editable. A save made outside of any span
    keeps the value the instance has, which on creation is the empty string, or ``None`` for
    a nullable field. ``QuerySet.update()`` does not change the field, and
    ``save(update_fields=...)`` only does when the field is listed.

    Filter by trace with the ``trace_id`` lookup::

        Order.objects.filter(traceparent__trace_id="0af7651916cd43dd8448eb211c80319c")

    The lookup matches by prefix. On PostgreSQL, an index serves it when it is created with
    ``db_index=True`` or, in ``Meta.indexes``, with ``opclasses=["varchar_pattern_ops"]``.
    """

    default_validators = [validate_traceparent]  # noqa: RUF012
    description = _("W3C traceparent")

    def __init__(
        self,
        *args: Any,  # noqa: ANN401
        auto_current: bool = False,
        auto_current_add: bool = False,
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        """Set up the field, which is blank and not editable when it stores the current span."""
        self.auto_current = auto_current
        self.auto_current_add = auto_current_add

        kwargs.setdefault("max_length", _MAX_LENGTH)
        if auto_current or auto_current_add:
            kwargs["editable"] = False
            kwargs["blank"] = True

        super().__init__(*args, **kwargs)

    @override
    def check(self, **kwargs: Any) -> list[checks.CheckMessage]:
        """Check that the options are not used together."""
        return [*super().check(**kwargs), *self._check_mutually_exclusive_options()]

    def _check_mutually_exclusive_options(self) -> list[checks.CheckMessage]:
        if self.auto_current and self.auto_current_add:
            return [
                checks.Error(
                    "The options auto_current and auto_current_add are mutually exclusive. "
                    "Only one of these options may be present.",
                    obj=self,
                    id="django_opentelemetry.E001",
                ),
            ]
        return []

    @override
    def deconstruct(self) -> tuple[str, str, Sequence[Any], dict[str, Any]]:
        """Keep the options that are set, and leave out what they force."""
        name, path, args, kwargs = super().deconstruct()

        if self.auto_current:
            kwargs["auto_current"] = True
        if self.auto_current_add:
            kwargs["auto_current_add"] = True
        if self.auto_current or self.auto_current_add:
            del kwargs["editable"]
            del kwargs["blank"]

        return name, path, args, kwargs

    def from_db_value(
        self,
        value: str | None,
        _expression: Expression,
        _connection: BaseDatabaseWrapper,
    ) -> TraceParent | None:
        """Give the stored string the properties of a :class:`TraceParent`."""
        return value if value is None else TraceParent(value)

    @override
    def to_python(self, value: Any) -> Any:
        """Give the string the properties of a :class:`TraceParent`."""
        value = super().to_python(value)
        return value if value is None else TraceParent(value)

    @override
    def get_prep_value(self, value: Any) -> Any:
        """Hand the database driver a plain string."""
        value = super().get_prep_value(value)
        return value if value is None else str(value)

    @override
    def pre_save(self, model_instance: models.Model, add: bool) -> Any:
        """Store the context of the current span, when the save is one the options ask for."""
        if self.auto_current or (self.auto_current_add and add):
            span_context = trace.get_current_span().get_span_context()
            if span_context.is_valid:
                value = TraceParent.from_span_context(span_context)
                setattr(model_instance, self.attname, value)
                return value

        return super().pre_save(model_instance, add)


@TraceParentField.register_lookup
class TraceID(_Lookup):
    """Match the instances whose stored context belongs to a trace, given its hexadecimal ID."""

    lookup_name = "trace_id"
    prepare_rhs = False

    @override
    def as_sql(self, compiler: SQLCompiler, connection: BaseDatabaseWrapper) -> tuple[str, Any]:
        """Match by the prefix every ``traceparent`` of the trace starts with."""
        prefix = f"{_VERSION}-{str(self.rhs).lower()}-"
        return StartsWith(self.lhs, prefix).as_sql(compiler, connection)
