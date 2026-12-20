"""The environment's ``.pwa`` files and the deploys made from them."""

from __future__ import annotations

from tortoise import fields

from control.platform.fields import AnyJSONField, Stamped


class CodeFile(Stamped):
    """One ``.pwa`` file of an environment. Its declarations mirror the environment's definitions and are rewritten when they change; the
    file keeps the author's layout and comments."""

    name = fields.CharField(max_length=128, unique=True)
    description = fields.TextField(default="")
    source = fields.TextField(default="")

    class Meta:
        table = "pb_code_files"
        ordering = ["name"]


class CodeDeploy(Stamped):
    """A deploy of the code: what it changed, and the files before it, for rolling back."""

    files = AnyJSONField(default=dict)
    previous = AnyJSONField(default=dict)
    #: The values the files' variables had, secrets left out.
    variables = AnyJSONField(null=True)
    changes = AnyJSONField(default=list)
    actor = fields.CharField(max_length=200, default="")
    note = fields.CharField(max_length=300, default="")

    class Meta:
        table = "pb_code_deploys"
