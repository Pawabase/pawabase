from tortoise import migrations
from tortoise.migrations import operations as ops


class Migration(migrations.Migration):
    """Branches, revisions, releases, API versions and deployments are gone: one live definition per environment."""

    dependencies = [("models", "0037_passkeys")]

    operations = [
        ops.DeleteModel(name="Deployment"),
        ops.DeleteModel(name="Release"),
        ops.DeleteModel(name="ApiVersion"),
        ops.DeleteModel(name="DefinitionRevision"),
        ops.DeleteModel(name="Branch"),
    ]
