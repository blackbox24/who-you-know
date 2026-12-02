from django.test import TestCase, override_settings
from django.urls import reverse


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class HomePageTests(TestCase):
    def test_homepage_renders_landing_sections_and_faq(self):
        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Get started")
        self.assertContains(response, 'id="about"')
        self.assertContains(response, 'id="testimonials"')
        self.assertContains(response, 'id="faq"')
        self.assertContains(response, 'id="footer"')
        self.assertContains(response, "site-footer__transition")
        self.assertContains(response, "What if I leave checkout without paying")
        self.assertContains(response, "Does Who You Know guarantee or insure funds?")
        self.assertEqual(response.content.count(b'class="faq-item"'), 18)

    def test_testimonials_are_not_fabricated(self):
        response = self.client.get(reverse("home"))

        self.assertContains(response, "We’re not publishing made-up success stories.")

    def test_header_uses_brand_mark_and_favicon(self):
        response = self.client.get(reverse("home"))

        self.assertContains(response, 'aria-label="Who You Know home"')
        self.assertContains(response, "images/who-you-know-mark.svg")
