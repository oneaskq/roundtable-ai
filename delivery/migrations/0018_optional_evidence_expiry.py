from datetime import timedelta

from django.db import migrations, models


def restore_legacy_deadlines(apps, schema_editor):
    evidence = apps.get_model('delivery', 'CapabilityEvidence').objects.using(schema_editor.connection.alias)
    evidence.filter(expires_at__isnull=True).update(expires_at=models.F('verified_at') + timedelta(days=30))


class Migration(migrations.Migration):
    dependencies = [('delivery', '0017_userteamconfig_userproviderconnection')]

    operations = [
        migrations.AlterField(
            model_name='capabilityevidence',
            name='expires_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(migrations.RunPython.noop, restore_legacy_deadlines),
    ]
