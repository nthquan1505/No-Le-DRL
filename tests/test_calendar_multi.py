import unittest
from unittest.mock import MagicMock, patch

from src.schedule.calendar import add_calendar_events, read_all_calendars
from src.schedule.engine import ScheduleContext


class CalendarTests(unittest.TestCase):
    def test_reads_secondary_calendar_and_skips_freebusy_only(self):
        service = MagicMock()
        service.calendarList.return_value.list.return_value.execute.side_effect = [
            {"items": [{"id": "main", "accessRole": "owner"}], "nextPageToken": "next"},
            {"items": [{"id": "class", "accessRole": "reader"},
                       {"id": "other", "accessRole": "freeBusyReader"}]},
        ]
        with patch("src.schedule.calendar.read_calendar") as read:
            read_all_calendars(service, ScheduleContext())
            self.assertEqual([c.kwargs["calendar_id"] for c in read.call_args_list], ["main", "class"])

    def test_declined_invitation_and_work_location_do_not_block(self):
        base = {"start": {"date": "2026-11-30"}, "end": {"date": "2026-12-01"}}
        events = [dict(base, id="a", attendees=[{"self": True, "responseStatus": "declined"}]),
                  dict(base, id="b", eventType="workingLocation"),
                  dict(base, id="c", transparency="transparent"), dict(base, id="d")]
        ctx = add_calendar_events(ScheduleContext(), events)
        self.assertEqual(len(ctx.busy_intervals), 1)
        self.assertEqual(len(ctx.flexible_intervals), 1)
