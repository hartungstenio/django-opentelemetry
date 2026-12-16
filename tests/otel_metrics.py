from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import Group

from django_opentelemetry import model_metrics

from .models import RegisteredModel, SimpleModel

if TYPE_CHECKING:
    from collections.abc import Mapping

    from opentelemetry.util.types import AttributeValue


@model_metrics.register(RegisteredModel)
class RegisteredModelMetrics(model_metrics.ModelMetrics[RegisteredModel]):
    label = "registered_model"

    def get_attributes(self, instance: RegisteredModel) -> Mapping[str, AttributeValue]:
        return {**super().get_attributes(instance), "name": instance.name}


model_metrics.site.register(Group)
model_metrics.site.register(SimpleModel, label="simple_model")
