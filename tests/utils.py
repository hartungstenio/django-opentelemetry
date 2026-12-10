from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from opentelemetry.sdk.metrics.export import InMemoryMetricReader


def get_data_point(metric_reader: InMemoryMetricReader, name: str, attributes: Mapping[str, Any]) -> Any:  # noqa: ANN401
    """Return the data point of the metric ``name`` recorded with exactly ``attributes``."""
    metrics_data = metric_reader.get_metrics_data()
    assert metrics_data is not None

    for resource_metric in metrics_data.resource_metrics:
        for scope_metric in resource_metric.scope_metrics:
            for metric in scope_metric.metrics:
                if metric.name != name:
                    continue
                for data_point in metric.data.data_points:
                    if data_point.attributes == attributes:
                        return data_point

    msg = f"No data point of {name} with {attributes}"
    raise AssertionError(msg)
