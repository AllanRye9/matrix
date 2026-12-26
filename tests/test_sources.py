import json
import re
import unittest
from pathlib import Path

from jobbot.extract import enrich, parse_listing
from jobbot.models import Job

SOURCES = {s["name"]: s for s in json.loads(
    (Path(__file__).resolve().parent.parent / "sources.json").read_text(encoding="utf-8"))}

# URL paths as seen on each site in December 2026.
SAMPLES = {
    "GeezJobs Uganda": "/job-detail/quality-controller-newrest",
    "Development Careers (NGO/UN)": "/jobs/protection-team-leader-2",
    "Work.co.ug": "/jobs/askari-mityana-municipal-council-714903",
    "NextRoleHub": "/job/senior-mining-engineer-unmc/",
}


class NewSourcesTest(unittest.TestCase):
    def test_patterns(self):
        for name, path in SAMPLES.items():
            self.assertRegex(path, re.compile(SOURCES[name]["link_pattern"]), name)

    def test_view_details_prefix(self):
        jobs = parse_listing('<a href="/job-detail/x-y">View Details \u2013 Credit Controller</a>',
                             "https://ug.geezjobs.com/", "g", "^/job-detail/")
        self.assertEqual(jobs[0].title, "Credit Controller")

    def test_title_from_heading(self):
        job, _ = enrich(Job("w", "long card text", "https://work.co.ug/jobs/a"),
                        "<h1>Askari at Mityana Municipal Council</h1>", True)
        self.assertEqual((job.title, job.company), ("Askari", "Mityana Municipal Council"))


if __name__ == "__main__":
    unittest.main()
