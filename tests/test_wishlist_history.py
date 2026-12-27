"""Policy tests use calendar dates and synthetic shop addresses only."""
from datetime import date, timedelta
import json
import unittest

from tools.wishlist_history import decide, link_key


MONDAY = date(2026, 12, 28)
URL = 'https://store.invalid/p?private=one'
CONTROL = 'https://other.invalid/ok'


def run(before, states, day=0, sole=(), weekly=True, report=False):
    return decide(before, {CONTROL: 'ok', **states}, set(sole),
                  MONDAY + timedelta(days=day), weekly=weekly, report=report)


class HistoryTests(unittest.TestCase):
    def test_sunday_manual_summary_then_four_weeks_cover_28_addresses_once(self):
        blocked = {f'https://shop.invalid/{i}': 'unknown' for i in range(28)}
        state, alerts, batch = run({}, blocked, -1, weekly=False, report=True)
        self.assertEqual((alerts, batch), ([], []))
        self.assertNotIn('invalid', json.dumps(state))
        shown = []
        for week in range(4):
            state, alerts, batch = run(json.loads(json.dumps(state)), blocked, week * 7)
            self.assertEqual(len(batch), 7)
            self.assertFalse(set(shown).intersection(batch))
            self.assertEqual(alerts, [])
            shown.extend(batch)
            state, _, rerun = run(state, blocked, week * 7)
            self.assertEqual(rerun, [])
            state, _, manual = run(state, blocked, week * 7 + 4, weekly=False, report=True)
            self.assertEqual(manual, [])
        self.assertEqual(set(shown), set(blocked))
        _, _, next_batch = run(state, blocked, 28)
        self.assertEqual(next_batch, shown[:7])

    def test_sole_links_first_but_shared_and_alternate_offers_do_not_starve(self):
        blocked = {f'https://shop.invalid/{i}': 'unknown' for i in range(9)}
        sole = list(blocked)[2:]
        state, _, first = run({}, blocked, sole=sole)
        self.assertEqual(set(first), set(sole))
        _, _, second = run(state, blocked, 7, sole=sole)
        self.assertEqual(set(second[:2]), set(blocked) - set(sole))

    def test_previously_working_address_ages_at_30_days_and_recovery_clears_risk(self):
        state, _, _ = run({}, {URL: 'ok'})
        state, _, early = run(state, {URL: 'unknown'}, 29)
        self.assertEqual(early, [])
        row = state['links'][link_key(URL)]
        self.assertEqual(row['last_ok'], '2026-12-28')
        self.assertEqual(row['status'], 'BLOCKED')
        state, _, due = run(state, {URL: 'unknown'}, 30)
        self.assertEqual(due, [URL])
        self.assertEqual(state['links'][link_key(URL)]['status'], 'STALE')
        self.assertEqual(state['links'][link_key(URL)]['failures'], 2)
        state, _, _ = run(state, {URL: 'ok'}, 31)
        self.assertEqual(state['links'][link_key(URL)]['failures'], 0)
        self.assertEqual(run(state, {URL: 'unknown'}, 38)[2], [])

    def test_unchanged_problem_is_reminded_after_30_days_and_recurs_after_recovery(self):
        state, fresh, _ = run({}, {URL: 'removed'})
        self.assertEqual(fresh, [URL])
        state, repeat, _ = run(state, {URL: 'removed'}, 29)
        self.assertEqual(repeat, [])
        state, reminder, _ = run(state, {URL: 'removed'}, 30)
        self.assertEqual(reminder, [URL])
        state, _, _ = run(state, {URL: 'ok'}, 31)
        self.assertEqual(run(state, {URL: 'home'}, 32)[1], [URL])

    def test_different_wording_for_the_same_problem_does_not_restart_the_clock(self):
        state, _, _ = run({}, {URL: 'removed'})
        self.assertEqual(run(state, {URL: 'missing'}, 7)[1], [])
        state, _, _ = run({}, {URL: 'sold_out'})
        self.assertEqual(run(state, {URL: 'unavailable'}, 7)[1], [URL])

    def test_short_queue_does_not_repeat_the_same_card_every_week(self):
        state, _, _ = run({}, {URL: 'unknown'})
        self.assertEqual(run(state, {URL: 'unknown'}, 7)[2], [])
        self.assertEqual(run(state, {URL: 'unknown'}, 28)[2], [URL])

    def test_block_does_not_clear_a_confirmed_removal_or_send_it_as_manual(self):
        state, _, _ = run({}, {URL: 'removed'})
        state, alerts, batch = run(state, {URL: 'unknown'}, 7)
        self.assertEqual((alerts, batch), ([], []))
        row = state['links'][link_key(URL)]
        self.assertEqual(row['last_known'], 'removed')
        self.assertEqual(row['last_alert'], '2026-12-28')
        self.assertEqual(run(state, {URL: 'removed'}, 14)[1], [])

    def test_changed_url_has_new_history_and_deleted_urls_disappear(self):
        other = URL + '2'
        first, _, _ = run({}, {URL: 'missing'})
        second, alerts, _ = run(first, {other: 'missing'}, 1)
        self.assertEqual(alerts, [other])
        self.assertNotIn(link_key(URL), second['links'])
        self.assertNotIn('private', json.dumps(second))
        self.assertNotIn(link_key(other), run(second, {}, 2)[0]['links'])

    def test_sold_out_needs_a_later_observation_and_resets_if_restocked(self):
        for kind in ('sold_out', 'unavailable'):
            state, alerts, _ = run({}, {URL: kind})
            self.assertFalse(alerts)
            self.assertEqual(state['links'][link_key(URL)]['status'], 'OUT_OF_STOCK')
            state, alerts, _ = run(state, {URL: kind}, 6)
            self.assertFalse(alerts)
            self.assertEqual(run(state, {URL: kind}, 7)[1], [URL])
            self.assertFalse(run(state, {URL: 'unknown'}, 7)[1])
            state, _, _ = run(state, {URL: 'ok'}, 7)
            self.assertFalse(run(state, {URL: kind}, 14)[1])
            self.assertEqual(run(state, {URL: 'removed'}, 14)[1], [URL])

    def test_manual_summary_never_consumes_the_problem_alert(self):
        state, alerts, _ = run({}, {URL: 'delisted'}, -1, weekly=False, report=True)
        self.assertEqual(alerts, [])
        self.assertEqual(run(state, {URL: 'delisted'})[1], [URL])

    def test_conflicting_observations_do_not_claim_success_or_failure(self):
        state, alerts, batch = run({}, {URL: 'suspicious'})
        self.assertEqual((alerts, batch), ([], []))
        self.assertEqual(state['links'][link_key(URL)]['status'], 'SUSPICIOUS')
        self.assertEqual(run(state, {URL: 'home'}, 7)[1], [URL])

    def test_outage_does_not_advance_the_rotation(self):
        state, alerts, batch = decide({}, {URL: 'unknown'}, set(), MONDAY, weekly=True)
        self.assertEqual((alerts, batch), ([], []))
        self.assertEqual(run(state, {URL: 'unknown'})[2], [URL])
