"""Dashboards people build and publish."""

from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class Dashboard(Stamped):
    """A page (or several) of widgets, published as its own web page.

    Attributes:
    name: URL slug, unique per environment — the dashboard is published at ``/dashboards/v1/<env>/<name>``.
    definition: ``{"pages": [{"id", "name", "path", "widgets": [...]}]}`` — see ``nesto.observe.dashboards.engine``.
    public: Anyone may load the published page. Off keeps it configured but not servable (not yet signed-in
        gating — a later, separate feature).
    publishable_key_ciphertext: The environment's own publishable key, sealed with ``nesto.keys``, embedded
        in the rendered page so its client-side code can call the REST API as any browser app would. Pasted
        once when publishing, like a webhook's signing secret; never returned once set.
    """

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=64)
    title = fields.CharField(max_length=160, default="")
    description = fields.TextField(default="")
    definition = AnyJSONField(default=dict)
    enabled = fields.BooleanField(default=True)
    public = fields.BooleanField(default=False)
    publishable_key_ciphertext = fields.TextField(null=True)

    class Meta:
        table = "pb_dashboards"
        unique_together = (("env", "name"),)
        ordering = ["name"]

    def describe(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "definition": self.definition,
            "enabled": self.enabled,
            "public": self.public,
            "published": bool(self.publishable_key_ciphertext),
        }
