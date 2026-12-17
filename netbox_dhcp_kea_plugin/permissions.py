"""Permission checks against an object, for the code that makes its own.

A NetBox permission can be limited to some objects by its constraints. The
generic views and viewsets honour that. The plugin's own endpoints have to ask
the same way: ``has_perm()`` without an object is true for a user who holds the
permission for any object at all.
"""


def secret_permission(model):
    """The permission that reading the secret a `model` object stores takes."""
    return f"{model._meta.app_label}.view_secret_{model._meta.model_name}"


def secret_viewable(user, model):
    """The `model` objects whose stored secret `user` may read."""
    return model.objects.restrict(user, "view_secret")


def secret_viewable_pks(request, model):
    """The primary keys of the `model` objects whose stored secret the request's user may read.

    Looked up once per request, so a list does not ask again for each row.
    """
    cache = getattr(request, "_kea_secret_viewable_pks", None)
    if cache is None:
        cache = {}
        request._kea_secret_viewable_pks = cache
    if model not in cache:
        cache[model] = set(secret_viewable(request.user, model).values_list("pk", flat=True))
    return cache[model]


def outside_permission(user, action, objects):
    """Those of `objects` that `user`'s `action` permission does not cover.

    Asked of the database, as NetBox does after a create or an update: the
    constraints are a filter, and only a saved object can be matched to it.
    """
    return [obj for obj in objects if not type(obj).objects.restrict(user, action).filter(pk=obj.pk).exists()]
