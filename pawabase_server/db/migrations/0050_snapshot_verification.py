"""A snapshot remembers when it was last read back and checked, and whether it was whole.

Until now a check was a button: its answer showed on screen and was gone on reload, and a snapshot nobody checked was trusted
until the day it was restored. Snapshots are now checked as they are taken, and the result is kept.
"""

from tortoise import fields, migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    dependencies = [("models", "0049_project_keys")]

    operations = [
        ops.AddField(
            model_name="BackupSnapshot", name="verified_at", field=fields.DatetimeField(null=True)
        ),
        ops.AddField(
            model_name="BackupSnapshot", name="verified_ok", field=fields.BooleanField(null=True)
        ),
        ops.AddField(
            model_name="BackupSnapshot", name="verify_error", field=fields.TextField(null=True)
        ),
    ]
