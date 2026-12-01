"""Add denormalized catch-up fields to Stream and Channel."""

from django.db import migrations, models


def backfill_stream_catchup(apps, schema_editor):
    """Derive is_catchup/catchup_days from Stream.custom_properties JSON."""
    if schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("""
                UPDATE dispatcharr_channels_stream
                SET is_catchup = TRUE,
                    catchup_days = COALESCE(
                        CASE WHEN (custom_properties->>'tv_archive_duration') ~ '^\\d+$'
                             THEN (custom_properties->>'tv_archive_duration')::int
                             ELSE NULL
                        END, 7
                    )
                WHERE custom_properties IS NOT NULL
                  AND custom_properties != 'null'::jsonb
                  AND (
                      custom_properties->>'tv_archive' = '1'
                      -- JSON booleans extract as lowercase 'true' via ->>; the
                      -- 'True' spelling covers Python-str values stored by
                      -- older import code.
                      OR custom_properties->>'tv_archive' = 'true'
                      OR custom_properties->>'tv_archive' = 'True'
                  )
            """)
        return

    Stream = apps.get_model("dispatcharr_channels", "Stream")
    to_update = []
    for stream in (
        Stream.objects.exclude(custom_properties=None)
        .only("id", "custom_properties")
        .iterator(chunk_size=2000)
    ):
        props = stream.custom_properties
        if not isinstance(props, dict):
            continue
        if str(props.get("tv_archive", "")).lower() not in ("1", "true"):
            continue
        raw_days = str(props.get("tv_archive_duration", ""))
        stream.is_catchup = True
        stream.catchup_days = int(raw_days) if raw_days.isdigit() else 7
        to_update.append(stream)
        if len(to_update) >= 1000:
            Stream.objects.bulk_update(to_update, ["is_catchup", "catchup_days"])
            to_update.clear()
    if to_update:
        Stream.objects.bulk_update(to_update, ["is_catchup", "catchup_days"])


def backfill_channel_catchup(apps, schema_editor):
    """Roll up catch-up fields from streams to channels."""
    if schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute("""
                UPDATE dispatcharr_channels_channel c SET
                    is_catchup = EXISTS (
                        SELECT 1 FROM dispatcharr_channels_channelstream cs
                        JOIN dispatcharr_channels_stream s ON s.id = cs.stream_id
                        WHERE cs.channel_id = c.id AND s.is_catchup = TRUE
                    ),
                    catchup_days = COALESCE((
                        SELECT MAX(s.catchup_days) FROM dispatcharr_channels_channelstream cs
                        JOIN dispatcharr_channels_stream s ON s.id = cs.stream_id
                        WHERE cs.channel_id = c.id AND s.is_catchup = TRUE
                    ), 0)
            """)
        return

    Channel = apps.get_model("dispatcharr_channels", "Channel")
    ChannelStream = apps.get_model("dispatcharr_channels", "ChannelStream")
    rollups = (
        ChannelStream.objects.filter(stream__is_catchup=True)
        .values("channel_id")
        .annotate(max_days=models.Max("stream__catchup_days"))
    )
    for row in rollups:
        Channel.objects.filter(id=row["channel_id"]).update(
            is_catchup=True,
            catchup_days=row["max_days"] or 0,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("dispatcharr_channels", "0037_auto_sync_overhaul"),
    ]

    operations = [
        # Stream fields
        migrations.AddField(
            model_name="stream",
            name="is_catchup",
            field=models.BooleanField(
                default=False,
                db_index=True,
                help_text="Whether this stream supports catch-up/timeshift (tv_archive=1)",
            ),
        ),
        migrations.AddField(
            model_name="stream",
            name="catchup_days",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Number of days of catch-up archive available (tv_archive_duration)",
            ),
        ),
        # Channel fields
        migrations.AddField(
            model_name="channel",
            name="is_catchup",
            field=models.BooleanField(
                default=False,
                db_index=True,
                help_text="Whether any stream on this channel supports catch-up (tv_archive=1)",
            ),
        ),
        migrations.AddField(
            model_name="channel",
            name="catchup_days",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Max catch-up archive days across all streams on this channel",
            ),
        ),
        # Backfill existing data
        migrations.RunPython(
            backfill_stream_catchup,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.RunPython(
            backfill_channel_catchup,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
