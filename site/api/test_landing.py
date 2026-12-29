"""First-party landing events and completed GitHub registrations."""
import datetime
import io
import json
import queue
import re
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
        visits = patch.object(landing, '_visits', landing.collections.OrderedDict())
        visits.start()
        self.addCleanup(visits.stop)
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

    def page(self, path, headers=None, method='GET'):
        request = urllib.request.Request(self.base + path, method=method, headers={
            'Accept': 'text/html', 'Sec-Fetch-Dest': 'document', 'Sec-Fetch-Mode': 'navigate', **(headers or {})})
        with urllib.request.urlopen(request) as r:
            self.html = r.read()
            view = re.search(rb'data-view="([0-9a-f]{32})"', self.html)
            if view:
                self.assertEqual(self.send('$pageview', view=view[1].decode())[0], 202)
            return r.status, r.headers

    def test_documents_and_clicks_are_counted_once(self):
        for path in ['/challenge/', '/challenge/how/', '/challenge/about/', '/challenge/process/',
                     '/challenge/research/', '/challenge/problems', '/challenge/account']:
            self.assertEqual(self.page(path)[0], 200)
            event = self.events.get(timeout=1)
            self.assertEqual(event['event'], '$pageview')
            self.assertEqual(event['properties']['$pathname'], path)
            self.assertEqual(event['properties']['$current_url'], server.BASE + path)
        self.assertEqual(self.send('$pageview')[0], 204)  # pre-deploy browser tab
        self.assertEqual(self.send('join_clicked', choice='hero')[0], 202)
        self.assertEqual(self.events.get(timeout=1)['event'], 'join_clicked')
        self.assertTrue(self.events.empty())

    def test_muse_page_and_copies_keep_their_source(self):
        self.page('/challenge/muse/?s=x1', {'Referer': 'https://t.co/secret'})
        view = self.events.get(timeout=1)
        self.assertEqual(view['properties']['$pathname'], '/challenge/muse/')
        token = re.search(rb'data-view="([0-9a-f]{32})"', self.html)[1].decode()
        self.assertEqual(self.send('prompt_copied', choice='muse', view=token)[0], 202)
        copy = self.events.get(timeout=1)
        self.assertEqual(copy['distinct_id'], view['distinct_id'])
        props = copy['properties']
        self.assertEqual((props['utm_source'], props['utm_content'], props['mode'], props['$pathname']),
                         ('x', 'x1', 'muse', '/challenge/muse/'))
        self.assertEqual(self.send('prompt_copied', choice='muse', view='expired')[0], 202)
        self.assertEqual(self.events.get(timeout=1)['properties']['$pathname'], '/challenge/muse/')

    def test_landing_offers_the_sandbox_and_one_agent_line(self):
        html = (test_accounts.HERE.parent / 'dist/challenge/index.html').read_text()
        self.assertEqual(re.findall(r'data-mode="(\w+)"', html), ['run', 'any'])
        for old in ('Quickstart', 'Keep going', 'keep-going', 'claim one', 'does one task'):
            self.assertNotIn(old, html)
        self.assertEqual(self.send('prompt_copied', choice='any')[0], 202)

    def test_no_background_or_private_traffic(self):
        for h in [{'Sec-Fetch-Dest':'empty'}, {'User-Agent':'Twitterbot/1.0'}, {'Sec-Purpose':'prefetch'},
                  {'DNT':'1'}, {'Sec-GPC':'1'}, {'User-Agent':'TelegramBot (like TwitterBot)'}]:
            self.page('/challenge/', h)
        self.page('/challenge/', method='HEAD')
        self.page('/challenge/api/health')
        self.page('/challenge/admin/live')
        self.assertTrue(self.events.empty())
        self.page('/challenge/?s=t2&token=secret', {'Referer': 'https://t.co/secret'})
        props = self.events.get(timeout=1)['properties']
        self.assertEqual((props['utm_source'], props['utm_content']), ('telegram', 't2'))
        self.assertNotIn('secret', str(props))
        self.assertEqual(landing.page_path('/challenge/invite/secret', {}), '/challenge/invite')
        self.assertEqual(landing.page_path('/science', {'q':'secret'}), '/science/search')
        self.assertEqual(landing.page_path('/science', {'view':'graph'}), '/science/graph')
        self.assertEqual(landing.page_path('/science/secret', {}), '/science/record')
        self.assertEqual(self.send('commons_view', choice='questions')[0], 202)
        self.assertEqual(self.events.get(timeout=1)['properties']['$pathname'], '/science/questions')
        self.assertEqual(self.send('commons_view', choice='secret')[0], 400)

    def test_visit_spans_documents_and_commons(self):
        for path in ['/challenge/?$session_id=' + self.visit, '/challenge/how/', '/challenge/']:
            self.assertNotIn('Set-Cookie', self.page(path)[1])
        self.send('commons_view', choice='graph')
        views = [self.events.get(timeout=1) for _ in range(4)]
        self.assertEqual(len({e['distinct_id'] for e in views}), 1)
        sessions = {e['properties']['$session_id'] for e in views}
        self.assertEqual(len(sessions), 1)
        session = uuid.UUID(sessions.pop())
        self.assertEqual(session.version, 7)
        self.assertNotEqual(str(session), self.visit)
        stamp = datetime.datetime.fromisoformat(views[0]['timestamp'])
        self.assertEqual(session.int >> 80, int(stamp.timestamp() * 1000))
        self.page('/challenge/', {'User-Agent':'Different browser'})
        self.assertNotEqual(self.events.get(timeout=1)['distinct_id'], views[0]['distinct_id'])

    def test_exit_and_metrics_bound_to_one_document(self):
        self.page('/challenge/?token=secret')
        view = self.events.get(timeout=1)
        match = re.search(rb'data-view="([0-9a-f]{32})"', self.html)
        self.assertIsNotNone(match)
        token = match[1].decode()
        self.assertEqual(self.send('$pageleave', view='invalid')[0], 204)
        self.assertEqual(self.send('$web_vitals', view=token, metrics={'LCP':-1})[0], 204)
        self.assertEqual(self.send('$web_vitals', view=token, metrics={'LCP':123, 'url':'secret'})[0], 202)
        self.assertEqual(self.send('$pageleave', view=token, duration=4, depth=[100, 600, 400, 1200])[0], 202)
        self.assertEqual(self.send('$pageleave', view=token, duration=4)[0], 204)
        metrics, leave = list(self.events.queue)
        self.assertEqual(metrics['properties']['$web_vitals_LCP_value'], 123)
        self.assertEqual(leave['properties']['$prev_pageview_duration'], 4)
        self.assertEqual(leave['properties']['$prev_pageview_max_scroll_percentage'], .75)
        self.assertAlmostEqual(leave['properties']['$prev_pageview_max_content_percentage'], 1000/1200, places=3)
        self.assertEqual(leave['properties']['$prev_pageview_pathname'], '/challenge/')
        for e in [metrics, leave]:
            self.assertEqual(e['distinct_id'], view['distinct_id'])
            self.assertEqual(e['properties']['$session_id'], view['properties']['$session_id'])
            self.assertNotIn('secret', str(e))
        self.page('/challenge/', {'DNT':'1'})
        self.assertNotIn(b'data-view=', self.html)

    def test_visit_expires_after_inactivity(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        with patch('landing.time.monotonic', side_effect=[0, 1700, 3500]):
            first = landing.visit('127.0.0.1', {}, now)
            self.assertEqual(first, landing.visit('127.0.0.1', {}, now))
            self.assertNotEqual(first, landing.visit('127.0.0.1', {}, now))

    def test_html_fetch_without_navigation(self):
        self.page('/challenge/', {'Sec-Fetch-Dest':'', 'Sec-Fetch-Mode':''})
        self.page('/challenge/', {'User-Agent':'Mozilla/5.0 HeadlessChrome/124'})
        self.assertTrue(self.events.empty())

    def test_campaign_actions_and_registration(self):
        tags = dict(utm_source='telegram', utm_medium='social', utm_campaign='launch', utm_content='group-a')
        status, headers = self.page('/challenge/?' + urllib.parse.urlencode(tags) + '&token=secret',
                                    {'Cookie': f'lc_visit={self.visit}', 'Referer': 'https://example.com/secret'})
        self.assertEqual(status, 200)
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
        for value in ('secret', 'octo-cat', self.visit, 'example.com/secret', state):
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
        self.assertEqual(self.send('prompt_copied', choice='any', utm_source='https://private', utm_medium='lck_secret',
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
            self.assertEqual(self.send('github_signup_clicked', headers={header: '1'})[0], 204)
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

class Acquisition(unittest.TestCase):
    def test_referrer(self):
        tags = landing.source_tags({'utm_term':'New Labs','utm_id':'123'}, {'Referer':'https://news.example.org/private?a=secret'})
        self.assertEqual(tags['$referrer'], 'https://news.example.org/')
        self.assertEqual(tags['utm_term'], 'new-labs')
        self.assertEqual(tags['utm_id'], '123')
        self.assertNotIn('secret', str(tags))

    def test_confirmation(self):
        h = {'Sec-Fetch-Dest':'document','Sec-Fetch-Mode':'navigate'}
        with patch.object(landing,'TOKEN','test'), patch.object(landing,'pending',queue.Queue()) as events:
            token = landing.document(landing.ORIGINS[0], '/challenge/t/848', h, '8.8.8.8')
            self.assertTrue(events.empty())
            for _ in range(2):
                landing.followup({'event':'$pageview','view':token})
            self.assertEqual(events.qsize(),1)

    def test_compressed_html(self):
        import gzip
        from unittest.mock import Mock
        handler = Mock(command='GET', path='/science?q=test', headers={}, wfile=io.BytesIO())
        with patch.object(server,'client_ip',return_value='127.0.0.1'), patch.object(landing,'document',return_value='example'):
            server.Handler.send(handler, 200, gzip.compress(b'<head></head>'), 'text/html', {'Content-Encoding':'gzip'})
        self.assertIn(b'data-view="example"', gzip.decompress(handler.wfile.getvalue()))

    def test_visit_retains_acquisition(self):
        h = {'Sec-Fetch-Dest':'document','Sec-Fetch-Mode':'navigate','Referer':'https://news.example.org/story'}
        with patch.object(landing,'TOKEN','test'), patch.object(landing,'pending',queue.Queue()) as events, patch.object(landing,'_visits',landing.collections.OrderedDict()):
            token = landing.document(landing.ORIGINS[0], '/challenge/?utm_campaign=trial', h, '8.8.8.8')
            landing.followup({'event':'$pageview','view':token})
            landing.capture('$pageview', {}, '/science/graph', '8.8.8.8', {})
            first, second = [events.get_nowait()['properties'] for _ in range(2)]
            self.assertEqual(first['$session_id'], second['$session_id'])
            self.assertEqual(second['lc_entry_referring_domain'], 'news.example.org')
            self.assertEqual(second['lc_entry_utm_campaign'], 'trial')
            self.assertNotIn('8.8.8.8', str(second))
            self.assertNotIn('story', str(second))

    def test_geo_limits(self):
        with patch.object(landing, '_geo') as db:
            db.get.return_value = {'country':{'iso_code':'ES','names':{'en':'Spain'}},
                'subdivisions':[{'names':{'en':'Catalonia'}}], 'city':{'names':{'en':'Barcelona'}},
                'location':{'latitude':41.4}}
            self.assertEqual(landing.geography('8.8.8.8'), {'$geoip_country_code':'ES',
                '$geoip_country_name':'Spain','$geoip_subdivision_1_name':'Catalonia','$geoip_city_name':'Barcelona'})
