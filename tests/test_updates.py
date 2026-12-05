import json
import unittest
from unittest.mock import Mock, patch

from backend.updates import ReleaseCheck


def checker(repo):
    path = Mock()
    path.read_text.return_value = json.dumps({"version": "0.9.0", "releaseRepo": repo})
    return ReleaseCheck(path)


class ReleaseTests(unittest.TestCase):
    @patch("backend.updates.threading.Thread")
    def test_schedule(self, worker):
        for repo in ("", "org/..", "org/name?query"):
            self.assertIsNone(checker(repo).snapshot())
        worker.assert_not_called()
        check = checker("org/name")
        check.snapshot()
        check.snapshot()
        worker.return_value.start.assert_called_once()

    @patch("backend.updates.httpx.get")
    def test_notice(self, get):
        check = checker("org/name")
        data = get.return_value.raise_for_status.return_value.json
        data.return_value = {"tag_name": "v0.10.0"}
        check._refresh()
        self.assertEqual(check.notice["url"], "https://github.com/org/name/releases/tag/v0.10.0")
        for release in ({"tag_name": "0.9.0"}, {"tag_name": "0.8.0"},
                        {"tag_name": "v2.0.0", "draft": True},
                        {"tag_name": "v2.0.0", "prerelease": True}, {"tag_name": "latest"}):
            data.return_value = release
            check._refresh()
            self.assertIsNone(check.notice)
        get.side_effect = OSError()
        check._refresh()
        self.assertIsNone(check.notice)
