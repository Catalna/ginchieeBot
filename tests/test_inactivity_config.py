import importlib
import os
import unittest


class InactivityConfigTests(unittest.TestCase):
    def test_config_exposes_monitored_admin_days_and_hour(self):
        os.environ["MONITORED_USER_ID"] = "6668307937"
        os.environ["ADMIN_USER_ID"] = "8531988372"
        os.environ["INACTIVITY_DAYS"] = "3"
        os.environ["INACTIVITY_CHECKIN_HOUR"] = "9"

        import config.settings as settings

        settings = importlib.reload(settings)

        self.assertEqual(settings.MONITORED_USER_ID, 6668307937)
        self.assertEqual(settings.ADMIN_USER_ID, 8531988372)
        self.assertEqual(settings.INACTIVITY_DAYS, 3)
        self.assertEqual(settings.INACTIVITY_CHECKIN_HOUR, 9)


if __name__ == "__main__":
    unittest.main()
