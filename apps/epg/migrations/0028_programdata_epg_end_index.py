
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('epg', '0027_programdata_epg_start_end_index'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='programdata',
            index=models.Index(
                fields=['epg', 'end_time'],
                name='epg_prog_epg_end_idx',
            ),
        ),
    ]
