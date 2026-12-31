import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from playwright.sync_api import sync_playwright

source = Path(__file__).with_name('careerradar_auto_apply.py')
if not source.exists():
    source = Path(__file__).resolve().parents[1] / 'careerradar_auto_apply.py'
spec = importlib.util.spec_from_file_location('auto_apply', source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

URL = 'https://boards.greenhouse.io/example/jobs/12345'
HTML = '''<html><body><h1>Software Engineer</h1><form method="post" action="/example/jobs/12345">
<input id="first_name" required><input id="last_name" required><input id="email" type="email" required>
<input id="phone" required><input id="resume" name="resume" type="file" required>
{extra}<button id="submit_app" type="submit">Submit application</button></form></body></html>'''

class ApplicationTests(unittest.TestCase):
    def test_urls_and_confirmation(self):
        self.assertTrue(module.supported_url(URL))
        for url in ['https://boards.greenhouse.io.evil.test/example/jobs/12345',
                    'https://evil.test/example/jobs/12345', 'http://boards.greenhouse.io/example/jobs/12345']:
            self.assertFalse(module.supported_url(url))
        self.assertTrue(module.confirmation('Thank you for applying!'))
        self.assertFalse(module.confirmation('Submit application'))

    def test_form_with_mocked_network(self):
        with TemporaryDirectory() as tmp, sync_playwright() as pw:
            resume = Path(tmp) / 'resume.pdf'
            resume.write_bytes(b'%PDF-test')
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                posted = []
                def route(r):
                    if r.request.method == 'POST':
                        posted.append(True)
                        r.fulfill(status=200, content_type='text/html', body='<p>Thank you for applying!</p>')
                    else:
                        r.fulfill(status=200, content_type='text/html', body=HTML.format(extra=''))
                page.route('**/*', route)
                job = SimpleNamespace(job_title='Software Engineer')
                profile = {'full_name': 'Test Candidate', 'email': 'test@example.com', 'phone': '1234567890'}
                button = module.fill_form(page, URL, job, profile, resume)
                button.click()
                self.assertTrue(posted)
                self.assertTrue(module.confirmation(page.locator('body').inner_text()))
            finally:
                browser.close()

    def test_required_unknown_is_blocked(self):
        with TemporaryDirectory() as tmp, sync_playwright() as pw:
            resume = Path(tmp) / 'resume.pdf'
            resume.write_bytes(b'%PDF-test')
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.route('**/*', lambda r: r.fulfill(status=200, content_type='text/html',
                    body=HTML.format(extra='<input required name="work_authorization">')))
                with self.assertRaisesRegex(ValueError, 'require review'):
                    module.fill_form(page, URL, SimpleNamespace(job_title='Software Engineer'),
                        {'full_name': 'Test Candidate', 'email': 'test@example.com', 'phone': '123'}, resume)
            finally:
                browser.close()

if __name__ == '__main__':
    unittest.main()
