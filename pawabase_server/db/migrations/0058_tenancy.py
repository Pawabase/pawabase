from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

"""The registry of where each project keeps its platform data (db.tenancy): projects with their own platform database, and which
project each environment name and API key belongs to."""


class Migration(migrations.Migration):
    dependencies = [('models', '0057_builder_sessions')]

    initial = False

    operations = [
        ops.CreateModel(
            name='EnvironmentIndex',
            fields=[
                ('created_at', CreatedAtField()),
                ('updated_at', UpdatedAtField()),
                ('deleted_at', SoftDeleteField(null=True)),
                ('name', fields.CharField(primary_key=True, unique=True, db_index=True, max_length=128)),
                ('project_id', fields.CharField(db_index=True, max_length=64)),
            ],
            options={'table': 'pb_environment_index', 'app': 'models', 'pk_attr': 'name', 'table_description': "Which project an environment belongs to, by its full name: kept in the installation's database so a request naming an"},
            bases=['Model'],
        ),
        ops.CreateModel(
            name='KeyIndex',
            fields=[
                ('created_at', CreatedAtField()),
                ('updated_at', UpdatedAtField()),
                ('deleted_at', SoftDeleteField(null=True)),
                ('key_hash', fields.CharField(primary_key=True, unique=True, db_index=True, max_length=128)),
                ('project_id', fields.CharField(db_index=True, max_length=64)),
            ],
            options={'table': 'pb_key_index', 'app': 'models', 'pk_attr': 'key_hash', 'table_description': "Which project an API key belongs to, by the key's hash: how a request with only a key finds its project's database."},
            bases=['Model'],
        ),
        ops.CreateModel(
            name='ProjectPlatform',
            fields=[
                ('created_at', CreatedAtField()),
                ('updated_at', UpdatedAtField()),
                ('deleted_at', SoftDeleteField(null=True)),
                ('project_id', fields.CharField(primary_key=True, unique=True, db_index=True, max_length=64)),
                ('schema', fields.CharField(default='pawabase', max_length=63)),
                ('status', fields.CharField(default='copying', max_length=16)),
                ('moved_at', fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={'table': 'pb_project_platforms', 'app': 'models', 'pk_attr': 'project_id', 'table_description': "Where a project's platform data lives when it is not the installation's own database: a ``pawabase`` schema inside the"},
            bases=['Model'],
        ),
    ]
