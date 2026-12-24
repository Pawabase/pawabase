"""A model in a schema that is shared, to check where its table and index are made."""

from sillo.record import Model
from tortoise import fields


class Note(Model):
    id = fields.IntField(primary_key=True)
    owner = fields.CharField(max_length=20, db_index=True)
    slug = fields.CharField(max_length=20)

    class Meta:
        table = "pb_notes"
        schema = "meta"
        indexes = [("owner", "slug")]
