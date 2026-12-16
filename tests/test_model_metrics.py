from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from django.apps import apps
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured
from django.db.models.deletion import Collector
from django.db.models.signals import post_delete, post_save
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, MetricsData

from django_opentelemetry.model_metrics import (
    AlreadyRegisteredError,
    MetricsSite,
    ModelMetrics,
    NotRegisteredError,
    register,
)
from django_opentelemetry.model_metrics import site as model_metrics_site

from .models import RegisteredModel, SimpleModel, TracedModel
from .utils import get_data_point

if TYPE_CHECKING:
    from collections.abc import Generator

    from pytest_django.fixtures import SettingsWrapper

pytestmark = pytest.mark.django_db


@pytest.fixture
def site() -> Generator[MetricsSite, Any, None]:
    site = MetricsSite()
    try:
        yield site
    finally:
        site.unregister([model for model in (SimpleModel, TracedModel) if site.is_registered(model)])


def test_model_creation(metric_reader: InMemoryMetricReader) -> None:
    SimpleModel.objects.create(name="Bob")
    metric_data: MetricsData | None = metric_reader.get_metrics_data()

    assert metric_data is not None
    assert isinstance(metric_data, MetricsData)
    assert len(metric_data.resource_metrics) > 0

    for resource_metric in metric_data.resource_metrics:
        for scope_metric in resource_metric.scope_metrics:
            for metric in scope_metric.metrics:
                if metric.name == "django.model.inserts":
                    assert metric.unit == "{operation}"
                    data_points = list(metric.data.data_points)
                    assert len(data_points) == 1
                    assert data_points[0].attributes["model"] == "simple_model"  # type: ignore[attr-defined]
                    return

                if metric.name.startswith("django.model."):
                    pytest.fail(f"Unexpected metric {metric.name}")

    pytest.fail("Metric not found")


def test_model_update(metric_reader: InMemoryMetricReader) -> None:
    instance = SimpleModel.objects.create(name="Bob")

    instance.name = "Mark"
    instance.save()
    metric_data: MetricsData | None = metric_reader.get_metrics_data()

    assert metric_data is not None
    assert len(metric_data.resource_metrics) > 0

    for resource_metric in metric_data.resource_metrics:
        for scope_metric in resource_metric.scope_metrics:
            for metric in scope_metric.metrics:
                if metric.name == "django.model.updates":
                    assert metric.unit == "{operation}"
                    data_points = list(metric.data.data_points)
                    assert len(data_points) == 1
                    assert data_points[0].attributes["model"] == "simple_model"  # type: ignore[attr-defined]
                    return

    pytest.fail("Metric not found")


def test_model_delete(metric_reader: InMemoryMetricReader) -> None:
    instance = SimpleModel.objects.create(name="Bob")

    instance.delete()
    metric_data: MetricsData | None = metric_reader.get_metrics_data()

    assert metric_data is not None
    assert len(metric_data.resource_metrics) > 0

    for resource_metric in metric_data.resource_metrics:
        for scope_metric in resource_metric.scope_metrics:
            for metric in scope_metric.metrics:
                if metric.name == "django.model.deletes":
                    assert metric.unit == "{operation}"
                    data_points = list(metric.data.data_points)
                    assert len(data_points) == 1
                    assert data_points[0].attributes["model"] == "simple_model"  # type: ignore[attr-defined]
                    return

    pytest.fail("Metric not found")


def test_registered_model_insert(metric_reader: InMemoryMetricReader) -> None:
    RegisteredModel.objects.create(name="registered insert")

    data_point = get_data_point(
        metric_reader,
        "django.model.inserts",
        {"model": "registered_model", "name": "registered insert"},
    )
    assert data_point.value == 1


def test_registered_model_update(metric_reader: InMemoryMetricReader) -> None:
    instance = RegisteredModel.objects.create(name="registered update")

    instance.save()

    data_point = get_data_point(
        metric_reader,
        "django.model.updates",
        {"model": "registered_model", "name": "registered update"},
    )
    assert data_point.value == 1


def test_registered_model_delete(metric_reader: InMemoryMetricReader) -> None:
    instance = RegisteredModel.objects.create(name="registered delete")

    instance.delete()

    data_point = get_data_point(
        metric_reader,
        "django.model.deletes",
        {"model": "registered_model", "name": "registered delete"},
    )
    assert data_point.value == 1


def test_registered_model_default_label(metric_reader: InMemoryMetricReader) -> None:
    before = _value_or_zero(metric_reader, "django.model.inserts", {"model": "auth.group"})

    Group.objects.create(name="default label")

    assert get_data_point(metric_reader, "django.model.inserts", {"model": "auth.group"}).value == before + 1


