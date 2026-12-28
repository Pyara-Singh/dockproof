import unittest
from unittest.mock import patch

import app


class HealthTest(unittest.TestCase):
    def test_normal_release_is_healthy_in_both_targets(self):
        with patch.object(app, "FAIL_IN_STAGING", False):
            self.assertEqual(app.health("preview"), 200)
            self.assertEqual(app.health("staging"), 200)

    def test_failure_fixture_is_environment_specific(self):
        with patch.object(app, "FAIL_IN_STAGING", True):
            self.assertEqual(app.health("preview"), 200)
            self.assertEqual(app.health("staging"), 503)
