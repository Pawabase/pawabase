from tortoise import migrations
from tortoise.migrations import operations as ops
import functools
from json import dumps, loads
from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField
from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise.fields.base import OnDelete
from tortoise import fields

class Migration(migrations.Migration):
    dependencies = [('models', '0036_bandwidth')]

    initial = False

    operations = [
        ops.CreateModel(
            name='Passkey',
            fields=[
                ('created_at', CreatedAtField()),
                ('updated_at', UpdatedAtField()),
                ('deleted_at', SoftDeleteField(null=True)),
                ('id', fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ('user', fields.ForeignKeyField('models.AuthUser', source_field='user_id', db_constraint=True, to_field='id', related_name='passkeys', on_delete=OnDelete.CASCADE)),
                ('env', fields.CharField(max_length=63)),
                ('credential_id', fields.CharField(max_length=1024)),
                ('public_key', fields.TextField(unique=False)),
                ('sign_count', fields.BigIntField(default=0)),
                ('transports', AnyJSONField(default=list, encoder=functools.partial(dumps, separators=(',', ':')), decoder=loads)),
                ('device_type', fields.CharField(default='single_device', description="``single_device`` or ``multi_device`` (synced between a person's devices), and whether the credential is backed up.", max_length=16)),
                ('backed_up', fields.BooleanField(default=False)),
                ('name', fields.CharField(default='Passkey', max_length=100)),
                ('last_used_at', fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={'table': 'akz_passkeys', 'app': 'models', 'unique_together': (('env', 'credential_id'),), 'pk_attr': 'id', 'table_description': "A passkey: a public key the person's device holds the private half of (WebAuthn)."},
            bases=['Model'],
        ),
    ]
