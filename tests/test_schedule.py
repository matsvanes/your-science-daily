import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from neuronews import schedule as sched
from neuronews.episode_settings import EpisodeSettings, save_episode_settings
from neuronews.schedule import Schedule, is_episode_day, load_schedule, next_episode_day, schedule_from_form

MON, TUE, WED, THU, FRI, SAT, SUN = (date(2026, 10, 26) + timedelta(days=offset) for offset in range(7))
NEXT_MON = date(2026, 11, 2)


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def aired(self, *days):
        for day in days:
            (self.out / day.isoformat()).mkdir(parents=True, exist_ok=True)
            (self.out / day.isoformat() / "digest.json").write_text("{}")

    def test_every_day_by_default(self):
        self.assertTrue(is_episode_day(Schedule(), SAT, FRI))

    def test_every_other_day_counts_from_the_last_episode(self):
        every_2 = Schedule(every_days=2)
        self.assertFalse(is_episode_day(every_2, TUE, MON))
        self.assertTrue(is_episode_day(every_2, WED, MON))
        # A missed Wednesday is made up on Thursday.
        self.assertTrue(is_episode_day(every_2, THU, MON))
        self.assertTrue(is_episode_day(every_2, MON, None))

    def test_weekdays_only(self):
        weekdays = Schedule(every_days=2, weekends=False)
        self.assertFalse(is_episode_day(weekdays, SAT, THU))
        self.assertFalse(is_episode_day(weekdays, SUN, THU))
        self.assertTrue(is_episode_day(weekdays, NEXT_MON, FRI))

    def test_next_episode_day(self):
        self.aired(MON)
        self.assertEqual(next_episode_day(Schedule(every_days=3), MON, self.out), THU)
        self.assertEqual(next_episode_day(Schedule(every_days=3), TUE, self.out), THU)
        self.aired(FRI)
        self.assertEqual(next_episode_day(Schedule(weekends=False), FRI, self.out), NEXT_MON)
        # Due today and not out yet: today.
        self.assertEqual(next_episode_day(Schedule(), SAT, self.out), SAT)

    def test_form_and_saving_keep_the_rest(self):
        data = self.root / "data"
        save_episode_settings(data, EpisodeSettings(4, 6, 30), {"host": "af_heart"}, Schedule(every_days=3, weekends=False))
        self.assertEqual(load_schedule(data), Schedule(every_days=3, weekends=False))
        # Saving only the format keeps the schedule.
        save_episode_settings(data, EpisodeSettings(3, 0, 20))
        self.assertEqual(load_schedule(data), Schedule(every_days=3, weekends=False))
        current = load_schedule(data)
        self.assertEqual(schedule_from_form({"weekends": "true"}, current), Schedule(every_days=3, weekends=True))
        self.assertEqual(schedule_from_form({"every_days": "99"}, current).every_days, 14)
        self.assertIsNone(schedule_from_form({"every_days": "often"}, current))
        self.assertIsNone(schedule_from_form({"weekends": "maybe"}, current))

    def test_command_writes_the_github_output(self):
        data = self.root / "data"
        save_episode_settings(data, EpisodeSettings(4, 6, 30), schedule=Schedule(weekends=False))
        output = self.root / "github_output"
        env = {"NEURONEWS_ROOT": str(self.root), "GITHUB_OUTPUT": str(output)}
        with mock.patch.dict("os.environ", env), mock.patch.object(sched, "datetime") as clock, redirect_stdout(io.StringIO()) as printed:
            clock.now.return_value.date.return_value = FRI
            sched.main(["schedule", "today"])
            sched.main(["schedule", "tomorrow"])
        self.assertEqual(output.read_text(), "run=true\nrun=false\n")
        self.assertIn("Sat 31 Oct is not an episode day", printed.getvalue())


if __name__ == "__main__":
    unittest.main()
