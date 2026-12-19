"""The buckets an environment defines."""

from __future__ import annotations

from tortoise import fields

from binx.platform.fields import AnyJSONField, Stamped


class Bucket(Stamped):
    """A storage bucket: who may do what with its objects, and what it takes.

    Attributes:
        public: Anyone may read (writes still follow ``write_policy``).
        read_policy, write_policy: Policy references; conditions see ``object.key`` and ``object.segments``.
        accepts: Content types accepted after sniffing (empty is anything).
        max_bytes: Largest object (0 is the environment's default).
    """

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=128)
    description = fields.TextField(default="")
    public = fields.BooleanField(default=False)
    read_policy = AnyJSONField(null=True)
    write_policy = AnyJSONField(null=True)
    accepts = AnyJSONField(default=list)
    max_bytes = fields.BigIntField(default=0)
    signed_uploads = fields.BooleanField(default=True)
    signed_downloads = fields.BooleanField(default=False)
    #: Who may list, replace and delete. Unset: listing follows ``read_policy``, replacing and deleting follow ``write_policy``.
    list_policy = AnyJSONField(null=True)
    update_policy = AnyJSONField(null=True)
    delete_policy = AnyJSONField(null=True)
    #: Delivery transformations (see ``delivery/transform.py``); ``{}`` is the defaults.
    transforms = AnyJSONField(default=dict)
    #: ``Cache-Control: max-age`` for served objects. 0 revalidates every time.
    cache_max_age = fields.IntField(default=0)

    class Meta:
        table = "pb_buckets"
        unique_together = (("env", "name"),)
        ordering = ["name"]
