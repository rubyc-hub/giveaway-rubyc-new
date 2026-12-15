import unittest

from dashboard_security import role_for_token


class DashboardRoleTests(unittest.TestCase):
    def test_manager_and_viewer_tokens_have_distinct_permissions(self):
        self.assertEqual(role_for_token("manager-secret", "manager-secret", "viewer-secret"), "manager")
        self.assertEqual(role_for_token("viewer-secret", "manager-secret", "viewer-secret"), "viewer")
        self.assertIsNone(role_for_token("invalid-secret", "manager-secret", "viewer-secret"))


if __name__ == "__main__":
    unittest.main()
