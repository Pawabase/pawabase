"""The country each request came from, for the request history and Studio's map of where traffic comes from."""

from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0046_org_access")]

    operations = [
        ops.AddField(
            model_name="RequestLog", name="country", field=fields.CharField(max_length=2, null=True)
        ),
    ]
