import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobbot import runner
from jobbot.districts import district_of
from jobbot.extract import enrich, split_title
from jobbot.models import Job
from jobbot.store import Store
from jobbot.waha import format_message


class DistrictTest(unittest.TestCase):
    def test_detection(self):
        self.assertEqual(district_of("Driver - Gulu"), "Gulu")
        self.assertEqual(district_of("Officer", "Entebbe"), "Wakiso")
        self.assertEqual(district_of("Kampala and Lira"), "Lira")
        self.assertEqual(district_of("Officer", ""), "")
        job, _ = enrich(Job("s", "Nurse", "https://x/a"), "<p>Duty Station: Arua</p><footer>Kampala</footer>")
        self.assertEqual(job.district, "Arua")
        self.assertIn("District: Arua", format_message(job))

    def test_deadline_tail_is_cut(self):
        self.assertEqual(split_title("Planner at Arua District Local Government | Deadline: 14 January 2027"),
                         ("Planner", "Arua District Local Government"))

    def run_with(self, titles, limit):
        jobs = [Job("s", t, f"https://x/{i}", detail_page=False) for i, t in enumerate(titles)]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(runner, "collect", return_value=(jobs, "ok")), \
                mock.patch("builtins.print") as out:
            store = Store(str(Path(d) / "s.db"))
            runner.run([{"name": "s"}], None, store, None, limit, dry_run=True)
            store.close()
        return [c.args[0].split("*")[1].removeprefix("New Job: ") for c in out.call_args_list]

    def test_upcountry_goes_first(self):
        titles = ["A Kampala", "B Kampala", "C Kampala", "D Gulu", "E Mbale"]
        self.assertEqual(self.run_with(titles, 3), ["A Kampala", "D Gulu", "E Mbale"])

    def test_held_jobs_fill_spare_room(self):
        self.assertEqual(len(self.run_with(["A Kampala", "B Kampala", "C Kampala"], 3)), 3)


if __name__ == "__main__":
    unittest.main()
