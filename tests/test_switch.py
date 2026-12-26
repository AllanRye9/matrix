import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import job_poster
import piitrade_status
import status_server
from jobbot import switch
from jobbot.waha import Waha

NOON = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)


class SwitchTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = Path(self.dir.name) / ".env"
        for p in (mock.patch.object(switch, "ENV_FILE", self.env),
                  mock.patch.dict(os.environ, {"STATE_DB": str(Path(self.dir.name) / "s.db")}, clear=True),
                  mock.patch("job_poster.load_dotenv"), mock.patch("piitrade_status.load_dotenv")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def test_values(self):
        self.assertFalse(switch.is_on(switch.JOBS))
        os.environ[switch.JOBS] = " ON "
        self.assertTrue(switch.is_on(switch.JOBS))
        self.env.write_text("PIITRADE_JOB_POSTING=off\n")  # edited while running
        self.assertFalse(switch.is_on(switch.JOBS))

    def test_paused_bots_touch_nothing(self):
        with mock.patch("job_poster.run") as jobs, mock.patch("piitrade_status.piitrade.run") as listings:
            self.assertEqual((job_poster.main([]), piitrade_status.main([])), (0, 0))
        jobs.assert_not_called()
        listings.assert_not_called()

    def test_scheduler_follows_each_switch(self):
        attempted = {}
        with mock.patch("status_server.subprocess.run") as run:
            run.return_value.returncode = 0
            status_server.tick(120, "6-20", attempted, NOON)
            run.assert_not_called()
            os.environ[switch.LISTINGS] = "on"
            status_server.tick(120, "6-20", attempted, NOON)
            status_server.tick(120, "6-20", attempted, NOON)
            self.assertEqual([Path(c.args[0][1]).name for c in run.call_args_list], ["piitrade_status.py"])
            os.environ[switch.JOBS] = "on"
            status_server.tick(120, "6-20", attempted, NOON)
            self.assertEqual(Path(run.call_args.args[0][1]).name, "job_poster.py")

    def test_page_says_paused_not_overdue(self):
        old = [{"at": "2026-01-01T00:00:00+00:00", "exit_code": 0}]
        page = status_server.render("WORKING", "", old, 120, NOON, (switch.JOBS,))
        self.assertIn("Job posting is paused", page)
        self.assertNotIn("has not run", page)

    def test_photo_goes_to_the_channel(self):
        waha = Waha("http://w", "1@newsletter")
        with mock.patch.object(waha.http, "post") as post:
            post.return_value.status_code, post.return_value.ok = 201, True
            waha.post_photo("abc", "cap")
        self.assertEqual(post.call_args.args[0], "http://w/api/sendImage")
        self.assertEqual(post.call_args.kwargs["json"]["chatId"], "1@newsletter")


if __name__ == "__main__":
    unittest.main()
