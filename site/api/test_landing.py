"""First-party landing events and completed GitHub registrations."""
import io
import json
import queue
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import landing
import server
import test_accounts


class Landing(test_accounts.Fixture):
    visit = '5090536c-d208-4e0f-a8bd-89ea51bd625e'

    def setUp(self):
        super().setUp()
        self.events = queue.Queue()
        for obj, name, value in [(landing, 'pending', self.events), (landing, 'TOKEN', 'test'),
                                 (server, 'BASE', landing.ORIGINS[0])]:
            change = patch.object(obj, name, value)
            change.start()
            self.addCleanup(change.stop)

    def send(self, event='$pageview', headers=None, **extra):
        data = json.dumps(dict(event=event, visit=self.visit, **extra)).encode()
        request = urllib.request.Request(self.base + '/challenge/api/visit', data, {
            'Origin': server.BASE, 'Content-Type': 'application/json', **(headers or {})})
        try:
            with urllib.request.urlopen(request) as r:
                return r.status, r.headers
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers

    def test_visit_and_registration(self):
        status, headers = self.send(utm_source='news', utm_medium='lck_secret',
                                    referrer='example.com', token='secret', url='?code=secret')
        self.assertEqual(status, 202)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        cookie = 'lc_visit=' + self.cookies(headers)['lc_visit']
        self.assertEqual(self.send('prompt_copied', {'Cookie': cookie}, choice='run')[0], 202)
        for _ in range(2):
            _, _, headers = self.req('/challenge/auth/github', cookie=cookie)
            state = self.cookies(headers)['lc_oauth']
            status, _, _ = self.req(f'/challenge/auth/github/callback?state={state}&code=good-code',
                                    cookie=f'{cookie}; lc_oauth={state}')
            self.assertEqual(status, 303)
        events = list(self.events.queue)
        self.assertEqual([e['event'] for e in events], ['$pageview', 'prompt_copied', 'registration_completed'])
        self.assertEqual(events[0]['properties']['utm_source'], 'news')
        self.assertEqual(events[0]['properties']['$referring_domain'], 'example.com')
        self.assertEqual(events[1]['properties']['mode'], 'run')
        self.assertNotIn('secret', json.dumps(events))
        self.assertNotIn('octo-cat', json.dumps(events))
        for event in events:
            self.assertEqual(event['distinct_id'], self.visit)
            self.assertEqual(event['properties']['$session_id'], self.visit)
            self.assertFalse(event['properties']['$process_person_profile'])

    def test_browser_cannot_report_signups_or_custom_events(self):
        for event, choice in [('registration_completed', None), ('$identify', None), ('prompt_copied', 'oops')]:
            self.assertEqual(self.send(event, choice=choice)[0], 400)
        self.assertEqual(self.send(headers={'Origin': 'https://other.example'})[0], 403)
        self.visit = 'lck_secret'
        self.assertEqual(self.send()[0], 400)
        self.assertTrue(self.events.empty())

    def test_disabled(self):
        for header in ['DNT', 'Sec-GPC']:
            self.assertEqual(self.send(headers={header: '1'})[0], 204)
        with patch.object(landing, 'TOKEN', None):
            self.assertEqual(self.send()[0], 204)
        with patch.object(server, 'BASE', self.base):
            self.assertEqual(self.send(headers={'Origin': landing.ORIGINS[0]})[0], 204)
        self.assertTrue(self.events.empty())


class Delivery(unittest.TestCase):
    def test_ingestion_status(self):
        for status, accepted in [('Ok', True), (1, True), (0, False)]:
            response = io.BytesIO(json.dumps({'status': status}).encode())
            with patch('urllib.request.urlopen', return_value=response):
                self.assertEqual(landing.send({'event': '$pageview'}), accepted)
