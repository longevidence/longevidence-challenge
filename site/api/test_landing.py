"""First-party landing events and completed GitHub registrations."""
import datetime
import io
import json
import queue
import unittest
import urllib.error
import urllib.request
import uuid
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

    def test_web_analytics_session_per_pageview(self):
        for _ in range(2):
            status, headers = self.send(utm_source='x', **{'$session_id': self.visit})
            self.assertEqual(status, 202)
            self.assertNotIn('Set-Cookie', headers)
        views = [self.events.get_nowait() for _ in range(2)]
        sessions = set()
        for view in views:
            props = view['properties']
            self.assertIn('$session_id', props)
            session = uuid.UUID(props['$session_id'])
            self.assertEqual(session.version, 7)
            self.assertNotEqual(str(session), self.visit)
            stamp = datetime.datetime.fromisoformat(view['timestamp'])
            self.assertEqual(session.int >> 80, int(stamp.timestamp() * 1000))
            sessions.add(session)
        self.assertEqual(len(sessions), 2)

    def test_campaign_actions_and_registration(self):
        tags = dict(utm_source='telegram', utm_medium='social', utm_campaign='launch', utm_content='group-a')
        status, headers = self.send(headers={'Cookie': f'lc_visit={self.visit}'}, **tags,
                                    referrer='example.com', token='secret', url='?code=secret')
        self.assertEqual(status, 202)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.send('prompt_copied', choice='run', **tags)[0], 202)
        query = urllib.parse.urlencode(tags)
        _, html, _ = self.req('/challenge/account?' + query + '&token=secret')
        self.assertIn('/challenge/auth/github?' + query.replace('&', '&amp;'), html)
        self.assertNotIn('secret', html)
        for _ in range(2):
            _, _, headers = self.req('/challenge/auth/github?' + query)
            self.assertNotIn('utm_', headers['Location'])
            self.assertNotIn('group-a', str(headers))
            state = self.cookies(headers)['lc_oauth']
            status, _, _ = self.req(f'/challenge/auth/github/callback?state={state}&code=good-code',
                                    cookie=f'lc_oauth={state}')
            self.assertEqual(status, 303)
            self.assertIsNone(landing.finish(state))
        events = list(self.events.queue)
        self.assertEqual([e['event'] for e in events], ['$pageview', 'prompt_copied', 'registration_completed'])
        self.assertEqual(events[1]['properties']['mode'], 'run')
        self.assertEqual(len({e['distinct_id'] for e in events}), len(events))
        for action in events[1:]:
            self.assertNotIn('$session_id', action['properties'])
        for value in ('secret', 'octo-cat', self.visit, 'example.com', state):
            self.assertNotIn(value, json.dumps(events))
        for event in events:
            self.assertFalse(event['properties']['$process_person_profile'])
            self.assertEqual(landing.campaign(event['properties']), tags)

    def test_untagged_signup_and_opt_out(self):
        for suffix, code in [('', 'good-code'), ('?utm_source=x', 'admin-code')]:
            _, _, headers = self.req('/challenge/auth/github' + suffix)
            state = self.cookies(headers)['lc_oauth']
            with patch.object(landing, 'TOKEN', None if suffix else 'test'):
                status, _, _ = self.req(f'/challenge/auth/github/callback?state={state}&code={code}',
                                        cookie=f'lc_oauth={state}; lc_visit={self.visit}')
                self.assertEqual(status, 303)
        self.assertTrue(self.events.empty())

    def test_campaign_validation(self):
        self.assertEqual(self.send(utm_source='https://private', utm_medium='lck_secret',
                                   utm_campaign=['invalid'], utm_content='me@example.com')[0], 202)
        self.assertEqual(landing.campaign(self.events.get_nowait()['properties']), {'utm_source': 'direct'})
        with patch('landing.time.monotonic', side_effect=[0, 1, 2, 601]):
            landing.remember('a', {'utm_source': 'x'})
            landing.remember('b', {'utm_source': 'telegram'})
            self.assertEqual(landing.finish('b'), {'utm_source': 'telegram'})
            self.assertIsNone(landing.finish('a'))

    def test_browser_cannot_report_signups_or_custom_events(self):
        for event, choice in [('registration_completed', None), ('$identify', None), ('prompt_copied', 'oops')]:
            self.assertEqual(self.send(event, choice=choice)[0], 400)
        self.assertEqual(self.send(headers={'Origin': 'https://other.example'})[0], 403)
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
