from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('epg', '0024_remove_epgsource_api_key_epgsource_password_and_more'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='programdata',
            index=models.Index(fields=['epg', 'id'], name='epg_prog_epg_id_idx'),
        ),
    ]
