"""Which allowance a builder conversation's latest message was counted against, so a run that fails can give it back."""

from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0060_database_backup_logs")]

    initial = False

    operations = [
        ops.AddField(
            model_name="BuilderSession",
            name="charged",
            field=fields.CharField(max_length=8, null=True),
        ),
    ]
