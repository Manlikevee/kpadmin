from django.test import TestCase
from django.urls import reverse


class BookFeatureTests(TestCase):
    """The home page carries the block for the Word of the Day book."""

    def setUp(self):
        self.html = self.client.get(reverse("core:home")).content.decode()

    def test_block_is_on_the_home_page_once(self):
        self.assertEqual(self.html.count('id="kpBookTitle"'), 1)
        self.assertIn("Word of the Day, Volume One", self.html)
        self.assertIn("173 devotionals", self.html)

    def test_button_goes_to_the_link_the_church_gave_in_a_new_tab(self):
        self.assertEqual(self.html.count('href="https://amzn.eu/d/0eS18ykF"'), 1)
        start = self.html.index('href="https://amzn.eu/d/0eS18ykF"')
        tag = self.html[start:self.html.index(">", start)]
        self.assertIn('target="_blank"', tag)
        self.assertIn("noopener", tag)

    def test_image_is_served_and_described(self):
        self.assertRegex(self.html, r'src="[^"]*word-of-the-day-volume-one[^"]*\.jpg"')
        self.assertIn("by Gentle Donald", self.html)

    def test_block_comes_after_the_hero_and_before_the_service_times(self):
        self.assertLess(self.html.index('id="kpBookTitle"'), self.html.index('class="times"'))
