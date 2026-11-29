"""The variables each deploy of the code used (secret ones are never kept)."""

from tortoise import migrations
from tortoise.migrations import operations as ops

from pawabase_server.db.fields import AnyJSONField


class Migration(migrations.Migration):
    dependencies = [("models", "0055_code_files")]

    operations = [
        ops.AddField(model_name="CodeDeploy", name="variables", field=AnyJSONField(null=True)),
    ]
