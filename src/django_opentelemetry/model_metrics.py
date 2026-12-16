"""Register the models whose inserts, updates and deletes are counted, as models are registered in the admin."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Generic, TypeVar

from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.db.models.base import ModelBase
from django.db.models.signals import post_delete, post_save
from opentelemetry import metrics

from . import features

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from opentelemetry.util.types import AttributeValue

_ModelT = TypeVar("_ModelT", bound=models.Model)
_M = TypeVar("_M", bound="ModelMetrics[Any]")

meter: metrics.Meter = metrics.get_meter("django_opentelemetry")

model_inserts: metrics.Counter = meter.create_counter(
    "django.model.inserts",
    unit="{operation}",
    description="Number of insert operations by model.",
)
model_updates: metrics.Counter = meter.create_counter(
    "django.model.updates",
    unit="{operation}",
    description="Number of update operations by model.",
)
model_deletes: metrics.Counter = meter.create_counter(
    "django.model.deletes",
    unit="{operation}",
    description="Number of delete operations by model.",
)


class AlreadyRegisteredError(ImproperlyConfigured):
    """Raised when a model that is already registered is registered again."""


class NotRegisteredError(ImproperlyConfigured):
    """Raised when a model that is not registered is unregistered."""


class ModelMetrics(Generic[_ModelT]):
    """Configure the metrics of a registered model.

    Subclass it to change the metrics of a model, as ``ModelAdmin`` is subclassed to change its admin, and
    parametrize it with the model, such as ``ModelMetrics[Order]``, to type the instances it receives.

    It connects its receivers to ``post_save`` and ``post_delete`` for its model only, so the deletes of
    other models can still be fast deletes.
    """

    #: Value of the ``model`` attribute. Defaults to the lowercase label of the model, such as ``shop.order``.
    label: str | None = None
    #: Count the instances created, in ``django.model.inserts``.
    count_inserts: bool = True
    #: Count the instances updated, in ``django.model.updates``.
    count_updates: bool = True
    #: Count the instances deleted, in ``django.model.deletes``. When off, ``post_delete`` is not connected.
    count_deletes: bool = True

    def __init__(self, model: type[_ModelT], site: MetricsSite) -> None:
        """Configure the metrics of ``model``, registered in ``site``."""
        self.model = model
        self.site = site

    def get_label(self) -> str:
        """Return the value of the ``model`` attribute."""
        return self.label or self.model._meta.label_lower

    def get_attributes(self, instance: _ModelT) -> Mapping[str, AttributeValue]:  # noqa: ARG002
        """Return the attributes of the data point recorded for ``instance``.

        Override it to add attributes; keep their values few, as each combination is a separate time series.
        """
        return {"model": self.get_label()}

    def connect(self) -> None:
        """Connect the receivers of the counted operations to the signals of the model."""
        if self.count_inserts or self.count_updates:
            post_save.connect(self.on_post_save, sender=self.model, weak=False)
        if self.count_deletes:
            post_delete.connect(self.on_post_delete, sender=self.model, weak=False)

    def disconnect(self) -> None:
        """Disconnect the receivers from the signals of the model."""
        post_save.disconnect(self.on_post_save, sender=self.model)
        post_delete.disconnect(self.on_post_delete, sender=self.model)

    def on_post_save(self, *, instance: _ModelT, created: bool, **_kwargs: Any) -> None:  # noqa: ANN401
        """Count the insert or the update of ``instance``."""
        if created and self.count_inserts:
            model_inserts.add(1, self.get_attributes(instance))
        elif not created and self.count_updates:
            model_updates.add(1, self.get_attributes(instance))

    def on_post_delete(self, *, instance: _ModelT, **_kwargs: Any) -> None:  # noqa: ANN401
        """Count the delete of ``instance``."""
        model_deletes.add(1, self.get_attributes(instance))


class MetricsSite:
    """Registry of the models whose inserts, updates and deletes are counted."""

    def __init__(self) -> None:
        """Create an empty registry."""
        self._registry: dict[type[models.Model], ModelMetrics[Any]] = {}

    def register(
        self,
        model_or_iterable: type[models.Model] | Iterable[type[models.Model]],
        metrics_class: type[ModelMetrics[Any]] | None = None,
        **options: Any,  # noqa: ANN401
    ) -> None:
        """Count the inserts, updates and deletes of the given models.

        ``options`` override the attributes of ``metrics_class``, such as ``label`` or ``count_deletes``.
        Nothing is counted when ``OTEL_MODEL_METRICS`` is ``False``.
        """
        metrics_class = metrics_class or ModelMetrics
        if unknown := [name for name in options if not hasattr(metrics_class, name)]:
            msg = f"Unknown {metrics_class.__name__} options: {', '.join(unknown)}."
            raise TypeError(msg)
        if options:
            metrics_class = type(f"{metrics_class.__name__}WithOptions", (metrics_class,), options)

        for model in _as_models(model_or_iterable):
            if model._meta.abstract:
                msg = f"The model {model.__name__} is abstract, so it cannot be registered for metrics."
                raise ImproperlyConfigured(msg)
            if model in self._registry:
                msg = f"The model {model.__name__} is already registered for metrics."
                raise AlreadyRegisteredError(msg)
            model_metrics = self._registry[model] = metrics_class(model, self)
            if features.should_collect_model_metrics():
                model_metrics.connect()

    def unregister(self, model_or_iterable: type[models.Model] | Iterable[type[models.Model]]) -> None:
        """Stop counting the inserts, updates and deletes of the given models."""
        for model in _as_models(model_or_iterable):
            if model not in self._registry:
                msg = f"The model {model.__name__} is not registered for metrics."
                raise NotRegisteredError(msg)
            self._registry.pop(model).disconnect()

    def is_registered(self, model: type[models.Model]) -> bool:
        """Return if ``model`` is registered."""
        return model in self._registry

    def get(self, model: type[models.Model]) -> ModelMetrics[Any] | None:
        """Return the configuration of ``model``, or ``None`` if it is not registered."""
        return self._registry.get(model)


def _as_models(model_or_iterable: type[models.Model] | Iterable[type[models.Model]]) -> Iterable[type[models.Model]]:
    if isinstance(model_or_iterable, ModelBase):
        return [model_or_iterable]
    return model_or_iterable


site = MetricsSite()
_default_site = site


def register(*models_: type[models.Model], site: MetricsSite | None = None) -> Callable[[type[_M]], type[_M]]:
    """Register the given models with the decorated ``ModelMetrics`` subclass.

    .. code-block:: python

        @register(Order)
        class OrderMetrics(ModelMetrics[Order]):
            label = "order"
    """

    def wrapper(metrics_class: type[_M]) -> type[_M]:
        if not models_:
            msg = "At least one model must be passed to register."
            raise ValueError(msg)
        if not issubclass(metrics_class, ModelMetrics):
            msg = "Wrapped class must subclass ModelMetrics."
            raise TypeError(msg)
        (site or _default_site).register(models_, metrics_class)
        return metrics_class

    return wrapper
