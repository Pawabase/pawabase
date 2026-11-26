"""Publishable keys keep their value, so Studio and integrations can show one again instead of making a new key each time.

A publishable key is made to sit in browser code and only reaches what the access rules allow, so it is stored as it is. Secret keys
stay hash-only. Keys made before this have no stored value (``NULL``): rotate one to get a key whose value can be read.
"""

from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0053_schedule_runs")]

    initial = False

    operations = [
        ops.AddField(model_name="ApiKey", name="publishable_value", field=fields.CharField(max_length=128, null=True)),
    ]
