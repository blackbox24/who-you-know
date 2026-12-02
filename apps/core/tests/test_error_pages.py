from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase, override_settings
from django.views.defaults import bad_request, page_not_found, permission_denied, server_error


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class ErrorPageTests(TestCase):
    @override_settings(DEBUG=False)
    def test_unknown_url_uses_branded_not_found_page(self):
        response = self.client.get("/not-a-real-page/")

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "We couldn’t find that page.", status_code=404)
        self.assertContains(response, 'class="error-scene"', status_code=404)

    def test_default_error_handlers_render_branded_recovery_pages(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        exception = Exception("test error")
        responses = (
            (bad_request(request, exception), 400, "That request didn’t come through clearly."),
            (
                permission_denied(request, exception),
                403,
                "This page isn’t available to this account.",
            ),
            (page_not_found(request, exception), 404, "We couldn’t find that page."),
            (server_error(request), 500, "Something went wrong on our side."),
        )

        for response, status_code, message in responses:
            with self.subTest(status_code=status_code):
                self.assertEqual(response.status_code, status_code)
                self.assertContains(response, message, status_code=status_code)
                self.assertContains(response, 'class="error-scene"', status_code=status_code)
