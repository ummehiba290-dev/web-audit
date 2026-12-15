import unittest

from supabase_url import normalize_supabase_base


class SupabaseUrlNormalizationTests(unittest.TestCase):
    def test_project_root_is_unchanged(self):
        self.assertEqual(normalize_supabase_base("https://xyz.supabase.co"), "https://xyz.supabase.co")

    def test_rest_v1_suffix_and_trailing_slash_are_removed(self):
        self.assertEqual(normalize_supabase_base("https://xyz.supabase.co/rest/v1/"), "https://xyz.supabase.co")

    def test_repeated_rest_v1_suffixes_are_removed(self):
        self.assertEqual(normalize_supabase_base("https://xyz.supabase.co/rest/v1/rest/v1///"), "https://xyz.supabase.co")


if __name__ == "__main__":
    unittest.main()
