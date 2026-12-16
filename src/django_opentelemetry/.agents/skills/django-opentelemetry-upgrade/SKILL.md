---
name: django-opentelemetry-upgrade
description: Official django-opentelemetry upgrade guidance. Use when upgrading django-opentelemetry in a Django project, to find and rewrite code and settings that a new release changed, removed or deprecated.
---

# django-opentelemetry upgrade

Apply the sections of every release between the installed version and the
target version, oldest first. Each section says how to find the affected code
in the project and how to rewrite it. For how to use the library afterwards,
follow the `django-opentelemetry` skill.

## Unreleased

### `metric_label`, `OTEL_MODEL_META` and `OTEL_EXTRA_MODELS` were removed

Models are counted only when registered, as models are registered in the
admin. A model `Meta` that still sets `metric_label` makes Django raise
`TypeError: 'class Meta' got invalid attribute(s): metric_label` when the
models load, so every one must go.

Find it: search the project for `metric_label`, `OTEL_MODEL_META` and
`OTEL_EXTRA_MODELS`, in models, settings and tests.

Rewrite: for every model with a `metric_label`, delete it from the `Meta` and
register the model, with the same label so the `model` attribute of the
metrics does not change, in a `otel_metrics.py` module next to the `models.py` of
its application. Register the models of `OTEL_EXTRA_MODELS` in the
`otel_metrics.py` of one of the project's applications, then delete the setting and
`OTEL_MODEL_META`.

Before:

```python
# shop/models.py
class Order(models.Model):
    class Meta:
        metric_label = "order"


# settings.py
OTEL_MODEL_META = True
OTEL_EXTRA_MODELS = {"auth.User": "user"}
```

After:

```python
# shop/models.py
class Order(models.Model):
    pass


# shop/otel_metrics.py
from django.contrib.auth.models import User
from django_opentelemetry import model_metrics

from .models import Order

model_metrics.site.register(Order, label="order")
model_metrics.site.register(User, label="user")
```

`metric_label` is not recorded in migrations, so no migration is needed.
Tests that changed `OTEL_EXTRA_MODELS` with `override_settings` or the
pytest-django `settings` fixture register and unregister the model instead:

```python
def test_user_metrics():
    model_metrics.site.register(User, label="user")
    try:
        ...
    finally:
        model_metrics.site.unregister(User)
```

### `django_opentelemetry.model_signals` was removed

The model metrics no longer connect global `post_save` and `post_delete`
receivers: each registered model gets its own, and the other models are not
connected at all, so they keep Django's fast delete.

Find it: search the project for `model_signals`, `on_model_insert_or_update`
and `on_model_delete`. Projects usually disconnected the receivers to get fast
deletes back.

Rewrite: delete the `disconnect` calls of models that are not counted, as
nothing is connected to them any more. For a counted model whose deletes must
stay fast, register it without deletes instead.

Before:

```python
from django.db.models.signals import post_delete
from django_opentelemetry import model_signals

post_delete.disconnect(model_signals.on_model_delete)
```

After, in the `otel_metrics.py` module of the app of `Order`:

```python
from django_opentelemetry import model_metrics

from .models import Order

model_metrics.site.register(Order, label="order", count_deletes=False)
```
