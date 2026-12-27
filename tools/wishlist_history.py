"""Choose notices from automatic observations, using calendar dates in Moscow."""

from datetime import date
from hashlib import sha256


BROKEN = {'missing', 'removed', 'delisted', 'home'}
OUT_OF_STOCK = {'sold_out', 'unavailable'}
INCONCLUSIVE = {'unknown', 'suspicious'}


def link_key(url):
    # The artifact does not need the shop's URL, its parameters or the page text.
    return sha256(url.encode()).hexdigest()


def elapsed(day, since, days):
    return not since or (day - date.fromisoformat(since)).days >= days


def advance(old, kind, day):
    now = day.isoformat()
    row = dict(old, checked=now)
    row.setdefault('first_seen', now)
    if kind in INCONCLUSIVE:
        row['failures'] = old.get('failures', 0) + 1
        if kind == 'suspicious':
            row['status'] = 'SUSPICIOUS'
        elif elapsed(day, old.get('last_ok', row['first_seen']), 30):
            row['status'] = 'STALE'
        else:
            row['status'] = 'BLOCKED'
        return row

    row.update(last_known=kind, known_on=now, failures=0)
    if kind == 'ok':
        row.update(status='OK', last_ok=now)
        for field in ('since', 'last_alert', 'last_shown'):
            row.pop(field, None)
    else:
        row['status'] = 'BROKEN' if kind in BROKEN else 'OUT_OF_STOCK'
        category = BROKEN if kind in BROKEN else OUT_OF_STOCK
        if old.get('last_known') not in category:
            row['since'] = now
            row.pop('last_alert', None)
    return row


def decide(previous, observations, sole, day, *, weekly=False, report=False):
    """Return a proposed snapshot, confirmed alerts and the weekly review queue.

    Publish this snapshot only once the notification step succeeds. Manual counts
    update observations but never acknowledge an alert or move the review queue.
    """
    prior = previous.get('links', {})
    rows = {url: advance(prior.get(link_key(url), {}), kind, day)
            for url, kind in observations.items()}
    snapshot = {'version': 1, 'links': {link_key(url): row for url, row in rows.items()},
                'last_batch': previous.get('last_batch')}
    if rows and all(k in INCONCLUSIVE for k in observations.values()):
        snapshot['outage_alert'] = previous.get('outage_alert')
        if not report and elapsed(day, snapshot['outage_alert'], 30):
            snapshot['outage_alert'] = day.isoformat()
        return snapshot, [], []
    if report:
        return snapshot, [], []

    alerts, queue = [], []
    for url, row in rows.items():
        known = row.get('last_known')
        if known in BROKEN or (row['status'] == 'OUT_OF_STOCK' and elapsed(day, row['since'], 7)):
            if elapsed(day, row.get('last_alert'), 30):
                alerts.append(url)
                row['last_alert'] = day.isoformat()
        elif (row['status'] in ('BLOCKED', 'STALE') and elapsed(day, row.get('last_ok'), 30)
              and elapsed(day, row.get('last_shown'), 28)):
            # A never-verified address enters on the first scheduled check.
            queue.append(url)

    batch = []
    if weekly and queue and elapsed(day, snapshot['last_batch'], 7):
        # Oldest selection first. Within a round prefer a wish's only offer.
        queue.sort(key=lambda u: (rows[u].get('last_shown', ''), u not in sole,
                                  rows[u].get('last_ok', ''), rows[u]['first_seen'], link_key(u)))
        batch = queue[:7]
        snapshot['last_batch'] = day.isoformat()
        for url in batch:
            rows[url]['last_shown'] = day.isoformat()
    return snapshot, alerts, batch