class TestModelMetrics:
    def test_count_only_deletes(self, site: MetricsSite, metric_reader: InMemoryMetricReader) -> None:
        site.register(TracedModel, label="traced_deletes", count_inserts=False, count_updates=False)

        instance = TracedModel.objects.create()
        instance.save()
        instance.delete()

        assert not post_save.has_listeners(TracedModel)
        assert get_data_point(metric_reader, "django.model.deletes", {"model": "traced_deletes"}).value == 1
        with pytest.raises(AssertionError):
            get_data_point(metric_reader, "django.model.inserts", {"model": "traced_deletes"})
        with pytest.raises(AssertionError):
            get_data_point(metric_reader, "django.model.updates", {"model": "traced_deletes"})

    def test_count_only_inserts(self, site: MetricsSite, metric_reader: InMemoryMetricReader) -> None:
        site.register(TracedModel, label="traced_inserts", count_updates=False, count_deletes=False)

        instance = TracedModel.objects.create()
        instance.save()

        assert not post_delete.has_listeners(TracedModel)
        assert get_data_point(metric_reader, "django.model.inserts", {"model": "traced_inserts"}).value == 1
        with pytest.raises(AssertionError):
            get_data_point(metric_reader, "django.model.updates", {"model": "traced_inserts"})


class TestMetricsSite:
    def test_register_with_options(self, site: MetricsSite) -> None:
        site.register(SimpleModel, label="custom")

        model_metrics = site.get(SimpleModel)
        assert model_metrics is not None
        assert model_metrics.get_attributes(SimpleModel(name="Bob")) == {"model": "custom"}

    def test_register_unknown_option(self, site: MetricsSite) -> None:
        with pytest.raises(TypeError, match="Unknown ModelMetrics options: count_delete"):
            site.register(TracedModel, count_delete=False)

        assert not site.is_registered(TracedModel)

    def test_register_twice(self, site: MetricsSite) -> None:
        site.register(SimpleModel)

        with pytest.raises(AlreadyRegisteredError):
            site.register(SimpleModel)

    def test_register_abstract_model(self, site: MetricsSite) -> None:
        with pytest.raises(ImproperlyConfigured):
            site.register(AbstractBaseUser)

    def test_register_with_metrics_off(self, site: MetricsSite, settings: SettingsWrapper) -> None:
        settings.OTEL_MODEL_METRICS = False

        site.register(TracedModel)

        assert site.is_registered(TracedModel)
        assert not post_save.has_listeners(TracedModel)

    def test_unregister(self, site: MetricsSite) -> None:
        site.register([SimpleModel, TracedModel])

        site.unregister(SimpleModel)

        assert not site.is_registered(SimpleModel)
        assert site.is_registered(TracedModel)
        with pytest.raises(NotRegisteredError):
            site.unregister(SimpleModel)

    def test_unregister_disconnects(self, site: MetricsSite) -> None:
        site.register(TracedModel)

        site.unregister(TracedModel)

        assert not post_save.has_listeners(TracedModel)
        assert not post_delete.has_listeners(TracedModel)


def test_register_decorator_with_site(site: MetricsSite) -> None:
    @register(SimpleModel, TracedModel, site=site)
    class Metrics(ModelMetrics[Any]):
        pass

    assert isinstance(site.get(SimpleModel), Metrics)
    assert isinstance(site.get(TracedModel), Metrics)
    assert not model_metrics_site.is_registered(TracedModel)


def test_register_decorator_without_models() -> None:
    with pytest.raises(ValueError, match="At least one model"):
        register()(ModelMetrics)


def test_register_decorator_with_other_class() -> None:
    with pytest.raises(TypeError, match="subclass ModelMetrics"):
        register(SimpleModel)(object)  # type: ignore[type-var]


def test_unregistered_model_can_fast_delete() -> None:
    assert Collector(using="default", origin=None).can_fast_delete(TracedModel.objects.all())
    assert not Collector(using="default", origin=None).can_fast_delete(SimpleModel.objects.all())


def test_autodiscover_custom_module(settings: SettingsWrapper, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, MetricsSite]] = []
    monkeypatch.setattr(
        "django_opentelemetry.apps.autodiscover_modules",
        lambda module_name, register_to: calls.append((module_name, register_to)),
    )
    settings.OTEL_MODEL_METRICS_MODULE = "custom_metrics"

    apps.get_app_config("django_opentelemetry").ready()

    assert calls == [("custom_metrics", model_metrics_site)]


def test_autodiscover_off(settings: SettingsWrapper, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        "django_opentelemetry.apps.autodiscover_modules",
        lambda module_name, **_kwargs: calls.append(module_name),
    )
    settings.OTEL_MODEL_METRICS_MODULE = None

    apps.get_app_config("django_opentelemetry").ready()

    assert calls == []


def _value_or_zero(metric_reader: InMemoryMetricReader, name: str, attributes: dict[str, str]) -> int:
    try:
        return int(get_data_point(metric_reader, name, attributes).value)
    except AssertionError:
        return 0
