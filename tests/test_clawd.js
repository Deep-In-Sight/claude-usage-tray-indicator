// Unit tests for the Clawd block helpers (no shell, no D-Bus).
//
// Run from the repo:  gjs -m tests/test_clawd.js

import {
    accountStateOf, clawdBlock, linkDot, shouldFetchOnRequest, usageArgs,
} from '../claude-usage@localhost/clawd.js';
import {SIGN_IN_EXPIRED, parseLimits} from '../claude-usage@localhost/usage.js';
import {SAMPLE, equal, report} from './fixtures.js';

const now = new Date(2026, 11, 10, 18, 5, 0);   // local time
const base = {
    link: 'connected', last_seen: Math.floor(now.getTime() / 1000), fw: '1.0.0', board: 'lowcost',
    mode: 'ble', power: 'awake', battery_pct: 82, battery_mv: 3990, on_usb: false,
    charging: false, charged: false, last_usage_age_s: 120,
};
const st = extra => ({...base, ...extra});

// -- block text
{
    equal(clawdBlock(null, now), {title: 'Clawd link not running', pill: null, rows: [], hint: '', showPair: false},
        'helper not running');
    equal(linkDot(null), null, 'no dot without the helper');

    const b = clawdBlock(st({}), now);
    equal(b.title, 'Clawd', 'connected title');
    equal(b.pill, {text: 'connected', kind: 'ok'}, 'connected pill');
    equal(b.rows, [
        {key: 'Battery', value: '82% · on battery', icon: 'battery-level-80-symbolic'},
        {key: 'State', value: 'awake · BLE mode'},
        {key: 'Showing', value: 'numbers from 2 min ago'},
    ], 'connected rows');
    equal(b.showPair, false, 'connected: no Pair');
    equal(linkDot(st({})), 'connected', 'connected dot');

    const bat = extra => clawdBlock(st(extra), now).rows[0];
    equal(bat({on_usb: true, charging: true}),
        {key: 'Battery', value: '82% · charging', icon: 'battery-level-80-charging-symbolic'}, 'charging');
    equal(bat({on_usb: true, charged: true, battery_pct: 100}),
        {key: 'Battery', value: '100% · charged', icon: 'battery-level-100-charged-symbolic'}, 'charged');
    equal(bat({on_usb: true, battery_pct: -1}),
        {key: 'Battery', value: 'unknown · on USB', icon: 'battery-missing-symbolic'}, 'unknown battery on USB');
    equal(bat({battery_pct: 4}).icon, 'battery-level-0-symbolic', 'near-empty icon');
    equal(clawdBlock(st({last_usage_age_s: -1}), now).rows[2].value, 'no numbers yet',
        'no numbers received yet');
}
{
    const seen = Math.floor(new Date(2026, 11, 10, 17, 40, 0).getTime() / 1000);
    for (const link of ['away', 'connecting', 'paused']) {
        const b = clawdBlock(st({link, last_seen: seen, battery_pct: 78}), now);
        equal(b.pill, {text: 'asleep', kind: 'off'}, `${link} pill`);
        equal(b.rows, [{key: 'Last seen', value: '17:40 · battery 78%'}], `${link} rows`);
        equal(b.hint, 'Pat its head to wake it', `${link} hint`);
        equal(b.showPair, false, `${link}: no Pair`);
        equal(linkDot(st({link})), 'away', `${link} dot`);
    }
    equal(clawdBlock(st({link: 'away', last_seen: 0, battery_pct: -1}), now).rows[0].value,
        'not seen yet', 'away and never seen');
}
{
    const b = clawdBlock(st({link: 'unpaired'}), now);
    equal(b, {title: 'Clawd', pill: {text: 'not paired', kind: 'off'}, rows: [],
        hint: "Hold Clawd's head ~6 s until its eyes turn purple, then click Pair.", showPair: true},
    'unpaired');
    equal(linkDot(st({link: 'unpaired'})), null, 'unpaired: no dot');
    equal(clawdBlock(st({link: 'pairing'}), now).pill.text, 'pairing', 'pairing pill');
    equal(clawdBlock(st({link: 'pairing'}), now).showPair, false, 'pairing: no second Pair');
}

// -- account state
{
    equal(accountStateOf(SIGN_IN_EXPIRED), 'signed_out', 'sign-in expired');
    equal(SIGN_IN_EXPIRED, 'Sign-in expired: open Claude Code to renew it', 'exported text');
    equal(accountStateOf('Not signed in: no Claude Code login found'), 'signed_out', 'not signed in');
    equal(accountStateOf("Offline: can't reach api.anthropic.com"), 'unreachable', 'offline');
    equal(accountStateOf(null), 'ok', 'null');
    equal(accountStateOf(undefined), 'ok', 'undefined');
}

// -- PushUsage arguments
{
    equal(usageArgs(parseLimits(SAMPLE), 1000, null, 1120),
        [71, 1795276800, true, 76, 1795276800, 'ok', 120], 'sample');
    equal(usageArgs(parseLimits({}), 0, null, 5), null, 'nothing yet: no push');
    equal(usageArgs(parseLimits({}), 0, "Offline: can't reach api.anthropic.com", 5), null,
        'offline before any numbers: no push');
    equal(usageArgs(parseLimits({}), 0, SIGN_IN_EXPIRED, 5), [0, 0, false, 0, 0, 'signed_out', 0],
        'signed out before any numbers');
    equal(usageArgs(parseLimits(SAMPLE), 1000, "Offline: can't reach api.anthropic.com", 1300)[5],
        'unreachable', 'old numbers with offline note');
    const noFable = parseLimits({seven_day: SAMPLE.seven_day});
    equal(usageArgs(noFable, 1000, null, 1000), [71, 1795276800, false, 0, 0, 'ok', 0], 'no Fable limit');
    equal(usageArgs({weekly: {percent: 50, resetsAt: null}, scoped: {percent: null, resetsAt: null}},
        1000, null, 999)[6], 0, 'clock going back never gives a negative age');
}
{
    // Account switch (generation bump): numbers are dropped, then the new
    // account's reply is what gets pushed.
    const other = JSON.parse(JSON.stringify(SAMPLE));
    other.limits[0].percent = 12;
    other.limits[1].percent = 3;
    let limits = parseLimits(SAMPLE), lastOk = 1000;
    equal(usageArgs(limits, lastOk, null, 1010)[0], 71, 'before switch');
    limits = parseLimits({});
    lastOk = 0;
    equal(usageArgs(limits, lastOk, null, 1020), null, 'right after switch: nothing pushed');
    limits = parseLimits(other);
    lastOk = 1030;
    equal(usageArgs(limits, lastOk, null, 1030), [12, 1795276800, true, 3, 1795276800, 'ok', 0],
        'new account numbers');
}

// -- refresh requests
{
    equal(shouldFetchOnRequest(0, 59999), false, 'under 60 s');
    equal(shouldFetchOnRequest(0, 60000), true, 'at 60 s');
    equal(shouldFetchOnRequest(0, 120000, 300000), false, 'tap during 429 back-off: no fetch');
    equal(shouldFetchOnRequest(0, 300000, 300000), true, 'tap once back-off is over');
    equal(shouldFetchOnRequest(250000, 300000, 300000), false, 'back-off over but last fetch under 60 s ago');
    equal(shouldFetchOnRequest(0, 120000, 0), true, 'no back-off');
}

report();
