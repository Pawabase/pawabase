"""Tags on flows, so they can be labelled and searched by label."""

import functools
from json import dumps, loads

from tortoise import migrations
from tortoise.migrations import operations as ops

from pawabase_server.db.fields import AnyJSONField

JSON = dict(encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads)


class Migration(migrations.Migration):
    dependencies = [("models", "0044_agents")]

    operations = [
        ops.AddField(model_name="Flow", name="tags", field=AnyJSONField(null=True, **JSON)),
        ops.RunSQL("UPDATE pb_flows SET tags = '[]' WHERE tags IS NULL"),
        ops.AlterField(model_name="Flow", name="tags", field=AnyJSONField(default=list, **JSON)),
    ]
