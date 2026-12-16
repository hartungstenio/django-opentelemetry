from __future__ import annotations

from django.db import models

from django_opentelemetry.fields import TraceParentField


class SimpleModel(models.Model):
    name = models.CharField(max_length=100)

    def __str__(self) -> str:
        return str(self.pk)


class TracedModel(models.Model):
    created_trace = TraceParentField(auto_current_add=True)
    updated_trace = TraceParentField(auto_current=True)
    nullable_trace = TraceParentField(auto_current_add=True, null=True)
    manual_trace = TraceParentField(blank=True)

    def __str__(self) -> str:
        return str(self.pk)


class RegisteredModel(models.Model):
    name = models.CharField(max_length=100)

    def __str__(self) -> str:
        return str(self.pk)
