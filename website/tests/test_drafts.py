import hashlib
import json
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase

from website.models import LogEntry

SLUG = '261216-wip'
URL = f'/log/{SLUG}/'
ADD = '/admin/website/logentry/add/'


class DraftTests(TestCase):
    """Drafts, driven through the real admin form and checked from the public site."""

    def setUp(self):
        self.admin = Client()
        self.admin.force_login(User.objects.create_superuser('author'))

    def submit(self, button, **fields):
        entry = LogEntry.objects.filter(slug=SLUG).first()
        url = f'/admin/website/logentry/{entry.pk}/change/' if entry else ADD
        response = self.admin.post(url, {
            'title': 'wip', 'slug': SLUG, 'content_markdown': 'unfinished thought',
            'publish_date_0': '2026-12-16', 'publish_date_1': '12:00:00',
            'assets-TOTAL_FORMS': 0, 'assets-INITIAL_FORMS': 0,
            button: '1', **fields,
        })
        self.assertEqual(response.status_code, 302)  # 200 would mean the form had errors
        return response

    def assertPublic(self, visible):
        self.assertEqual(self.client.get(URL).status_code, 200 if visible else 404)
        for listing in ('/log/', '/log/rss.xml'):
            self.assertEqual(b'unfinished thought' in self.client.get(listing).content, visible, listing)

    def test_save_draft_is_hidden_from_the_public(self):
        self.submit('_continue')
        self.assertPublic(False)

    def test_save_draft_again_stays_hidden_and_keeps_the_edit(self):
        self.submit('_continue')
        self.submit('_continue', content_markdown='unfinished thought, longer')
        self.assertPublic(False)
        self.assertEqual(LogEntry.objects.get().content_markdown, 'unfinished thought, longer')

    def test_save_draft_returns_to_the_edit_page(self):
        response = self.submit('_continue')
        self.assertEqual(response.url, f'/admin/website/logentry/{LogEntry.objects.get().pk}/change/')

    def test_author_can_preview_a_draft_from_its_edit_page(self):
        edit_page = self.admin.get(self.submit('_continue').url)
        self.assertContains(edit_page, f'href="{URL}"')
        self.assertContains(self.admin.get(URL), 'unfinished thought')
        self.assertPublic(False)

    def test_publish_makes_a_draft_public(self):
        self.submit('_continue')
        self.submit('_publish')
        self.assertPublic(True)

    def test_publish_without_drafting_first(self):
        self.submit('_publish')
        self.assertPublic(True)

    def test_saving_a_live_entry_keeps_it_live(self):
        self.submit('_publish')
        for button in ('_save', '_continue'):
            self.submit(button)
            self.assertPublic(True)

    def test_unpublish_hides_a_live_entry(self):
        self.submit('_publish')
        self.submit('_unpublish')
        self.assertPublic(False)

    def test_buttons_match_the_state_of_the_entry(self):
        # Enter triggers a form's first submit button, so on a draft that must not be Publish.
        add = self.admin.get(ADD).content.decode()
        self.assertIn('value="Save draft"', add)
        self.assertLess(add.index('value="Save draft"'), add.index('value="Publish"'))
        self.assertNotIn('value="Unpublish"', add)

        self.submit('_publish')
        live = self.admin.get(f'/admin/website/logentry/{LogEntry.objects.get().pk}/change/').content.decode()
        self.assertLess(live.index('value="Save"'), live.index('value="Unpublish"'))
        self.assertNotIn('value="Save draft"', live)
        self.assertNotIn('value="Publish"', live)

    def test_social_posts_wait_for_publish(self):
        with self.captureOnCommitCallbacks() as queued:
            self.submit('_continue', share_to_bluesky='on')
        self.assertEqual(queued, [])
        with self.captureOnCommitCallbacks() as queued:
            self.submit('_publish', share_to_bluesky='on')
        self.assertEqual(len(queued), 1)

    def test_writer_app_neither_sees_nor_overwrites_a_draft(self):
        cache.clear()
        self.submit('_continue')
        auth = {'HTTP_AUTHORIZATION': 'Bearer t'}
        with mock.patch.dict('os.environ', {'WRITER_TOKEN_HASH': hashlib.sha256(b't').hexdigest()}):
            listed = self.client.get('/api/writer/entries', **auth).json()['entries']
            put = self.client.put(
                f'/api/writer/entries/{SLUG}', json.dumps({'title': 'x', 'content_markdown': 'clobbered'}),
                content_type='application/json', **auth)
        self.assertEqual(listed, [])
        self.assertEqual(put.status_code, 409)
        self.assertEqual(LogEntry.objects.get().content_markdown, 'unfinished thought')
        self.assertPublic(False)
