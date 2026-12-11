from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('workspace', '0011_learn_existing_preferences')]
    operations = [
        migrations.AddField(model_name='message', name='reply_style',
                            field=models.JSONField(null=True, editable=False)),
    ]
