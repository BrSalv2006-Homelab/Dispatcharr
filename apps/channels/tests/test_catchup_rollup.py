"""Catch-up rollup semantics and write avoidance."""

from unittest.mock import patch

from django.test import TestCase

from apps.channels.models import Channel, ChannelStream, Stream
from apps.channels.utils import (
    rollup_catchup_for_account,
    rollup_catchup_for_channels,
)
from apps.m3u.models import M3UAccount


class CatchupRollupBehaviorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.account = M3UAccount.objects.create(
            name="rollup-behavior",
            server_url="http://example.test",
            account_type="XC",
            is_active=True,
        )

    def _channel(self, name, *, days=5, catchup=True):
        channel = Channel.objects.create(name=name)
        stream = Stream.objects.create(
            name=f"{name}-stream",
            url=f"http://example.test/{name}",
            m3u_account=self.account,
            is_catchup=catchup,
            catchup_days=days,
        )
        ChannelStream.objects.create(channel=channel, stream=stream, order=0)
        return channel, stream

    def test_id_list_rollup_takes_the_largest_days_per_channel(self):
        first, _ = self._channel("days-a", days=4)
        second, _ = self._channel("days-b", days=11)
        extra = Stream.objects.create(
            name="days-a-extra",
            url="http://example.test/days-a-extra",
            m3u_account=self.account,
            is_catchup=True,
            catchup_days=9,
        )
        ChannelStream.objects.create(channel=first, stream=extra, order=1)
        Channel.objects.filter(pk__in=[first.pk, second.pk]).update(
            is_catchup=False, catchup_days=0
        )

        rollup_catchup_for_channels([first.id, second.id])

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.is_catchup, first.catchup_days), (True, 9))
        self.assertEqual((second.is_catchup, second.catchup_days), (True, 11))

    def test_channel_with_no_streams_is_reset(self):
        channel = Channel.objects.create(name="no-streams")
        Channel.objects.filter(pk=channel.pk).update(is_catchup=True, catchup_days=9)

        rollup_catchup_for_channels([channel.id])

        channel.refresh_from_db()
        self.assertEqual((channel.is_catchup, channel.catchup_days), (False, 0))

    def test_zero_day_catchup_stream_still_marks_the_channel(self):
        channel, _ = self._channel("zero-days", days=0)
        Channel.objects.filter(pk=channel.pk).update(is_catchup=False)

        rollup_catchup_for_channels([channel.id])

        channel.refresh_from_db()
        self.assertEqual((channel.is_catchup, channel.catchup_days), (True, 0))

    def test_unchanged_channels_are_not_rewritten(self):
        channel, stream = self._channel("steady", days=6)

        with patch.object(Channel.objects, "bulk_update") as mock_bulk:
            rollup_catchup_for_channels([channel.id])
            rollup_catchup_for_account(self.account.id)
            mock_bulk.assert_not_called()

        Stream.objects.filter(pk=stream.pk).update(is_catchup=False)
        rollup_catchup_for_channels([channel.id])

        channel.refresh_from_db()
        self.assertEqual((channel.is_catchup, channel.catchup_days), (False, 0))

    def test_account_rollup_corrects_stale_flags_and_skips_unlinked_channels(self):
        linked, stream = self._channel("linked", days=3)
        unlinked = Channel.objects.create(name="unlinked")
        Stream.objects.filter(pk=stream.pk).update(is_catchup=False)
        Channel.objects.filter(pk=linked.pk).update(is_catchup=True, catchup_days=3)
        Channel.objects.filter(pk=unlinked.pk).update(is_catchup=True, catchup_days=8)

        rollup_catchup_for_account(self.account.id)

        linked.refresh_from_db()
        unlinked.refresh_from_db()
        self.assertEqual((linked.is_catchup, linked.catchup_days), (False, 0))
        self.assertEqual((unlinked.is_catchup, unlinked.catchup_days), (True, 8))
